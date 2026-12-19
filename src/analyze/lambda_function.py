import base64
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

comprehend = boto3.client("comprehend")
table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
sns = boto3.client("sns")
ALERT_TOPIC_ARN = os.environ.get("ALERT_TOPIC_ARN", "")
ALERT_THRESHOLD = 0.9
ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")
MAX_BYTES = 5000
TTL_SECONDS = 30 * 24 * 3600
PRODUCT_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")

ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "")

def resp(status, body):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
        },
        "body": json.dumps(body),
    }


def emit_metrics(**m):
    """CloudWatch Embedded Metric Format: log ra stdout là tự thành metric."""
    units = {"AnalyzeLatency": "Milliseconds"}
    print(json.dumps({
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [{
                "Namespace": "SentimentApp",
                "Dimensions": [[]],
                "Metrics": [{"Name": k, "Unit": units.get(k, "Count")} for k in m],
            }],
        },
        **m,
    }))


def parse_request(event):
    """Trả về (text, product_id), ném ValueError nếu dữ liệu sai."""
    raw = event.get("body") or "{}"
    try:
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode("utf-8")
        body = json.loads(raw)
    except ValueError:
        raise ValueError("Invalid JSON")
    if not isinstance(body, dict):
        raise ValueError("Body must be a JSON object")

    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text is required")
    text = text.strip()
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError(f"text exceeds {MAX_BYTES} bytes")

    product_id = body.get("product_id")
    if not isinstance(product_id, str) or not PRODUCT_ID_PATTERN.fullmatch(product_id):
        raise ValueError("product_id is required (1-64 chars: letters, digits, _ or -)")
    return text, product_id

def notify_very_negative(item):
    """Gui email tuc thoi neu diem negative > 0.9. Loi SNS khong lam hong API."""
    neg = float(item["scores"]["negative"])
    if not ALERT_TOPIC_ARN or neg <= ALERT_THRESHOLD:
        return
    try:
        sns.publish(
            TopicArn=ALERT_TOPIC_ARN,
            Subject=f"[Review tieu cuc] San pham {item['product_id']} ({neg:.2f})",
            Message=(
                f"San pham: {item['product_id']}\n"
                f"Diem negative: {neg:.2f}\n"
                f"Noi dung: {item['text'][:300]}\n"
                f"ID: {item['id']}"
            ),
        )
        logger.info(json.dumps({"event": "alert_sent", "id": item["id"], "negative": neg}))
    except (ClientError, BotoCoreError) as err:
        logger.error(json.dumps({"event": "alert_error", "error": str(err)}))

def lambda_handler(event, context):
    claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}
    owner = claims.get("sub")
    if not owner:
        return resp(401, {"error": "unauthorized"})
    try:
        text, product_id = parse_request(event)
    except ValueError as err:
        logger.warning(json.dumps({"event": "invalid_request", "error": str(err)}))
        return resp(400, {"error": str(err)})

    try:
        start = time.time()
        res = comprehend.detect_sentiment(Text=text, LanguageCode="en")
        latency = int((time.time() - start) * 1000)

        now = int(time.time())
        item = {
            "id": str(uuid.uuid4()),
            "product_id": product_id,
            "text": text,
            "sentiment": res["Sentiment"],
            "scores": {k.lower(): Decimal(str(round(v, 4)))
                       for k, v in res["SentimentScore"].items()},
            "source": "realtime",
            "owner_id": owner,
            "review_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "created_at": now,
            "expires_at": now + TTL_SECONDS,
        }
        table.put_item(Item=item)
    except (ClientError, BotoCoreError) as err:
        logger.error(json.dumps({"event": "aws_error", "error": str(err)}))
        return resp(500, {"error": "Internal error"})

    logger.info(json.dumps({"event": "analyzed", "id": item["id"],
                            "sentiment": item["sentiment"], "latency_ms": latency}))
    emit_metrics(ReviewsAnalyzed=1,
                 NegativeReviews=1 if item["sentiment"] == "NEGATIVE" else 0,
                 AnalyzeLatency=latency)
                 
    notify_very_negative(item)

    return resp(200, {
        "id": item["id"],
        "product_id": product_id,
        "sentiment": item["sentiment"],
        "scores": {k: float(v) for k, v in item["scores"].items()},
    })