#!/usr/bin/env bash
# Delete EVERYTHING this project created in AWS, so the bill goes back to $0.
# Asks for confirmation before deleting the bucket (the data is not recoverable).
# Usage:  bash infra/teardown_aws.sh
set -uo pipefail
export MSYS_NO_PATHCONV=1
export AWS_PAGER=""

# Load .env if present (without overriding already-exported variables)
if [ -f .env ]; then
  while IFS='=' read -r k v || [ -n "${k:-}" ]; do
    k="${k%%#*}"; k="${k//[[:space:]]/}"
    [[ "$k" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    v="${v%$'\r'}"
    export "$k=${!k:-$v}"
  done < .env
fi

REGION="${AWS_REGION:-us-east-1}"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="${S3_BUCKET:-fuel-margin-$ACCOUNT}"
FUNCTION="fuel-margin-fetch-prices"
ROLE="fuel-margin-lambda-role"
SF_ROLE="fuel-margin-snowflake-read-role"
RULE="fuel-margin-daily-prices"

echo "==> Schedule"
aws events remove-targets --rule "$RULE" --ids fetch-prices --region "$REGION" >/dev/null 2>&1
aws events delete-rule --name "$RULE" --region "$REGION" 2>/dev/null && echo "   deleted $RULE"

echo "==> Lambda + logs"
aws lambda delete-function --function-name "$FUNCTION" --region "$REGION" 2>/dev/null && echo "   deleted $FUNCTION"
aws logs delete-log-group --log-group-name "/aws/lambda/$FUNCTION" --region "$REGION" 2>/dev/null && echo "   deleted log group"

echo "==> IAM roles"
aws iam delete-role-policy --role-name "$ROLE" --policy-name write-raw-prices 2>/dev/null
aws iam detach-role-policy --role-name "$ROLE" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole 2>/dev/null
aws iam delete-role --role-name "$ROLE" 2>/dev/null && echo "   deleted $ROLE"

aws iam delete-role-policy --role-name "$SF_ROLE" --policy-name read-raw 2>/dev/null
aws iam delete-role --role-name "$SF_ROLE" 2>/dev/null && echo "   deleted $SF_ROLE"

echo "==> S3 bucket s3://$BUCKET"
read -r -p "   Delete the bucket and ALL its data? Type the bucket name to confirm: " answer
if [ "$answer" = "$BUCKET" ]; then
  aws s3 rb "s3://$BUCKET" --force && echo "   deleted bucket"
else
  echo "   skipped (bucket kept)"
fi

echo "Done. Not touched by this script: your own AWS CLI IAM user/keys and any optional Budgets."
