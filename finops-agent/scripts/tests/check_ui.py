"""Headless Edge check (Playwright) that every page renders for an admin and a viewer, and that only the admin sees action buttons.
pip install playwright (uses the installed Microsoft Edge). Needs build/outputs.json and build/tokens.json."""
import json
import os
import time

from playwright.sync_api import sync_playwright

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
URL = json.load(open(os.path.join(ROOT, "build", "outputs.json")))["SiteUrl"]
tok = json.load(open(os.path.join(ROOT, "build", "tokens.json")))
PAGES = ["overview", "agent", "recs", "ai", "activity", "policy", "how"]
fail = 0
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    for who, admin in (("finops.testadmin@example.com", True), ("finops.testuser@example.com", False)):
        ctx = b.new_context(viewport={"width": 1400, "height": 900})
        sess = json.dumps({"access": tok[who]["access"], "email": who, "exp": int(time.time() * 1000) + 3000000})
        ctx.add_init_script(f"sessionStorage.setItem('finops.session', {json.dumps(sess)});")
        pg = ctx.new_page()
        errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.goto(URL)
        pg.wait_for_selector(".kpi", timeout=90000)
        badge = pg.inner_text(".who").split("\n")[-1]
        print(who, "badge:", badge)
        fail += badge != ("Admin" if admin else "Viewer")
        for name in PAGES:
            pg.goto(URL + "#" + name)
            pg.wait_for_function("document.querySelector('#main') && !document.querySelector('#main').innerText.includes('Loading...')", timeout=90000)
            box = pg.query_selector("#main > .note")
            print("  ", name, "error box:", box.inner_text()[:80] if box else "none")
            fail += bool(box)
        pg.goto(URL + "#recs")
        pg.wait_for_selector(".rec, .card", timeout=30000)
        buttons = pg.locator("[data-act]").count()
        print("   action buttons:", buttons)
        fail += (buttons == 0) if admin and pg.locator(".rec").count() else (buttons != 0)
        print("   console errors:", errs[:3])
        ctx.close()
    b.close()
print("RESULT:", "PASS" if not fail else f"FAIL ({fail})")