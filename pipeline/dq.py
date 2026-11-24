"""Data quality checks -> iceberg.ops.dq_results (queryable and trendable, not just logs).
Each check is one SQL returning one number, compared against a threshold.
'error' failures roll the checked tables back to their last snapshot and fail the task without retry;
Gold only builds when the latest run of every source group passed. 'warn' only records."""
import operator
import os
import uuid
from datetime import datetime, timezone

from pipeline.lake import NonRetryable, rollback, trino_query

S, G = "iceberg.silver", "iceberg.gold"
LINEAGE_NAMESPACE = "trino://trino:8080"  # what Airflow and the SQL parser name Trino tables
OPS = {">=": operator.ge, "<=": operator.le, "==": operator.eq}

# group -> [(layer, table, check, sql, op, threshold, severity)]
CHECKS = {
    "prices": [
        ("silver", "prices_weekly", "ticker_count",
         f"SELECT count(DISTINCT ticker) FROM {S}.prices_weekly", ">=", 22, "error"),
        ("silver", "prices_weekly", "null_adj_close",
         f"SELECT count(*) FROM {S}.prices_weekly WHERE adj_close IS NULL OR adj_close <= 0", "==", 0, "error"),
        ("silver", "prices_weekly", "duplicate_ticker_weeks",
         f"SELECT count(*) FROM (SELECT 1 FROM {S}.prices_weekly GROUP BY ticker, week_date HAVING count(*) > 1)",
         "==", 0, "error"),
        ("silver", "prices_weekly", "weekly_moves_over_50pct",
         f"""SELECT count(*) FROM (SELECT adj_close / lag(adj_close) OVER (PARTITION BY ticker ORDER BY week_date) - 1 AS r
             FROM {S}.prices_weekly) WHERE abs(r) > 0.5""", "<=", 3, "warn"),
        ("silver", "prices_weekly", "days_since_latest_week",
         f"SELECT date_diff('day', max(week_date), current_date) FROM {S}.prices_weekly", "<=", 10, "warn"),
    ],
    "sec": [
        ("silver", "sec_quarterly", "company_count",
         f"SELECT count(DISTINCT cik) FROM {S}.sec_quarterly", ">=", 20, "error"),
        ("silver", "sec_quarterly", "negative_revenue_quarters",
         f"SELECT count(*) FROM {S}.sec_quarterly WHERE metric = 'revenue' AND value < 0", "==", 0, "error"),
        ("silver", "sec_quarterly", "companies_with_32q_revenue_since_2016",
         f"""SELECT count(*) FROM (SELECT cik FROM {S}.sec_quarterly
             WHERE metric = 'revenue' AND period_end >= DATE '2016-01-01' GROUP BY cik HAVING count(*) >= 32)""",
         ">=", 20, "warn"),
        ("silver", "sec_quarterly", "restated_pct",
         f"SELECT 100.0 * count_if(is_restated) / count(*) FROM {S}.sec_quarterly", "<=", 15, "warn"),
    ],
    "fred": [
        ("silver", "fred_observations", "series_count",
         f"SELECT count(DISTINCT series_id) FROM {S}.fred_observations", ">=", 10, "error"),
        ("silver", "fred_observations", "stale_series",
         f"""SELECT count(*) FROM (SELECT series_id, max(obs_date) AS last_obs FROM {S}.fred_observations GROUP BY 1) o
             JOIN {S}.fred_series s USING (series_id)
             WHERE date_diff('day', last_obs, current_date) > IF(s.frequency = 'Q', 200, 100)""", "==", 0, "warn"),
    ],
    "gold": [
        ("gold", "dim_company", "multiple_current_versions",
         f"SELECT count(*) FROM (SELECT cik FROM {G}.dim_company WHERE is_current GROUP BY cik HAVING count(*) > 1)",
         "==", 0, "error"),
        ("gold", "dim_company", "duplicate_company_keys",
         f"SELECT count(*) - count(DISTINCT company_key) FROM {G}.dim_company", "==", 0, "error"),
        ("gold", "dim_company", "versions_ending_before_start",
         f"SELECT count(*) FROM {G}.dim_company WHERE valid_to < valid_from", "==", 0, "error"),
        ("gold", "fact_company_monthly", "companies_in_latest_month",
         f"""SELECT count(*) FROM {G}.fact_company_monthly
             WHERE month_key = (SELECT max(month_key) FROM {G}.fact_company_monthly)""", ">=", 20, "error"),
        ("gold", "fact_company_monthly", "lookahead_violations",
         f"SELECT count(*) FROM {G}.fact_company_monthly WHERE fin_filed_date_key > month_key", "==", 0, "error"),
        ("gold", "fact_company_monthly", "companies_missing_fundamentals_latest",  # cross-source: prices vs SEC
         f"""SELECT count(*) FROM {G}.fact_company_monthly
             WHERE month_key = (SELECT max(month_key) FROM {G}.fact_company_monthly) AND revenue_ttm IS NULL""",
         "==", 0, "warn"),
        ("gold", "fact_financials", "q4_negative_revenue",
         f"SELECT count(*) FROM {G}.fact_financials WHERE revenue < 0", "==", 0, "error"),
    ],
}

DDL = [
    "CREATE SCHEMA IF NOT EXISTS iceberg.ops",
    """CREATE TABLE IF NOT EXISTS iceberg.ops.dq_results (
        run_ts timestamp(6) with time zone, check_group varchar, layer varchar, table_name varchar,
        check_name varchar, severity varchar, value double, op varchar, threshold double, passed boolean)""",
]


def _sql_str(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def run(group: str, rollback_to: dict[str, int | None] | None = None) -> None:
    """rollback_to: snapshots taken before the checked tables were written (lake.snapshots)."""
    for stmt in DDL:
        trino_query(stmt)
    rows, errors, results = [], [], []
    for layer, table, name, sql, op, threshold, severity in CHECKS[group]:
        try:
            value = trino_query(sql)[0][0]
        except Exception as e:  # a check that cannot run is a failed check, not a crash
            print(f"{name}: query failed: {e}")
            value = None
        passed = value is not None and OPS[op](float(value), threshold)
        print(f"[{'PASS' if passed else severity.upper()}] {table}.{name} = {value} (want {op} {threshold})")
        if not passed and severity == "error":
            errors.append(name)
        results.append((layer, table, name, severity, op, threshold, value, passed))
        rows.append("(current_timestamp, " + ", ".join([
            _sql_str(group), _sql_str(layer), _sql_str(table), _sql_str(name), _sql_str(severity),
            "NULL" if value is None else f"DOUBLE '{float(value)}'", _sql_str(op),
            f"DOUBLE '{float(threshold)}'", "true" if passed else "false"]) + ")")
    trino_query("INSERT INTO iceberg.ops.dq_results VALUES " + ", ".join(rows))
    emit_lineage(group, results, failed=bool(errors))
    if errors:
        if rollback_to:
            rollback(rollback_to)
        raise NonRetryable(f"Data quality errors in {group}: {errors}"
                           + (f"; rolled back {sorted(rollback_to)}" if rollback_to else ""))


def emit_lineage(group: str, results: list, failed: bool) -> None:
    """Send the check results to Marquez as a dataQualityAssertions facet on each checked table, so the
    lineage graph shows pass/fail next to the data. Datasets use the same namespace/name as the Airflow
    tasks and the Gold SQL parser, so the results attach to the existing nodes. Lineage is best effort:
    it never fails or hides a check result."""
    url = os.environ.get("OPENLINEAGE_URL")
    if not url:
        return
    try:
        from openlineage.client import OpenLineageClient
        from openlineage.client.event_v2 import InputDataset, Job, Run, RunEvent, RunState
        from openlineage.client.facet_v2 import data_quality_assertions_dataset as dqa

        by_table = {}
        for layer, table, name, severity, op, threshold, value, passed in results:
            by_table.setdefault(f"iceberg.{layer}.{table}", []).append(dqa.Assertion(
                assertion=name, success=passed, severity=severity,
                expected=f"{op} {threshold:g}", actual=None if value is None else f"{float(value):g}"))
        inputs = [InputDataset(namespace=LINEAGE_NAMESPACE, name=name,
                               inputFacets={"dataQualityAssertions": dqa.DataQualityAssertionsDatasetFacet(assertions=a)})
                  for name, a in by_table.items()]
        OpenLineageClient(config={"transport": {"type": "http", "url": url}}).emit(RunEvent(
            eventType=RunState.FAIL if failed else RunState.COMPLETE,
            eventTime=datetime.now(timezone.utc).isoformat(),
            run=Run(runId=str(uuid.uuid4())),
            job=Job(namespace="lakehouse", name=f"data_quality.{group}"),
            inputs=inputs, producer="https://github.com/lakehouse/pipeline/dq"))
    except Exception as e:
        print(f"lineage not sent: {type(e).__name__}: {e}")


SOURCES = ("prices", "sec", "fred")
# Each source's schedule plus slack for a late or retried run. A source that stopped running is not
# passing: an extract that fails never writes a DQ row, so without this the previous run's pass would
# keep Gold rebuilding on data that is no longer being refreshed.
MAX_AGE_DAYS = {"prices": 10, "sec": 40, "fred": 40}


def require_sources_passed() -> None:
    """Gold reads every source's Silver, so it waits until the latest DQ run of each source has no
    failed 'error' check AND is recent enough, not only the source that triggered it."""
    rows = {g: (failed, age) for g, failed, age in trino_query(f"""
        SELECT check_group, count_if(severity = 'error' AND NOT passed),
               date_diff('day', max(run_ts), current_timestamp) FROM (
            SELECT *, max(run_ts) OVER (PARTITION BY check_group) AS last_ts
            FROM iceberg.ops.dq_results WHERE check_group IN ({", ".join(f"'{g}'" for g in SOURCES)}))
        WHERE run_ts = last_ts GROUP BY check_group""")}
    problems = [f"{g}: latest run failed or missing" for g in SOURCES if rows.get(g, (1, 0))[0]]
    problems += [f"{g}: last run {rows[g][1]} days ago, limit {MAX_AGE_DAYS[g]}"
                 for g in SOURCES if g in rows and not rows[g][0] and rows[g][1] > MAX_AGE_DAYS[g]]
    if problems:
        raise NonRetryable("Gold not built - " + "; ".join(sorted(problems))
                           + ". Fix the source and re-run its DAG.")
