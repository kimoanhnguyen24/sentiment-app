import json
import logging
import os
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

REGION = os.environ.get("AWS_REGION", "ap-southeast-1")
BUCKET = os.environ["UPLOAD_BUCKET"]
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "")
EXPIRES = 300  

s3 = boto3.client(
    "s3",
    region_name=REGION,
    endpoint_url=f"https://s3.{REGION}.amazonaws.com",
    config=Config(signature_version="s3v4"),
)


def resp(status, body):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
        },
        "body": json.dumps(body),
    }


def lambda_handler(event, context):
    claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}
    user = claims.get("sub", "anonymous")
    key = f"uploads/{user}/{uuid.uuid4()}.csv"

    try:
        url = s3.generate_presigned_url(
            "put_object",
            Params={"Bucket": BUCKET, "Key": key, "ContentType": "text/csv"},
            ExpiresIn=EXPIRES,
            HttpMethod="PUT",
        )
    except (ClientError, BotoCoreError) as err:
        logger.error(json.dumps({"event": "presign_error", "error": str(err)}))
        return resp(500, {"error": "Internal error"})

    logger.info(json.dumps({"event": "presigned", "key": key}))
    return resp(200, {
        "upload_url": url,
        "key": key,
        "method": "PUT",
        "content_type": "text/csv",
        "expires_in": EXPIRES,
    })