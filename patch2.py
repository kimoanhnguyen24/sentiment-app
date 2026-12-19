import sys
if 'gsi-owner' in open('template.yaml', encoding='utf-8').read():
    sys.exit('Ban da chay patch nay roi, khong can chay lai.')

import re

def edit(path, pairs):
    s = open(path, encoding='utf-8').read()
    for old, new in pairs:
        assert s.count(old) == 1, f'Khong tim thay trong {path}: {old[:60]!r}'
        s = s.replace(old, new)
    open(path, 'w', encoding='utf-8').write(s)
    print('Da sua', path)

# 1) template.yaml: them thuoc tinh owner_id va chi muc gsi-owner
edit('template.yaml', [
    ("        - {AttributeName: sentiment, AttributeType: S}\n",
     "        - {AttributeName: sentiment, AttributeType: S}\n        - {AttributeName: owner_id, AttributeType: S}\n"),
    ("      TimeToLiveSpecification: {AttributeName: expires_at, Enabled: true}",
     "        - IndexName: gsi-owner\n"
     "          KeySchema: [{AttributeName: owner_id, KeyType: HASH}, {AttributeName: created_at, KeyType: RANGE}]\n"
     "          Projection: {ProjectionType: ALL}\n"
     "      TimeToLiveSpecification: {AttributeName: expires_at, Enabled: true}"),
])

# 2) analyze: luu owner_id (lay tu token Cognito)
edit('src/analyze/lambda_function.py', [
    ("def lambda_handler(event, context):\n    try:\n        text, product_id = parse_request(event)",
     "def lambda_handler(event, context):\n"
     "    claims = ((event.get(\"requestContext\") or {}).get(\"authorizer\") or {}).get(\"claims\") or {}\n"
     "    owner = claims.get(\"sub\")\n"
     "    if not owner:\n"
     "        return resp(401, {\"error\": \"unauthorized\"})\n"
     "    try:\n        text, product_id = parse_request(event)"),
    ('            "source": "realtime",\n', '            "source": "realtime",\n            "owner_id": owner,\n'),
])

# 3) batch: owner_id lay tu duong dan file uploads/<sub>/<uuid>.csv
edit('src/batch/lambda_function.py', [
    ("def process_object(bucket, key):\n",
     "def process_object(bucket, key):\n"
     "    parts = key.split(\"/\")\n"
     "    owner = parts[1] if len(parts) >= 3 and parts[0] == \"uploads\" else \"unknown\"\n"),
    ('                "source_file": key,\n', '                "source_file": key,\n                "owner_id": owner,\n'),
])

# 4) reader: moi truy van deu gioi han theo owner_id cua nguoi dang nhap
open('src/reader/lambda_function.py', 'w', encoding='utf-8').write(r'''import os, json, base64
from decimal import Decimal
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import boto3
from boto3.dynamodb.conditions import Key, Attr

TABLE = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
IDX_OWNER = os.environ.get("IDX_OWNER", "gsi-owner")
SENTIMENTS = ["POSITIVE", "NEGATIVE", "NEUTRAL", "MIXED"]
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "")


def _default(o):
    if isinstance(o, Decimal):
        return int(o) if o % 1 == 0 else float(o)
    raise TypeError


def resp(status, body):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
        },
        "body": json.dumps(body, default=_default, ensure_ascii=False),
    }


def log(**kw):
    print(json.dumps(kw, default=_default, ensure_ascii=False))


def owner_of(event):
    """ID nguoi dung (sub) lay tu token Cognito da duoc API Gateway xac thuc."""
    claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}
    return claims.get("sub")


def own(owner, extra=None):
    cond = Key("owner_id").eq(owner)
    return cond & extra if extra is not None else cond


def query_all(**kwargs):
    items = []
    while True:
        r = TABLE.query(**kwargs)
        items.extend(r["Items"])
        if "LastEvaluatedKey" not in r:
            return items
        kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def to_iso(epoch):
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- GET /reviews ----------
def list_reviews(qs, owner):
    sentiment = (qs.get("sentiment") or "").upper() or None
    product_id = qs.get("product_id")
    if sentiment and sentiment not in SENTIMENTS:
        return resp(400, {"error": f"sentiment phải thuộc {SENTIMENTS}"})
    if not sentiment and not product_id:
        return resp(400, {"error": "cần ít nhất sentiment hoặc product_id"})

    try:
        limit = max(1, min(int(qs.get("limit", 20)), 100))
    except ValueError:
        return resp(400, {"error": "limit phải là số"})

    kwargs = {"IndexName": IDX_OWNER, "ScanIndexForward": False,  # mới nhất trước
              "KeyConditionExpression": own(owner)}
    flt = None
    if sentiment:
        flt = Attr("sentiment").eq(sentiment)
    if product_id:
        c = Attr("product_id").eq(product_id)
        flt = c if flt is None else flt & c
    kwargs["FilterExpression"] = flt

    last_key = None
    token = qs.get("next_token")
    if token:
        try:
            last_key = json.loads(base64.urlsafe_b64decode(token))
        except Exception:
            return resp(400, {"error": "next_token không hợp lệ"})

    # FilterExpression áp dụng sau Limit, nên lặp cho đến khi đủ item
    items = []
    while len(items) < limit:
        if last_key:
            kwargs["ExclusiveStartKey"] = last_key
        r = TABLE.query(Limit=limit - len(items), **kwargs)
        items.extend(r["Items"])
        last_key = r.get("LastEvaluatedKey")
        if not last_key:
            break

    for it in items:
        it.pop("owner_id", None)
    out = {"items": items, "count": len(items)}
    if last_key:
        out["next_token"] = base64.urlsafe_b64encode(
            json.dumps(last_key, default=_default).encode()
        ).decode()
    return resp(200, out)


# ---------- GET /stats/products ----------
def stats_products(_qs, owner):
    counts = defaultdict(lambda: dict.fromkeys(SENTIMENTS, 0))
    for it in query_all(
        IndexName=IDX_OWNER,
        KeyConditionExpression=own(owner),
        ProjectionExpression="product_id, sentiment",
    ):
        if it.get("sentiment") in SENTIMENTS:
            counts[it.get("product_id", "unknown")][it["sentiment"]] += 1

    result = []
    for pid, c in counts.items():
        total = sum(c.values())
        result.append({
            "product_id": pid,
            "total": total,
            "counts": c,
            "ratios": {k: round(v / total, 4) for k, v in c.items()},
        })
    result.sort(key=lambda x: x["total"], reverse=True)
    return resp(200, {"products": result})


# ---------- GET /stats/trend ----------
def stats_trend(qs, owner):
    try:
        days = int(qs.get("days", 30))
    except ValueError:
        return resp(400, {"error": "days phải là số"})
    if not 1 <= days <= 90:
        return resp(400, {"error": "days phải từ 1 đến 90"})

    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    start_epoch = int(start.timestamp())

    daily = {}
    for i in range(days):
        d = (start + timedelta(days=i)).strftime("%Y-%m-%d")
        daily[d] = dict.fromkeys(SENTIMENTS, 0)

    for it in query_all(
        IndexName=IDX_OWNER,
        KeyConditionExpression=own(owner, Key("created_at").gte(start_epoch)),
        ProjectionExpression="created_at, sentiment",
    ):
        d = to_iso(it["created_at"])[:10]
        if d in daily and it.get("sentiment") in SENTIMENTS:
            daily[d][it["sentiment"]] += 1

    series = []
    for d, c in daily.items():
        total = sum(c.values())
        series.append({
            "date": d, "total": total, "counts": c,
            "negative_ratio": round(c["NEGATIVE"] / total, 4) if total else 0,
        })
    return resp(200, {"days": days, "timezone": "UTC", "series": series})


ROUTES = {
    "/reviews": list_reviews,
    "/stats/products": stats_products,
    "/stats/trend": stats_trend,
}


def handler(event, _ctx):
    path = (event.get("rawPath") or event.get("path") or "").rstrip("/")
    fn = next((f for p, f in ROUTES.items() if path.endswith(p)), None)
    if not fn:
        return resp(404, {"error": "not found"})
    owner = owner_of(event)
    if not owner:
        return resp(401, {"error": "unauthorized"})
    qs = event.get("queryStringParameters") or {}
    try:
        res = fn(qs, owner)
        log(level="INFO", path=path, params=qs, status=res["statusCode"])
        return res
    except Exception as e:
        log(level="ERROR", path=path, params=qs, error=str(e))
        return resp(500, {"error": "internal error"})
''')
print('Da viet lai src/reader/lambda_function.py')

# 5) tests: gia lap nguoi dung dang nhap
open('tests/test_reader.py', 'w', encoding='utf-8').write(r'''import os, json, importlib.util

os.environ.setdefault("AWS_DEFAULT_REGION", "ap-southeast-1")
os.environ.setdefault("TABLE_NAME", "test-table")
os.environ["ALLOWED_ORIGIN"] = "https://example.cloudfront.net"

ROOT = os.path.join(os.path.dirname(__file__), "..", "src")


def load(name):
    path = os.path.join(ROOT, name, "lambda_function.py")
    spec = importlib.util.spec_from_file_location(f"{name}_fn", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


app = load("reader")


def call(path, qs=None, sub="user-1"):
    event = {"path": path, "queryStringParameters": qs}
    if sub:
        event["requestContext"] = {"authorizer": {"claims": {"sub": sub}}}
    return app.handler(event, None)


def test_reviews_needs_a_filter():
    assert call("/reviews")["statusCode"] == 400


def test_reviews_rejects_bad_sentiment():
    assert call("/reviews", {"sentiment": "HAPPY"})["statusCode"] == 400


def test_reviews_rejects_bad_limit():
    assert call("/reviews", {"sentiment": "POSITIVE", "limit": "abc"})["statusCode"] == 400


def test_reviews_rejects_bad_token():
    r = call("/reviews", {"sentiment": "POSITIVE", "next_token": "!!!"})
    assert r["statusCode"] == 400


def test_trend_rejects_bad_days():
    for d in ("abc", "0", "91"):
        assert call("/stats/trend", {"days": d})["statusCode"] == 400


def test_unknown_path_is_404():
    assert call("/nope")["statusCode"] == 404


def test_requires_login():
    for path in ("/reviews", "/stats/products", "/stats/trend"):
        assert call(path, {"sentiment": "NEGATIVE"}, sub=None)["statusCode"] == 401


def test_error_body_is_json_with_error_key():
    body = json.loads(call("/reviews")["body"])
    assert "error" in body


def test_cors_header_uses_configured_origin():
    r = app.resp(200, {})
    assert r["headers"].get("Access-Control-Allow-Origin") == "https://example.cloudfront.net"
''')
print('Da viet lai tests/test_reader.py')
