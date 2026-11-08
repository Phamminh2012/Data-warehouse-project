-- Periodic snapshot, grain: company x month-end. The DSS app's main table.
-- Everything on a row was public at that month end (filing-date and release-lag
-- joins), except fwd_* columns, which are the realised outcome used to evaluate
-- decisions (backtest / future ML label) and must never be used as an input.
-- fwd_* entry rule: buy at the first weekly close strictly after month_end (prices
-- are weekly, so the month's last bar can predate filings joined up to month_end),
-- sell at the same rule's price three month ends later (NULL until that bar exists).
CREATE OR REPLACE TABLE iceberg.gold.fact_company_monthly AS
WITH months AS (
    SELECT date_key AS month_key, full_date AS month_end
    FROM iceberg.gold.dim_date
    WHERE is_month_end AND full_date BETWEEN DATE '2016-01-31' AND last_day_of_month(current_date)
),
wk AS (  -- last trading week of each month, per company
    SELECT c.cik, d.full_date AS week_date, f.adj_close, f.ma_40w, f.volatility_52w,
           f.return_26w, f.return_52w, f.excess_return_52w_vs_qqq,
           row_number() OVER (PARTITION BY c.cik, year(d.full_date), month(d.full_date)
                              ORDER BY d.full_date DESC) AS rn
    FROM iceberg.gold.fact_stock_weekly f
    JOIN iceberg.gold.dim_company c ON c.company_key = f.company_key
    JOIN iceberg.gold.dim_date d ON d.date_key = f.date_key
),
px AS (
    SELECT m.month_key, w.cik, w.adj_close, w.volatility_52w, w.return_26w, w.return_52w,
           w.excess_return_52w_vs_qqq, w.adj_close / w.ma_40w - 1 AS price_vs_ma40w,
           w.adj_close / lag(w.adj_close) OVER (PARTITION BY w.cik ORDER BY m.month_key) - 1 AS return_1m
    FROM months m
    JOIN wk w ON w.rn = 1 AND year(w.week_date) = year(m.month_end) AND month(w.week_date) = month(m.month_end)
),
entry AS (  -- first weekly close strictly after each month end, all tickers incl. QQQ/SPY (from Silver)
    SELECT ticker, month_key, month_end, adj_close
    FROM (SELECT p.ticker, m.month_key, m.month_end, p.adj_close,
                 row_number() OVER (PARTITION BY p.ticker, m.month_end ORDER BY p.week_date) AS rn
          FROM months m
          JOIN iceberg.silver.prices_weekly p ON p.week_date > m.month_end)
    WHERE rn = 1
),
fwd AS (  -- matched by date, not row offset: a missing month gives NULL, never a misaligned return
    SELECT a.ticker, a.month_key, b.adj_close / a.adj_close - 1 AS fwd_3m
    FROM entry a
    JOIN entry b ON b.ticker = a.ticker AND b.month_end = last_day_of_month(date_add('month', 3, a.month_end))
),
bench AS (
    SELECT month_key,
           max(fwd_3m) FILTER (WHERE ticker = 'QQQ') AS qqq_fwd_return_3m,
           max(fwd_3m) FILTER (WHERE ticker = 'SPY') AS spy_fwd_return_3m
    FROM fwd
    GROUP BY month_key
),
fin AS (  -- latest quarter whose filing was public by month end (lookahead-safe)
    SELECT m.month_key, c.cik, f.fiscal_year, f.fiscal_quarter, f.calendar_quarter,
           f.period_end_date_key, f.first_filed_date_key, f.revenue_ttm, f.revenue_growth_yoy,
           f.net_margin_ttm, f.roe_ttm, f.debt_to_equity, f.debt_ratio,
           row_number() OVER (PARTITION BY m.month_key, c.cik ORDER BY f.period_end_date_key DESC) AS rn
    FROM months m
    JOIN iceberg.gold.fact_financials f ON f.first_filed_date_key <= m.month_key
    JOIN iceberg.gold.dim_company c ON c.company_key = f.company_key
),
mac AS (  -- latest macro value already published by month end
    SELECT m.month_key, i.series_id, x.value, x.yoy_change,
           row_number() OVER (PARTITION BY m.month_key, i.series_id ORDER BY x.date_key DESC) AS rn
    FROM months m
    JOIN iceberg.gold.fact_macro x ON x.available_date_key <= m.month_key
    JOIN iceberg.gold.dim_indicator i ON i.indicator_key = x.indicator_key
),
macro AS (
    SELECT month_key,
        max(value)      FILTER (WHERE series_id = 'FEDFUNDS') AS fed_funds_rate,
        max(value)      FILTER (WHERE series_id = 'DGS10')    AS treasury_10y,
        max(value)      FILTER (WHERE series_id = 'T10Y2Y')   AS yield_spread_10y2y,
        max(yoy_change) FILTER (WHERE series_id = 'CPIAUCSL') AS cpi_yoy,
        max(value)      FILTER (WHERE series_id = 'UNRATE')   AS unemployment_rate,
        max(yoy_change) FILTER (WHERE series_id = 'GDPC1')    AS real_gdp_yoy,
        max(value)      FILTER (WHERE series_id = 'VIXCLS')   AS vix,
        max(value)      FILTER (WHERE series_id = 'UMCSENT')  AS consumer_sentiment,
        max(yoy_change) FILTER (WHERE series_id = 'IPG3344S') AS semis_production_yoy,
        max(yoy_change) FILTER (WHERE series_id = 'A34SNO')   AS tech_orders_yoy
    FROM mac
    WHERE rn = 1
    GROUP BY month_key
),
base AS (
    SELECT p.month_key, c.company_key, c.sub_industry,
           p.adj_close, p.return_1m, p.return_26w, p.return_52w, p.excess_return_52w_vs_qqq,
           p.volatility_52w, p.price_vs_ma40w,
           f.fiscal_year, f.fiscal_quarter, f.calendar_quarter,
           f.period_end_date_key AS fin_period_end_date_key,
           f.first_filed_date_key AS fin_filed_date_key,
           f.revenue_ttm, f.revenue_growth_yoy, f.net_margin_ttm, f.roe_ttm, f.debt_to_equity, f.debt_ratio,
           mo.fed_funds_rate, mo.treasury_10y, mo.yield_spread_10y2y, mo.cpi_yoy, mo.unemployment_rate,
           mo.real_gdp_yoy, mo.vix, mo.consumer_sentiment, mo.semis_production_yoy, mo.tech_orders_yoy,
           fr.fwd_3m AS fwd_return_3m, b.qqq_fwd_return_3m, b.spy_fwd_return_3m
    FROM px p
    JOIN months m ON m.month_key = p.month_key
    JOIN iceberg.gold.dim_company c
      ON c.cik = p.cik AND m.month_end BETWEEN c.valid_from AND c.valid_to
    LEFT JOIN fin f    ON f.month_key = p.month_key AND f.cik = p.cik AND f.rn = 1
    LEFT JOIN fwd fr   ON fr.month_key = p.month_key AND fr.ticker = c.ticker
    LEFT JOIN bench b  ON b.month_key = p.month_key
    LEFT JOIN macro mo ON mo.month_key = p.month_key
),
-- Pillar inputs as 0-100 percentiles WITHIN sub-industry and month, so a chipmaker is
-- judged against chipmakers. Partitioning by "x IS NULL" keeps missing values out of the ranking.
ranked AS (
    SELECT base.*,
        CASE WHEN revenue_growth_yoy IS NOT NULL THEN 100 * percent_rank() OVER (
            PARTITION BY month_key, sub_industry, revenue_growth_yoy IS NULL ORDER BY revenue_growth_yoy) END AS r_growth,
        CASE WHEN net_margin_ttm IS NOT NULL THEN 100 * percent_rank() OVER (
            PARTITION BY month_key, sub_industry, net_margin_ttm IS NULL ORDER BY net_margin_ttm) END AS r_margin,
        CASE WHEN roe_ttm IS NOT NULL THEN 100 * percent_rank() OVER (
            PARTITION BY month_key, sub_industry, roe_ttm IS NULL ORDER BY roe_ttm) END AS r_roe,
        CASE WHEN debt_to_equity IS NOT NULL THEN 100 * percent_rank() OVER (
            PARTITION BY month_key, sub_industry, debt_to_equity IS NULL ORDER BY debt_to_equity DESC) END AS r_de,
        CASE WHEN debt_ratio IS NOT NULL THEN 100 * percent_rank() OVER (
            PARTITION BY month_key, sub_industry, debt_ratio IS NULL ORDER BY debt_ratio DESC) END AS r_debt_ratio,
        CASE WHEN volatility_52w IS NOT NULL THEN 100 * percent_rank() OVER (
            PARTITION BY month_key, sub_industry, volatility_52w IS NULL ORDER BY volatility_52w DESC) END AS r_risk,
        CASE WHEN return_26w IS NOT NULL THEN 100 * percent_rank() OVER (
            PARTITION BY month_key, sub_industry, return_26w IS NULL ORDER BY return_26w) END AS r_momentum
    FROM base
)
SELECT
    month_key, company_key,
    adj_close, return_1m, return_26w, return_52w, excess_return_52w_vs_qqq, volatility_52w, price_vs_ma40w,
    fiscal_year, fiscal_quarter, calendar_quarter, fin_period_end_date_key, fin_filed_date_key,
    revenue_ttm, revenue_growth_yoy, net_margin_ttm, roe_ttm, debt_to_equity, debt_ratio,
    fed_funds_rate, treasury_10y, yield_spread_10y2y, cpi_yoy, unemployment_rate, real_gdp_yoy, vix,
    consumer_sentiment, semis_production_yoy, tech_orders_yoy,
    r_growth AS score_growth,
    (coalesce(r_margin, r_roe) + coalesce(r_roe, r_margin)) / 2  AS score_profitability,
    (coalesce(r_de, r_debt_ratio) + coalesce(r_debt_ratio, r_de)) / 2 AS score_health,
    r_risk AS score_risk,
    r_momentum AS score_momentum,
    fwd_return_3m, qqq_fwd_return_3m, spy_fwd_return_3m
FROM ranked
