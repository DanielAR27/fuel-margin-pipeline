-- =====================================================================
-- 04_demo_time_travel_clone.sql  -  Time Travel + zero-copy clone demo
-- Safe to run: everything it breaks, it restores. Runs as PIPELINE_ROLE.
-- Each SELECT has a "step" column so the output reads as a story.
-- =====================================================================

-- ======================= PART 1: TIME TRAVEL =======================

-- 1. Baseline
SELECT '1. before' AS step, COUNT(*) AS total_rows, COUNT_IF(product_id = 'diesel') AS diesel_rows
FROM FUEL_MARGIN.MARTS.FCT_SALES;

-- 2. "Oops": someone deletes every diesel sale by mistake
DELETE FROM FUEL_MARGIN.MARTS.FCT_SALES WHERE product_id = 'diesel';
SET oops_query = LAST_QUERY_ID();

SELECT '2. after the bad DELETE' AS step, COUNT(*) AS total_rows, COUNT_IF(product_id = 'diesel') AS diesel_rows
FROM FUEL_MARGIN.MARTS.FCT_SALES;

-- 3. Time Travel: read the table as it was right BEFORE that statement
SELECT '3. time travel: BEFORE the DELETE' AS step, COUNT(*) AS total_rows, COUNT_IF(product_id = 'diesel') AS diesel_rows
FROM FUEL_MARGIN.MARTS.FCT_SALES BEFORE (STATEMENT => $oops_query);

-- 4. Restore only the deleted rows from that past version
INSERT INTO FUEL_MARGIN.MARTS.FCT_SALES
SELECT * FROM FUEL_MARGIN.MARTS.FCT_SALES BEFORE (STATEMENT => $oops_query)
WHERE product_id = 'diesel';

SELECT '4. restored' AS step, COUNT(*) AS total_rows, COUNT_IF(product_id = 'diesel') AS diesel_rows
FROM FUEL_MARGIN.MARTS.FCT_SALES;

-- 5. Worse "oops": DROP a whole table...
DROP TABLE FUEL_MARGIN.MARTS.MART_MARGIN_MONTHLY;
SHOW TABLES HISTORY LIKE 'MART_MARGIN_MONTHLY' IN SCHEMA FUEL_MARGIN.MARTS;   -- dropped_on is filled

-- 6. ...and bring it back with UNDROP (data and grants included)
UNDROP TABLE FUEL_MARGIN.MARTS.MART_MARGIN_MONTHLY;
SELECT '6. after UNDROP' AS step, COUNT(*) AS total_rows
FROM FUEL_MARGIN.MARTS.MART_MARGIN_MONTHLY;

-- ===================== PART 2: ZERO-COPY CLONE =====================

-- 7. Clone the whole MARTS schema: instant, no data is copied.
--    Both point to the same storage until one of them changes.
CREATE OR REPLACE SCHEMA FUEL_MARGIN.MARTS_DEV CLONE FUEL_MARGIN.MARTS;

SELECT '7. clone created' AS step,
       (SELECT COUNT(*) FROM FUEL_MARGIN.MARTS.FCT_SALES)     AS prod_rows,
       (SELECT COUNT(*) FROM FUEL_MARGIN.MARTS_DEV.FCT_SALES) AS dev_rows;

-- 8. Experiment safely in the clone: what if diesel operating cost were $0.50?
UPDATE FUEL_MARGIN.MARTS_DEV.DIM_PRODUCT SET opex_usd_gal = 0.50 WHERE product_id = 'diesel';

SELECT '8. clone changed, prod untouched' AS step,
       (SELECT opex_usd_gal FROM FUEL_MARGIN.MARTS.DIM_PRODUCT     WHERE product_id = 'diesel') AS prod_diesel_opex,
       (SELECT opex_usd_gal FROM FUEL_MARGIN.MARTS_DEV.DIM_PRODUCT WHERE product_id = 'diesel') AS dev_diesel_opex;

-- 9. Throw the sandbox away
DROP SCHEMA FUEL_MARGIN.MARTS_DEV;
SELECT '9. clone dropped' AS step, COUNT(*) AS schemas_named_marts_dev
FROM FUEL_MARGIN.INFORMATION_SCHEMA.SCHEMATA WHERE schema_name = 'MARTS_DEV';
