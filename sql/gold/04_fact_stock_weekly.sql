-- Grain: company x week. Windows are computed per ticker before the SCD2 join,
-- so a company version change never breaks a rolling window.
CREATE OR REPLACE TABLE iceberg.gold.fact_stock_weekly AS
WITH r AS (
    SELECT *,
           adj_close / lag(adj_close) OVER (PARTITION BY ticker ORDER BY week_date) - 1 AS weekly_return
    FROM iceberg.silver.prices_weekly
),
w AS (
    SELECT *,
        CASE WHEN count(weekly_return) OVER (PARTITION BY ticker ORDER BY week_date ROWS 12 PRECEDING) = 13
             THEN stddev_samp(weekly_return) OVER (PARTITION BY ticker ORDER BY week_date ROWS 12 PRECEDING) * sqrt(52) END AS volatility_13w,
        CASE WHEN count(weekly_return) OVER (PARTITION BY ticker ORDER BY week_date ROWS 51 PRECEDING) = 52
             THEN stddev_samp(weekly_return) OVER (PARTITION BY ticker ORDER BY week_date ROWS 51 PRECEDING) * sqrt(52) END AS volatility_52w,
        CASE WHEN count(*) OVER (PARTITION BY ticker ORDER BY week_date ROWS 9 PRECEDING) = 10
             THEN avg(adj_close) OVER (PARTITION BY ticker ORDER BY week_date ROWS 9 PRECEDING) END AS ma_10w,
        CASE WHEN count(*) OVER (PARTITION BY ticker ORDER BY week_date ROWS 39 PRECEDING) = 40
             THEN avg(adj_close) OVER (PARTITION BY ticker ORDER BY week_date ROWS 39 PRECEDING) END AS ma_40w,
        adj_close / lag(adj_close, 26) OVER (PARTITION BY ticker ORDER BY week_date) - 1 AS return_26w,
        adj_close / lag(adj_close, 52) OVER (PARTITION BY ticker ORDER BY week_date) - 1 AS return_52w
    FROM r
),
bench AS (
    SELECT week_date,
           max(weekly_return) FILTER (WHERE ticker = 'QQQ') AS qqq_return,
           max(weekly_return) FILTER (WHERE ticker = 'SPY') AS spy_return,
           max(return_52w)    FILTER (WHERE ticker = 'QQQ') AS qqq_return_52w
    FROM w
    GROUP BY week_date
),
co AS (  -- inner join drops the ETFs: they are benchmarks, not companies
    SELECT w.*, c.company_key, c.sub_industry
    FROM w
    JOIN iceberg.gold.dim_company c
      ON c.ticker = w.ticker AND w.week_date BETWEEN c.valid_from AND c.valid_to
),
peer AS (
    SELECT sub_industry, week_date, avg(weekly_return) AS peer_avg_return
    FROM co
    GROUP BY sub_industry, week_date
)
SELECT
    co.company_key,
    year(co.week_date) * 10000 + month(co.week_date) * 100 + day(co.week_date) AS date_key,
    co.open, co.high, co.low, co.close, co.adj_close, co.volume, co.dividend,
    co.weekly_return, co.volatility_13w, co.volatility_52w, co.ma_10w, co.ma_40w,
    co.return_26w, co.return_52w,
    b.qqq_return, b.spy_return, p.peer_avg_return,
    co.weekly_return - b.qqq_return     AS excess_return_vs_qqq,
    co.weekly_return - p.peer_avg_return AS excess_return_vs_peers,
    co.return_52w - b.qqq_return_52w    AS excess_return_52w_vs_qqq
FROM co
LEFT JOIN bench b ON b.week_date = co.week_date
LEFT JOIN peer p  ON p.week_date = co.week_date AND p.sub_industry = co.sub_industry
