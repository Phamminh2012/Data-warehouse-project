# CLAUDE.md

Project context for Claude Code when working in this repository.

## Project

**Financial Market Intelligence Lakehouse and DSS** — CO4031 Data Warehouses and
Decision Support Systems course project (HCMUT).

A decision support system for investment analysts evaluating US-listed technology
stocks. Integrates market prices, corporate fundamentals, and macroeconomic
indicators into a lakehouse, then exposes screening and comparison dashboards so
an analyst can narrow 20 companies down to a shortlist and justify the choice.

The system supports decisions; it does not generate buy/sell signals. Gold-layer
time travel is intentionally kept so historical feature snapshots can later back
a stock-prediction model without lookahead bias — this is a stated future-work
item, not part of the current deliverable.

## Business Problem (rubric requires: context, decision makers, goals)

- **Context:** An investment firm manages S&P 500 equity portfolios on behalf
  of its clients. Its technology allocation must go to the tech constituents
  most likely to deliver the best return to those clients. Each quarter,
  after earnings season, the team re-decides which of 20 S&P 500 tech
  companies to hold.
- **Decision makers:** Portfolio Manager (decides the holdings), Investment
  Committee (approves). Equity analysts are the day-to-day users who
  build the case.
- **Goals:**
  1. Pick the tech companies expected to return the most to clients —
     measured against simply holding QQQ/SPY (the backtest page proves it).
  2. Shortlist in < 1 hour instead of days of manual spreadsheet work.
  3. Consistent, explainable scoring — every pick traceable to growth,
     profitability, health, risk, momentum pillars.
  4. Point-in-time correct: only data that was public at decision time
     (filing-date join), so the process can be audited and backtested.
  5. Macro-aware: see rates/inflation/semiconductor cycle next to the picks.

## Deliverables & Timeline

Today's reference: Thu 2026-10-08. App must be complete within 6 weeks
(by ~2026-11-19). Final submission: **2026-12-20 23:00**.

Grading weights drive priority: Application 50% (must run, fit the business
problem, AND be interactive for decision makers) > videos 25% (final
presentation 15% + demo 10%, demo **20–30 min, never over 30**) > report 15%
> final slides 10% (+ in-class 15%). Every member presents an equal share.
Report structure is fixed: Introduction, Business problem, Proposed solution,
Application development, Evaluation, Conclusion, References, Appendix 1
Teamwork report. Equations (returns, volatility, score) must be properly
typeset.

| Week | Dates | Goal | Done when |
|---|---|---|---|
| 1 | Oct 8–14 | Infra up, seeds, extract all 3 sources → Bronze. Streamlit skeleton reading a dummy table from Trino. | Trino queries Iceberg; Bronze has full history; Streamlit shows a row from Trino |
| 2 | Oct 15–21 | Silver for all 3 sources, DQ checks, SEC quarter tests | `pytest` passes; `ops.dq_results` populated |
| 3 | Oct 22–28 | Gold dims + 3 facts | Spot-checks vs 10-K pass |
| 4 | Oct 29–Nov 4 | fact_company_monthly + pillar scores; DAGs scheduled; dashboards 1–2 | Full Airflow cycle hands-off |
| 5 | Nov 5–11 | Dashboards 3–4, lineage, data catalog, in-class slides | Analyst flow works end to end |
| 6 | Nov 12–19 | Freeze, evaluation (backtest), rehearse in-class (≈2.5 min/member) | Presented |
| 7–10 | Nov 20–Dec 20 | Report, final slides, presentation video, demo video | Submitted with group number in filenames |

Bonus target (≤ 2 pts, "excellent decision support"): a backtest page —
"top-5 by score each quarter since 2018 vs QQQ" — only possible because the
filing-date join is lookahead-safe. Plus a weight-sensitivity view showing
how the shortlist changes as pillar weights move.

## Architecture (Medallion Lakehouse)

```
Alpha Vantage ─┐
SEC EDGAR     ─┼─► Airflow ─► Bronze (RustFS) ─► Silver (Iceberg) ─► Gold (Iceberg) ─► Trino ─► Streamlit DSS app
FRED          ─┘
```

| Layer | Storage | Content |
|---|---|---|
| Bronze | RustFS (S3-compatible; MinIO stopped shipping images in 2025) | Raw JSON as returned by each API, partitioned by source and load date. Never transformed. |
| Silver | Apache Iceberg | Cleaned, deduplicated, standardized. One table per source. |
| Gold | Apache Iceberg | Star schema for BI and future ML feature extraction. |

- **Catalog:** PostgreSQL, Iceberg JDBC catalog (no REST server container). One
  Postgres instance hosts 3 DBs: `airflow`, `iceberg_catalog`, `marquez`.
- **Transforms:** No Spark — data is tiny (~12k price rows, ~100k XBRL facts).
  Bronze→Silver in Python with PyIceberg (`SqlCatalog`, same JDBC schema as
  Trino). Silver→Gold as SQL files run through Trino (`CREATE TABLE AS`, `MERGE`).
- **Query engine:** Trino — serves the DSS app and any future Python ML reads against the same Gold tables
- **Orchestration:** Apache Airflow 3.x, LocalExecutor, one DAG per source cadence
- **DSS app:** Streamlit (multipage, Plotly charts) reading Gold via the `trino`
  Python client, runs as a container in the same compose stack. Chosen over
  Power BI (Windows-only, no native Trino connector) and Superset/Metabase
  (adjustable score weights are awkward there; native sliders here).
- **Ports:** Marquez on 5002 (macOS AirPlay holds 5000).

Do not introduce Hive. It was evaluated and rejected: weak schema evolution,
no native upsert (needed for restated SEC filings), no time travel, and no
real setup-complexity savings over Iceberg.

## Data Sources — Free Tier Only

All ingestion must stay within free-tier limits. No paid plan is in scope.

| Source | Endpoint(s) used | Key constraint |
|---|---|---|
| Alpha Vantage | `TIME_SERIES_WEEKLY_ADJUSTED` only (free per official docs, verified 2026-10-08; `DAILY_ADJUSTED` is premium) | **25 requests/day, 5/minute.** 22 tickers (20 companies + QQQ + SPY) = 22 calls, fits in one run, 3 spare for retries. Sleep ≥13s between calls. Detect the quota "Note"/"Information" JSON field and fail the task — never insert it as data. |
| SEC EDGAR | `company_tickers.json`, `submissions/CIK##########.json`, `api/xbrl/companyfacts/CIK##########.json` | No key. Must send a `User-Agent` header with name + email. Max 10 req/sec. |
| FRED | `fred/series/observations` | Free API key. 10 series total (below). |

FRED series (list in `seeds/fred_series.csv`): FEDFUNDS, DGS10, T10Y2Y,
CPIAUCSL, UNRATE, GDPC1, VIXCLS, UMCSENT, plus tech-cycle series IPG3344S
(semiconductor industrial production) and A34SNO (new orders, computers &
electronics).

**Never** poll on a sub-weekly schedule "just in case." Ingestion cadence must
match actual source update frequency:

| DAG | Schedule | Why |
|---|---|---|
| `av_weekly_prices` | Weekly (Saturday) | Alpha Vantage data only changes after Friday close |
| `sec_fundamentals` | Monthly (1st) | Filings are quarterly; monthly polling is already generous |
| `fred_macro` | Monthly (2nd) | Mixes monthly/quarterly series; daily series (DGS10, VIXCLS) aggregated to month-end in Silver |
| `build_gold_snapshot` | Airflow Dataset trigger on *any* Silver update (prices, SEC, FRED) | Trino SQL only, no API calls; rebuild is seconds |

## Scope

- **Companies:** 20 US-listed tech companies across 4 sub-industries, plus QQQ and SPY as benchmarks.
- **Period:** 2016–present (2015 pulled as warm-up for YoY/rolling calcs).
- **Classification:** SEC gives `sic` / `sicDescription` (coarse, 1937-era). Map
  this to a business-defined `sub_industry` via a maintained seed file
  (`company_classification.csv`), joined in during Silver → Gold. Do not rely on
  SIC codes alone for grouping.

| Sub-industry | Tickers |
|---|---|
| Semiconductors | NVDA, AMD, INTC, QCOM, TXN |
| Software | MSFT, ORCL, ADBE, CRM, NOW |
| Hardware & Networking | AAPL, CSCO, ANET, FFIV, MSI |
| Internet & IT Services | GOOGL, META, IBM, ACN, CTSH |

Selection rules (state in report): US-listed; among the largest in its
sub-industry; continuous price + SEC XBRL history from 2015; single CIK over
the whole period; total fits the 25-call/day Alpha Vantage budget.

(Excluded: DELL — incomplete price history post-2018 relist; AVGO — CIK split
across its 2018 redomicile; HPQ — Nov 2015 HP/HPE split breaks the 2015
warm-up YoY, replaced by FFIV.)

Sub-industry benchmark: equal-weight average return of the 4 peers, computed
in Gold — zero extra API calls.

## Gold Schema (Fact Constellation)

Shared conformed dimensions across all facts: `dim_date`, `dim_company`.

- **dim_date** — date_key, **calendar attributes only**, is_week_end, is_quarter_end. Fiscal calendars differ per company, so a shared date row cannot hold them — fiscal attributes live on fact_financials.
- **dim_company** — SCD Type 2; ticker, cik, name, sic_code, exchange, sub_industry (from seed file), fiscal_year_end_month. New version when any of name/sic/exchange/fiscalYearEnd (SEC submissions) or seed sub_industry changes. FB→META rename is the demo example.
- **dim_indicator** — one row per FRED series
- **fact_stock_weekly** — grain: company × week. OHLCV + adj_close, dividend. Derived: weekly_return, volatility_13w/52w (stdev × √52), ma_10w/ma_40w, excess_return_vs_QQQ
- **fact_financials** — grain: company × fiscal quarter. Columns `period_end_date_key`, `first_filed_date_key`, `last_filed_date_key`, `is_restated`, `fiscal_year`, `fiscal_quarter`, `calendar_quarter` (from period end — peer comparisons align on this, since NVDA "Q1 FY25" ends Apr 2024). Values = latest filed. **Never join prices to fundamentals by period end; use `first_filed_date_key` to avoid lookahead bias.** Derived: revenue_growth_yoy, net_margin, ROE, debt_to_equity, debt_ratio
- **fact_macro** — grain: indicator × observation date (long/narrow format so new FRED series don't require a schema change)
- **fact_company_monthly** — periodic snapshot, grain: company × month. Primary table for the DSS app; combines latest filed fundamentals (as of month end, by `first_filed_date_key`) + weekly price rollup + macro values, avoiding cross-grain joins in BI. Also holds the 5 pillar scores (growth, profitability, health, risk, momentum) as 0–100 percentiles **within sub-industry** — so software margins don't automatically beat chipmakers'. The app only applies the user's weights.

## Change Data Capture (CDC)

Do not build a custom CDC system. Use Iceberg's native snapshotting, which
every Silver/Gold write already produces automatically:

Trino syntax (the Spark `.changes()` form does not exist in Trino):

```sql
SELECT * FROM gold."fact_financials$history";                        -- every snapshot, with timestamp
SELECT * FROM gold.fact_financials FOR VERSION AS OF <snapshot_id>;  -- time travel
-- what changed between two snapshots (works for MERGE too, unlike table_changes):
SELECT * FROM gold.fact_financials FOR VERSION AS OF <new_id>
EXCEPT
SELECT * FROM gold.fact_financials FOR VERSION AS OF <old_id>;
```

On top of this, two source-specific rules already in the pipeline also serve as CDC:

- **SEC restated filings** — a period can appear in multiple filings. Silver
  keeps every version. Gold keeps the latest value plus `first_filed_date_key`
  (used for the lookahead-safe join), `last_filed_date_key`, `is_restated`.
  Known, accepted leak: a restated value appears from the first filing date.
  Report quantifies it with `count(*) WHERE is_restated`.
- **dim_company metadata changes** (sector reclassification, exchange change,
  fiscal year change) — SCD Type 2: `valid_from`, `valid_to`, `is_current`.

Rationale to state in the report: choosing Iceberg means CDC and time travel
come from the storage layer itself rather than hand-rolled logic — this is a
direct justification for Iceberg over Hive, not just an architecture preference.

## Data Governance

Kept lightweight but real, three pieces:

1. **Data quality rules** (owned by Member 3) — row counts, null rates, value
   ranges, cross-source consistency checks. Run after every Silver load.
   Results written to a `dq_results` table (table, check_name, pass/fail,
   value, run timestamp) so quality is itself queryable and trend-able, not
   just logged to stdout.
2. **Data catalog** — `docs/data_catalog.md` (written). One entry per table: owner,
   grain, source, refresh cadence, columns and types, and whether it holds
   PII (none in this project — all data is public tickers/filings/macro
   series). Most of this already lives in the "Gold Schema" section of this
   file; the catalog doc should expand it per-table rather than duplicate it.
3. **Access/versioning** — Iceberg branch/tag features, optional polish only,
   not required for grading.

## Data Lineage Dashboard

Use **OpenLineage + Marquez**, not DataHub/OpenMetadata (too heavy to stand
up in 6 weeks) and not a static diagram (not interactive, weak against the
rubric's "interactively for the decision makers" criterion — though that
criterion is really about the investment dashboards, not lineage).

- Marquez runs as one additional Docker container.
- Airflow integrates via `apache-airflow-providers-openlineage`
  (`openlineage-airflow` is deprecated). SQL tasks get lineage, incl.
  column-level, automatically; Python tasks must declare `inlets`/`outlets`
  (~2 lines per task) or they show up as disconnected.
- Produces an actual graph: source API → Bronze → Silver → Gold → fact
  tables, with run history and column-level lineage.
- Treat this as a 5th dashboard alongside the 4 Streamlit investment
  dashboards. It belongs in the report's Evaluation section as evidence of
  system observability, separate from the DSS's investment-decision function.
- **Owner: Member 1** (platform owner). This is an Airflow-adjacent add-on
  once the DAGs already exist, not new ETL logic — roughly half a week.

## Known ETL Pitfalls (must be handled, not skipped)

1. **SEC has no Q4 filing.** Derive Q4 = FY(10-K) − (Q1+Q2+Q3), flow items only.
2. **SEC cash flow items are YTD cumulative.** De-cumulate: Q2 = H1 − Q1, etc.
3. **Restated filings.** Same period appears in multiple filings — keep latest `filed` value, but preserve the original `filed` date for the lookahead-safe join.
4. **XBRL tags vary by company/year.** Use fallback tag order (`seeds/xbrl_tag_map.csv`), don't assume one tag name works for all 20 companies. Per company the best-covered tag wins first, seed priority second, so a series never flips between definitions (e.g. total vs non-current debt).
6. **Current fiscal year has no 10-K yet.** Its Q1–Q3 must still be emitted from 10-Qs, or the latest quarters vanish.
5. **Fiscal years ≠ calendar years.** AAPL (Sep), NVDA (Jan), MSFT (Jun), etc. — fiscal_year/fiscal_quarter on fact_financials, plus calendar_quarter from period end for peer comparison. SEC's `fy` field is the *filing's* fiscal year, not the period's — derive from period end.

## Team / Code Ownership

| Member | Owns | Code areas |
|---|---|---|
| 1 | Platform + market data | Docker/infra, Alpha Vantage DAG, Bronze→Silver prices, fact_stock_weekly, **OpenLineage/Marquez setup and lineage dashboard** |
| 2 | Fundamentals | SEC DAGs, XBRL tag mapping, Q4/YTD/restatement logic, dim_company, fact_financials |
| 3 | Macro + modeling | FRED DAG, star schema design, dim_date/dim_indicator/fact_macro, fact_company_monthly, **data quality checks + dq_results table**, data catalog doc |
| 4 | BI/DSS | Streamlit DSS app (`app/`), composite investment score, backtest page, report/demo coordination |

## Conventions

- All dates as `YYYYMMDD` integer surrogate keys in dim_date joins.
- All derived metrics computed in Silver→Gold transforms, not in the app, so Gold is directly ML-training-ready. The app only filters, weights, and plots.
- Store raw API responses as-is in Bronze before any parsing — reprocessing on transform bugs should never cost API quota.
- App pages follow the analyst flow: (1) Market overview — returns/volatility by sub-industry vs QQQ/SPY/peer avg; (2) Fundamentals screener — filters on growth/margin/leverage; (3) Head-to-head comparison of 2–4 companies on calendar quarters; (4) Shortlist — ranking by weighted score with macro context. Plus backtest page (bonus) and Marquez lineage (5th, observability).
- Composite investment score weights (growth/profitability/health/risk/momentum) must be exposed as sliders in the app, not hardcoded — this is a grading-relevant interactivity requirement.