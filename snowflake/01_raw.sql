-- RAW LAYER: load files from S3 as-is (no cleaning) with COPY INTO.
-- Tables are created once (IF NOT EXISTS) and never replaced: COPY INTO keeps
-- per-table load metadata, so re-running this file skips files already loaded.
-- Two audit columns record where each row came from and when.

CREATE TABLE IF NOT EXISTS FUEL_MARGIN.RAW.SALES (
    sale_id             NUMBER,
    sale_date           DATE,      -- taken from the partition folder name
    product             STRING,
    region              STRING,
    customer_id         STRING,
    volume_gal          NUMBER,
    unit_price_usd_gal  FLOAT,
    _source_file        STRING,
    _loaded_at          TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

CREATE TABLE IF NOT EXISTS FUEL_MARGIN.RAW.PRICES (
    price_date     DATE,
    series         STRING,
    product        STRING,
    region         STRING,
    price_usd_gal  FLOAT,
    _source_file   STRING,
    _loaded_at     TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

CREATE TABLE IF NOT EXISTS FUEL_MARGIN.RAW.CUSTOMERS (
    customer_id      STRING,
    segment          STRING,
    customer_markup  FLOAT,
    _source_file     STRING,
    _loaded_at       TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

-- Sales: Parquet, one folder per day (sale_date=YYYY-MM-DD/).
COPY INTO FUEL_MARGIN.RAW.SALES
    (sale_id, sale_date, product, region, customer_id, volume_gal, unit_price_usd_gal, _source_file)
FROM (
    SELECT
        $1:sale_id::NUMBER,
        TO_DATE(REGEXP_SUBSTR(METADATA$FILENAME, 'sale_date=([0-9]{4}-[0-9]{2}-[0-9]{2})', 1, 1, 'e', 1)),
        $1:product::STRING,
        $1:region::STRING,
        $1:customer_id::STRING,
        $1:volume_gal::NUMBER,
        $1:unit_price_usd_gal::FLOAT,
        METADATA$FILENAME
    FROM @FUEL_MARGIN.RAW.S3_RAW_STAGE/sales/
)
FILE_FORMAT = (FORMAT_NAME = 'FUEL_MARGIN.RAW.FF_PARQUET')
PATTERN = '.*[.]parquet';

-- Prices: one CSV per Lambda run (plus the initial history file).
COPY INTO FUEL_MARGIN.RAW.PRICES (price_date, series, product, region, price_usd_gal, _source_file)
FROM (
    SELECT $1::DATE, $2, $3, $4, $5::FLOAT, METADATA$FILENAME
    FROM @FUEL_MARGIN.RAW.S3_RAW_STAGE/prices/
)
FILE_FORMAT = (FORMAT_NAME = 'FUEL_MARGIN.RAW.FF_CSV')
PATTERN = '.*[.]csv';

COPY INTO FUEL_MARGIN.RAW.CUSTOMERS (customer_id, segment, customer_markup, _source_file)
FROM (
    SELECT $1, $2, $3::FLOAT, METADATA$FILENAME
    FROM @FUEL_MARGIN.RAW.S3_RAW_STAGE/customers/
)
FILE_FORMAT = (FORMAT_NAME = 'FUEL_MARGIN.RAW.FF_CSV');
