"""HTTP API Lambda behind API Gateway (Cognito JWT authorizer)."""
import json
import os
import re
import time
import traceback

import boto3

from . import common as c
from . import recs, tools

WORKER = os.environ["WORKER_FUNCTION"]
EXECUTOR = os.environ["EXECUTOR_FUNCTION"]
SCHEDULER = os.environ["SCHEDULER_FUNCTION"]
DAILY_CHAT_LIMIT = int(os.environ.get("DAILY_CHAT_LIMIT", "100"))
_lambda = boto3.client("lambda")


class HttpError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def resp(status, body):
    return {"statusCode": status, "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
            "body": json.dumps(c.from_ddb(body), default=str)}


def claims(event):
    return event["requestContext"]["authorizer"]["jwt"]["claims"]


def is_admin(event):
    return "admins" in str(claims(event).get("cognito:groups", ""))


_emails = {}


def email_of(event):
    """The access token carries no email claim, so ask Cognito once per user (cached while the Lambda is warm)."""
    cl = claims(event)
    sub = cl["sub"]
    if sub not in _emails:
        try:
            tok = (event.get("headers") or {}).get("authorization", "").replace("Bearer ", "")
            u = boto3.client("cognito-idp", region_name=c.REGION).get_user(AccessToken=tok)
            _emails[sub] = next((a["Value"] for a in u["UserAttributes"] if a["Name"] == "email"), cl.get("username", sub))
        except Exception as e:
            print("email lookup failed", repr(e))
            return cl.get("username") or sub
    return _emails[sub]


def actor_of(event):
    return email_of(event)


def bump_quota(owner, kind, limit):
    day = c.today()
    try:
        c.ddb().update_item(Key={"pk": f"QUOTA#{owner}", "sk": f"{day}#{kind}"}, UpdateExpression="ADD cnt :one SET #t = :ttl",
                            ConditionExpression="attribute_not_exists(cnt) OR cnt < :lim", ExpressionAttributeNames={"#t": "ttl"},
                            ExpressionAttributeValues={":one": 1, ":lim": limit, ":ttl": int(time.time()) + 3 * 86400})
        return True
    except c.ddb().meta.client.exceptions.ConditionalCheckFailedException:
        return False


def safe(fn, default=None):
    try:
        return fn()
    except Exception as e:
        print("section failed", fn, repr(e))
        return default if default is not None else {"error": c.clean(e, 160)}


# ---------------------------------------------------------------- read endpoints
def dashboard(ev, body, params, q):
    from concurrent.futures import ThreadPoolExecutor
    jobs = {
        "month": ("month_view", 1800, tools.get_month_view),
        "by_service": ("summary_30_service", 1800, lambda: tools.get_cost_summary(30, "SERVICE", top_n=8)),
        "daily": ("daily_30", 1800, lambda: tools.get_daily_costs(30)),
        "anomalies": ("anomalies", 3600, lambda: tools.get_cost_anomalies(30)),
        "tagging": ("tagging2", 3600, lambda: tools.check_tagging("default")),
        "ai": ("ai_14", 3600, lambda: tools.get_ai_spend(14)),
    }
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {k: ex.submit(c.cached, *v) for k, v in jobs.items()}
    month, by_service, daily, anomalies, tagging, ai = (
        safe(futs[k].result, {}) for k in ("month", "by_service", "daily", "anomalies", "tagging", "ai"))
    daily = daily if "series" in daily else {"series": []}
    all_recs = recs.list_recs(None, None, limit=500)
    open_ = [r for r in all_recs if r["status"] in ("OPEN", "APPROVED", "GRACE")]
    done = [r for r in all_recs if r["status"] == "EXECUTED"]
    spend30 = by_service.get("total") or 0
    cloud_waste = sum(r["monthlySavings"] for r in open_ if r["category"] == "cloud" and r.get("source") == "scan" and r["action"] in c.ACTION_TIERS)
    return {
        "month": month, "last30": by_service, "daily": daily["series"], "anomalies": anomalies,
        "tagging": {k: v for k, v in tagging.items() if k in ("requiredTags", "resourcesChecked", "nonCompliant", "fullyUntagged", "compliancePct")},
        "ai": {"estTotalCost": ai.get("estTotalCost"), "costByTier": ai.get("costByTier"), "models": ai.get("models", [])[:5],
               "opportunities": len(ai.get("opportunities", []))},
        "recs": {"open": len(open_), "openSavings": round(sum(r["monthlySavings"] for r in open_), 2),
                 "byTier": {t: {"count": sum(1 for r in open_ if r["tier"] == t), "savings": round(sum(r["monthlySavings"] for r in open_ if r["tier"] == t), 2)}
                            for t in ("L3", "L2", "L1")},
                 "cloudSavings": round(sum(r["monthlySavings"] for r in open_ if r["category"] == "cloud"), 2),
                 "aiSavings": round(sum(r["monthlySavings"] for r in open_ if r["category"] == "ai"), 2),
                 "executed": len(done), "verified": sum(1 for r in done if r.get("verified")),
                 "verifiedSavings": round(sum(r["monthlySavings"] for r in done if r.get("verified")), 2),
                 "executedSavings": round(sum(r["monthlySavings"] for r in done), 2)},
        "wastePct": round(cloud_waste / spend30 * 100, 1) if spend30 else None,
        "digest": c.from_ddb(c.ddb().get_item(Key={"pk": "DIGEST", "sk": "LATEST"}).get("Item") or {}),
        "scan": c.from_ddb(c.ddb().get_item(Key={"pk": "SCAN", "sk": "LATEST"}).get("Item") or {}),
        "settings": c.get_settings(),
    }


def costs(ev, body, params, q):
    days = int(q.get("days", 30))
    return c.cached(f"costs_{days}_{q.get('group', 'SERVICE')}", 1800, lambda: tools.get_cost_summary(days, q.get("group", "SERVICE"), top_n=20))


def ai_spend(ev, body, params, q):
    days = int(q.get("days", 14))
    spend = c.cached(f"ai_{days}", 3600, lambda: tools.get_ai_spend(days))
    return {"spend": spend, "byFeature": tools.get_ai_usage_by_feature(min(days, 30))}


def list_recs_(ev, body, params, q):
    items = recs.list_recs(q.get("status") or None, q.get("category") or None, limit=200)
    return {"items": items}


def audit_(ev, body, params, q):
    return {"items": c.query_gsi("AUDIT", limit=min(int(q.get("limit", 80)), 200))}


def tagging_(ev, body, params, q):
    return c.cached("tagging2", 3600, lambda: tools.check_tagging("default"))


def policy(ev, body, params, q):
    return tools.get_policy()


def get_settings(ev, body, params, q):
    return c.get_settings()


def put_settings(ev, body, params, q):
    s = c.put_settings(body)
    c.audit("settings", actor_of(ev), f"Settings changed: mode={s['mode']}, cap={s['maxActionsPerDay']}/day, grace={s['graceDays']} days")
    return s


def list_exc(ev, body, params, q):
    return {"items": recs.list_exceptions()}


def add_exc(ev, body, params, q):
    if not str(body.get("pattern", "")).strip() or not str(body.get("reason", "")).strip():
        raise HttpError(400, "pattern and reason are required")
    return recs.add_exception(body["pattern"], body["reason"], actor_of(ev))


def del_exc(ev, body, params, q):
    recs.delete_exception(params["id"], actor_of(ev))
    return {"ok": True}


# ---------------------------------------------------------------- decisions
def decide(ev, body, params, q):
    rid, verb = params["id"], params["verb"]
    r = recs.get(rid)
    if not r:
        raise HttpError(404, "Recommendation not found")
    actor = actor_of(ev)
    if verb in ("reject", "dismiss"):
        if r["status"] not in ("OPEN", "APPROVED"):
            raise HttpError(409, f"Cannot {verb} an item that is {r['status']}")
        recs.update(rid, status="REJECTED" if verb == "reject" else "DISMISSED", decidedBy=actor, decidedAt=c.now_iso(), decisionNote=c.clean(body.get("note"), 300))
        c.audit("decision", actor, f"{verb.capitalize()}ed {rid}: {r['title']}", recId=rid)
        return {"status": "REJECTED" if verb == "reject" else "DISMISSED"}
    if verb != "approve":
        raise HttpError(400, "Unknown decision")
    if r["status"] != "OPEN":
        raise HttpError(409, f"Item is {r['status']}")
    if r["tier"] == "L1":
        recs.update(rid, status="ACCEPTED", decidedBy=actor, decidedAt=c.now_iso())
        c.audit("decision", actor, f"Accepted L1 recommendation {rid} (to be done by a person): {r['title']}", recId=rid)
        return {"status": "ACCEPTED", "message": "Marked as accepted. This is a recommend-only item, so the change must be made by your team."}
    recs.update(rid, status="APPROVED", decidedBy=actor, decidedAt=c.now_iso())
    c.audit("decision", actor, f"Approved {rid}: {r['title']}", recId=rid)
    res = json.loads(_lambda.invoke(FunctionName=EXECUTOR, InvocationType="RequestResponse",
                                    Payload=json.dumps({"op": "execute", "recId": rid, "actor": actor, "via": "approval", "allowTag": bool(body.get("allowTag"))}).encode())["Payload"].read())
    if not res.get("ok"):
        # A refused or failed action goes back to the queue so the approver can fix the cause (grant the tag, wait) or reject it.
        if recs.get(rid)["status"] == "APPROVED":
            recs.update(rid, status="OPEN", lastError=c.clean(res.get("error"), 300))
    return res


# ---------------------------------------------------------------- scan and agent jobs
def start_scan(ev, body, params, q):
    cur = c.ddb().get_item(Key={"pk": "SCAN", "sk": "LATEST"}).get("Item") or {}
    if cur.get("status") == "RUNNING" and cur.get("startedAt", "") > time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 900)):
        raise HttpError(409, "A scan is already running")
    _lambda.invoke(FunctionName=SCHEDULER, InvocationType="Event", Payload=json.dumps({"trigger": f"manual:{actor_of(ev)}"}).encode())
    return {"started": True}


def create_job(ev, body, params, q):
    owner = claims(ev)["sub"]
    action = body.get("action")
    payload = body.get("payload") or {}
    if action != "chat":
        raise HttpError(400, "Unsupported action")
    msg = str(payload.get("message", "")).strip()
    if not msg:
        raise HttpError(400, "Message is empty")
    if not bump_quota(owner, "chat", DAILY_CHAT_LIMIT):
        raise HttpError(429, "Daily limit for agent questions reached")
    job_id = c.new_id("job")
    session = re.sub(r"[^A-Za-z0-9_-]", "", str(payload.get("sessionId", "")))[:60] or job_id
    c.ddb().put_item(Item=c.to_ddb({"pk": f"JOB#{job_id}", "sk": "META", "owner": owner, "status": "QUEUED", "steps": [],
                                    "createdAt": c.now_iso(), "ttl": int(time.time()) + 86400}))
    _lambda.invoke(FunctionName=WORKER, InvocationType="Event", Payload=json.dumps(
        {"action": "chat", "owner": owner, "jobId": job_id, "sessionId": session, "message": msg[:2000], "admin": is_admin(ev)}).encode())
    return {"jobId": job_id, "sessionId": session}


def get_job(ev, body, params, q):
    r = c.ddb().get_item(Key={"pk": f"JOB#{params['id']}", "sk": "META"}).get("Item")
    if not r or r["owner"] != claims(ev)["sub"]:
        raise HttpError(404, "Job not found")
    return {k: r.get(k) for k in ("status", "steps", "result", "error")}


def me(ev, body, params, q):
    cl = claims(ev)
    return {"email": email_of(ev), "admin": is_admin(ev)}


def session_start(ev, body, params, q):
    """The browser calls this once after sign-in so the audit row carries the IP address and browser."""
    http = ev["requestContext"]["http"]
    cl = claims(ev)
    fwd = (ev.get("headers") or {}).get("x-forwarded-for", "")   # through CloudFront the source IP is the edge; the viewer is first here
    ip = fwd.split(",")[0].strip() or http.get("sourceIp")
    c.record_login(cl["sub"], email_of(ev), "SESSION_START", "api", ip=ip, user_agent=http.get("userAgent"))
    return {"ok": True}


def logins(ev, body, params, q):
    return {"items": c.query_gsi_table(c.LOGIN_TABLE, "LOGIN", limit=min(int(q.get("limit", 100)), 300))}


ADMIN_ONLY = {"decide", "put_settings", "add_exc", "del_exc", "start_scan", "logins"}

ROUTES = [
    ("GET", r"/api/me", me), ("POST", r"/api/session", session_start), ("GET", r"/api/logins", logins),
    ("GET", r"/api/dashboard", dashboard), ("GET", r"/api/costs", costs), ("GET", r"/api/ai", ai_spend),
    ("GET", r"/api/recommendations", list_recs_), ("POST", r"/api/recommendations/(?P<id>R-[0-9a-f]+)/(?P<verb>approve|reject|dismiss)", decide),
    ("GET", r"/api/audit", audit_), ("GET", r"/api/policy", policy), ("GET", r"/api/tagging", tagging_),
    ("GET", r"/api/settings", get_settings), ("PUT", r"/api/settings", put_settings),
    ("GET", r"/api/exceptions", list_exc), ("POST", r"/api/exceptions", add_exc), ("DELETE", r"/api/exceptions/(?P<id>X-[0-9a-f]+)", del_exc),
    ("POST", r"/api/scan", start_scan), ("POST", r"/api/jobs", create_job), ("GET", r"/api/jobs/(?P<id>job-[0-9a-f]+)", get_job),
]


def handler(event, context):
    method = event["requestContext"]["http"]["method"]
    path = event["rawPath"]
    try:
        if method == "OPTIONS":  # CORS preflight must be answered with 2xx
            return {"statusCode": 204, "headers": {}, "body": ""}
        body = json.loads(event.get("body") or "{}") if event.get("body") else {}
        for m, pat, fn in ROUTES:
            mt = re.fullmatch(pat, path)
            if m == method and mt:
                if fn.__name__ in ADMIN_ONLY and not is_admin(event):
                    raise HttpError(403, "This action needs an administrator. Your account can view data and ask the agent.")
                return resp(200, fn(event, body, mt.groupdict(), event.get("queryStringParameters") or {}))
        return resp(404, {"error": "Not found"})
    except HttpError as e:
        return resp(e.status, {"error": e.message})
    except Exception as e:
        traceback.print_exc()
        return resp(500, {"error": f"{type(e).__name__}: {c.clean(e, 200)}"})
