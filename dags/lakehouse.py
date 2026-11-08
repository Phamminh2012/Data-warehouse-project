"""The 4 lakehouse DAGs. Business logic lives in pipeline/; this file only wires it.

Lineage: inlets/outlets are Assets with s3:// and trino:// URIs, which the OpenLineage
provider converts to datasets for Marquez. Gold SQL tasks get table + column lineage
automatically from the SQL parser.
"""
import functools
from datetime import datetime, timedelta

from airflow.providers.common.sql.operators.sql import SQLExecuteQueryOperator
from airflow.sdk import Asset, dag, task
from airflow.sdk.exceptions import AirflowFailException

from pipeline import dq, extract, silver
from pipeline.lake import NonRetryable, snapshots
from pipeline.notify import telegram_on_failure
from pipeline.run import GOLD_SQL, GOLD_TABLES, SILVER_TABLES

TRINO = "trino://trino:8080/iceberg"
# on_failure_callback fires once a task has used up its retries, not on every attempt.
DEFAULTS = {"retries": 1, "retry_delay": timedelta(minutes=5), "on_failure_callback": telegram_on_failure}
DAG_ARGS = {"start_date": datetime(2026, 1, 1), "catchup": False, "max_active_runs": 1}  # concurrent Iceberg overwrites conflict


def no_retry(fn):
    """Quota, bad key and failed data quality cannot succeed on retry: fail at once so the alert is immediate."""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except NonRetryable as e:
            raise AirflowFailException(str(e)) from None
    return run


def source_dag(dag_id, schedule, extract_fn, silver_fn, group, api, bronze):
    validated = Asset(name=f"{group}_validated")  # emitted only when DQ passes -> triggers Gold
    tables = SILVER_TABLES[group]

    @dag(dag_id=dag_id, schedule=schedule, **DAG_ARGS,
         default_args=DEFAULTS, tags=["lakehouse", group])
    def _dag():
        bronze_asset = Asset(f"s3://lakehouse/bronze/{bronze}")
        e = task(task_id="extract_to_bronze", inlets=[Asset(api)], outlets=[bronze_asset])(
            no_retry(extract_fn))(load_date="{{ ds }}")  # logical date: retries and reruns hit the same partition
        before = task(task_id="snapshot_silver")(snapshots)(tables)
        s = task(task_id="bronze_to_silver", inlets=[bronze_asset],
                 outlets=[Asset(f"{TRINO}/{t.replace('.', '/')}") for t in tables])(silver_fn)()
        q = task(task_id="data_quality", outlets=[validated])(no_retry(dq.run))(group, before)
        e >> before >> s >> q

    _dag()
    return validated


PRICES = source_dag("av_weekly_prices", "0 6 * * 6", extract.alpha_vantage, silver.prices, "prices",
                    "https://www.alphavantage.co/query/TIME_SERIES_WEEKLY_ADJUSTED", "alpha_vantage")
SEC = source_dag("sec_fundamentals", "0 6 1 * *", extract.sec, silver.sec, "sec",
                 "https://data.sec.gov/api/xbrl/companyfacts", "sec")
FRED = source_dag("fred_macro", "0 6 2 * *", extract.fred, silver.fred, "fred",
                  "https://api.stlouisfed.org/fred/series/observations", "fred")


@dag(dag_id="build_gold_snapshot", schedule=(PRICES | SEC | FRED), **DAG_ARGS, tags=["lakehouse", "gold"],
     default_args={"on_failure_callback": telegram_on_failure})
def build_gold_snapshot():
    # Gold reads all three sources, so every source's latest DQ run must have passed, not just the trigger's.
    prev = task(task_id="check_sources_passed")(no_retry(dq.require_sources_passed))()
    before = task(task_id="snapshot_gold")(snapshots)(GOLD_TABLES)
    prev >> before
    prev = before
    for f in GOLD_SQL:
        op = SQLExecuteQueryOperator(task_id=f.stem, conn_id="trino_default", sql=f.read_text(),
                                     split_statements=True)
        prev >> op
        prev = op
    prev >> task(task_id="data_quality")(no_retry(dq.run))("gold", before)  # failure rolls Gold back


build_gold_snapshot()
