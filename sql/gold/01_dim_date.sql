-- Calendar attributes only: fiscal calendars differ per company, so fiscal
-- year/quarter live on fact_financials.
CREATE OR REPLACE TABLE iceberg.gold.dim_date AS
SELECT
    year(d) * 10000 + month(d) * 100 + day(d)                     AS date_key,
    d                                                             AS full_date,
    year(d)                                                       AS year,
    quarter(d)                                                    AS quarter,
    month(d)                                                      AS month,
    day(d)                                                        AS day_of_month,
    day_of_week(d)                                                AS day_of_week,
    week_of_year(d)                                               AS week_of_year,
    concat(CAST(year(d) AS varchar), '-Q', CAST(quarter(d) AS varchar)) AS year_quarter,
    day_of_week(d) = 5                                            AS is_week_end,
    d = last_day_of_month(d)                                      AS is_month_end,
    d = last_day_of_month(d) AND month(d) % 3 = 0                 AS is_quarter_end
FROM UNNEST(sequence(DATE '2013-01-01', DATE '2030-12-31', INTERVAL '1' DAY)) AS t(d)
