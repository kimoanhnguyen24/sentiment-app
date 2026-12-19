import os, json, importlib.util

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
