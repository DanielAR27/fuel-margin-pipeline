-- RAW LAYER: faithful copy of what arrives, nothing cleaned.
CREATE SCHEMA IF NOT EXISTS raw;

CREATE OR REPLACE TABLE raw.sales AS
SELECT * FROM read_parquet('data/sales/*/*.parquet', hive_partitioning = true);

CREATE OR REPLACE TABLE raw.prices AS
SELECT * FROM read_csv('data/eia_prices.csv', header = true);

CREATE OR REPLACE TABLE raw.customers AS
SELECT * FROM read_csv('data/customers.csv', header = true);
