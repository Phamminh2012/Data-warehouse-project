"""Unit tests for the pipeline glue: extract quota/skip logic, DQ severity, Silver parsing.
No Docker, S3 or Trino needed: all IO is monkeypatched."""
from datetime import date as d

import pandas as pd
import pytest

from pipeline import dq, extract, lake, silver


# ---------- extract.alpha_vantage ----------

class Resp:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


@pytest.fixture
def av(monkeypatch):
    """Two companies + QQQ/SPY. Returns (written paths, calls made, sleeps made)."""
    written, calls, sleeps = [], [], []
    monkeypatch.setenv("AV_API_KEY", "k")
    monkeypatch.setattr(extract, "ensure_bucket", lambda: None)
    monkeypatch.setattr(extract, "seed", lambda name: pd.DataFrame({"ticker": ["AAA", "BBB"]}))
    monkeypatch.setattr(extract, "put_json", lambda path, obj: written.append(path))
    monkeypatch.setattr(extract.time, "sleep", sleeps.append)

    def get(url, params, timeout):
        calls.append(params["symbol"])
        return Resp({"Weekly Adjusted Time Series": {}})
    monkeypatch.setattr(extract.requests, "get", get)
    monkeypatch.setattr(extract, "exists", lambda path: False)
    return written, calls, sleeps


def test_av_fetches_every_ticker_and_paces_calls(av):
    written, calls, sleeps = av
    extract.alpha_vantage("2026-01-01")
    assert calls == ["AAA", "BBB", "QQQ", "SPY"]
    assert all("load_date=2026-01-01" in p for p in written)
    assert len(sleeps) == 3  # no sleep before the first call


def test_av_skips_tickers_already_downloaded_today(av, monkeypatch):
    written, calls, sleeps = av
    monkeypatch.setattr(extract, "exists", lambda path: path.endswith(("AAA.json", "QQQ.json")))
    extract.alpha_vantage("2026-01-01")
    assert calls == ["BBB", "SPY"]  # retry does not burn quota twice
    assert len(sleeps) == 1


def test_av_quota_message_raises_and_writes_nothing(av, monkeypatch):
    written, calls, _ = av
    monkeypatch.setattr(extract.requests, "get", lambda *a, **k: Resp({"Information": "rate limit"}))
    with pytest.raises(RuntimeError, match="refused AAA"):
        extract.alpha_vantage("2026-01-01")
    assert written == []


def test_sec_requires_contact_in_user_agent(monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "no-email-here")
    with pytest.raises(RuntimeError, match="SEC_USER_AGENT"):
        extract._sec_get("https://data.sec.gov/x")


# ---------- dq.run ----------

def run_dq(monkeypatch, checks, results, inserts):
    """Run group 't' with fake Trino. results: sql -> value or Exception. INSERTs are appended to inserts."""

    def fake(sql):
        if sql.startswith("INSERT"):
            inserts.append(sql)
            return []
        if sql.startswith("CREATE"):
            return []
        r = results[sql]
        if isinstance(r, Exception):
            raise r
        return [(r,)]
    monkeypatch.setattr(dq, "trino_query", fake)
    monkeypatch.setitem(dq.CHECKS, "t", checks)
    dq.run("t")
    return inserts


def test_dq_error_failure_raises_but_still_records_every_result(monkeypatch):
    checks = [("silver", "x", "a", "SQL_A", ">=", 22, "error"),
              ("silver", "x", "b", "SQL_B", "==", 0, "warn")]
    inserts = []
    with pytest.raises(RuntimeError, match=r"\['a'\]"):
        run_dq(monkeypatch, checks, {"SQL_A": 21, "SQL_B": 0}, inserts)
    # results are written before the raise, and SQL_B ran although SQL_A already failed
    assert len(inserts) == 1
    assert "'a'" in inserts[0] and "'b'" in inserts[0] and "false" in inserts[0] and "true" in inserts[0]


def test_dq_warn_failure_does_not_raise(monkeypatch):
    checks = [("silver", "x", "w", "SQL_W", "<=", 15, "warn")]
    inserts = []
    run_dq(monkeypatch, checks, {"SQL_W": 40}, inserts)
    assert len(inserts) == 1 and "false" in inserts[0]


def test_dq_query_that_cannot_run_counts_as_failed_error(monkeypatch):
    checks = [("silver", "x", "c", "SQL_C", "==", 0, "error")]
    with pytest.raises(RuntimeError, match=r"\['c'\]"):
        run_dq(monkeypatch, checks, {"SQL_C": Exception("table missing")}, [])


@pytest.mark.parametrize("op,value,threshold,ok", [
    (">=", 22, 22, True), (">=", 21, 22, False), ("<=", 5.5, 15, True), ("==", 0, 0, True), ("==", 1, 0, False)])
def test_dq_operators(op, value, threshold, ok):
    assert dq.OPS[op](float(value), threshold) is ok


def test_dq_every_check_is_well_formed():
    for group, checks in dq.CHECKS.items():
        for layer, table, name, sql, op, threshold, severity in checks:
            assert op in dq.OPS and severity in ("error", "warn") and sql.strip(), (group, name)
        names = [c[2] for c in checks]
        assert len(names) == len(set(names)), f"duplicate check name in {group}"


# ---------- silver.prices / silver.fred ----------

def capture_silver(monkeypatch):
    out = {}
    monkeypatch.setattr(silver, "write_silver", lambda name, df: out.__setitem__(name, df))
    return out


def test_prices_filters_warmup_start_and_parses_types(monkeypatch):
    bar = lambda c: {"1. open": "1", "2. high": "2", "3. low": "0.5", "4. close": c, "5. adjusted close": c,
                     "6. volume": "100", "7. dividend amount": "0.0"}
    data = {"Weekly Adjusted Time Series": {"2014-12-26": bar("9"), "2015-01-02": bar("10"), "2015-01-09": bar("11")}}
    monkeypatch.setattr(silver, "latest_bronze", lambda prefix: {"AAA": "p"})
    monkeypatch.setattr(silver, "get_json", lambda path: data)
    out = capture_silver(monkeypatch)
    silver.prices()
    df = out["prices_weekly"]
    assert list(df.week_date) == [d(2015, 1, 2), d(2015, 1, 9)]  # 2014 row dropped
    assert df.adj_close.tolist() == [10.0, 11.0] and df.volume.dtype.kind == "i"


def test_fred_daily_series_collapses_to_last_value_of_month_and_missing_dropped(monkeypatch):
    meta = pd.DataFrame({"series_id": ["VIX", "UN"], "frequency": ["D", "M"]})
    monkeypatch.setattr(silver, "seed", lambda name: meta)
    monkeypatch.setattr(silver, "latest_bronze", lambda prefix: {"VIX": "v", "UN": "u"})
    obs = {"v": [{"date": "2024-01-02", "value": "10"}, {"date": "2024-01-31", "value": "12"},
                 {"date": "2024-02-01", "value": "."}, {"date": "2024-02-15", "value": "20"}],
           "u": [{"date": "2024-01-01", "value": "3.7"}]}
    monkeypatch.setattr(silver, "get_json", lambda path: {"observations": obs[path]})
    out = capture_silver(monkeypatch)
    silver.fred()
    df = out["fred_observations"].set_index(["series_id", "obs_date"]).value
    assert df[("VIX", d(2024, 1, 1))] == 12 and df[("VIX", d(2024, 2, 1))] == 20  # "." ignored
    assert df[("UN", d(2024, 1, 1))] == 3.7 and len(df) == 3


# ---------- lake.run_sql_file ----------

def test_run_sql_file_skips_comment_only_statements(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(lake, "trino_query", ran.append)
    f = tmp_path / "x.sql"
    f.write_text("-- header only;\nCREATE TABLE a AS SELECT 1;\n-- trailing comment\n")
    lake.run_sql_file(f)
    assert len(ran) == 1 and ran[0].strip().startswith("CREATE TABLE a")
