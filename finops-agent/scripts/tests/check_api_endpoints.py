"""Calls every API endpoint as viewer and admin with a browser Origin header; all reads must be 200 with CORS headers.
Needs build/outputs.json and build/tokens.json."""
import json
import os
import time
import urllib.error
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = json.load(open(os.path.join(ROOT, "build", "outputs.json")))
API, ORIGIN = OUT["ApiUrl"], OUT["SiteUrl"].rstrip("/")
tok = json.load(open(os.path.join(ROOT, "build", "tokens.json")))
bad = 0
for who in tok:
    print("==", who)
    for m, p in [("GET", "/api/me"), ("POST", "/api/session"), ("GET", "/api/dashboard"), ("GET", "/api/costs?days=30&group=SERVICE"), ("GET", "/api/ai?days=14"),
                 ("GET", "/api/recommendations?status=OPEN"), ("GET", "/api/audit?limit=20"), ("GET", "/api/policy"), ("GET", "/api/settings"),
                 ("GET", "/api/exceptions"), ("GET", "/api/tagging")]:
        req = urllib.request.Request(API + p, method=m, data=b"{}" if m == "POST" else None,
                                     headers={"Authorization": "Bearer " + tok[who]["access"], "Origin": ORIGIN, "Content-Type": "application/json"})
        t0 = time.time()
        try:
            r = urllib.request.urlopen(req, timeout=40)
            code, cors = r.status, r.headers.get("access-control-allow-origin")
        except urllib.error.HTTPError as e:
            code, cors = e.code, e.headers.get("access-control-allow-origin")
        ok = code == 200 and cors == ORIGIN
        bad += not ok
        print(f"  {code} {round(time.time() - t0, 1)}s {'cors' if cors == ORIGIN else 'NO-CORS'} {p}")
print("RESULT:", "PASS" if not bad else f"FAIL ({bad})")