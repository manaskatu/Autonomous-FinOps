"""Daily autonomous cycle (EventBridge) or on-demand scan: Plan -> Analyze -> Recommend -> Act (L3 only) -> Verify -> Report."""
import json
import os
import time
import traceback

import boto3

from . import common as c
from . import recs, tools

_lambda = boto3.client("lambda", region_name=c.REGION)
EXECUTOR = os.environ["EXECUTOR_FUNCTION"]
WORKER = os.environ["WORKER_FUNCTION"]


def _call(fn, payload):
    r = _lambda.invoke(FunctionName=fn, InvocationType="RequestResponse", Payload=json.dumps(payload).encode())
    return json.loads(r["Payload"].read() or "{}")


def _set_scan(**f):
    c.ddb().put_item(Item=c.to_ddb({"pk": "SCAN", "sk": "LATEST", **f}))


def handler(event, context):
    trigger = (event or {}).get("trigger", "schedule")
    started = c.now_iso()
    _set_scan(status="RUNNING", startedAt=started, trigger=trigger)
    c.audit("scan", "supervisor", f"Scan started ({trigger})")
    summary = {"startedAt": started, "trigger": trigger}
    try:
        summary["scan"] = tools.scan_and_recommend("all")
        c.audit("scan", "supervisor", f"Scan found {summary['scan']['wasteFindings']} waste items, {summary['scan']['aiOpportunities']} AI opportunities, {summary['scan']['newRecommendations']} new recommendations")
        # Agent digest: the model explains and adds judgement. Failure must not stop the autonomous cycle.
        try:
            d = _call(WORKER, {"action": "digest", "owner": "system"})
            summary["digest"] = "ok" if (d or {}).get("status") != "ERROR" else d.get("error")
        except Exception as e:
            summary["digest"] = f"failed: {c.clean(e, 200)}"
        # Tagging Agent: draft an apply-tags plan for approval when none is waiting.
        try:
            if summary["scan"].get("tagGap") and not any(r.get("action") == "apply_tags" for r in recs.list_recs("OPEN")):
                d = _call(WORKER, {"action": "tagging", "owner": "system"})
                summary["tagging"] = "ok" if (d or {}).get("status") != "ERROR" else d.get("error")
        except Exception as e:
            summary["tagging"] = f"failed: {c.clean(e, 200)}"
        # Act: L3 only, in priority order, subject to settings, cap and tag checks inside the executor.
        acted = []
        if c.get_settings()["mode"] == "autonomous_l3":
            for r in recs.list_recs("OPEN"):
                if r.get("tier") != "L3":
                    continue
                res = _call(EXECUTOR, {"op": "execute", "recId": r["id"], "actor": "autonomous-agent", "via": "autonomy"})
                if res.get("ok"):
                    acted.append({"id": r["id"], "result": res.get("message")})
                elif "cap" in str(res.get("error", "")):
                    break
        summary["autonomousActions"] = acted
        summary["graceDeletes"] = _call(EXECUTOR, {"op": "grace"}).get("deleted", [])
        summary["verified"] = _call(EXECUTOR, {"op": "verify"}).get("verified", [])
        summary["status"] = "DONE"
    except Exception as e:
        traceback.print_exc()
        summary["status"] = "ERROR"
        summary["error"] = c.clean(f"{type(e).__name__}: {e}", 300)
        c.audit("failed", "supervisor", f"Scan failed: {summary['error']}")
    try:  # warm the dashboard cache so the first visitor does not wait for Cost Explorer
        from . import api
        for key in ("month_view", "summary_30_service", "daily_30", "anomalies", "tagging2", "ai_14"):
            c.ddb().delete_item(Key={"pk": f"CACHE#{key}", "sk": "META"})
        api.dashboard(None, {}, {}, {})
    except Exception as e:
        print("cache warm failed", repr(e))
    summary["finishedAt"] = c.now_iso()
    _set_scan(**summary)
    c.audit("scan", "supervisor", f"Scan {summary['status'].lower()}: {len(summary.get('autonomousActions', []))} autonomous action(s), {len(summary.get('verified', []))} verified")
    return {"status": summary["status"]}
