"""Shared helpers: config, clients, DynamoDB, policy tables, price tables, audit log, cache."""
import hashlib
import json
import os
import re
import time
import uuid
from decimal import Decimal
from functools import lru_cache

import boto3

REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or boto3.session.Session().region_name
# Cost Explorer and Cost Optimization Hub have a single global endpoint in us-east-1, whatever region the stack runs in.
GLOBAL_ENDPOINT_REGION = "us-east-1"
TABLE = os.environ.get("TABLE_NAME")  # set by CloudFormation
TOPIC_ARN = os.environ.get("TOPIC_ARN", "")
LOGIN_TABLE = os.environ.get("LOGIN_TABLE")  # set by CloudFormation
MANAGED_TAG = "finops-managed"
GRACE_TAG = "finops-delete-after"
SNAPSHOT_TAG = "finops-snapshot"

# ---------------------------------------------------------------- Autonomy policy (design section 5)
# Tier per executable action. Anything not listed is L1: recommend only, no executor exists for it.
ACTION_TIERS = {
    "gp2_to_gp3": "L3",
    "delete_unattached_volume": "L3",   # snapshot first, then a grace period before the delete
    "release_eip": "L3",
    "stop_sagemaker_notebook": "L3",
    "delete_old_snapshot": "L2",
    "delete_sagemaker_endpoint": "L2",
    "apply_tags": "L2",                  # Tagging Agent plan: adds missing required tags only, never overwrites
}
NEVER_ACTIONS = {
    "delete_prod_data", "delete_model_artifacts", "disable_guardrails", "modify_security_controls",
    "downgrade_safety_model", "delete_prod_training_data",
}
TIER_TEXT = {
    "L3": "Autonomous: executes on its own for finops-managed=true resources, then notifies",
    "L2": "One-click approval: a person approves, then the executor acts",
    "L1": "Recommend only: a person acts outside the agent",
}
DEFAULT_SETTINGS = {"mode": "autonomous_l3", "maxActionsPerDay": 5, "graceDays": 7, "requiredTags": ["Name", "Environment", "Owner", "Project", "CostCenter"], "tagDefaults": {}}

# ---------------------------------------------------------------- List prices (USD, US regions) used for estimates only
EBS_GB_MONTH = {"gp2": 0.10, "gp3": 0.08, "io1": 0.125, "io2": 0.125, "st1": 0.045, "sc1": 0.015, "standard": 0.05}
SNAPSHOT_GB_MONTH = 0.05
EIP_MONTH = 0.005 * 730
SM_INSTANCE_HOUR = {
    "ml.t2.medium": 0.056, "ml.t3.medium": 0.05, "ml.m5.large": 0.115, "ml.m5.xlarge": 0.23, "ml.c5.xlarge": 0.204,
    "ml.g4dn.xlarge": 0.736, "ml.g5.xlarge": 1.006, "ml.g5.2xlarge": 1.212, "ml.inf2.xlarge": 0.76, "ml.p3.2xlarge": 3.825,
}
# Per 1K tokens (input, output). Tier: small / mid / frontier.
MODEL_PRICES = {
    "amazon.nova-micro-v1:0": (0.000035, 0.00014, "small"),
    "amazon.nova-lite-v1:0": (0.00006, 0.00024, "small"),
    "amazon.nova-pro-v1:0": (0.0008, 0.0032, "mid"),
    "amazon.nova-premier-v1:0": (0.0025, 0.0125, "frontier"),
    "amazon.titan-embed-text-v2:0": (0.00002, 0.0, "small"),
    "anthropic.claude-3-haiku-20240307-v1:0": (0.00025, 0.00125, "small"),
    "anthropic.claude-3-5-haiku-20241022-v1:0": (0.0008, 0.004, "small"),
    "anthropic.claude-haiku-4-5-20251001-v1:0": (0.001, 0.005, "small"),
    "anthropic.claude-3-5-sonnet-20240620-v1:0": (0.003, 0.015, "mid"),
    "anthropic.claude-3-5-sonnet-20241022-v2:0": (0.003, 0.015, "mid"),
    "anthropic.claude-3-7-sonnet-20250219-v1:0": (0.003, 0.015, "mid"),
    "anthropic.claude-sonnet-4-20250514-v1:0": (0.003, 0.015, "mid"),
    "anthropic.claude-sonnet-4-5-20250929-v1:0": (0.003, 0.015, "mid"),
    "anthropic.claude-opus-4-20250514-v1:0": (0.015, 0.075, "frontier"),
    "anthropic.claude-opus-4-1-20250805-v1:0": (0.015, 0.075, "frontier"),
}
# Cheaper sibling to suggest for a model (same family, one step down).
DOWNGRADE = {
    "amazon.nova-premier-v1:0": "amazon.nova-pro-v1:0",
    "amazon.nova-pro-v1:0": "amazon.nova-lite-v1:0",
    "anthropic.claude-opus-4-20250514-v1:0": "anthropic.claude-sonnet-4-5-20250929-v1:0",
    "anthropic.claude-opus-4-1-20250805-v1:0": "anthropic.claude-sonnet-4-5-20250929-v1:0",
    "anthropic.claude-3-5-sonnet-20240620-v1:0": "anthropic.claude-haiku-4-5-20251001-v1:0",
    "anthropic.claude-3-5-sonnet-20241022-v2:0": "anthropic.claude-haiku-4-5-20251001-v1:0",
    "anthropic.claude-3-7-sonnet-20250219-v1:0": "anthropic.claude-haiku-4-5-20251001-v1:0",
    "anthropic.claude-sonnet-4-20250514-v1:0": "anthropic.claude-haiku-4-5-20251001-v1:0",
    "anthropic.claude-sonnet-4-5-20250929-v1:0": "anthropic.claude-haiku-4-5-20251001-v1:0",
}


def norm_model(model_id):
    """Strip the cross-region prefix and any ARN so prices can be looked up."""
    m = str(model_id).split("/")[-1]
    return re.sub(r"^(us|eu|apac|global|us-gov)\.", "", m)


def model_cost(model_id, in_tok, out_tok):
    p = MODEL_PRICES.get(norm_model(model_id))
    if not p:
        return None
    return in_tok / 1000 * p[0] + out_tok / 1000 * p[1]


# ---------------------------------------------------------------- AWS clients and DynamoDB
@lru_cache(None)
def ddb():
    if not TABLE:
        raise RuntimeError("TABLE_NAME is not set")
    return boto3.resource("dynamodb", region_name=REGION).Table(TABLE)


def to_ddb(obj):
    return json.loads(json.dumps(obj, default=str), parse_float=Decimal)


def from_ddb(obj):
    if isinstance(obj, list):
        return [from_ddb(i) for i in obj]
    if isinstance(obj, dict):
        return {k: from_ddb(v) for k, v in obj.items()}
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() else float(obj)
    return obj


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def today():
    return time.strftime("%Y-%m-%d", time.gmtime())


def new_id(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def sha(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def clean(value, n=120):
    """Tag values, names and log text are untrusted: strip control characters, cap the length."""
    s = re.sub(r"[\x00-\x1f\x7f]", " ", str(value if value is not None else ""))
    return s[:n]


def query_gsi_table(table, g1pk, limit=200):
    from boto3.dynamodb.conditions import Key
    r = boto3.resource("dynamodb", region_name=REGION).Table(table).query(
        IndexName="gsi1", KeyConditionExpression=Key("g1pk").eq(g1pk), ScanIndexForward=False, Limit=limit)
    return [from_ddb(i) for i in r["Items"]]


def query_gsi(g1pk, limit=200, newest_first=True):
    from boto3.dynamodb.conditions import Key
    r = ddb().query(IndexName="gsi1", KeyConditionExpression=Key("g1pk").eq(g1pk), ScanIndexForward=not newest_first, Limit=limit)
    return [from_ddb(i) for i in r["Items"]]


# ---------------------------------------------------------------- Settings, audit, cache
def get_settings():
    r = ddb().get_item(Key={"pk": "SETTINGS", "sk": "META"}).get("Item")
    s = dict(DEFAULT_SETTINGS)
    if r:
        s.update({k: v for k, v in from_ddb(r).items() if k in DEFAULT_SETTINGS})
    return s


def put_settings(new):
    cur = get_settings()
    if new.get("mode") in ("autonomous_l3", "recommend_only"):
        cur["mode"] = new["mode"]
    if "maxActionsPerDay" in new:
        cur["maxActionsPerDay"] = max(0, min(50, int(new["maxActionsPerDay"])))
    if "graceDays" in new:
        cur["graceDays"] = max(1, min(30, int(new["graceDays"])))
    if isinstance(new.get("requiredTags"), list):
        cur["requiredTags"] = [clean(t, 40) for t in new["requiredTags"][:8] if clean(t, 40)]
    if isinstance(new.get("tagDefaults"), dict):
        cur["tagDefaults"] = {clean(k, 40): clean(v, 128) for k, v in new["tagDefaults"].items()
                              if clean(k, 40) in cur["requiredTags"] and re.fullmatch(r"[A-Za-z0-9 _.:/=+@-]{1,128}", clean(v, 128) or "")}
    ddb().put_item(Item={"pk": "SETTINGS", "sk": "META", **to_ddb(cur)})
    return cur


def audit(kind, actor, text, **extra):
    """Append-only trace of reasoning and actions."""
    ts = now_iso()
    item = {"pk": f"AUDIT#{ts}#{uuid.uuid4().hex[:6]}", "sk": "META", "g1pk": "AUDIT", "g1sk": ts, "kind": kind,
            "actor": actor, "text": clean(text, 600), "ts": ts, "ttl": int(time.time()) + 400 * 86400}
    item.update({k: v for k, v in extra.items() if v is not None})
    ddb().put_item(Item=to_ddb(item))


def cached(key, ttl_seconds, fn):
    """Cost Explorer bills per request, so repeated calls within the TTL are served from DynamoDB."""
    r = ddb().get_item(Key={"pk": f"CACHE#{key}", "sk": "META"}).get("Item")
    if r and int(r.get("exp", 0)) > time.time():
        return from_ddb(json.loads(r["data"]))
    data = fn()
    try:
        ddb().put_item(Item={"pk": f"CACHE#{key}", "sk": "META", "data": json.dumps(data, default=str),
                             "exp": int(time.time()) + ttl_seconds, "ttl": int(time.time()) + ttl_seconds + 3600})
    except Exception as e:  # a cache failure must never break the caller
        print("cache write failed", repr(e))
    return data


def record_login(sub, email, kind, source, ip=None, user_agent=None, detail=None):
    """Append one row to the login-history table (audit). Never raises: a logging failure must not block sign-in."""
    try:
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        item = {"userSub": sub or "unknown", "sk": f"{ts}#{uuid.uuid4().hex[:8]}", "g1pk": "LOGIN", "g1sk": ts, "ts": ts,
                "email": clean(email, 200), "event": kind, "source": source}
        if ip:
            item["ip"] = clean(ip, 64)
        if user_agent:
            item["userAgent"] = clean(user_agent, 300)
        if detail:
            item["detail"] = clean(detail, 300)
        boto3.resource("dynamodb", region_name=REGION).Table(LOGIN_TABLE).put_item(Item=item)  # no-op error is caught below if unset
    except Exception as e:
        print("login audit failed", repr(e))


def notify(subject, message):
    if not TOPIC_ARN:
        return
    try:
        boto3.client("sns", region_name=REGION).publish(TopicArn=TOPIC_ARN, Subject=subject[:99], Message=message[:2000])
    except Exception as e:
        print("notify failed", repr(e))
