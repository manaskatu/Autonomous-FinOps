"""Bedrock Converse helpers (Amazon Nova) with token accounting per agent (the platform's own AI gateway log)."""
import json
import os
import re
import time

import boto3

REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or boto3.session.Session().region_name
# Model ids come from CloudFormation (inference-profile prefix us, eu or apac plus the Nova model name).
PRO = os.environ["MODEL_PRO"]
LITE = os.environ["MODEL_LITE"]
MICRO = os.environ.get("MODEL_MICRO", "")
TABLE = os.environ["TABLE_NAME"]
_client = boto3.client("bedrock-runtime", region_name=REGION)
_table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE)


def _record(feature, model, usage):
    """Count tokens per feature and model so the AI Cost Analyst can show cost per agent. Metadata only, never prompts."""
    try:
        norm = re.sub(r"^(us|eu|apac|global)\.", "", model)
        _table.update_item(
            Key={"pk": f"AIUSE#{time.strftime('%Y-%m-%d', time.gmtime())}", "sk": f"{feature}#{norm}"},
            UpdateExpression="ADD calls :one, inTok :i, outTok :o SET #t = :ttl",
            ExpressionAttributeNames={"#t": "ttl"},
            ExpressionAttributeValues={":one": 1, ":i": int(usage.get("inputTokens", 0)), ":o": int(usage.get("outputTokens", 0)),
                                       ":ttl": int(time.time()) + 120 * 86400},
        )
    except Exception as e:
        print("usage log failed", repr(e))


def converse(model, system, messages, tools=None, max_tokens=1500, temperature=0.2, feature="agent"):
    kwargs = dict(modelId=model, system=[{"text": system}], messages=messages,
                  inferenceConfig={"maxTokens": max_tokens, "temperature": temperature})
    if tools:
        kwargs["toolConfig"] = {"tools": tools}
    resp = None
    for attempt in range(5):
        try:
            resp = _client.converse(**kwargs)
            break
        except _client.exceptions.ThrottlingException:
            time.sleep(1.5 * (attempt + 1))
    if resp is None:
        resp = _client.converse(**kwargs)
    _record(feature, model, resp.get("usage", {}))
    return resp


def text_of(resp):
    txt = "".join(b.get("text", "") for b in resp["output"]["message"]["content"])
    return re.sub(r"<thinking>.*?</thinking>\s*", "", txt, flags=re.S)


def extract_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    i, j = text.find("{"), text.rfind("}")
    if i != -1 and j > i:
        return json.loads(text[i: j + 1])
    raise ValueError("Model did not return valid JSON")


def ask_json(model, system, user, max_tokens=600, feature="planner"):
    messages = [{"role": "user", "content": [{"text": user}]}]
    system = system + "\nReply with a single JSON object only. No prose, no markdown."
    for _ in range(2):
        resp = converse(model, system, messages, max_tokens=max_tokens, temperature=0.0, feature=feature)
        try:
            return extract_json(text_of(resp))
        except ValueError:
            messages += [resp["output"]["message"], {"role": "user", "content": [{"text": "That was not valid JSON. Reply with valid JSON only."}]}]
    raise ValueError("Model did not return valid JSON after retry")


def run_tool_agent(model, system, user, tool_specs, call_fn, feature, max_turns=6, history=None):
    """Bounded agent loop: the model may call tools until it produces a final answer."""
    messages = list(history or []) + [{"role": "user", "content": [{"text": user}]}]
    trace = []
    for turn in range(max_turns):
        last = turn == max_turns - 1
        resp = converse(model, system + ("\nYou have no tool calls left. Answer now from what you have." if last else ""), messages,
                        tools=tool_specs, max_tokens=1500, temperature=0.0, feature=feature)
        msg = resp["output"]["message"]
        if resp.get("stopReason") != "tool_use":
            return text_of(resp), trace
        messages.append(msg)
        results = []
        for block in msg["content"]:
            if "toolUse" in block:
                tu = block["toolUse"]
                out = call_fn(tu["name"], tu["input"])
                trace.append(tu["name"])
                if not isinstance(out, dict):
                    out = {"result": out}
                results.append({"toolResult": {"toolUseId": tu["toolUseId"], "content": [{"json": out}]}})
        messages.append({"role": "user", "content": results})
    return "", trace
