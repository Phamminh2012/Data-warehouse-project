"""Run pipeline steps without Airflow (same functions the DAGs call).

    docker compose exec airflow python -m pipeline.run all
    docker compose exec airflow python -m pipeline.run silver-sec gold
"""
import sys

from pipeline import dq, extract, silver
from pipeline.lake import ROOT, mark_existing_complete, run_sql_file, snapshots

GOLD_SQL = sorted((ROOT / "sql" / "gold").glob("*.sql"))
GOLD_TABLES = [f"gold.{f.stem[3:]}" for f in GOLD_SQL if f.stem != "00_init"]
SILVER_TABLES = {"prices": ["silver.prices_weekly"],
                 "sec": ["silver.sec_company", "silver.sec_former_names", "silver.sec_facts", "silver.sec_quarterly"],
                 "fred": ["silver.fred_observations", "silver.fred_series"]}


def checked(group: str, build) -> None:
    """Build, then check; a failed 'error' check rolls the tables back to the snapshots taken before."""
    before = snapshots(GOLD_TABLES if group == "gold" else SILVER_TABLES[group])
    build()
    dq.run(group, before)


def gold() -> None:
    dq.require_sources_passed()
    for f in GOLD_SQL:
        print("gold:", f.name)
        run_sql_file(f)


STEPS = {
    "extract-av": extract.alpha_vantage, "extract-sec": extract.sec, "extract-fred": extract.fred,
    "silver-prices": lambda: checked("prices", silver.prices), "silver-sec": lambda: checked("sec", silver.sec),
    "silver-fred": lambda: checked("fred", silver.fred), "gold": lambda: checked("gold", gold),
    "dq-prices": lambda: dq.run("prices"), "dq-sec": lambda: dq.run("sec"), "dq-fred": lambda: dq.run("fred"),
    "dq-gold": lambda: dq.run("gold"),
    "mark-bronze-complete": mark_existing_complete,  # one-time, for Bronze loaded before completion markers
}
STEPS["all"] = lambda: [STEPS[s]() for s in ["extract-av", "extract-sec", "extract-fred",
                                              "silver-prices", "silver-sec", "silver-fred", "gold"]]

if __name__ == "__main__":
    for step in sys.argv[1:] or ["all"]:
        print(f"== {step}")
        STEPS[step]()
