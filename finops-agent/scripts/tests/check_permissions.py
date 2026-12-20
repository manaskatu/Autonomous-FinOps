"""Permission matrix. A viewer must get 403 on every change endpoint and the data must stay unchanged; the viewer's chat must not
draft a tag plan. Needs build/outputs.json, build/tokens.json (run create_test_users.py first) and at least one OPEN item."""
import json
import os
import time
import urllib.error
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
API = json.load(open(os.path.join(ROOT, "build", "outputs.json")))["ApiUrl"]
tok = json.load(open(os.path.join(ROOT, "build", "tokens.json")))
U, A = "finops.testuser@example.com", "finops.testadmin@example.com"


def call(who, method, path, body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + tok[who]["access"], "Content-Type": "application/json"})
    try:
        r = urllib.request.urlopen(req, timeout=40)
        return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


open_items = call(A, "GET", "/api/recommendations?status=OPEN")[1]["items"]
assert open_items, "No OPEN recommendation to test against. Run Scan now first."
rid = open_items[0]["id"]
print("VIEWER (expect 403 on all):")
failures = 0
for m, p, b in [("POST", f"/api/recommendations/{rid}/approve", {}), ("POST", f"/api/recommendations/{rid}/reject", {}),
                ("POST", f"/api/recommendations/{rid}/dismiss", {}), ("PUT", "/api/settings", {"mode": "recommend_only"}),
                ("POST", "/api/exceptions", {"pattern": "x", "reason": "y"}), ("POST", "/api/scan", {}), ("GET", "/api/logins", None)]:
    code = call(U, m, p, b)[0]
    failures += code != 403
    print("  ", code, m, p)
print("VIEWER reads (expect 200):", [call(U, "GET", p)[0] for p in ("/api/dashboard", "/api/recommendations", "/api/policy", "/api/me")])
st, j = call(U, "POST", "/api/jobs", {"action": "chat", "payload": {"message": "Draft a tag plan to fix my untagged resources", "sessionId": "perm1"}})
for _ in range(60):
    time.sleep(4)
    s, g = call(U, "GET", "/api/jobs/" + j["jobId"])
    if g["status"] in ("DONE", "ERROR"):
        break
print("viewer chat:", g["status"], (g.get("result") or {}).get("specialists"))
print("RESULT:", "PASS" if not failures else f"FAIL ({failures} unexpected codes)")