import csv
import io
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import unquote_plus

import boto3
from botocore.config import Config

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Retry tự động có backoff khi Comprehend/DynamoDB giới hạn tốc độ
cfg = Config(retries={"max_attempts": 8, "mode": "adaptive"})
s3 = boto3.client("s3", config=cfg)
comprehend = boto3.client("comprehend", config=cfg)
table = boto3.resource("dynamodb", config=cfg).Table(os.environ["TABLE_NAME"])

MAX_TEXT_BYTES = 5000
MAX_FILE_BYTES = int(os.environ.get("MAX_FILE_BYTES", 5 * 1024 * 1024))
MAX_ROWS = int(os.environ.get("MAX_ROWS", 5000))
TTL_SECONDS = 30 * 24 * 3600
CHUNK = 25  # BatchDetectSentiment tối đa 25 văn bản mỗi lần
REQUIRED_COLUMNS = {"product_id", "text"}
PRODUCT_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")


def emit_metrics(**m):
    """CloudWatch Embedded Metric Format."""
    print(json.dumps({
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [{
                "Namespace": "SentimentApp",
                "Dimensions": [[]],
                "Metrics": [{"Name": k, "Unit": "Count"} for k in m],
            }],
        },
        **m,
    }))


def read_rows(bucket, key):
    """Đọc CSV, trả về (dòng hợp lệ, danh sách dòng lỗi). Ném lỗi nếu file hỏng."""
    head = s3.head_object(Bucket=bucket, Key=key)
    if head["ContentLength"] > MAX_FILE_BYTES:
        raise ValueError(f"File too large: {head['ContentLength']} bytes")

    raw = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    text = raw.decode("utf-8-sig")  # tự bỏ BOM nếu có

    reader = csv.DictReader(io.StringIO(text))
    reader.fieldnames = [(h or "").strip().lower() for h in (reader.fieldnames or [])]
    if not REQUIRED_COLUMNS.issubset(set(reader.fieldnames)):
        raise ValueError(f"CSV must have columns: {sorted(REQUIRED_COLUMNS)}; got {reader.fieldnames}")

    valid, bad = [], []
    for count, row in enumerate(reader, start=1):
        line_no = count + 1  # +1 vì dòng 1 là header
        if count > MAX_ROWS:
            raise ValueError(f"Too many rows (max {MAX_ROWS})")
        pid = (row.get("product_id") or "").strip()
        txt = (row.get("text") or "").strip()
        if not PRODUCT_ID_PATTERN.fullmatch(pid):
            bad.append((line_no, "invalid product_id"))
        elif not txt:
            bad.append((line_no, "empty text"))
        elif len(txt.encode("utf-8")) > MAX_TEXT_BYTES:
            bad.append((line_no, f"text exceeds {MAX_TEXT_BYTES} bytes"))
        else:
            valid.append((line_no, pid, txt))
    return valid, bad


def process_object(bucket, key):
    parts = key.split("/")
    owner = parts[1] if len(parts) >= 3 and parts[0] == "uploads" else "unknown"
    started = time.time()
    valid, bad = read_rows(bucket, key)
    for line_no, reason in bad:
        logger.warning(json.dumps({"event": "bad_row", "key": key, "line": line_no, "reason": reason}))

    now = int(time.time())
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    items = []
    failed = len(bad)

    for i in range(0, len(valid), CHUNK):
        chunk = valid[i:i + CHUNK]
        res = comprehend.batch_detect_sentiment(
            TextList=[t for _, _, t in chunk], LanguageCode="en"
        )
        for err in res.get("ErrorList", []):
            line_no = chunk[err["Index"]][0]
            failed += 1
            logger.warning(json.dumps({
                "event": "comprehend_row_error", "key": key, "line": line_no,
                "code": err.get("ErrorCode"), "message": err.get("ErrorMessage"),
            }))
        for r in res["ResultList"]:
            line_no, pid, txt = chunk[r["Index"]]
            items.append({
                # id cố định theo (file, dòng) => chạy lại chỉ ghi đè, không tạo trùng
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"s3://{bucket}/{key}#{line_no}")),
                "product_id": pid,
                "text": txt,
                "sentiment": r["Sentiment"],
                "scores": {k.lower(): Decimal(str(round(v, 4)))
                           for k, v in r["SentimentScore"].items()},
                "source": "batch",
                "source_file": key,
                "owner_id": owner,
                "review_date": today,
                "created_at": now,
                "expires_at": now + TTL_SECONDS,
            })

    # batch_writer tự chia nhóm 25 item và retry UnprocessedItems
    with table.batch_writer(overwrite_by_pkeys=["id"]) as writer:
        for item in items:
            writer.put_item(Item=item)

    negative = sum(1 for it in items if it["sentiment"] == "NEGATIVE")
    summary = {
        "event": "batch_done", "key": key, "total_rows": len(valid) + len(bad),
        "analyzed": len(items), "failed": failed, "negative": negative,
        "duration_ms": int((time.time() - started) * 1000),
    }
    logger.info(json.dumps(summary))
    emit_metrics(ReviewsAnalyzed=len(items), NegativeReviews=negative, BatchRowsFailed=failed)
    return summary


def lambda_handler(event, context):
    for record in event["Records"]:
        body = json.loads(record["body"])
        if "Records" not in body:  # ví dụ s3:TestEvent
            logger.info(json.dumps({"event": "skip_non_s3_message"}))
            continue
        for rec in body["Records"]:
            bucket = rec["s3"]["bucket"]["name"]
            key = unquote_plus(rec["s3"]["object"]["key"])
            try:
                process_object(bucket, key)
            except Exception as err:
                logger.error(json.dumps({"event": "batch_failed", "key": key,
                                         "error": str(err)}))
                raise  # để SQS gửi lại; sau 3 lần sẽ vào DLQ