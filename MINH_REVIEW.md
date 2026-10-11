# Financial Market Intelligence Lakehouse and DSS

## 1. Introduction

TODO: motivation, scope (20 US-listed tech stocks + QQQ/SPY, 2016–present), data sources (Alpha Vantage, SEC EDGAR, FRED), report outline.

## 2. Business problem definition

- **Context:** an investment firm manages S&P 500 portfolios for clients. Each quarter, after earnings season, it re-decides which of 20 S&P 500 tech companies to hold.
- **Decision makers:** Portfolio Manager (decides holdings), Investment Committee (approves). Equity analysts build the case day to day.
- **Goals:**
  1. Pick the companies expected to return the most, measured against holding QQQ/SPY.
  2. Shortlist in under 1 hour instead of days of manual spreadsheet work.
  3. Consistent, explainable scoring (growth, profitability, health, risk, momentum).
  4. Point-in-time correct: only data public at decision time (filing-date join).
  5. Macro-aware: rates, inflation and the semiconductor cycle next to the picks.

## 3. Proposed solution

Kimball four-step dimensional design.

### Step 1. Select the business process

Evaluating and selecting tech stocks each quarter. It is modeled as four processes: weekly stock trading, quarterly company financial reporting, macroeconomic observation, and the monthly company snapshot used for ranking.

### Step 2. Declare the grain

| Fact table | Grain |
|---|---|
| fact_stock_weekly | one company × one week |
| fact_financials | one company × one fiscal quarter |
| fact_macro | one indicator × one observation date |
| fact_company_monthly | one company × one month end (periodic snapshot) |

### Step 3. Choose the dimensions

| Dimension | Used by | Notes |
|---|---|---|
| dim_date | all facts | calendar attributes only; fiscal calendars differ per company, so fiscal attributes sit on fact_financials |
| dim_company | stock, financials, monthly | SCD Type 2 (valid_from, valid_to, is_current); sub_industry comes from the seed file |
| dim_indicator | fact_macro | one row per FRED series |

Dim_date and dim_company are conformed: shared across facts, so the facts form a fact constellation.

### Step 4. Identify the facts

| Fact table | Facts |
|---|---|
| fact_stock_weekly | OHLCV, adj_close, dividend, weekly_return, volatility_13w / 52w, ma_10w / ma_40w, excess_return_vs_QQQ |
| fact_financials | revenue, net_income, operating_cash_flow, total_assets, total_liabilities, stockholders_equity, long_term_debt, revenue_growth_yoy, net_margin, ROE, debt_to_equity, debt_ratio |
| fact_macro | observation value |
| fact_company_monthly | latest-filed fundamentals as of month end, weekly price rollup, macro values, five pillar scores (0–100 percentile within sub-industry) |

## 4. Application development

### 4.1 Infrastructure

Use docker to deploy in any environment:
- postgres: storing metadata (Iceberg catalog, Airflow state, Marquez lineage)
- rustfs: S3-compatible object store, holds the Bronze raw files and the Iceberg data files
- Trino: distributed SQL engine
- Airflow: orchestration
- marquez + marquez-web: OpenLineage for data tracking
- Streamlit: final dashboard

### 4.2 Data pipeline

TODO: Bronze → Silver → Gold, DAG schedules, data quality checks.

### 4.3 Dashboard

TODO: pages (Market overview, Screener, Compare, Shortlist, Backtest, Data quality).

## 5. Evaluation

TODO

## 6. Conclusion

TODO
