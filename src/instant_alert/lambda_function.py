import os, json, boto3

sns = boto3.client("sns")
TOPIC = os.environ["TOPIC_ARN"]
THRESHOLD = float(os.environ.get("THRESHOLD", "0.9"))


def lambda_handler(event, _ctx):
    records = event.get("Records", [])
    sent = 0
    for rec in records:
        if rec.get("eventName") != "INSERT":
            continue
        img = rec["dynamodb"].get("NewImage", {})
        if img.get("source", {}).get("S") != "realtime":
            continue
        try:
            neg = float(img["scores"]["M"]["negative"]["N"])
        except KeyError:
            continue
        if neg <= THRESHOLD:
            continue
        pid = img.get("product_id", {}).get("S", "?")
        text = img.get("text", {}).get("S", "")[:500]
        sns.publish(
            TopicArn=TOPIC,
            Subject=f"Canh bao review tieu cuc ({pid}, {neg:.2f})"[:100],
            Message=f"San pham: {pid}\nDiem tieu cuc: {neg:.4f} (nguong {THRESHOLD})\nNoi dung: {text}",
        )
        sent += 1
    print(json.dumps({"event": "instant_alert", "records": len(records), "sent": sent}))
    return {"sent": sent}