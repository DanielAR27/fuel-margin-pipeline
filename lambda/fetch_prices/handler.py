"""AWS Lambda: download recent EIA daily spot prices and land them in S3 as CSV.

Lightweight on purpose: only the standard library plus `xlrd` (no pandas),
so the deployment package stays tiny and cold starts are fast.

Each run writes ONE file named after the run date with the last LOOKBACK_DAYS
of prices:
    s3://<BUCKET>/raw/prices/eia_prices_<YYYY-MM-DD>.csv
Overlapping windows are intentional: EIA sometimes revises recent values, and
the staging layer in Snowflake keeps the latest value per (date, series).

Environment variables: BUCKET (required), PREFIX, LOOKBACK_DAYS.
"""
import csv
import datetime as dt
import io
import os
import time
import urllib.error
import urllib.request

import xlrd

XLS_URL = "https://www.eia.gov/dnav/pet/hist_xls/{series}d.xls"
SERIES = {
    "RWTC": ("crude_wti", "Cushing"),
    "RBRTE": ("crude_brent", "Europe"),
    "EER_EPJK_PF4_RGC_DPG": ("jet_fuel", "Gulf Coast"),
    "EER_EPD2DXL0_PF4_RGC_DPG": ("diesel", "Gulf Coast"),
    "EER_EPD2DXL0_PF4_Y35NY_DPG": ("diesel", "New York Harbor"),
    "EER_EPD2DC_PF4_Y05LA_DPG": ("diesel", "Los Angeles"),
    "EER_EPMRU_PF4_RGC_DPG": ("gasoline", "Gulf Coast"),
    "EER_EPMRU_PF4_Y35NY_DPG": ("gasoline", "New York Harbor"),
}
COLUMNS = ["price_date", "series", "product", "region", "price_usd_gal"]


def download(url: str, retries: int = 3) -> bytes:
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "fuel-margin-pipeline"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError):
            if attempt == retries:
                raise
            time.sleep(2 ** attempt)


def parse_series(content: bytes, series: str, since: dt.date) -> list:
    product, region = SERIES[series]
    book = xlrd.open_workbook(file_contents=content)
    sheet = book.sheet_by_name("Data 1")
    rows = []
    for i in range(3, sheet.nrows):  # first 3 rows are headers
        date_cell, value_cell = sheet.cell(i, 0), sheet.cell(i, 1)
        if date_cell.ctype != xlrd.XL_CELL_DATE or value_cell.ctype != xlrd.XL_CELL_NUMBER:
            continue
        day = xlrd.xldate_as_datetime(date_cell.value, book.datemode).date()
        if day < since:
            continue
        price = value_cell.value
        if product.startswith("crude"):
            price = price / 42  # USD/barrel -> USD/gallon
        rows.append([day.isoformat(), series, product, region, round(price, 6)])
    return rows


def fetch_all(since: dt.date) -> tuple:
    rows, failed = [], []
    for series in SERIES:
        try:
            rows += parse_series(download(XLS_URL.format(series=series)), series, since)
        except Exception as e:  # one bad series must not lose the others
            print(f"WARN {series}: {type(e).__name__}: {e}")
            failed.append(series)
    return rows, failed


def to_csv(rows: list) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows(sorted(rows, key=lambda r: (r[1], r[0])))
    return buf.getvalue().encode("utf-8")


def lambda_handler(event, context):
    import boto3  # available in the Lambda runtime

    bucket = os.environ["BUCKET"]
    prefix = os.environ.get("PREFIX", "raw/prices/")
    lookback = int(os.environ.get("LOOKBACK_DAYS", "30"))
    today = dt.date.today()

    rows, failed = fetch_all(since=today - dt.timedelta(days=lookback))
    if not rows:
        raise RuntimeError(f"No prices downloaded (failed series: {failed})")

    key = f"{prefix}eia_prices_{today.isoformat()}.csv"
    boto3.client("s3").put_object(Bucket=bucket, Key=key, Body=to_csv(rows), ContentType="text/csv")
    result = {"key": key, "rows": len(rows), "failed_series": failed}
    print(result)
    if failed:  # partial data still lands, but the run shows up as an error in CloudWatch
        raise RuntimeError(f"Partial run: {result}")
    return result


if __name__ == "__main__":
    # Local test without AWS: print a summary instead of uploading.
    rows, failed = fetch_all(since=dt.date.today() - dt.timedelta(days=30))
    print(f"{len(rows)} rows, failed: {failed}")
    print(to_csv(rows).decode()[:400])
