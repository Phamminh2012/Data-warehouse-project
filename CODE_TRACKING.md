# Code Tracking — Activity Log

Newest entries at the bottom. Record what was done, what was verified, and what is open.

---

## 2026-10-08 — Planning and full first build

### Decisions (all recorded in CLAUDE.md)
- **Business problem:** investor managing S&P 500 portfolios picks which tech companies to hold
  to return the most to clients. Decision makers: Portfolio Manager + Investment Committee.
- **BI layer: Streamlit instead of Power BI.** Power BI is Windows-only and has no native
  Trino connector. Streamlit gives native sliders for the adjustable score weights (grading
  requirement: "interactive for the decision makers").
- **Object storage: RustFS instead of MinIO.** MinIO stopped publishing Docker images in
  2025 (`docker pull minio/minio` now fails). RustFS is S3-compatible and Apache-licensed.
- **Universe expanded to 20 companies** (CLAUDE.md listed only 16): added TXN, NOW, MSI, CTSH.
  HPQ replaced by FFIV (the Nov 2015 HP/HPE split breaks the 2015 warm-up YoY).
- **FRED series:** FEDFUNDS, DGS10, T10Y2Y, CPIAUCSL, UNRATE, GDPC1, VIXCLS, UMCSENT,
  IPG3344S, A34SNO (both tech series checked on FRED).
- **Alpha Vantage `TIME_SERIES_WEEKLY_ADJUSTED` is still free** (official docs, checked 2026-10-08).
- `dim_date` is calendar-only. Fiscal attributes live on `fact_financials`, plus
  `calendar_quarter` for peer comparison.
- Restatements: Gold keeps the latest value + `first_filed_date_key` (used for the
  lookahead-safe join) + `is_restated`.
- Trino CDC syntax: `"$snapshots"`, `FOR VERSION AS OF`, `EXCEPT` diff. The Spark `.changes()`
  form from the original notes does not exist in Trino.
- No Spark. PyIceberg (Silver) + Trino SQL (Gold). Airflow 3.3.2, Trino 483, Marquez 0.51.1.
- Timeline: app complete by ~2026-11-19, final submission **2026-12-20 23:00**.

### Built
| Area | Files |
|---|---|
| Infra | `docker-compose.yml`, `infra/postgres/init.sql`, `infra/trino/catalog/iceberg.properties`, `infra/airflow/Dockerfile`, `app/Dockerfile`, `.env.example` |
| Seeds | `seeds/company_classification.csv`, `seeds/fred_series.csv` (with release lags), `seeds/xbrl_tag_map.csv` |
| Pipeline | `pipeline/lake.py`, `extract.py`, `silver.py`, `dq.py`, `run.py` |
| Gold SQL | `sql/gold/00_init.sql` … `07_fact_company_monthly.sql` |
| Orchestration | `dags/lakehouse.py` (4 DAGs, Asset-triggered Gold, OpenLineage inlets/outlets) |
| App | `app/common.py`, `Home.py`, `pages/1_Screener … 5_Data_Quality.py` |
| Tests | `tests/test_sec_quarters.py` |
| Docs | `README.md`, this file |

### Verified
- `pytest tests` → 2 passed (YTD de-cumulation, Q4 = FY − 9M, Q4 = FY − (Q1+Q2+Q3),
  restatement keeps first filed date, tag priority, NVDA-style fiscal year label).
- PyIceberg (Silver) ↔ Trino (Gold) share one Postgres JDBC catalog: write, read, CTAS work.
- **End-to-end on synthetic data** (a scratch script wrote fake API responses into Bronze in
  the exact API formats):
  - Silver: all 11 DQ checks pass. 260 fiscal years × 4 quarters derived. Restatement flagged.
  - Gold: all 8 SQL files build. All 5 Gold DQ checks pass, including `lookahead_violations = 0`.
  - SCD2: META keeps its `FACEBOOK INC` version (from SEC formerNames), and a seed
    reclassification of NOW created a new version.
  - Streamlit: all 6 pages run headless (`streamlit.testing.AppTest`) with no exceptions.
- Bug found and fixed: a `;` inside a SQL comment broke the statement splitter in
  `05_fact_financials.sql`. **Rule: never put `;` in SQL comments.**
- Synthetic data deleted afterwards (`docker compose down -v`).

### Not yet verified / open (do next)
1. **Add API keys to `.env`** and run with real data:
   `docker compose up -d --build` then `docker compose exec airflow python -m pipeline.run all`.
2. Check real SEC data: every company should have ~40 quarters since 2016
   (`dq-sec` check `companies_with_32q_revenue_since_2016`). If a company is missing
   revenue or debt, add its XBRL tag to `seeds/xbrl_tag_map.csv`. Spot-check AAPL and
   NVDA annual revenue against their 10-Ks.
3. **Airflow DAGs not yet run** in the scheduler. Confirm `airflow dags list-import-errors`
   is empty, then trigger the 3 source DAGs and confirm `build_gold_snapshot` auto-triggers.
4. **Marquez lineage not yet checked:** confirm the graph shows API → Bronze → Silver → Gold.
5. Visual review of app pages in a browser (headless tests pass, layout not yet reviewed).
6. Latest month in `fact_company_monthly` is month-to-date (e.g. Oct 2026 on Oct 8). Decide
   whether to label it in the app or exclude it.
7. Report work: equations (returns, volatility, score), evaluation section using the
   backtest page, teamwork appendix.

---

## 2026-10-09 — Airflow, lineage, visual review, data catalog (still synthetic data)

API keys are still empty in `.env`, so everything below was verified on synthetic data again.
That data was wiped afterwards.

### Fixed
- **Marquez crashed on start** (`password authentication failed for user "marquez"`). The
  image's bundled config hardcodes DB user `marquez/marquez`. `infra/postgres/init.sql`
  now creates that role and makes it owner of the `marquez` database. Verified on a fresh volume.
  Also set `platform: linux/amd64` (Marquez publishes no arm64 image, so it runs emulated on Apple Silicon).
- **Concurrent DAG runs conflicted** (`CommitFailedException` on a Silver overwrite).
  Unpausing a DAG starts a scheduled run next to any manual one. All DAGs now use
  `max_active_runs=1` (`DAG_ARGS` in `dags/lakehouse.py`).
- The app labels the latest month as "Oct 2026 (month to date)" (closes item 6 above).

### Verified
- `airflow dags list-import-errors`: none. All 4 DAGs load.
- Full Airflow run: `av_weekly_prices` (extract → silver → DQ) succeeded, and its DQ task's
  Asset **automatically triggered `build_gold_snapshot`** (run_type `asset_triggered`). All 9
  Gold tasks succeeded. The extract made no API calls because today's files already existed
  (the quota-protection skip works).
- **Marquez lineage graph connects end to end:** Bronze (s3) → `bronze_to_silver` →
  Silver tables → each Gold SQL job → Gold tables → `fact_company_monthly`. Column-level
  lineage is recorded (23 fields on `fact_financials`). Limitation: the SQL parser names
  CTE-derived columns `hive.m`, so the table-level graph is the reliable one for the demo.
  The API source node is not shown, because https Assets have no OpenLineage converter.
- Visual review of all 6 pages via Playwright screenshots: layouts render correctly. The macro
  and backtest numbers look odd only because the synthetic data is a random walk.

### Added
- `docs/data_catalog.md`: every Bronze path and every Silver/Gold/ops table with owner,
  grain, source, refresh, columns and types (taken from Trino `information_schema`), PII = none.

### Still open
1. Add API keys to `.env` and run with real data (items 1–2 from 2026-10-08).
2. Trigger `sec_fundamentals` and `fred_macro` in Airflow with real keys (only
   `av_weekly_prices` and `build_gold_snapshot` have run in the scheduler so far).
3. Report and slides.

---

## 2026-10-09 (later) — First run on REAL data

Keys added to `.env`. Loaded with `python -m pipeline.run` (extract → silver → DQ for all 3
sources). Gold was built **through Airflow** (`build_gold_snapshot`, all tasks success).

### Bugs found by real data, fixed
- **Current fiscal year was dropped.** Quarters were derived only inside fiscal years that
  already had a 10-K, so 2026 10-Qs were missing (AAPL stopped at Sep 2025). `derive_quarters`
  now also emits the fiscal year in progress (Q1–Q3 from 10-Qs). New test:
  `test_fiscal_year_in_progress_is_emitted`.
- **Debt tags missing / inconsistent.** ORCL, NOW and NVDA debt was under unmapped tags, and
  AAPL flipped between `LongTermDebt` and `LongTermDebtNoncurrent`. Added fallbacks
  (`DebtInstrumentCarryingAmount`, `LongTermNotesPayable`, `ConvertibleLongTermNotesPayable`,
  `LongTermNotesAndLoans`). Tag choice is now **per company by coverage first, seed priority
  second**, so each company's series uses one consistent tag.

### Verified on real data
- `pytest`: 3 passed.
- All DQ checks pass: prices 5/5, SEC 4/4 (restated quarters 5.6%), FRED 2/2, Gold 5/5
  (`lookahead_violations = 0`).
- **Spot-check vs 10-K, exact match:** AAPL FY2023 $383.285B, FY2024 $391.035B; MSFT FY2024
  $245.122B; NVDA FY2024 $60.922B, FY2025 $130.497B (Q4 derived as FY − 9M YTD).
- Coverage: all 20 companies have 41–43 quarters since 2016. Latest filed quarter is mostly
  calendar 2026-Q2. **CTSH stops at 2026-Q1** because its Q2 filing is not in SEC companyfacts
  yet (correct point-in-time behaviour). Zero debt is genuine for ANET (no debt), FFIV (repaid
  2023) and META (pre-2022).
- dim_company SCD2 with real SEC data: META = "Facebook Inc" (2005-05-06 → 2021-10-27), then
  "Meta Platforms, Inc.".
- App: all 6 pages run on real data. Backtest with default weights, top 5 per quarter since
  2018: $10k → ~$108k (32.3%/yr) vs QQQ $49k (20.6%/yr), beating QQQ in 62% of quarters.
- Alpha Vantage quota used today: 22 of 25 calls. **Do not run `extract-av` again today.**

### Notes / still open
- The latest Alpha Vantage week is week-to-date (run on a Friday before the close). The Saturday
  schedule avoids this in normal operation.
- Source DAGs have run via the CLI, not yet on their Airflow schedules. Unpause them in the
  Airflow UI when ready (the price DAG will not re-spend quota on a day already pulled).
- Report and slides.
