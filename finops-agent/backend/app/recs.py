"""Scored recommendation backlog, exceptions registry and decision log (DynamoDB)."""
from . import common as c

OPEN_STATES = ("OPEN", "APPROVED", "GRACE")


def score(monthly_savings, confidence, risk, effort, quality_risk):
    """priority = monthly_savings x confidence / (risk x effort x quality_risk); risk, effort, quality_risk are 1 (low) to 3 (high)."""
    d = max(1, risk) * max(1, effort) * max(1, quality_risk)
    return round(float(monthly_savings) * float(confidence) / d, 2)


def rec_id(action, resource_id, region):
    return "R-" + c.sha([action, resource_id, region])[:8]


def get(rid):
    r = c.ddb().get_item(Key={"pk": f"REC#{rid}", "sk": "META"}).get("Item")
    return c.from_ddb(r) if r else None


def list_recs(status=None, category=None, limit=200):
    items = [i for i in c.query_gsi("REC", limit=500) if i.get("pk", "").startswith("REC#")]
    if status:
        wanted = set(status.split(","))
        items = [i for i in items if i.get("status") in wanted]
    if category:
        items = [i for i in items if i.get("category") == category]
    items.sort(key=lambda i: i.get("score", 0), reverse=True)
    return items[:limit]


def update(rid, **fields):
    names = {f"#{k}": k for k in fields}
    vals = {f":{k}": v for k, v in c.to_ddb(fields).items()}
    c.ddb().update_item(Key={"pk": f"REC#{rid}", "sk": "META"},
                        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
                        ExpressionAttributeNames=names, ExpressionAttributeValues=vals)


# ---------- exceptions registry (design section 4) ----------
def list_exceptions():
    return [i for i in c.query_gsi("EXC", limit=200)]


def add_exception(pattern, reason, actor):
    eid = c.new_id("X")
    item = {"pk": f"EXC#{eid}", "sk": "META", "g1pk": "EXC", "g1sk": c.now_iso(), "id": eid,
            "pattern": c.clean(pattern, 120), "reason": c.clean(reason, 300), "createdBy": actor, "createdAt": c.now_iso()}
    c.ddb().put_item(Item=c.to_ddb(item))
    c.audit("exception", actor, f"Exception added for '{item['pattern']}': {item['reason']}")
    return item


def delete_exception(eid, actor):
    c.ddb().delete_item(Key={"pk": f"EXC#{eid}", "sk": "META"})
    c.audit("exception", actor, f"Exception {eid} removed")


def is_excepted(resource_id, title=""):
    for x in list_exceptions():
        p = (x.get("pattern") or "").lower()
        if p and (p == str(resource_id).lower() or p in str(title).lower()):
            return x
    return None


# ---------- save ----------
def save(title, category, agent, action, resource_id, region, monthly_savings, confidence=0.7, risk=1, effort=1,
         quality_risk=1, evidence="", source="agent", details=None):
    """Create or refresh a recommendation. The tier comes from the policy table in code, never from the caller."""
    action = c.clean(action, 60) or "review"
    if action in c.NEVER_ACTIONS:
        return {"error": f"Action '{action}' is blocked by policy (never allowed)."}
    category = category if category in ("cloud", "ai") else "cloud"
    risk, effort, quality_risk = (min(3, max(1, int(x))) for x in (risk, effort, quality_risk))
    confidence = min(1.0, max(0.05, float(confidence)))
    monthly_savings = max(0.0, round(float(monthly_savings or 0), 2))
    rid = rec_id(action, resource_id, region)
    exc = is_excepted(resource_id, title)
    if exc:
        return {"skipped": "exception", "exception": exc["pattern"], "reason": exc["reason"]}
    cur = get(rid)
    sc = score(monthly_savings, confidence, risk, effort, quality_risk)
    if cur:
        if cur["status"] == "CANCELLED" and source == "scan":  # the finding is back, so reopen it
            update(rid, status="OPEN", title=c.clean(title, 160), monthlySavings=monthly_savings, score=sc, evidence=c.clean(evidence, 700), updatedAt=c.now_iso())
            return {"id": rid, "status": "OPEN", "created": True, "score": sc}
        if cur["status"] in ("REJECTED", "DISMISSED", "EXECUTED", "CANCELLED"):
            return {"id": rid, "status": cur["status"], "skipped": "already decided"}
        update(rid, title=c.clean(title, 160), monthlySavings=monthly_savings, score=sc, evidence=c.clean(evidence, 700), updatedAt=c.now_iso())
        return {"id": rid, "status": cur["status"], "updated": True, "score": sc}
    item = {"pk": f"REC#{rid}", "sk": "META", "g1pk": "REC", "g1sk": c.now_iso(), "id": rid, "title": c.clean(title, 160),
            "category": category, "agent": c.clean(agent, 40), "action": action, "resourceId": c.clean(resource_id, 120),
            "region": c.clean(region, 30), "monthlySavings": monthly_savings, "confidence": confidence, "risk": risk,
            "effort": effort, "qualityRisk": quality_risk, "score": sc, "tier": c.ACTION_TIERS.get(action, "L1"),
            "status": "OPEN", "evidence": c.clean(evidence, 700), "source": source, "createdAt": c.now_iso()}
    if details:
        item["details"] = details
    c.ddb().put_item(Item=c.to_ddb(item), ConditionExpression="attribute_not_exists(pk)")
    c.audit("recommendation", agent, f"New {item['tier']} recommendation {rid}: {item['title']} (about ${monthly_savings}/month)", recId=rid)
    return {"id": rid, "status": "OPEN", "tier": item["tier"], "score": sc, "created": True}


def close_stale(live_keys, categories=("cloud", "ai")):
    """Recommendations produced by the deterministic scan are cancelled when the finding no longer exists."""
    n = 0
    for r in list_recs("OPEN"):
        if r.get("source") == "scan" and r["id"] not in live_keys and r.get("category") in categories:
            update(r["id"], status="CANCELLED", closedReason="Finding no longer present", updatedAt=c.now_iso())
            n += 1
    return n
