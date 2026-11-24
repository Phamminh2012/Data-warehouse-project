"""Unit tests for the pipeline glue: extract quota/skip logic, DQ severity, Silver parsing.
No Docker, S3 or Trino needed: all IO is monkeypatched."""
from datetime import date as d

import pandas as pd
import pytest

import requests
from pyarrow import fs

from pipeline import dq, extract, lake, notify, silver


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
    monkeypatch.setattr(extract, "mark_complete", lambda source, d: written.append(f"_complete/{source}/{d}"))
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
    assert all("load_date=2026-01-01" in p for p in written[:-1])
    assert written[-1] == "_complete/alpha_vantage/2026-01-01"  # marker only after every ticker
    assert len(sleeps) == 3  # no sleep before the first call


def test_av_quota_reply_never_echoes_the_api_key(av, monkeypatch):
    """Alpha Vantage answers an exhausted quota by quoting the key back in plain text, so the error
    reaching the Airflow log and the alert must not carry it."""
    key = "AVTESTKEY1234567"
    monkeypatch.setenv("AV_API_KEY", key)
    monkeypatch.setattr(extract.requests, "get", lambda url, params, timeout: Resp(
        {"Information": f"We have detected your API key as {key} and our standard API rate limit is"
                        " 25 requests per day."}))
    with pytest.raises(lake.NonRetryable) as e:
        extract.alpha_vantage("2026-01-01")
    assert key not in str(e.value) and "***" in str(e.value)


def test_av_skips_tickers_already_downloaded_today(av, monkeypatch):
    written, calls, sleeps = av
    monkeypatch.setattr(extract, "exists", lambda path: path.endswith(("AAA.json", "QQQ.json")))
    extract.alpha_vantage("2026-01-01")
    assert calls == ["BBB", "SPY"]  # retry does not burn quota twice
    assert len(sleeps) == 1


def test_av_quota_message_raises_and_writes_nothing(av, monkeypatch):
    written, calls, _ = av
    monkeypatch.setattr(extract.requests, "get", lambda *a, **k: Resp({"Information": "rate limit"}))
    with pytest.raises(lake.NonRetryable, match="refused AAA"):  # retrying cannot fix a quota or key error
        extract.alpha_vantage("2026-01-01")
    assert written == []  # no data, no completion marker


def test_av_missing_key_fails_before_any_call(av, monkeypatch):
    written, calls, _ = av
    monkeypatch.setenv("AV_API_KEY", " ")
    with pytest.raises(lake.NonRetryable, match="AV_API_KEY"):
        extract.alpha_vantage("2026-01-01")
    assert calls == []


@pytest.mark.parametrize("status,err", [(401, lake.NonRetryable), (403, lake.NonRetryable),
                                        (429, RuntimeError), (503, RuntimeError)])
def test_http_errors_never_contain_the_api_key(monkeypatch, status, err):
    url = "https://api.stlouisfed.org/fred/series/observations?api_key=SECRET123&series_id=X"

    def get(*a, **k):
        resp = requests.Response()
        resp.status_code, resp.url = status, url
        raise requests.HTTPError(f"{status} Client Error for url: {url}", response=resp)
    monkeypatch.setattr(extract.requests, "get", get)
    with pytest.raises(err) as e:
        extract._get("https://api.stlouisfed.org/fred/series/observations", params={"api_key": "SECRET123"})
    assert "SECRET123" not in str(e.value) and str(status) in str(e.value)
    assert e.value.__suppress_context__  # original traceback (with the URL) is not printed
    assert (e.type is lake.NonRetryable) == (err is lake.NonRetryable)


def test_connection_error_hides_key_and_stays_retryable(monkeypatch):
    def get(*a, **k):
        raise requests.ConnectionError("Max retries exceeded with url: /query?apikey=SECRET123")
    monkeypatch.setattr(extract.requests, "get", get)
    with pytest.raises(RuntimeError) as e:
        extract._get("https://www.alphavantage.co/query", params={"apikey": "SECRET123"})
    assert "SECRET123" not in str(e.value) and not isinstance(e.value, lake.NonRetryable)


def test_telegram_alert_redacts_keys(monkeypatch):
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "c")
    monkeypatch.setattr(notify.requests, "post", lambda url, json, timeout: sent.append(json["text"]))
    ti = type("TI", (), {"dag_id": "d", "task_id": "t"})()
    notify.telegram_on_failure({"task_instance": ti, "run_id": "r",
                                "exception": Exception("for url: /q?symbol=X&apikey=SECRET123&x=1")})
    assert "SECRET123" not in sent[0] and "apikey=***" in sent[0]


def test_telegram_alert_redacts_a_key_quoted_outside_a_url(monkeypatch):
    """The apikey= pattern only covers URLs; a provider may quote the key back in prose instead."""
    sent = []
    monkeypatch.setenv("AV_API_KEY", "AVTESTKEY1234567")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "c")
    monkeypatch.setattr(notify.requests, "post", lambda url, json, timeout: sent.append(json["text"]))
    ti = type("TI", (), {"dag_id": "d", "task_id": "t"})()
    notify.telegram_on_failure({"task_instance": ti, "run_id": "r",
                                "exception": Exception("we have detected your API key as AVTESTKEY1234567")})
    assert "AVTESTKEY1234567" not in sent[0] and "***" in sent[0]


def test_sec_requires_contact_in_user_agent(monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "no-email-here")
    with pytest.raises(RuntimeError, match="SEC_USER_AGENT"):
        extract._sec_get("https://data.sec.gov/x")


# ---------- dq.run ----------

@pytest.fixture(autouse=True)
def no_lineage(monkeypatch):
    """The container sets OPENLINEAGE_URL; unit tests must not post to Marquez."""
    monkeypatch.delenv("OPENLINEAGE_URL", raising=False)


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


def test_dq_error_rolls_back_to_snapshot_before_the_write(monkeypatch):
    rolled = []
    monkeypatch.setattr(dq, "rollback", rolled.append)
    checks = [("silver", "x", "a", "SQL_A", "==", 0, "error")]
    with pytest.raises(lake.NonRetryable, match="rolled back"):
        monkeypatch.setattr(dq, "trino_query", lambda sql: [] if sql.startswith(("INSERT", "CREATE")) else [(5,)])
        monkeypatch.setitem(dq.CHECKS, "t", checks)
        dq.run("t", {"silver.x": 42})
    assert rolled == [{"silver.x": 42}]


def test_dq_results_reach_lineage_as_assertions_per_table(monkeypatch):
    client = pytest.importorskip("openlineage.client")
    sent = []
    monkeypatch.setenv("OPENLINEAGE_URL", "http://marquez:5000")
    monkeypatch.setattr(client.OpenLineageClient, "emit", lambda self, event: sent.append(event))
    checks = [("silver", "x", "a", "SQL_A", ">=", 22, "error"),
              ("silver", "x", "b", "SQL_B", "==", 0, "warn"),
              ("gold", "y", "c", "SQL_C", "==", 0, "error")]
    with pytest.raises(RuntimeError):
        run_dq(monkeypatch, checks, {"SQL_A": 21, "SQL_B": 0, "SQL_C": Exception("missing")}, [])
    (event,) = sent
    assert event.eventType.value == "FAIL" and event.job.name == "data_quality.t"
    got = {i.name: [(a.assertion, a.success, a.expected, a.actual)
                    for a in i.inputFacets["dataQualityAssertions"].assertions] for i in event.inputs}
    assert got == {"iceberg.silver.x": [("a", False, ">= 22", "21"), ("b", True, "== 0", "0")],
                   "iceberg.gold.y": [("c", False, "== 0", None)]}
    assert {i.namespace for i in event.inputs} == {"trino://trino:8080"}


def test_lineage_failure_never_breaks_the_checks(monkeypatch):
    client = pytest.importorskip("openlineage.client")
    monkeypatch.setenv("OPENLINEAGE_URL", "http://marquez:5000")

    def down(self, event):
        raise ConnectionError("marquez down")
    monkeypatch.setattr(client.OpenLineageClient, "emit", down)
    inserts = run_dq(monkeypatch, [("silver", "x", "w", "SQL_W", "==", 0, "warn")], {"SQL_W": 0}, [])
    assert len(inserts) == 1


def test_dq_warn_failure_does_not_roll_back(monkeypatch):
    rolled = []
    monkeypatch.setattr(dq, "rollback", rolled.append)
    run_dq(monkeypatch, [("silver", "x", "w", "SQL_W", "==", 0, "warn")], {"SQL_W": 3}, [])
    assert rolled == []


def test_gold_waits_for_every_source(monkeypatch):
    monkeypatch.setattr(dq, "trino_query", lambda sql: [("prices", 0, 1), ("sec", 2, 1)])  # fred never checked
    with pytest.raises(lake.NonRetryable, match="fred: latest run failed.*sec: latest run failed"):
        dq.require_sources_passed()
    monkeypatch.setattr(dq, "trino_query", lambda sql: [("prices", 0, 1), ("sec", 0, 1), ("fred", 0, 1)])
    dq.require_sources_passed()


def test_gold_refuses_a_source_that_stopped_running(monkeypatch):
    """A failed extract writes no DQ row, so the previous pass stays the latest one: the age test is
    what stops Gold rebuilding on prices that are no longer refreshed."""
    monkeypatch.setattr(dq, "trino_query",
                        lambda sql: [("prices", 0, 14), ("sec", 0, 3), ("fred", 0, 3)])
    with pytest.raises(lake.NonRetryable, match="prices: last run 14 days ago, limit 10"):
        dq.require_sources_passed()
    monkeypatch.setattr(dq, "trino_query",
                        lambda sql: [("prices", 0, 10), ("sec", 0, 40), ("fred", 0, 40)])
    dq.require_sources_passed()  # exactly at the limit is still fresh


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


# ---------- lake: completion markers ----------

def test_bronze_files_ignores_loads_without_completion_marker(monkeypatch, tmp_path):
    monkeypatch.setattr(lake, "_s3", lambda: fs.SubTreeFileSystem(str(tmp_path), fs.LocalFileSystem()))
    def put(path, obj):  # local disk needs parent folders, S3 does not
        f = tmp_path / "lakehouse" / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{}")
    monkeypatch.setattr(lake, "put_json", put)
    for day in ("2026-01-03", "2026-01-10"):
        lake.put_json(f"bronze/alpha_vantage/weekly_adjusted/load_date={day}/AAA.json", {})
    lake.mark_complete("alpha_vantage", "2026-01-03")  # 2026-01-10 load died halfway
    assert [d for d, _, _ in lake.bronze_files("alpha_vantage/weekly_adjusted")] == ["2026-01-03"]
    assert lake.latest_bronze("alpha_vantage/weekly_adjusted")["AAA"].endswith("2026-01-03/AAA.json")
    lake.mark_existing_complete()
    assert lake.latest_bronze("alpha_vantage/weekly_adjusted")["AAA"].endswith("2026-01-10/AAA.json")
