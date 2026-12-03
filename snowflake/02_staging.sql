-- STAGING LAYER: the same data, cleaned and correctly typed.

-- Sales: drop duplicates by sale_id and flag missing customers.
CREATE OR REPLACE TABLE FUEL_MARGIN.STAGING.SALES AS
SELECT
    sale_id,
    sale_date,
    product,
    region,
    COALESCE(customer_id, 'UNKNOWN') AS customer_id,
    volume_gal,
    unit_price_usd_gal
FROM FUEL_MARGIN.RAW.SALES
QUALIFY ROW_NUMBER() OVER (PARTITION BY sale_id ORDER BY _loaded_at DESC) = 1;

CREATE OR REPLACE TABLE FUEL_MARGIN.STAGING.CUSTOMERS AS
SELECT customer_id, segment, customer_markup
FROM FUEL_MARGIN.RAW.CUSTOMERS
QUALIFY ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY _loaded_at DESC) = 1;

-- Prices: the Lambda re-sends the last 30 days every run, so the same
-- (date, series) appears in several files. Keep the value from the newest file
-- (files are named eia_prices_<run date>.csv; the initial history file is the oldest).
CREATE OR REPLACE TABLE FUEL_MARGIN.STAGING.PRICES AS
SELECT price_date, series, product, region, price_usd_gal
FROM FUEL_MARGIN.RAW.PRICES
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY price_date, series
    ORDER BY TRY_TO_DATE(REGEXP_SUBSTR(_source_file, '[0-9]{4}-[0-9]{2}-[0-9]{2}')) DESC NULLS LAST,
             _loaded_at DESC
) = 1;

-- WTI crude (USD/gallon) for EVERY calendar day:
-- weekends and holidays carry forward the last known price.
CREATE OR REPLACE TABLE FUEL_MARGIN.STAGING.CRUDE_DAILY AS
WITH bounds AS (
    SELECT MIN(sale_date) AS first_day, MAX(sale_date) AS last_day FROM FUEL_MARGIN.STAGING.SALES
),
spine AS (
    SELECT DATEADD(DAY, ROW_NUMBER() OVER (ORDER BY SEQ4()) - 1, b.first_day) AS price_date
    FROM bounds b, TABLE(GENERATOR(ROWCOUNT => 10000))
),
wti AS (
    SELECT price_date, price_usd_gal FROM FUEL_MARGIN.STAGING.PRICES WHERE product = 'crude_wti'
)
SELECT
    s.price_date,
    LAST_VALUE(w.price_usd_gal IGNORE NULLS) OVER (
        ORDER BY s.price_date ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
    ) AS wti_usd_gal
FROM spine s
LEFT JOIN wti w ON w.price_date = s.price_date
WHERE s.price_date <= (SELECT last_day FROM bounds);
