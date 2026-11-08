# Data Catalog

All tables are Apache Iceberg tables in the Trino catalog `iceberg`. Query them as
`iceberg.<schema>.<table>`. **No table holds PII**: all data is public market prices,
public SEC filings and public macro series.

Owners follow the team split in CLAUDE.md: M1 = platform + market data,
M2 = fundamentals, M3 = macro + modeling + data quality, M4 = BI/DSS.

Every table keeps its version history. To see it, query `"<table>$snapshots"`. To read
an old version, use `FOR VERSION AS OF <snapshot_id>`.

---

## Bronze (raw, object storage)

Raw API responses are stored unchanged as JSON at
`s3://lakehouse/bronze/<source>/<dataset>/load_date=YYYY-MM-DD/<key>.json`.

| Path | Source | Key | Refresh | Owner |
|---|---|---|---|---|
| `alpha_vantage/weekly_adjusted` | Alpha Vantage `TIME_SERIES_WEEKLY_ADJUSTED` | ticker | Weekly (Sat) | M1 |
| `sec/company_tickers` | SEC `company_tickers.json` | – | Monthly (1st) | M2 |
| `sec/submissions` | SEC `submissions/CIK*.json` | ticker | Monthly (1st) | M2 |
| `sec/companyfacts` | SEC `api/xbrl/companyfacts/CIK*.json` | ticker | Monthly (1st) | M2 |
| `sec/classification` | Snapshot of `seeds/company_classification.csv` | – | Monthly (1st) | M2 |
| `fred/observations` | FRED `series/observations` | series_id | Monthly (2nd) | M3 |

---

## Silver (`iceberg.silver`)

Silver is rebuilt in full from the newest Bronze pull on every run. No API quota is spent.

### prices_weekly
Owner M1 · Grain: ticker × week · Source: Alpha Vantage · Refresh: weekly · Rows: ~13k

| Column | Type | Description |
|---|---|---|
| ticker | varchar | 20 companies + QQQ, SPY |
| week_date | date | Last trading day of the week |
| open, high, low, close | double | Unadjusted weekly prices |
| adj_close | double | Split/dividend-adjusted close (used for all returns) |
| volume | bigint | Weekly volume |
| dividend | double | Dividend paid that week |

### sec_company
Owner M2 · Grain: company × load date (every monthly snapshot kept, which feeds SCD2) · Source: SEC submissions + seed

| Column | Type | Description |
|---|---|---|
| cik | bigint | SEC Central Index Key |
| ticker | varchar | Ticker from the seed file |
| name | varchar | Registrant name at load time |
| sic, sic_description | varchar | SEC Standard Industrial Classification |
| exchange | varchar | Listing exchange for this ticker |
| fiscal_year_end | varchar | `MMDD` |
| sub_industry | varchar | Business classification from the seed at load time |
| load_date | date | Bronze load the row came from |

### sec_former_names
Owner M2 · Grain: company × former name · Source: SEC submissions `formerNames`

| Column | Type | Description |
|---|---|---|
| cik | bigint | |
| name | varchar | Former registrant name (e.g. FACEBOOK INC) |
| valid_from, valid_to | date | Period the name was used |

### sec_facts
Owner M2 · Grain: company × metric × period × filing (**every filing version kept**) · Source: SEC companyfacts

| Column | Type | Description |
|---|---|---|
| cik, ticker | bigint, varchar | |
| metric | varchar | revenue, net_income, operating_cash_flow, total_assets, total_liabilities, stockholders_equity, long_term_debt |
| tag | varchar | XBRL us-gaap tag the value came from |
| priority | bigint | Fallback order from `seeds/xbrl_tag_map.csv` (1 = preferred) |
| start, end | date | Period (start is NULL for balance-sheet instants) |
| val | double | Value in USD |
| form | varchar | 10-K, 10-Q, 10-K/A, 10-Q/A |
| filed | date | Filing date |
| accn | varchar | SEC accession number |

### sec_quarterly
Owner M2 · Grain: company × metric × fiscal quarter · Source: derived from `sec_facts`

| Column | Type | Description |
|---|---|---|
| cik, metric | bigint, varchar | |
| fiscal_year, fiscal_quarter | bigint | Derived from period end (not SEC's `fy` field) |
| period_start, period_end | date | Discrete quarter |
| value | double | Discrete quarterly value, latest filed |
| first_filed | date | First public date of the period's numbers (lookahead-safe join date) |
| last_filed | date | Latest filing of the period |
| is_restated | boolean | Value changed between filings |
| method | varchar | `direct`, `ytd_diff` (YTD de-cumulated or Q4 = FY − 9M), `fy_minus_quarters`, `instant` |

### fred_observations
Owner M3 · Grain: series × observation date · Source: FRED · Refresh: monthly

| Column | Type | Description |
|---|---|---|
| series_id | varchar | FRED series ID |
| obs_date | date | Period start (daily series reduced to the month's last value, dated to month start) |
| value | double | Observation value |

### fred_series
Owner M3 · Grain: series · Source: `seeds/fred_series.csv`

| Column | Type | Description |
|---|---|---|
| series_id, name, frequency, unit | varchar | `frequency`: D / M / Q |
| release_lag_months | bigint | Months until the value is published (used for lookahead-safe joins) |

---

## Gold (`iceberg.gold`)

Fact constellation with shared dimensions `dim_date` and `dim_company`. Gold is rebuilt
by `build_gold_snapshot` after any source passes its quality checks. Date keys are
`YYYYMMDD` integers.

### dim_date
Owner M3 · Grain: calendar day, 2013–2030 · Calendar attributes only (fiscal years differ by company)

`date_key bigint, full_date date, year, quarter, month, day_of_month, day_of_week, week_of_year bigint, year_quarter varchar, is_week_end, is_month_end, is_quarter_end boolean`

### dim_company (SCD Type 2)
Owner M2 · Grain: company version · Source: `sec_company` + `sec_former_names`

| Column | Type | Description |
|---|---|---|
| company_key | bigint | Surrogate key (one per version): hash of cik + valid_from, so it is stable across rebuilds |
| ticker, cik, name | | Natural keys + name valid in this version |
| sic_code, sic_description, exchange | varchar | SEC attributes |
| sub_industry | varchar | Semiconductors / Software / Hardware & Networking / Internet & IT Services |
| fiscal_year_end_month | integer | 1–12 |
| valid_from, valid_to | date | Version validity (`9999-12-31` = open) |
| is_current | boolean | Current version flag |

A new version starts when name, SIC, exchange, fiscal year end, or seed sub_industry changes.

### dim_indicator
Owner M3 · Grain: FRED series

`indicator_key integer, series_id, name, frequency, unit varchar, release_lag_months integer`

### fact_stock_weekly
Owner M1 · Grain: company × week · Source: `prices_weekly`

| Column | Type | Description |
|---|---|---|
| company_key, date_key | | FKs (company version valid that week) |
| open, high, low, close, adj_close, volume, dividend | | Weekly prices |
| weekly_return | double | adj_close / previous adj_close − 1 |
| volatility_13w, volatility_52w | double | Stdev of weekly returns × √52 (NULL until window is full) |
| ma_10w, ma_40w | double | Moving averages of adj_close |
| return_26w, return_52w | double | Trailing price returns |
| qqq_return, spy_return | double | Benchmark weekly returns |
| peer_avg_return | double | Equal-weight sub-industry average |
| excess_return_vs_qqq, excess_return_vs_peers, excess_return_52w_vs_qqq | double | Relative performance |

### fact_financials
Owner M2 · Grain: company × fiscal quarter · Source: `sec_quarterly`

| Column | Type | Description |
|---|---|---|
| company_key | bigint | FK (version valid at period end) |
| fiscal_year, fiscal_quarter | bigint | Company's own fiscal calendar |
| calendar_quarter | varchar | Calendar quarter the period mostly covers (peer alignment) |
| period_end_date_key | bigint | |
| first_filed_date_key | bigint | **Use this to join to prices** (no lookahead) |
| last_filed_date_key, is_restated | | Restatement tracking |
| revenue, net_income, operating_cash_flow | double | Discrete quarter |
| total_assets, total_liabilities, stockholders_equity, long_term_debt | double | At quarter end. Liabilities fall back to assets − equity. A missing debt tag counts as 0 |
| revenue_ttm, net_income_ttm | double | Sum of 4 consecutive quarters |
| revenue_growth_yoy | double | vs the same fiscal quarter a year earlier |
| net_margin, net_margin_ttm | double | |
| roe_ttm, debt_to_equity | double | NULL when equity ≤ 0 |
| debt_ratio | double | Liabilities / assets |

### fact_macro
Owner M3 · Grain: indicator × observation date (long format)

`indicator_key integer, date_key bigint, available_date_key bigint (obs date + release lag), value double, yoy_change double`

### fact_company_monthly (main table for the DSS app)
Owner M3 (scores: M4) · Grain: company × month end, 2016 onward · Periodic snapshot

| Column group | Columns | Description |
|---|---|---|
| Keys | month_key, company_key | The latest month is month-to-date |
| Price | adj_close, return_1m, return_26w, return_52w, excess_return_52w_vs_qqq, volatility_52w, price_vs_ma40w | Last trading week of the month |
| Fundamentals | fiscal_year, fiscal_quarter, calendar_quarter, fin_period_end_date_key, fin_filed_date_key, revenue_ttm, revenue_growth_yoy, net_margin_ttm, roe_ttm, debt_to_equity, debt_ratio | Latest quarter **filed** by month end |
| Macro | fed_funds_rate, treasury_10y, yield_spread_10y2y, cpi_yoy, unemployment_rate, real_gdp_yoy, vix, consumer_sentiment, semis_production_yoy, tech_orders_yoy | Latest value **published** by month end |
| Scores | score_growth, score_profitability, score_health, score_risk, score_momentum | 0–100 percentile within sub-industry and month |
| Outcome (label) | fwd_return_3m, qqq_fwd_return_3m, spy_fwd_return_3m | Realized next-3-month return of the company / QQQ / SPY: bought at the first weekly close **after** month end, sold at the first weekly close after the month end 3 months later. NULL until that close exists. **Evaluation only, never an input** |

---

## Operations (`iceberg.ops`)

### dq_results
Owner M3 · Grain: check × run · Written after every Silver load and Gold build

| Column | Type | Description |
|---|---|---|
| run_ts | timestamp(6) with tz | Run time |
| check_group | varchar | prices / sec / fred / gold |
| layer, table_name, check_name | varchar | What was checked |
| severity | varchar | `error` (fails the task and blocks the Gold rebuild) or `warn` |
| value, op, threshold | double, varchar, double | Measured value and rule |
| passed | boolean | |

Check definitions live in `pipeline/dq.py`.
