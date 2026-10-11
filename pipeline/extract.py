"""API -> Bronze. Raw responses stored as-is; nothing is parsed beyond error detection."""
import os
import time
from datetime import date

import requests

from pipeline.lake import ensure_bucket, exists, put_json, seed

BENCHMARKS = ["QQQ", "SPY"]


def _today() -> str:
    return date.today().isoformat()


def alpha_vantage(load_date: str | None = None) -> None:
    """22 calls (20 companies + 2 ETFs) on a 25/day free quota. Tickers already pulled for this
    load_date are skipped, so a retry after a failure does not burn quota twice."""
    load_date = load_date or _today()
    ensure_bucket()
    tickers = seed("company_classification").ticker.tolist() + BENCHMARKS
    called = False
    for t in tickers:
        path = f"bronze/alpha_vantage/weekly_adjusted/load_date={load_date}/{t}.json"
        if exists(path):
            continue
        if called:
            time.sleep(13)  # free tier: 5 calls/minute
        r = requests.get("https://www.alphavantage.co/query", timeout=60, params={
            "function": "TIME_SERIES_WEEKLY_ADJUSTED", "symbol": t, "apikey": os.environ["AV_API_KEY"]})
        r.raise_for_status()
        called = True
        data = r.json()
        if "Weekly Adjusted Time Series" not in data:  # quota "Note"/"Information" or error message
            raise RuntimeError(f"Alpha Vantage refused {t}: {data}")
        put_json(path, data)


def _sec_get(url: str):
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if "@" not in ua:
        raise RuntimeError("SEC_USER_AGENT must be 'Name email@domain' (SEC fair-access policy)")
    r = requests.get(url, headers={"User-Agent": ua}, timeout=60)
    r.raise_for_status()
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


def fred(load_date: str | None = None) -> None:
    load_date = load_date or _today()
    ensure_bucket()
    for sid in seed("fred_series").series_id:
        r = requests.get("https://api.stlouisfed.org/fred/series/observations", timeout=60, params={
            "series_id": sid, "api_key": os.environ["FRED_API_KEY"], "file_type": "json",
            "observation_start": "2013-01-01"})
        r.raise_for_status()
        put_json(f"bronze/fred/observations/load_date={load_date}/{sid}.json", r.json())
