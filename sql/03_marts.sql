-- MARTS LAYER: star schema (1 fact + 4 dimensions) and 1 summary table.
CREATE SCHEMA IF NOT EXISTS marts;

-- ---------- DIMENSIONS ----------
CREATE OR REPLACE TABLE marts.dim_product AS
SELECT * FROM (VALUES
    ('jet_fuel', 'Jet fuel', 0.35),
    ('diesel',   'Diesel',   0.30),
    ('gasoline', 'Gasoline', 0.30)
) AS t(product_id, product_name, opex_usd_gal);   -- assumption: operating cost per gallon

CREATE OR REPLACE TABLE marts.dim_region AS
SELECT DISTINCT region AS region_id FROM staging.sales;

CREATE OR REPLACE TABLE marts.dim_customer AS
SELECT customer_id, segment FROM staging.customers
UNION ALL
SELECT 'UNKNOWN', 'unknown';

CREATE OR REPLACE TABLE marts.dim_date AS
SELECT
    price_date                                       AS date_id,
    YEAR(price_date)                                 AS year,
    QUARTER(price_date)                              AS quarter,
    YEAR(price_date) || '-Q' || QUARTER(price_date)  AS year_quarter,
    MONTH(price_date)                                AS month,
    STRFTIME(price_date, '%Y-%m')                    AS year_month,
    DAYOFWEEK(price_date) IN (0, 6)                  AS is_weekend
FROM staging.crude_daily;

-- ---------- FACT ----------
-- Cost per gallon = WTI crude on the sale date + the product's operating cost.
CREATE OR REPLACE TABLE marts.fct_sales AS
SELECT
    s.sale_id,
    s.sale_date                                   AS date_id,
    s.product                                     AS product_id,
    s.region                                      AS region_id,
    s.customer_id,
    s.volume_gal,
    s.unit_price_usd_gal,
    c.wti_usd_gal + p.opex_usd_gal                AS unit_cost_usd_gal,
    s.volume_gal * s.unit_price_usd_gal           AS revenue_usd,
    s.volume_gal * (c.wti_usd_gal + p.opex_usd_gal) AS cost_usd,
    s.volume_gal * (s.unit_price_usd_gal - c.wti_usd_gal - p.opex_usd_gal) AS margin_usd
FROM staging.sales s
JOIN staging.crude_daily c ON c.price_date = s.sale_date
JOIN marts.dim_product  p ON p.product_id = s.product;

-- ---------- SUMMARY (what the agent queries) ----------
CREATE OR REPLACE TABLE marts.mart_margin_monthly AS
SELECT
    d.year_month,
    d.year_quarter,
    f.product_id,
    f.region_id,
    COUNT(*)                                      AS n_sales,
    SUM(f.volume_gal)                             AS volume_gal,
    SUM(f.revenue_usd)                            AS revenue_usd,
    SUM(f.cost_usd)                               AS cost_usd,
    SUM(f.margin_usd)                             AS margin_usd,
    SUM(f.margin_usd) / SUM(f.volume_gal)         AS margin_usd_per_gal,
    SUM(f.margin_usd) / SUM(f.revenue_usd)        AS margin_pct
FROM marts.fct_sales f
JOIN marts.dim_date d ON d.date_id = f.date_id
GROUP BY ALL;
