# S&P 500 Tech Investment DSS — Lakehouse

CO4031 Data Warehouses and Decision Support Systems (HCMUT) course project.

## What this is

**Business problem.** An investment firm manages S&P 500 portfolios for its clients.
Each quarter, after earnings season, the Portfolio Manager and Investment Committee
must decide **which of 20 S&P 500 tech companies to hold** so the tech allocation
returns the most to clients — and must be able to justify the decision.

**Solution.** A lakehouse that integrates stock prices (Alpha Vantage), company
fundamentals (SEC EDGAR filings) and macroeconomic indicators (FRED), and a
Streamlit decision-support app on top of it:

| Page | Decision it supports |
|---|---|
| Market overview | How are tech sub-industries doing vs QQQ / SPY? |
| Screener | Which companies pass my growth / margin / debt / risk filters? |
| Compare | How do 2–4 candidates compare quarter by quarter? |
| Shortlist | Top-N by a weighted score — **weights are sliders**; shows why each pick made the list and how robust the ranking is |
| Backtest | Would this scoring have beaten QQQ/SPY historically? (uses only data public at each decision date) |
| Data quality | Quality check results, table version history (time travel), link to lineage |

Universe (20 companies, 4 sub-industries) + QQQ and SPY as benchmarks:

| Sub-industry | Tickers |
|---|---|
| Semiconductors | NVDA, AMD, INTC, QCOM, TXN |
| Software | MSFT, ORCL, ADBE, CRM, NOW |
| Hardware & Networking | AAPL, CSCO, ANET, FFIV, MSI |
| Internet & IT Services | GOOGL, META, IBM, ACN, CTSH |

## Architecture

```
Alpha Vantage ─┐
SEC EDGAR     ─┼─► Airflow ─► Bronze (RustFS/S3, raw JSON) ─► Silver (Iceberg) ─► Gold (Iceberg star schema) ─► Trino ─► Streamlit app
FRED          ─┘                                                                                                       Marquez (lineage)
```

| Component | Role | URL |
|---|---|---|
| RustFS | S3-compatible object storage (MinIO no longer ships images) | http://localhost:9001 (lakeadmin / lakeadmin123) |
| PostgreSQL | Iceberg JDBC catalog + Airflow + Marquez metadata | internal |
| Apache Iceberg | Table format: snapshots give time travel and change tracking | – |
| Trino | SQL engine: builds Gold, serves the app | http://localhost:8080 |
| Airflow 3 | Orchestration, 4 DAGs | http://localhost:8081 |
| Marquez | Data lineage UI (OpenLineage); data quality results appear per table (Quality column, `data_quality.<group>` jobs) | http://localhost:3000 |
| Streamlit | The DSS app | **http://localhost:8501** |

**Gold schema (fact constellation):** `dim_date`, `dim_company` (SCD Type 2),
`dim_indicator`, `fact_stock_weekly`, `fact_financials`, `fact_macro`,
`fact_company_monthly` (periodic snapshot the app reads). Fundamentals join prices
by **filing date**, never period end, so there is no lookahead bias.

## How to run

Requirements: Docker Desktop (≥ 8 GB memory for Docker), free API keys.

1. **API keys** — copy `.env.example` to `.env` and fill in:
   - `AV_API_KEY` — https://www.alphavantage.co/support/#api-key (free, instant)
   - `FRED_API_KEY` — https://fred.stlouisfed.org/docs/api/api_key.html (free)
   - `SEC_USER_AGENT` — `"Your Name your.email@example.com"` (SEC requires a real contact)

2. **Start the stack**
   ```bash
   docker compose up -d --build
   ```
   First start takes a few minutes. Check with `docker compose ps`.

3. **Load data** — either way works:
   - **Airflow UI** (http://localhost:8081): unpause and trigger `av_weekly_prices`,
     `sec_fundamentals`, `fred_macro`. When they succeed, `build_gold_snapshot`
     triggers itself.
   - **Command line** (same code, no Airflow):
     ```bash
     docker compose exec airflow python -m pipeline.run all
     ```
   The Alpha Vantage step makes 22 calls with a 13 s pause each (~5 min). The free
   quota is 25 calls/day, so **don't run the price extract more than once a day**.
   If it fails halfway, re-running skips tickers already downloaded today.

4. **Open the app:** http://localhost:8501

Other commands:
```bash
docker compose exec airflow python -m pipeline.run silver-sec gold   # rebuild from Bronze, no API calls
docker compose exec airflow python -m pipeline.run mark-bronze-complete  # once, if your Bronze predates completion markers
docker compose exec -w /opt/project airflow pytest -q tests          # unit tests
./backup.sh                                                          # copy Bronze + Iceberg + catalog to backups/
docker compose exec trino trino                                      # SQL shell, e.g. SELECT * FROM iceberg.gold.dim_company
docker compose down        # stop (data kept)
docker compose down -v     # stop and DELETE all data
```

## Schedules

| DAG | Schedule | Why |
|---|---|---|
| `av_weekly_prices` | Saturday 06:00 | Weekly prices only change after Friday close |
| `sec_fundamentals` | 1st of month | Filings are quarterly |
| `fred_macro` | 2nd of month | Monthly/quarterly series |
| `build_gold_snapshot` | When any source passes its quality checks | SQL only, seconds |

**Failure handling.**
- Each extract writes to `load_date=<logical date>` and writes `bronze/<source>/_complete/<date>.json` last; Silver reads only complete loads.
- Silver and Gold tables are snapshotted before they are written. If an `error` data quality check fails, they are rolled back to that snapshot.
- Gold builds only when the latest quality run of **every** source passed, not just the one that triggered it.
- Quota errors, bad API keys and failed quality checks fail at once without retry (a retry cannot fix them), so the Telegram alert is immediate. Network errors and 5xx/429 still retry once.
- Error messages never contain request URLs, because Alpha Vantage and FRED put the API key in the query string.

## Repository layout

```
app/              Streamlit DSS app (Home.py + pages/)
dags/             Airflow DAGs (wiring only)
pipeline/         extract.py (API → Bronze), silver.py (Bronze → Silver), dq.py (quality checks),
                  lake.py (storage/catalog/Trino helpers), run.py (CLI)
sql/gold/         Silver → Gold SQL, run in file order
seeds/            company classification, XBRL tag fallback map, FRED series list
tests/            unit tests: SEC quarter logic, extract, data quality, Silver parsing, backtest
infra/            Postgres init, Trino catalog, Airflow image
backup.sh         back up / restore Bronze, Iceberg files and the catalog
docs/             data_catalog.md (every table: owner, grain, columns)
CODE_TRACKING.md  activity log
```


