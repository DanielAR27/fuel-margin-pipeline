#!/usr/bin/env bash
# Deploy the daily EIA price fetcher: IAM role -> Lambda -> EventBridge schedule.
# Idempotent: safe to re-run (updates the code if the function already exists).
# Usage (Git Bash / Linux / macOS):  bash infra/deploy_lambda.sh
set -euo pipefail
export MSYS_NO_PATHCONV=1   # stop Git Bash from rewriting "/aws/..." into Windows paths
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
RULE="fuel-margin-daily-prices"
SCHEDULE="cron(0 15 * * ? *)"   # every day at 15:00 UTC
TAGS="project=fuel-margin-pipeline"

echo "==> 1/5 Package code (handler + xlrd only)"
rm -rf build/lambda && mkdir -p build/lambda
python -m pip install -q xlrd==2.0.2 --target build/lambda --no-compile --disable-pip-version-check
cp lambda/fetch_prices/handler.py build/lambda/
(cd build/lambda && python -c "import shutil; shutil.make_archive('../fetch_prices', 'zip', '.')")
ls -lh build/fetch_prices.zip

echo "==> 2/5 IAM role with least privilege"
if ! aws iam get-role --role-name "$ROLE" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE" --tags Key=project,Value=fuel-margin-pipeline \
    --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  NEW_ROLE=1
fi
# Logs to CloudWatch (AWS managed policy)
aws iam attach-role-policy --role-name "$ROLE" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
# Write ONLY to raw/prices/ in this bucket - no read, no delete, no other prefix
aws iam put-role-policy --role-name "$ROLE" --policy-name write-raw-prices --policy-document "{
  \"Version\": \"2012-10-17\",
  \"Statement\": [{\"Effect\": \"Allow\", \"Action\": \"s3:PutObject\",
                   \"Resource\": \"arn:aws:s3:::$BUCKET/raw/prices/*\"}]}"
ROLE_ARN=$(aws iam get-role --role-name "$ROLE" --query Role.Arn --output text)
[ "${NEW_ROLE:-0}" = 1 ] && { echo "   waiting for the new role to propagate..."; sleep 15; }

echo "==> 3/5 Log group with 14-day retention (logs are not kept forever)"
aws logs create-log-group --log-group-name "/aws/lambda/$FUNCTION" --region "$REGION" 2>/dev/null || true
aws logs put-retention-policy --log-group-name "/aws/lambda/$FUNCTION" --retention-in-days 14 --region "$REGION"

echo "==> 4/5 Lambda function"
if aws lambda get-function --function-name "$FUNCTION" --region "$REGION" >/dev/null 2>&1; then
  aws lambda update-function-code --function-name "$FUNCTION" --region "$REGION" \
    --zip-file fileb://build/fetch_prices.zip >/dev/null
  aws lambda wait function-updated --function-name "$FUNCTION" --region "$REGION"
else
  aws lambda create-function --function-name "$FUNCTION" --region "$REGION" \
    --runtime python3.13 --architectures arm64 --handler handler.lambda_handler \
    --role "$ROLE_ARN" --zip-file fileb://build/fetch_prices.zip \
    --memory-size 256 --timeout 120 --tags "$TAGS" \
    --environment "Variables={BUCKET=$BUCKET,PREFIX=raw/prices/,LOOKBACK_DAYS=30}" >/dev/null
  aws lambda wait function-active --function-name "$FUNCTION" --region "$REGION"
fi
# Scheduled (async) runs: retry once on failure, not the default twice
aws lambda put-function-event-invoke-config --function-name "$FUNCTION" --region "$REGION" \
  --maximum-retry-attempts 1 >/dev/null

echo "==> 5/5 EventBridge daily schedule"
RULE_ARN=$(aws events put-rule --name "$RULE" --schedule-expression "$SCHEDULE" \
  --region "$REGION" --query RuleArn --output text)
aws lambda add-permission --function-name "$FUNCTION" --region "$REGION" \
  --statement-id eventbridge-daily --action lambda:InvokeFunction \
  --principal events.amazonaws.com --source-arn "$RULE_ARN" >/dev/null 2>&1 || true
FUNCTION_ARN=$(aws lambda get-function --function-name "$FUNCTION" --region "$REGION" \
  --query Configuration.FunctionArn --output text)
aws events put-targets --rule "$RULE" --region "$REGION" \
  --targets "Id=fetch-prices,Arn=$FUNCTION_ARN" >/dev/null

echo "Done. Function: $FUNCTION | schedule: $SCHEDULE | output: s3://$BUCKET/raw/prices/"
