-- STAGING LAYER: the same data, cleaned and correctly typed.
CREATE SCHEMA IF NOT EXISTS staging;

-- Sales: drop duplicates by sale_id and flag missing customers.
CREATE OR REPLACE TABLE staging.sales AS
SELECT
    sale_id,
    CAST(sale_date AS DATE)            AS sale_date,
    product,
    region,
    COALESCE(customer_id, 'UNKNOWN')   AS customer_id,
    volume_gal,
    unit_price_usd_gal
FROM raw.sales
QUALIFY ROW_NUMBER() OVER (PARTITION BY sale_id ORDER BY sale_id) = 1;

CREATE OR REPLACE TABLE staging.customers AS
SELECT customer_id, segment, customer_markup FROM raw.customers;

-- WTI crude (USD/gallon) for EVERY calendar day:
-- weekends and holidays carry forward the last known price.
CREATE OR REPLACE TABLE staging.crude_daily AS
WITH spine AS (
    SELECT CAST(d AS DATE) AS price_date
    FROM generate_series(
        (SELECT MIN(sale_date) FROM staging.sales),
        (SELECT MAX(sale_date) FROM staging.sales),
        INTERVAL 1 DAY) AS t(d)
),
wti AS (
    SELECT CAST(price_date AS DATE) AS price_date, price_usd_gal
    FROM raw.prices WHERE product = 'crude_wti'
)
SELECT
    s.price_date,
    LAST_VALUE(w.price_usd_gal IGNORE NULLS) OVER (ORDER BY s.price_date) AS wti_usd_gal
FROM spine s LEFT JOIN wti w USING (price_date);
