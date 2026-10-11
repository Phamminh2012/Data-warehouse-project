"""Run pipeline steps without Airflow (same functions the DAGs call).

    docker compose exec airflow python -m pipeline.run all
    docker compose exec airflow python -m pipeline.run silver-sec gold
"""
import sys

from pipeline import dq, extract, silver
from pipeline.lake import ROOT, run_sql_file

GOLD_SQL = sorted((ROOT / "sql" / "gold").glob("*.sql"))


def gold() -> None:
    for f in GOLD_SQL:
        print("gold:", f.name)
        run_sql_file(f)


STEPS = {
    "extract-av": extract.alpha_vantage, "extract-sec": extract.sec, "extract-fred": extract.fred,
    "silver-prices": silver.prices, "silver-sec": silver.sec, "silver-fred": silver.fred,
    "dq-prices": lambda: dq.run("prices"), "dq-sec": lambda: dq.run("sec"), "dq-fred": lambda: dq.run("fred"),
    "gold": gold, "dq-gold": lambda: dq.run("gold"),
}
STEPS["all"] = lambda: [STEPS[s]() for s in STEPS if s != "all"]

if __name__ == "__main__":
    for step in sys.argv[1:] or ["all"]:
        print(f"== {step}")
        STEPS[step]()
