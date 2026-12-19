#!/usr/bin/env bash
# Usage: ./deploy.sh you@example.com [domain] [acm-cert-arn-us-east-1] [hosted-zone-id]
set -euo pipefail
STACK=sentiment-app
REGION=ap-southeast-1
EMAIL=${1:?Thieu email nhan canh bao}
DOMAIN=${2:-}; CERT=${3:-}; ZONE=${4:-}

PARAMS=("AlertEmail=$EMAIL")
[ -n "$DOMAIN" ] && PARAMS+=("DomainName=$DOMAIN")
[ -n "$CERT" ]   && PARAMS+=("CertificateArn=$CERT")
[ -n "$ZONE" ]   && PARAMS+=("HostedZoneId=$ZONE")

sam validate --lint --region "$REGION"
sam build || echo "Bo qua build (code Lambda khong co thu vien ngoai, sam deploy van dong goi duoc)"
sam deploy --stack-name "$STACK" --region "$REGION" --resolve-s3 \
  --capabilities CAPABILITY_IAM --no-confirm-changeset --no-fail-on-empty-changeset \
  --parameter-overrides "${PARAMS[@]}"

out() { aws cloudformation describe-stacks --stack-name "$STACK" --region "$REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }

cat > frontend/config.js <<EOF
window.APP_CONFIG = {
  apiUrl: "$(out ApiUrl)",
  cognitoDomain: "$(out CognitoDomain)",
  clientId: "$(out ClientId)"
};
EOF

aws s3 sync frontend/ "s3://$(out WebBucketName)/" --delete
aws cloudfront create-invalidation --distribution-id "$(out DistributionId)" --paths "/*" --no-cli-pager >/dev/null

echo "Xong. Mo: $(out SiteUrl)"
echo "Nho bam Confirm trong email SNS gui toi $EMAIL"
if [ -n "$DOMAIN" ]; then echo "Ten mien rieng: tro $DOMAIN ve $(out CloudFrontDomain) (neu chua dung Route 53)"; fi
