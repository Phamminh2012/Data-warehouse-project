-- SCD Type 2. Versions come from (a) SEC formerNames history and (b) every
-- monthly SEC snapshot in Silver: a new version starts whenever name, SIC,
-- exchange, fiscal year end, or the seed sub_industry changes.
CREATE OR REPLACE TABLE iceberg.gold.dim_company AS
WITH snap AS (
    SELECT *,
           concat_ws('|', name, coalesce(sic, ''), coalesce(exchange, ''),
                     coalesce(fiscal_year_end, ''), coalesce(sub_industry, '')) AS attrs
    FROM iceberg.silver.sec_company
),
flagged AS (
    SELECT *,
           CASE WHEN attrs = lag(attrs) OVER (PARTITION BY cik ORDER BY load_date) THEN 0 ELSE 1 END AS is_new
    FROM snap
),
grouped AS (
    SELECT *, sum(is_new) OVER (PARTITION BY cik ORDER BY load_date) AS version
    FROM flagged
),
observed AS (
    SELECT cik, version, min(load_date) AS observed_from,
           arbitrary(ticker) AS ticker, arbitrary(name) AS name, arbitrary(sic) AS sic,
           arbitrary(sic_description) AS sic_description, arbitrary(exchange) AS exchange,
           arbitrary(fiscal_year_end) AS fiscal_year_end, arbitrary(sub_industry) AS sub_industry
    FROM grouped
    GROUP BY cik, version
),
former AS (  -- every monthly load repeats a former name with a newer "to" date: keep one row per name.
             -- SEC also lists the CURRENT name (CSCO, ACN), which is not a former name.
    SELECT f.cik, f.name, f.valid_from, max(f.valid_to) AS valid_to
    FROM iceberg.silver.sec_former_names f
    WHERE NOT EXISTS (SELECT 1 FROM observed o WHERE o.cik = f.cik AND o.version = 1 AND o.name = f.name)
    GROUP BY f.cik, f.name, f.valid_from
),
former_end AS (
    SELECT cik, max(valid_to) AS last_former_day
    FROM former
    GROUP BY cik
),
versions AS (
    -- Names the company had before SEC snapshots began (e.g. FACEBOOK INC -> Meta Platforms).
    SELECT o.cik, o.ticker, f.name, o.sic, o.sic_description, o.exchange, o.fiscal_year_end,
           o.sub_industry, coalesce(f.valid_from, DATE '1900-01-01') AS valid_from
    FROM former f
    JOIN observed o ON o.cik = f.cik AND o.version = 1
    UNION ALL
    SELECT o.cik, o.ticker, o.name, o.sic, o.sic_description, o.exchange, o.fiscal_year_end,
           o.sub_industry,
           CASE WHEN o.version = 1
                -- never after the first observation, or a later version would sort before it
                THEN least(coalesce(date_add('day', 1, fe.last_former_day), DATE '1900-01-01'), o.observed_from)
                ELSE o.observed_from END AS valid_from
    FROM observed o
    LEFT JOIN former_end fe ON fe.cik = o.cik
),
dated AS (
    SELECT *,
           coalesce(date_add('day', -1, lead(valid_from) OVER (PARTITION BY cik ORDER BY valid_from)),
                    DATE '9999-12-31') AS valid_to
    FROM versions
)
SELECT
    -- hash of the version's natural key: the same version keeps the same key on every rebuild
    from_big_endian_64(xxhash64(to_utf8(CAST(cik AS varchar) || '|' || CAST(valid_from AS varchar)))) AS company_key,
    ticker, cik, name, sic AS sic_code, sic_description, exchange, sub_industry,
    CAST(substr(fiscal_year_end, 1, 2) AS integer) AS fiscal_year_end_month,
    valid_from, valid_to,
    valid_to = DATE '9999-12-31' AS is_current
FROM dated
