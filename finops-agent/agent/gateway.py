"""Minimal MCP client for AgentCore Gateway (IAM / SigV4). Identity fields are injected by code, never by the model."""
import json
import os
import urllib.request

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

URL = os.environ.get("GATEWAY_URL", "")
REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or boto3.session.Session().region_name
PREFIX = "tools___"
HIDDEN = ("agent",)
_tools_cache = None


def _rpc(method, params=None, rid=1):
    body = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}).encode()
    creds = boto3.Session().get_credentials().get_frozen_credentials()
    req = AWSRequest(method="POST", url=URL, data=body, headers={"Content-Type": "application/json", "Accept": "application/json"})
    SigV4Auth(creds, "bedrock-agentcore", REGION).add_auth(req)
    r = urllib.request.Request(URL, data=body, headers=dict(req.headers.items()), method="POST")
    with urllib.request.urlopen(r, timeout=170) as resp:
        out = json.loads(resp.read())
    if "error" in out:
        raise RuntimeError(f"Gateway error: {out['error']}")
    return out["result"]


def list_tools():
    global _tools_cache
    if _tools_cache is None:
        tools, cursor = [], None
        while True:
            res = _rpc("tools/list", {"cursor": cursor} if cursor else {})
            tools += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                break
        _tools_cache = {t["name"].replace(PREFIX, ""): t for t in tools}
    return _tools_cache


def call(name, **args):
    res = _rpc("tools/call", {"name": PREFIX + name, "arguments": args})
    text = "".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text")
    try:
        data = json.loads(text)
    except ValueError:
        data = {"error": text[:500]}
    if res.get("isError") and "error" not in data:
        data = {"error": text[:500]}
    return data


def model_tool_specs(names):
    """Bedrock Converse toolSpec list for chosen tools; fields set by code (`agent`) are hidden from the model."""
    specs = []
    all_tools = list_tools()
    for n in names:
        t = all_tools[n]
        schema = json.loads(json.dumps(t["inputSchema"]))
        for h in HIDDEN:
            schema.get("properties", {}).pop(h, None)
        schema["required"] = [r for r in schema.get("required", []) if r not in HIDDEN]
        specs.append({"toolSpec": {"name": n, "description": t.get("description", n), "inputSchema": {"json": schema}}})
    return specs
