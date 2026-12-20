"""AgentCore Memory: short-term turns per chat session, long-term facts and preferences per user. Best effort: never breaks a reply."""
import datetime as dt
import os

import boto3

MEMORY_ID = os.environ.get("MEMORY_ID", "")
_client = boto3.client("bedrock-agentcore", region_name=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION"))


def history(actor, session, turns=4):
    """Recent turns of this chat session as Converse messages (oldest first)."""
    if not MEMORY_ID:
        return []
    try:
        r = _client.list_events(memoryId=MEMORY_ID, actorId=actor, sessionId=session, includePayloads=True, maxResults=turns)
        events = sorted(r.get("events", []), key=lambda e: e["eventTimestamp"])[-turns:]
        msgs = []
        for e in events:
            for p in e.get("payload", []):
                conv = p.get("conversational")
                if conv:
                    role = "user" if conv["role"] == "USER" else "assistant"
                    msgs.append({"role": role, "content": [{"text": conv["content"]["text"][:3000]}]})
        while msgs and msgs[0]["role"] != "user":
            msgs.pop(0)
        return msgs
    except Exception as e:
        print("memory history failed", repr(e))
        return []


def recall(actor, query):
    """Long-term records (facts such as exceptions the user mentioned, preferences such as report style)."""
    out = []
    if not MEMORY_ID:
        return out
    for ns in (f"/facts/{actor}/", f"/preferences/{actor}/"):
        try:
            r = _client.retrieve_memory_records(memoryId=MEMORY_ID, namespace=ns, searchCriteria={"searchQuery": query[:500], "topK": 3})
            out += [m["content"]["text"][:400] for m in r.get("memoryRecordSummaries", []) if m.get("content", {}).get("text")]
        except Exception as e:
            print("memory recall failed", ns, repr(e))
    return out[:6]


def remember(actor, session, user_text, assistant_text):
    if not MEMORY_ID:
        return
    try:
        _client.create_event(
            memoryId=MEMORY_ID, actorId=actor, sessionId=session, eventTimestamp=dt.datetime.now(dt.timezone.utc),
            payload=[{"conversational": {"content": {"text": user_text[:3000]}, "role": "USER"}},
                     {"conversational": {"content": {"text": assistant_text[:3000]}, "role": "ASSISTANT"}}])
    except Exception as e:
        print("memory write failed", repr(e))
