#!/usr/bin/env bash
# =============================================================================
# CloudVault AWS Deployment Helper Script
# =============================================================================
# Run manually ONLY after reviewing CloudFormation resources and AWS Free Tier
# terms. Requires AWS CLI v2 configured via `aws configure`.
#
# Usage:
#   chmod +x infrastructure/deploy.sh
#   ./infrastructure/deploy.sh dev us-east-1

set -euo pipefail

ENV_NAME="${1:-dev}"
AWS_REGION="${2:-us-east-1}"
STACK_NAME="cloudvault-${ENV_NAME}"

echo ">>> [1/4] Validating CloudFormation template..."
aws cloudformation validate-template \
  --template-body file://infrastructure/cloudformation.yaml \
  --region "${AWS_REGION}"

echo ">>> [2/4] Deploying CloudFormation stack: ${STACK_NAME} (${AWS_REGION})..."
aws cloudformation deploy \
  --template-file infrastructure/cloudformation.yaml \
  --stack-name "${STACK_NAME}" \
  --parameter-overrides Environment="${ENV_NAME}" \
  --capabilities CAPABILITY_NAMED_IAM \
  --region "${AWS_REGION}"

echo ">>> [3/4] Packaging and updating AWS Lambda function code..."
LAMBDA_NAME=$(aws cloudformation describe-stacks \
  --stack-name "${STACK_NAME}" \
  --region "${AWS_REGION}" \
  --query "Stacks[0].Outputs[?OutputKey=='LambdaFunctionName'].OutputValue" \
  --output text)

BUILD_DIR="build_lambda"
rm -rf "${BUILD_DIR}" lambda_package.zip
mkdir -p "${BUILD_DIR}"
pip install -r lambda_functions/file_processor/requirements.txt -t "${BUILD_DIR}" --quiet
cp lambda_functions/file_processor/lambda_function.py "${BUILD_DIR}/"
(cd "${BUILD_DIR}" && zip -rq ../lambda_package.zip .)

aws lambda update-function-code \
  --function-name "${LAMBDA_NAME}" \
  --zip-file fileb://lambda_package.zip \
  --region "${AWS_REGION}"

rm -rf "${BUILD_DIR}" lambda_package.zip

echo ">>> [4/4] Deployment complete! CloudFormation Outputs (copy to .env):"
aws cloudformation describe-stacks \
  --stack-name "${STACK_NAME}" \
  --region "${AWS_REGION}" \
  --query "Stacks[0].Outputs[*].[OutputKey,OutputValue]" \
  --output table
