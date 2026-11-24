"""API -> Bronze. Raw responses stored as-is; nothing is parsed beyond error detection.

load_date is the DAG's logical date ({{ ds }}), so a retry or a cleared run writes to the same partition.
Each extract writes bronze/<source>/_complete/<load_date>.json last; Silver ignores loads without it."""
import os
import time
from datetime import date
from urllib.parse import urlparse

import requests

from pipeline.lake import NonRetryable, ensure_bucket, exists, mark_complete, put_json, redact, seed

BENCHMARKS = ["QQQ", "SPY"]


def _today() -> str:
    return date.today().isoformat()


def _get(url: str, **kwargs) -> requests.Response:
    """requests.get whose errors never contain the URL: AV and FRED put the API key in the query string,
    and Airflow logs and the Telegram alert would otherwise show it."""
    try:
        r = requests.get(url, timeout=60, **kwargs)
        r.raise_for_status()
        return r
    except requests.RequestException as e:
        status = getattr(e.response, "status_code", None)
        msg = f"{type(e).__name__} {status or ''} from {urlparse(url).netloc}"
        # 4xx other than 429 (bad key, bad User-Agent, unknown series) will fail the same way on retry
        err = NonRetryable if status and 400 <= status < 500 and status != 429 else RuntimeError
        raise err(msg) from None  # from None: the original traceback carries the URL


def alpha_vantage(load_date: str | None = None) -> None:
    """22 calls (20 companies + 2 ETFs) on a 25/day free quota. Tickers already pulled for this
    load_date are skipped, so a retry after a failure does not burn quota twice."""
    load_date = load_date or _today()
    if not os.environ.get("AV_API_KEY", "").strip():
        raise NonRetryable("AV_API_KEY is not set in .env")
    ensure_bucket()
    tickers = seed("company_classification").ticker.tolist() + BENCHMARKS
    called = False
    for t in tickers:
        path = f"bronze/alpha_vantage/weekly_adjusted/load_date={load_date}/{t}.json"
        if exists(path):
            continue
        if called:
            time.sleep(13)  # free tier: 5 calls/minute
        r = _get("https://www.alphavantage.co/query", params={
            "function": "TIME_SERIES_WEEKLY_ADJUSTED", "symbol": t, "apikey": os.environ["AV_API_KEY"]})
        called = True
        data = r.json()
        if "Weekly Adjusted Time Series" not in data:
            # quota "Note"/"Information" or "Error Message" (bad key/symbol): a retry minutes later cannot succeed.
            # redact: the quota reply quotes our own API key back at us.
            raise NonRetryable(redact(f"Alpha Vantage refused {t}: {data}"))
        put_json(path, data)
    mark_complete("alpha_vantage", load_date)


def _sec_get(url: str):
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if "@" not in ua:
        raise NonRetryable("SEC_USER_AGENT must be 'Name email@domain' (SEC fair-access policy)")
    r = _get(url, headers={"User-Agent": ua})
    time.sleep(0.15)  # stay under 10 req/s
    return r.json()


def sec(load_date: str | None = None) -> None:
    load_date = load_date or _today()
    ensure_bucket()
    index = _sec_get("https://www.sec.gov/files/company_tickers.json")
    put_json(f"bronze/sec/company_tickers/load_date={load_date}/company_tickers.json", index)
    # Snapshot the seed with each load so sub_industry changes become SCD2 history.
    classification = seed("company_classification")
    put_json(f"bronze/sec/classification/load_date={load_date}/company_classification.json",
             classification.to_dict("records"))
    cik_by_ticker = {row["ticker"]: int(row["cik_str"]) for row in index.values()}
    for t in classification.ticker:
        cik = f"{cik_by_ticker[t]:010d}"
        put_json(f"bronze/sec/submissions/load_date={load_date}/{t}.json",
                 _sec_get(f"https://data.sec.gov/submissions/CIK{cik}.json"))
        put_json(f"bronze/sec/companyfacts/load_date={load_date}/{t}.json",
                 _sec_get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"))
    mark_complete("sec", load_date)


def fred(load_date: str | None = None) -> None:
    load_date = load_date or _today()
    if not os.environ.get("FRED_API_KEY", "").strip():
        raise NonRetryable("FRED_API_KEY is not set in .env")
    ensure_bucket()
    for sid in seed("fred_series").series_id:
        r = _get("https://api.stlouisfed.org/fred/series/observations", params={
            "series_id": sid, "api_key": os.environ["FRED_API_KEY"], "file_type": "json",
            "observation_start": "2013-01-01"})
        put_json(f"bronze/fred/observations/load_date={load_date}/{sid}.json", r.json())
    mark_complete("fred", load_date)
