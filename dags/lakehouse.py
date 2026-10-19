"""The 4 lakehouse DAGs. Business logic lives in pipeline/; this file only wires it.

Lineage: inlets/outlets are Assets with s3:// and trino:// URIs, which the OpenLineage
provider converts to datasets for Marquez. Gold SQL tasks get table + column lineage
automatically from the SQL parser.
"""
from datetime import datetime, timedelta

from airflow.providers.common.sql.operators.sql import SQLExecuteQueryOperator
from airflow.sdk import Asset, dag, task

from pipeline import dq, extract, silver
from pipeline.notify import telegram_on_failure
from pipeline.run import GOLD_SQL

TRINO = "trino://trino:8080/iceberg"
# on_failure_callback fires once a task has used up its retries, not on every attempt.
DEFAULTS = {"retries": 1, "retry_delay": timedelta(minutes=5), "on_failure_callback": telegram_on_failure}
DAG_ARGS = {"start_date": datetime(2026, 1, 1), "catchup": False, "max_active_runs": 1}  # concurrent Iceberg overwrites conflict


def source_dag(dag_id, schedule, extract_fn, silver_fn, group, api, bronze, tables):
    validated = Asset(name=f"{group}_validated")  # emitted only when DQ passes -> triggers Gold

    @dag(dag_id=dag_id, schedule=schedule, **DAG_ARGS,
         default_args=DEFAULTS, tags=["lakehouse", group])
    def _dag():
        bronze_asset = Asset(f"s3://lakehouse/bronze/{bronze}")
        e = task(task_id="extract_to_bronze", inlets=[Asset(api)], outlets=[bronze_asset])(extract_fn)()
        s = task(task_id="bronze_to_silver", inlets=[bronze_asset],
                 outlets=[Asset(f"{TRINO}/silver/{t}") for t in tables])(silver_fn)()
        q = task(task_id="data_quality", outlets=[validated])(dq.run)(group)
        e >> s >> q

    _dag()
    return validated


PRICES = source_dag("av_weekly_prices", "0 6 * * 6", extract.alpha_vantage, silver.prices, "prices",
                    "https://www.alphavantage.co/query/TIME_SERIES_WEEKLY_ADJUSTED", "alpha_vantage",
                    ["prices_weekly"])
SEC = source_dag("sec_fundamentals", "0 6 1 * *", extract.sec, silver.sec, "sec",
                 "https://data.sec.gov/api/xbrl/companyfacts", "sec",
                 ["sec_company", "sec_former_names", "sec_facts", "sec_quarterly"])
FRED = source_dag("fred_macro", "0 6 2 * *", extract.fred, silver.fred, "fred",
                  "https://api.stlouisfed.org/fred/series/observations", "fred",
                  ["fred_observations", "fred_series"])


@dag(dag_id="build_gold_snapshot", schedule=(PRICES | SEC | FRED), **DAG_ARGS, tags=["lakehouse", "gold"],
     default_args={"on_failure_callback": telegram_on_failure})
def build_gold_snapshot():
    prev = None
    for f in GOLD_SQL:
        op = SQLExecuteQueryOperator(task_id=f.stem, conn_id="trino_default", sql=f.read_text(),
                                     split_statements=True)
        if prev:
            prev >> op
        prev = op
    prev >> task(task_id="data_quality")(dq.run)("gold")


build_gold_snapshot()
