-- Grain: company x fiscal quarter. Join to prices ONLY via first_filed_date_key
-- (the day the numbers became public), never via period end.
CREATE OR REPLACE TABLE iceberg.gold.fact_financials AS
WITH q AS (
    SELECT cik, fiscal_year, fiscal_quarter, period_start, period_end,
        max(value) FILTER (WHERE metric = 'revenue')             AS revenue,
        max(value) FILTER (WHERE metric = 'net_income')          AS net_income,
        max(value) FILTER (WHERE metric = 'operating_cash_flow') AS operating_cash_flow,
        max(value) FILTER (WHERE metric = 'total_assets')        AS total_assets,
        max(value) FILTER (WHERE metric = 'total_liabilities')   AS total_liabilities,
        max(value) FILTER (WHERE metric = 'stockholders_equity') AS stockholders_equity,
        max(value) FILTER (WHERE metric = 'long_term_debt')      AS long_term_debt,
        max(first_filed) AS first_filed,
        max(last_filed)  AS last_filed,
        bool_or(is_restated) AS is_restated
    FROM iceberg.silver.sec_quarterly
    GROUP BY cik, fiscal_year, fiscal_quarter, period_start, period_end
),
t AS (
    SELECT q.*,
        -- some filers never tag Liabilities, so derive it from the balance sheet identity
        coalesce(total_liabilities, total_assets - stockholders_equity) AS liabilities,
        -- TTM only when 4 consecutive quarters (~1 year) are present
        date_diff('day', min(period_start) OVER (PARTITION BY cik ORDER BY period_end ROWS 3 PRECEDING), period_end)
            BETWEEN 350 AND 380 AS has_4q,
        count(revenue)    OVER (PARTITION BY cik ORDER BY period_end ROWS 3 PRECEDING) AS n_rev,
        count(net_income) OVER (PARTITION BY cik ORDER BY period_end ROWS 3 PRECEDING) AS n_ni,
        sum(revenue)      OVER (PARTITION BY cik ORDER BY period_end ROWS 3 PRECEDING) AS sum_rev,
        sum(net_income)   OVER (PARTITION BY cik ORDER BY period_end ROWS 3 PRECEDING) AS sum_ni,
        CASE WHEN lag(fiscal_year, 4)    OVER (PARTITION BY cik ORDER BY period_end) = fiscal_year - 1
              AND lag(fiscal_quarter, 4) OVER (PARTITION BY cik ORDER BY period_end) = fiscal_quarter
             THEN revenue / nullif(lag(revenue, 4) OVER (PARTITION BY cik ORDER BY period_end), 0) - 1
        END AS revenue_growth_yoy
    FROM q
),
m AS (
    SELECT t.*,
        CASE WHEN has_4q AND n_rev = 4 THEN sum_rev END AS revenue_ttm,
        CASE WHEN has_4q AND n_ni = 4  THEN sum_ni  END AS net_income_ttm,
        -- ponytail: no debt tag at all is read as zero debt (true for ANET). A filer using an
        -- unmapped debt tag would also read as zero -- add the tag to seeds/xbrl_tag_map.csv.
        coalesce(long_term_debt, 0) AS debt,
        date_add('day', date_diff('day', period_start, period_end) / 2, period_start) AS mid
    FROM t
)
SELECT
    c.company_key,
    m.fiscal_year,
    m.fiscal_quarter,
    -- calendar quarter the fiscal quarter mostly covers: aligns NVDA (Jan FYE) with AAPL (Sep FYE)
    concat(CAST(year(mid) AS varchar), '-Q', CAST(quarter(mid) AS varchar)) AS calendar_quarter,
    year(period_end) * 10000 + month(period_end) * 100 + day(period_end)    AS period_end_date_key,
    year(first_filed) * 10000 + month(first_filed) * 100 + day(first_filed) AS first_filed_date_key,
    year(last_filed) * 10000 + month(last_filed) * 100 + day(last_filed)    AS last_filed_date_key,
    m.is_restated,
    m.revenue, m.net_income, m.operating_cash_flow, m.total_assets,
    m.liabilities AS total_liabilities, m.stockholders_equity, m.debt AS long_term_debt,
    m.revenue_ttm, m.net_income_ttm, m.revenue_growth_yoy,
    m.net_income / nullif(m.revenue, 0)         AS net_margin,
    m.net_income_ttm / nullif(m.revenue_ttm, 0) AS net_margin_ttm,
    -- ratios on negative equity are meaningless (buyback-heavy filers like MSI): left NULL
    CASE WHEN m.stockholders_equity > 0 THEN m.net_income_ttm / m.stockholders_equity END AS roe_ttm,
    CASE WHEN m.stockholders_equity > 0 THEN m.debt / m.stockholders_equity END          AS debt_to_equity,
    m.liabilities / nullif(m.total_assets, 0) AS debt_ratio
FROM m
JOIN iceberg.gold.dim_company c
  ON c.cik = m.cik AND m.period_end BETWEEN c.valid_from AND c.valid_to
