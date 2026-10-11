CREATE OR REPLACE TABLE iceberg.gold.dim_indicator AS
SELECT
    CAST(row_number() OVER (ORDER BY series_id) AS integer) AS indicator_key,
    series_id, name, frequency, unit,
    CAST(release_lag_months AS integer) AS release_lag_months
FROM iceberg.silver.fred_series
