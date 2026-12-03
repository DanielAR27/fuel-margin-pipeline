"""Connect Snowflake to the S3 bucket (storage integration + external stage).

The trust handshake between the two accounts:
  1. AWS: create an IAM role that can only READ s3://<bucket>/raw/.
  2. Snowflake: create a STORAGE INTEGRATION pointing at that role. Snowflake
     answers with its own IAM user ARN and an EXTERNAL_ID.
  3. AWS: update the role's trust policy so ONLY that Snowflake user, presenting
     that external ID, can assume it (prevents the "confused deputy" problem).
  4. Snowflake: create an external stage on top of the integration and LIST it.

Idempotent: safe to re-run. Uses CREATE ... IF NOT EXISTS for the integration,
because CREATE OR REPLACE would generate a new external ID and break the trust.

Usage:
    python src/setup_snowflake_s3.py
"""
import json
import os
import sys
import time
from pathlib import Path

import boto3
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from snowflake_conn import connect  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ROLE_NAME = "fuel-margin-snowflake-read-role"
INTEGRATION = "S3_FUEL_MARGIN_INT"
STAGE = "FUEL_MARGIN.RAW.S3_RAW_STAGE"


def read_policy(bucket: str) -> dict:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": ["s3:GetObject", "s3:GetObjectVersion"],
             "Resource": f"arn:aws:s3:::{bucket}/raw/*"},
            {"Effect": "Allow", "Action": "s3:ListBucket",
             "Resource": f"arn:aws:s3:::{bucket}",
             "Condition": {"StringLike": {"s3:prefix": ["raw/*"]}}},
            {"Effect": "Allow", "Action": "s3:GetBucketLocation",
             "Resource": f"arn:aws:s3:::{bucket}"},
        ],
    }


def trust_policy(principal_arn: str, external_id: str = None) -> dict:
    stmt = {"Effect": "Allow", "Principal": {"AWS": principal_arn}, "Action": "sts:AssumeRole"}
    if external_id:
        stmt["Condition"] = {"StringEquals": {"sts:ExternalId": external_id}}
    return {"Version": "2012-10-17", "Statement": [stmt]}


def main():
    load_dotenv(ROOT / ".env")
    bucket = os.environ["S3_BUCKET"]
    iam = boto3.client("iam")
    account = boto3.client("sts").get_caller_identity()["Account"]

    print("1/4 AWS: read-only IAM role for Snowflake")
    try:
        role_arn = iam.get_role(RoleName=ROLE_NAME)["Role"]["Arn"]
    except iam.exceptions.NoSuchEntityException:
        # Temporary trust (our own account); replaced in step 3.
        role_arn = iam.create_role(
            RoleName=ROLE_NAME,
            AssumeRolePolicyDocument=json.dumps(trust_policy(f"arn:aws:iam::{account}:root")),
            Tags=[{"Key": "project", "Value": "fuel-margin-pipeline"}],
        )["Role"]["Arn"]
        time.sleep(10)
    iam.put_role_policy(RoleName=ROLE_NAME, PolicyName="read-raw",
                        PolicyDocument=json.dumps(read_policy(bucket)))

    con = connect("pipeline")
    cur = con.cursor()

    print("2/4 Snowflake: storage integration")
    cur.execute(f"""
        CREATE STORAGE INTEGRATION IF NOT EXISTS {INTEGRATION}
          TYPE = EXTERNAL_STAGE
          STORAGE_PROVIDER = 'S3'
          ENABLED = TRUE
          STORAGE_AWS_ROLE_ARN = '{role_arn}'
          STORAGE_ALLOWED_LOCATIONS = ('s3://{bucket}/raw/')
    """)
    props = {r[0]: r[2] for r in cur.execute(f"DESC INTEGRATION {INTEGRATION}").fetchall()}
    sf_user_arn = props["STORAGE_AWS_IAM_USER_ARN"]
    external_id = props["STORAGE_AWS_EXTERNAL_ID"]

    print("3/4 AWS: trust ONLY Snowflake's IAM user + external ID")
    iam.update_assume_role_policy(RoleName=ROLE_NAME,
                                  PolicyDocument=json.dumps(trust_policy(sf_user_arn, external_id)))

    print("4/4 Snowflake: external stage + file formats")
    cur.execute(f"""
        CREATE STAGE IF NOT EXISTS {STAGE}
          URL = 's3://{bucket}/raw/'
          STORAGE_INTEGRATION = {INTEGRATION}
    """)
    cur.execute("CREATE FILE FORMAT IF NOT EXISTS FUEL_MARGIN.RAW.FF_PARQUET TYPE = PARQUET")
    cur.execute("""CREATE FILE FORMAT IF NOT EXISTS FUEL_MARGIN.RAW.FF_CSV
                   TYPE = CSV SKIP_HEADER = 1 FIELD_OPTIONALLY_ENCLOSED_BY = '"'""")

    # IAM changes take a few seconds to propagate; retry the first LIST.
    for attempt in range(1, 7):
        try:
            files = cur.execute(f"LIST @{STAGE}").fetchall()
            break
        except Exception as e:
            if attempt == 6:
                raise
            print(f"   waiting for IAM to propagate ({type(e).__name__})...")
            time.sleep(10)

    by_folder = {}
    for f in files:
        folder = f[0].split("/raw/")[1].split("/")[0]
        by_folder[folder] = by_folder.get(folder, 0) + 1
    print(f"Stage OK: {len(files)} files visible from Snowflake -> {by_folder}")
    con.close()


if __name__ == "__main__":
    main()
