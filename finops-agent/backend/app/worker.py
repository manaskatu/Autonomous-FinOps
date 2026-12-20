"""Job worker: hands a request to the AgentCore Runtime and stores the outcome for the UI to poll."""
import hashlib
import json
import os

import boto3

from . import common as c

RUNTIME_ARN = os.environ["AGENT_RUNTIME_ARN"]
_agent = boto3.client("bedrock-agentcore", region_name=c.REGION)


def _set(job_id, **fields):
    names = {f"#{k}": k for k in fields}
    vals = {f":{k}": v for k, v in c.to_ddb(fields).items()}
    c.ddb().update_item(
        Key={"pk": f"JOB#{job_id}", "sk": "META"},
        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=vals,
    )


def _session(payload):
    # One runtime session per chat conversation keeps a warm microVM; AgentCore needs >= 33 characters.
    seed = f"{payload['owner']}|{payload.get('sessionId') or payload.get('jobId') or payload['action']}"
    return "sess-" + hashlib.sha256(seed.encode()).hexdigest()[:40]


def handler(event, context):
    job_id = event.get("jobId")
    result = {"status": "ERROR", "error": "No result"}
    try:
        if job_id:
            _set(job_id, status="RUNNING")
        r = _agent.invoke_agent_runtime(
            agentRuntimeArn=RUNTIME_ARN,
            runtimeSessionId=_session(event),
            payload=json.dumps(event).encode(),
            contentType="application/json",
            accept="application/json",
        )
        raw = r["response"].read().decode()
        try:
            result = json.loads(raw)
        except ValueError:
            result = {"status": "ERROR", "error": raw[:500]}
        if job_id:
            if isinstance(result, dict) and result.get("status") == "ERROR":
                _set(job_id, status="ERROR", error=result.get("error", "Agent error"))
            else:
                _set(job_id, status="DONE", result=result)
    except Exception as e:
        print("worker error", repr(e))
        result = {"status": "ERROR", "error": f"{type(e).__name__}: {str(e)[:300]}"}
        if job_id:
            _set(job_id, status="ERROR", error=result["error"])
    return result
