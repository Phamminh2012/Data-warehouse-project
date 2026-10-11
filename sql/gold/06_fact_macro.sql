-- Grain: indicator x observation date (long format: a new FRED series needs no schema change).
-- available_date_key = observation date + publication lag, used for lookahead-safe joins.
CREATE OR REPLACE TABLE iceberg.gold.fact_macro AS
WITH o AS (
    SELECT o.*, i.indicator_key, date_add('month', i.release_lag_months, o.obs_date) AS available_date
    FROM iceberg.silver.fred_observations o
    JOIN iceberg.gold.dim_indicator i ON i.series_id = o.series_id
)
SELECT
    o.indicator_key,
    year(o.obs_date) * 10000 + month(o.obs_date) * 100 + day(o.obs_date)                   AS date_key,
    year(available_date) * 10000 + month(available_date) * 100 + day(available_date)       AS available_date_key,
    o.value,
    o.value / nullif(prev.value, 0) - 1 AS yoy_change
FROM o
LEFT JOIN iceberg.silver.fred_observations prev
  ON prev.series_id = o.series_id AND prev.obs_date = date_add('year', -1, o.obs_date)
