"""Upload the local data files to S3, keeping the date partitions.

Bucket layout (the "landing zone" that Snowflake reads from):
    s3://<bucket>/raw/sales/sale_date=YYYY-MM-DD/part-0000.parquet
    s3://<bucket>/raw/customers/customers.csv
    s3://<bucket>/raw/prices/eia_prices_initial.csv   (the Lambda adds daily files here)

Idempotent: files already in S3 with the same size are skipped, so re-running is cheap.

Usage:
    python src/upload_to_s3.py
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3
from botocore.exceptions import ClientError
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def ensure_bucket(s3, bucket: str, region: str) -> None:
    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        if code not in ("404", "NoSuchBucket"):
            raise
        params = {"Bucket": bucket}
        if region != "us-east-1":
            params["CreateBucketConfiguration"] = {"LocationConstraint": region}
        s3.create_bucket(**params)
        print(f"Created bucket s3://{bucket} ({region})")


def planned_uploads():
    for f in sorted((DATA / "sales").glob("sale_date=*/*.parquet")):
        yield f, f"raw/sales/{f.parent.name}/{f.name}"
    yield DATA / "customers.csv", "raw/customers/customers.csv"
    yield DATA / "eia_prices.csv", "raw/prices/eia_prices_initial.csv"


def existing_sizes(s3, bucket: str) -> dict:
    sizes = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="raw/"):
        for obj in page.get("Contents", []):
            sizes[obj["Key"]] = obj["Size"]
    return sizes


def main():
    load_dotenv(ROOT / ".env")
    bucket = os.environ.get("S3_BUCKET")
    if not bucket:
        sys.exit("S3_BUCKET is missing in .env")
    region = os.environ.get("AWS_REGION", "us-east-1")
    s3 = boto3.client("s3", region_name=region)
    ensure_bucket(s3, bucket, region)

    remote = existing_sizes(s3, bucket)
    todo = [(f, k) for f, k in planned_uploads() if remote.get(k) != f.stat().st_size]
    total = sum(1 for _ in planned_uploads())
    print(f"{total} files planned, {total - len(todo)} already in S3, uploading {len(todo)}...")

    def upload(item):
        f, key = item
        s3.upload_file(str(f), bucket, key)

    with ThreadPoolExecutor(max_workers=16) as pool:
        for i, _ in enumerate(pool.map(upload, todo), 1):
            if i % 250 == 0 or i == len(todo):
                print(f"  {i}/{len(todo)}")
    print(f"Done -> s3://{bucket}/raw/")


if __name__ == "__main__":
    main()
