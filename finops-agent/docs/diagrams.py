"""Draws the architecture and flow diagrams for the run book (PIL only, no external tools).
Run:  python docs/diagrams.py      Output: docs/img/*.png
"""
import math
import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "img")
os.makedirs(OUT, exist_ok=True)
S = 2  # supersampling: logical px x S

NAVY, TEAL, ORANGE, PURPLE, BLUE, GREY, RED, GREEN = "#0b3c5d", "#0f766e", "#c2410c", "#7c3aed", "#2563eb", "#64748b", "#b91c1c", "#15803d"
LIGHT = {"teal": "#e6f4f1", "blue": "#e8f0fe", "orange": "#fdeee3", "purple": "#f1eafe", "grey": "#f1f5f9", "red": "#fde8e8", "green": "#e7f6ec", "navy": "#e6eef5"}
DARK = {"teal": TEAL, "blue": BLUE, "orange": ORANGE, "purple": PURPLE, "grey": GREY, "red": RED, "green": GREEN, "navy": NAVY}


def font(size, bold=False):
    for p in (r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf"):
        if os.path.exists(p):
            return ImageFont.truetype(p, int(size * S))
    return ImageFont.load_default()


class Canvas:
    def __init__(self, w, h, title=None):
        self.w, self.h = w, h
        self.img = Image.new("RGB", (w * S, h * S), "white")
        self.d = ImageDraw.Draw(self.img)
        if title:
            self.text(w / 2, 22, title, 20, True, NAVY, anchor="mm")

    # ---- primitives
    def text(self, x, y, s, size=12, bold=False, color="#1f2937", anchor="la"):
        self.d.text((x * S, y * S), s, font=font(size, bold), fill=color, anchor=anchor)

    def wrap(self, s, size, maxw, bold=False):
        f, out = font(size, bold), []
        for para in str(s).split("\n"):
            line = ""
            for word in para.split(" "):
                t = (line + " " + word).strip()
                if self.d.textlength(t, font=f) <= maxw * S:
                    line = t
                else:
                    out.append(line)
                    line = word
            out.append(line)
        return out

    def box(self, x, y, w, h, title, lines=None, color="teal", size=12, tsize=13):
        self.d.rounded_rectangle((x * S, y * S, (x + w) * S, (y + h) * S), radius=9 * S, fill=LIGHT[color], outline=DARK[color], width=2 * S)
        tl = self.wrap(title, tsize, w - 12, True)
        body = []
        for ln in (lines or []):
            body += self.wrap(ln, size, w - 14)
        total = len(tl) * (tsize + 4) + len(body) * (size + 3)
        cy = y + max(6, (h - total) / 2)
        for t in tl:
            self.text(x + w / 2, cy, t, tsize, True, DARK[color], "ma")
            cy += tsize + 4
        for t in body:
            self.text(x + w / 2, cy, t, size, False, "#374151", "ma")
            cy += size + 3
        return (x, y, w, h)

    def group(self, x, y, w, h, label, color="grey"):
        x0, y0, x1, y1 = x * S, y * S, (x + w) * S, (y + h) * S
        r = 12 * S
        # dashed rounded rect
        for seg in range(0, int(2 * (w + h) * S), 16 * S):
            pass
        self.d.rounded_rectangle((x0, y0, x1, y1), radius=r, outline=DARK[color], width=int(1.5 * S))
        self.text(x + 10, y + 6, label, 12, True, DARK[color])

    def diamond(self, cx, cy, w, h, label, color="orange", size=11):
        pts = [(cx * S, (cy - h / 2) * S), ((cx + w / 2) * S, cy * S), (cx * S, (cy + h / 2) * S), ((cx - w / 2) * S, cy * S)]
        self.d.polygon(pts, fill=LIGHT[color], outline=DARK[color])
        self.d.line(pts + [pts[0]], fill=DARK[color], width=2 * S)
        ls = self.wrap(label, size, w * 0.62)
        y = cy - len(ls) * (size + 3) / 2
        for t in ls:
            self.text(cx, y, t, size, True, DARK[color], "ma")
            y += size + 3

    def arrow(self, pts, label=None, color="#475569", dashed=False, lpos=0.5, loff=(0, -9), both=False, lsize=10):
        pts = [(px * S, py * S) for px, py in pts]
        for a, b in zip(pts, pts[1:]):
            if dashed:
                dx, dy = b[0] - a[0], b[1] - a[1]
                n = max(1, int(math.hypot(dx, dy) // (9 * S)))
                for i in range(0, n, 2):
                    p0 = (a[0] + dx * i / n, a[1] + dy * i / n)
                    p1 = (a[0] + dx * min(i + 1, n) / n, a[1] + dy * min(i + 1, n) / n)
                    self.d.line((p0, p1), fill=color, width=int(1.6 * S))
            else:
                self.d.line((a, b), fill=color, width=int(1.8 * S))
        self._head(pts[-2], pts[-1], color)
        if both:
            self._head(pts[1], pts[0], color)
        if label:
            # label near the middle of the longest segment
            segs = list(zip(pts, pts[1:]))
            a, b = max(segs, key=lambda s: math.hypot(s[1][0] - s[0][0], s[1][1] - s[0][1]))
            mx, my = (a[0] + (b[0] - a[0]) * lpos) / S + loff[0], (a[1] + (b[1] - a[1]) * lpos) / S + loff[1]
            tw = self.d.textlength(label, font=font(lsize)) / S
            self.d.rectangle(((mx - tw / 2 - 2) * S, (my - 1) * S, (mx + tw / 2 + 2) * S, (my + lsize + 3) * S), fill="white")
            self.text(mx, my, label, lsize, False, "#334155", "ma")

    def _head(self, a, b, color):
        ang = math.atan2(b[1] - a[1], b[0] - a[0])
        L, W = 11 * S, 5 * S
        p1 = (b[0] - L * math.cos(ang) + W * math.sin(ang), b[1] - L * math.sin(ang) - W * math.cos(ang))
        p2 = (b[0] - L * math.cos(ang) - W * math.sin(ang), b[1] - L * math.sin(ang) + W * math.cos(ang))
        self.d.polygon([b, p1, p2], fill=color)

    def save(self, name):
        path = os.path.join(OUT, name)
        self.img.save(path, optimize=True)
        print("wrote", path, self.img.size)
        return path


def center(r, side):
    x, y, w, h = r
    return {"l": (x, y + h / 2), "r": (x + w, y + h / 2), "t": (x + w / 2, y), "b": (x + w / 2, y + h)}[side]


# ====================================================================== 1. system architecture
def architecture():
    c = Canvas(1700, 900, "Autonomous FinOps Agent - system architecture")
    users = c.box(20, 70, 130, 520, "Users", ["Browser", "Admin or Viewer", "", "https://<your domain>"], "navy")
    # lane 1: web delivery
    c.text(190, 66, "WEB DELIVERY", 11, True, BLUE)
    r53 = c.box(190, 90, 160, 62, "Route 53", ["A / AAAA alias"], "blue", 10, 13)
    cf = c.box(400, 90, 160, 62, "CloudFront", ["ACM TLS 1.2+, OAC"], "blue", 10, 13)
    s3 = c.box(610, 90, 190, 62, "S3 site bucket", ["index.html, app.js, styles.css, config.json"], "blue", 10, 13)
    c.arrow([center(users, "r")[0:1] + (121,), (190, 121)])
    c.arrow([center(r53, "r"), center(cf, "l")])
    c.arrow([center(cf, "r"), center(s3, "l")])
    # lane 2: identity
    c.text(190, 196, "IDENTITY AND LOGIN AUDIT", 11, True, PURPLE)
    cog = c.box(190, 220, 160, 62, "Cognito user pool", ["Hosted UI + PKCE, group admins"], "purple", 10, 13)
    lg = c.box(400, 220, 160, 62, "Lambda login-audit", ["post-auth / post-confirm"], "purple", 10, 13)
    lt = c.box(610, 220, 190, 62, "DynamoDB login-history", ["who, when, IP, browser"], "purple", 10, 13)
    c.arrow([(150, 251), (190, 251)])
    c.arrow([center(cog, "r"), center(lg, "l")], "trigger", loff=(0, -14))
    c.arrow([center(lg, "r"), center(lt, "l")])
    # lane 3: api and agent
    c.text(190, 308, "API AND AGENT", 11, True, TEAL)
    apigw = c.box(190, 332, 160, 90, "API Gateway", ["HTTP API", "Cognito JWT authorizer"], "teal", 10, 13)
    api = c.box(380, 332, 190, 90, "Lambda finops-api", ["routes, admin check,", "dashboard, decisions"], "teal", 10, 13)
    wk = c.box(600, 332, 130, 90, "Lambda finops-worker", ["async chat jobs"], "teal", 10, 12)
    rt = c.box(760, 332, 290, 90, "AgentCore Runtime  finops_agent", ["Supervisor + 7 specialists", "(Cost, Anomaly, Waste, AI Cost,", "AI Waste, Governance, Tagging)"], "orange", 10, 13)
    gw = c.box(1080, 332, 130, 90, "AgentCore Gateway", ["MCP, IAM auth", "18 tools"], "orange", 10, 12)
    tl = c.box(1240, 332, 130, 90, "Lambda finops-tools", ["read-only data tools"], "orange", 10, 12)
    c.arrow([(150, 377), (190, 377)])
    c.arrow([center(apigw, "r"), center(api, "l")])
    c.arrow([center(api, "r"), center(wk, "l")], "async", loff=(0, -14))
    c.arrow([center(wk, "r"), center(rt, "l")])
    c.arrow([center(rt, "r"), center(gw, "l")])
    c.arrow([center(gw, "r"), center(tl, "l")])
    # data sources
    c.group(1400, 66, 280, 520, "Read-only data sources", "grey")
    for i, tx in enumerate(["Cost Explorer", "Compute Optimizer", "CloudWatch (Bedrock tokens)", "CloudTrail", "Resource Groups Tagging API", "EC2, RDS, SageMaker, Bedrock APIs", "Cost Optimization Hub (if enrolled)"]):
        c.box(1415, 96 + i * 68, 250, 50, tx, None, "grey", 10, 12)
    c.arrow([center(tl, "r"), (1400, 377)])
    # lane 4: models, memory, scheduler
    mem = c.box(760, 462, 130, 70, "AgentCore Memory", ["short-term turns,", "facts, preferences"], "orange", 10, 12)
    nova = c.box(910, 462, 140, 70, "Bedrock Nova", ["Lite, Pro (Micro reserved)"], "orange", 10, 12)
    c.arrow([(825, 422), (825, 462)])
    c.arrow([(980, 422), (980, 462)], "Converse", loff=(34, -2))
    sch = c.box(380, 462, 140, 70, "Lambda finops-scheduler", ["Scan now cycle"], "teal", 10, 12)
    ev = c.box(190, 462, 150, 70, "EventBridge rule", ["daily 06:00 UTC, DISABLED"], "grey", 10, 12)
    c.arrow([center(api, "b")[0:1] + (422,), (450, 462)], "Scan now", loff=(-36, 0))
    c.arrow([center(ev, "r"), center(sch, "l")], None, dashed=True)
    c.arrow([center(sch, "r"), (665, 497), (665, 422)], "digest + tag plan", lpos=0.3, loff=(0, 6))
    # lane 5: action path and state
    c.text(190, 560, "CONTROLLED ACTION PATH", 11, True, RED)
    ex = c.box(380, 590, 220, 80, "Lambda finops-executor", ["only identity that can change", "resources: tag finops-managed=true,", "never env=prod"], "red", 10, 12)
    sns = c.box(640, 590, 110, 80, "SNS topic", ["email notices"], "red", 10, 12)
    tg = c.box(380, 720, 370, 70, "Target resources", ["EBS volumes and snapshots, Elastic IPs, SageMaker notebooks/endpoints,", "tags (Resource Groups Tagging API)"], "red", 10, 12)
    c.arrow([(450, 532), (450, 590)], "execute L3", loff=(-38, 0))
    c.arrow([(545, 422), (545, 590)], "approve", loff=(30, 60))
    c.arrow([center(ex, "r"), center(sns, "l")])
    c.arrow([center(ex, "b"), center(tg, "t")])
    ddb = c.box(790, 590, 330, 80, "DynamoDB  finops-agent", ["recommendations, audit trail, settings, exceptions, jobs,", "caches, AI token log, tag plans.", "Used by api, worker, scheduler, executor, tools and runtime."], "green", 10, 12)
    c.text(790, 700, "Models: Amazon Nova Lite (planner, specialists), Nova Pro (answers, digest, Tagging Agent).", 11, False, "#374151")
    c.text(790, 720, "Tools reach AWS data only through AgentCore Gateway. No tool can execute a change.", 11, False, "#374151")
    c.text(790, 740, "Changes happen only in finops-executor, after policy checks and (L2) an admin approval.", 11, False, "#374151")
    c.save("01_architecture.png")


# ====================================================================== sequence helper
def sequence(name, title, actors, msgs, width=1700, step=46, notes=None):
    n = len(actors)
    top, h = 70, 70 + len(msgs) * step + 50
    c = Canvas(width, h + 40, title)
    gap = (width - 60) / n
    xs = [30 + gap * (i + 0.5) for i in range(n)]
    for i, (label, color) in enumerate(actors):
        c.box(xs[i] - gap / 2 + 10, top - 34, gap - 20, 44, label, None, color, 10, 12)
        c.d.line((xs[i] * S, (top + 10) * S, xs[i] * S, (h - 10) * S), fill="#cbd5e1", width=2 * S)
    y = top + 34
    for i, m in enumerate(msgs):
        a, b, text = m[0], m[1], m[2]
        dashed = len(m) > 3 and m[3] == "ret"
        color = "#7c3aed" if dashed else "#334155"
        if a == b:
            c.arrow([(xs[a], y), (xs[a] + 46, y), (xs[a] + 46, y + 16), (xs[a] + 6, y + 16)], None, color)
            c.text(xs[a] + 54, y + 1, f"{i + 1}. {text}", 10.5, False, "#111827")
        else:
            c.arrow([(xs[a], y), (xs[b], y)], None, color, dashed=dashed)
            mid = (xs[a] + xs[b]) / 2
            tw = c.d.textlength(f"{i + 1}. {text}", font=font(10.5)) / S
            c.d.rectangle(((mid - tw / 2 - 3) * S, (y - 17) * S, (mid + tw / 2 + 3) * S, (y - 2) * S), fill="white")
            c.text(mid, y - 17, f"{i + 1}. {text}", 10.5, False, "#111827", "ma")
        y += step
    c.save(name)


def chat_flow():
    actors = [("Browser", "navy"), ("API Gateway + finops-api", "teal"), ("finops-worker", "teal"), ("AgentCore Runtime", "orange"), ("Memory", "orange"), ("Gateway + finops-tools", "orange"), ("Bedrock Nova", "orange"), ("DynamoDB", "green")]
    m = [(0, 1, "POST /api/jobs {message} + JWT"), (1, 1, "verify JWT, quota, admin flag"), (1, 7, "put JOB item (QUEUED)"), (1, 2, "async Lambda invoke"), (1, 0, "202 {jobId}", "ret"),
         (2, 3, "InvokeAgentRuntime (owner, message, admin)"), (3, 4, "list_events + retrieve records"), (3, 6, "Planner (Nova Lite): pick specialists"),
         (3, 5, "specialist tool calls (MCP over SigV4)"), (5, 5, "call AWS read APIs (CE, CW, EC2...)"), (3, 6, "specialist reasoning (Lite or Pro)"), (3, 6, "Supervisor answer (Nova Pro)"),
         (3, 4, "create_event (turn)"), (3, 7, "token usage ADD, job steps"), (3, 2, "answer JSON", "ret"), (2, 7, "JOB = DONE + result"), (0, 1, "GET /api/jobs/{id} (poll every 2 s)"), (1, 0, "result", "ret")]
    sequence("02_chat_flow.png", "Chat request flow (Ask the agent)", actors, m)


def scan_flow():
    c = Canvas(1700, 900, "Scan cycle (admin clicks Scan now)")
    b1 = c.box(30, 80, 190, 62, "Scan now", ["POST /api/scan (admin)"], "navy")
    b2 = c.box(270, 80, 200, 62, "finops-scheduler", ["status RUNNING, audit row"], "teal")
    b3 = c.box(520, 80, 230, 62, "1. Detect (code, no model)", ["find_waste all regions, AI waste,", "Bedrock usage, Compute Optimizer"], "teal")
    b4 = c.box(800, 80, 230, 62, "2. Record", ["score, tier from policy table,", "exceptions, dedupe, close stale"], "teal")
    b5 = c.box(1080, 80, 250, 62, "3. Tagging summary", ["one L1 'Tag N resources' item", "closes itself at 100%"], "teal")
    b6 = c.box(1380, 80, 280, 62, "4. Agents write digest", ["Runtime action digest (Nova Pro)", "specialists in digest mode"], "orange")
    b7 = c.box(1380, 230, 280, 62, "5. Tagging Agent", ["only if tag gap and no open plan", "drafts one L2 apply-tags plan"], "orange")
    d1 = (1520, 380)
    c.diamond(d1[0], d1[1], 300, 100, "mode = autonomous_l3 and daily cap not reached?", "orange")
    b8 = c.box(1330, 480, 330, 70, "6. Executor (L3 only)", ["open L3 items in priority order; refuses if not tagged", "finops-managed=true or env=prod"], "red")
    b9 = c.box(900, 480, 330, 70, "7. Grace deletes", ["volumes whose grace date passed: re-check,", "snapshot completed, then delete"], "red")
    b10 = c.box(470, 480, 330, 70, "8. Verify", ["re-read AWS: expected state reached?", "set verified=true"], "red")
    b11 = c.box(40, 480, 330, 70, "9. Warm cache + finish", ["dashboard cache rebuilt,", "SCAN item DONE or ERROR, audit row"], "green")
    c.arrow([center(b1, "r"), center(b2, "l")])
    c.arrow([center(b2, "r"), center(b3, "l")])
    c.arrow([center(b3, "r"), center(b4, "l")])
    c.arrow([center(b4, "r"), center(b5, "l")])
    c.arrow([center(b5, "r"), center(b6, "l")])
    c.arrow([center(b6, "b"), center(b7, "t")])
    c.arrow([center(b7, "b"), (1520, 330)])
    c.arrow([(1520, 430), (1520, 480)], "yes", loff=(16, -4))
    c.arrow([(1370, 380), (1065, 380), (1065, 480)], "no: skip the executor", lpos=0.5, loff=(0, -14))
    c.arrow([center(b8, "l"), (1230, 515)], None)
    c.arrow([center(b9, "l"), center(b10, "r")])
    c.arrow([center(b10, "l"), center(b11, "r")])
    c.text(40, 620, "Notes", 13, True, NAVY)
    for i, t in enumerate(["The daily EventBridge rule exists but is DISABLED. Only admins start scans.", "Steps 1-3 and 6-9 are plain code; models write the digest and the tag plan only.",
                           "A partial scan (a region error) never closes existing findings.", "L2 and L1 items are never executed by a scan. L2 waits for an admin approval click."]):
        c.text(50, 650 + i * 22, "- " + t, 12)
    c.save("03_scan_cycle.png")


def tier_flow():
    c = Canvas(1700, 1020, "How a finding is classified (L1 / L2 / L3) and what happens next")
    f = c.box(30, 90, 200, 70, "Finding", ["from scan code or from an agent", "(save_recommendation)"], "navy")
    p = c.box(280, 90, 240, 70, "recs.save()", ["action name + resource + savings,", "confidence, risk, effort, quality risk"], "teal")
    n = c.diamond(670, 125, 230, 90, "action in NEVER list?", "red")
    blk = c.box(560, 200, 220, 56, "Refused (blocked by policy)", None, "red")
    x = c.diamond(920, 125, 230, 90, "resource in exceptions registry?", "orange")
    skp = c.box(810, 200, 220, 56, "Skipped", None, "grey")
    t = c.diamond(1180, 125, 250, 90, "action in ACTION_TIERS table?", "orange")
    c.arrow([center(f, "r"), center(p, "l")])
    c.arrow([center(p, "r"), (555, 125)])
    c.arrow([(670, 170), (670, 200)], "yes", loff=(14, -4))
    c.arrow([(785, 125), (805, 125)], "no", loff=(0, -14))
    c.arrow([(920, 170), (920, 200)], "yes", loff=(14, -4))
    c.arrow([(1035, 125), (1055, 125)], "no", loff=(0, -14))
    c.arrow([(1305, 125), (1360, 125)], "no", loff=(0, -14))
    l1 = c.box(1360, 85, 300, 80, "L1  Recommend only", ["no executor exists for the action", "(model routing, caching, commitments, rightsizing,", "Compute Optimizer, tag summary)"], "purple", 10.5)
    c.arrow([(1180, 170), (1180, 215)], "yes", loff=(14, -4))
    tier = c.box(1060, 225, 240, 70, "Tier from the table", ["L3 -> autonomous lane below", "L2 -> approval lane below"], "orange", 11)
    c.text(30, 330, "L1  Recommend only", 15, True, PURPLE)
    s1 = c.box(30, 360, 240, 70, "Open", ["item shown with evidence", "and scores"], "purple")
    s2 = c.box(310, 360, 240, 70, "Admin: 'I will do this'", ["status ACCEPTED, audit row", "nothing changes in AWS"], "purple")
    s3 = c.box(590, 360, 240, 70, "Team acts", ["in its own change process"], "purple")
    c.arrow([center(s1, "r"), center(s2, "l")])
    c.arrow([center(s2, "r"), center(s3, "l")])
    c.text(30, 470, "L2  One-click approval (delete_old_snapshot, delete_sagemaker_endpoint, apply_tags)", 15, True, BLUE)
    a1 = c.box(30, 500, 220, 70, "Open", ["waits on Recommendations"], "blue")
    a2 = c.box(290, 500, 240, 70, "Admin clicks Approve", ["API checks admins group, else 403", "status APPROVED"], "blue")
    a3 = c.box(570, 500, 260, 70, "Executor checks live state", ["not env=prod, tagged or tag granted,", "snapshot 90+ days, no AMI, plan valid"], "blue")
    a4 = c.box(870, 500, 220, 70, "Acts and logs", ["EXECUTED, SNS email,", "audit row"], "blue")
    a5 = c.box(1130, 500, 240, 70, "Verifier", ["re-reads AWS, sets verified"], "blue")
    c.arrow([center(a1, "r"), center(a2, "l")])
    c.arrow([center(a2, "r"), center(a3, "l")])
    c.arrow([center(a3, "r"), center(a4, "l")])
    c.arrow([center(a4, "r"), center(a5, "l")])
    c.arrow([center(a3, "b"), (700, 620), (140, 620), (140, 575)], "refused: back to Open with reason", lpos=0.5, loff=(0, 4))
    c.text(30, 660, "L3  Autonomous (gp2_to_gp3, delete_unattached_volume, release_eip, stop_sagemaker_notebook)", 15, True, TEAL)
    g1 = c.box(30, 690, 210, 70, "Open", ["during a scan"], "teal")
    g2 = c.diamond(380, 725, 250, 90, "autonomy on, under daily cap?", "orange", 10)
    g3 = c.box(540, 685, 260, 82, "Executor checks live state", ["tagged finops-managed=true (no self-tagging)", "and not env=prod; IAM re-checks"], "teal")
    g4 = c.box(850, 690, 260, 70, "Act", ["gp2->gp3 online, release EIP, stop notebook", "volume: snapshot + grace tag"], "teal")
    g5 = c.box(1160, 690, 240, 70, "GRACE (volumes)", ["delete after N days only if still", "unattached and backup complete"], "teal")
    g6 = c.box(1440, 690, 220, 70, "Verify + notify", ["verified, SNS email, audit"], "teal")
    c.arrow([center(g1, "r"), (255, 725)])
    c.arrow([(505, 725), (540, 725)], "yes", loff=(0, -14))
    c.arrow([center(g3, "r"), center(g4, "l")])
    c.arrow([center(g4, "r"), center(g5, "l")])
    c.arrow([center(g5, "r"), center(g6, "l")])
    stay = c.box(30, 810, 200, 50, "Stays Open", ["for a later scan or an admin"], "teal", 10, 12)
    c.arrow([(380, 770), (380, 835), (230, 835)], "no / refused", lpos=0.5, loff=(30, -14))
    c.text(30, 880, "Key rule: the tier comes from the ACTION_TIERS table in code (common.py). A model can suggest an action name but can never choose or raise a tier.", 12, True, NAVY)
    c.text(30, 906, "Anything not in the table is L1, so there is no code path that could execute it. The executor is a separate Lambda with its own role and tag conditions.", 12)
    c.text(30, 932, "Every decision, refusal and action is written to the audit trail (DynamoDB) and every executed item is re-read by the verifier.", 12)
    c.save("04_tier_flow.png")


def tagging_flow():
    actors = [("Admin / scan", "navy"), ("Tagging Agent (Nova Pro)", "orange"), ("Gateway + tools", "orange"), ("Tagging API", "grey"), ("DynamoDB", "green"), ("Executor", "red")]
    m = [(0, 1, "scan finds tag gap (or admin asks in chat)"), (1, 2, "get_tagging_candidates"), (2, 3, "get_resources (all types)", ), (3, 2, "resources + tags", "ret"), (2, 1, "groups: service, hint, evidence", "ret"),
         (1, 1, "choose values from evidence"), (1, 2, "propose_tag_plan(entries)"), (2, 2, "code evidence check: drop unverifiable values"), (2, 4, "store TAGPLAN, cancel old plan, create L2 item"),
         (0, 4, "admin reviews preview, clicks Approve"), (0, 5, "execute (via API, admin only)"), (5, 3, "re-read tags, add only missing keys"), (5, 3, "tag_resources (20 per call)"),
         (5, 4, "EXECUTED + doneArns, clear tag cache"), (5, 3, "verifier re-reads sample", "ret")]
    sequence("05_tagging_flow.png", "Tagging Agent flow", actors, m, 1500, 46)


def auth_flow():
    actors = [("Browser", "navy"), ("Cognito Hosted UI", "purple"), ("Post-auth Lambda", "purple"), ("Login-history table", "green"), ("API Gateway (JWT)", "teal"), ("finops-api", "teal")]
    m = [(0, 1, "Sign in or Create account (email + password)"), (1, 0, "email confirmation code (sign-up only)", "ret"), (0, 1, "authorization code + PKCE verifier"), (1, 2, "PostConfirmation / PostAuthentication trigger"),
         (2, 3, "put SIGN_UP_CONFIRMED / SIGN_IN row"), (1, 0, "tokens (id, access) via /oauth2/token", "ret"), (0, 4, "GET /api/me with access token"), (4, 5, "claims incl. cognito:groups"),
         (5, 0, "email, admin true/false -> Admin/Viewer badge", "ret"), (0, 4, "POST /api/session"), (5, 3, "put SESSION_START row (email, IP, browser)")]
    sequence("06_auth_flow.png", "Sign-in, role and login audit flow", actors, m, 1500, 46)


def deploy_flow():
    c = Canvas(1700, 520, "Build and deployment pipeline (python scripts/deploy.py)")
    xs = [30, 300, 570, 840, 1110, 1380]
    t = [("1. Build zips", ["pip install --platform manylinux2014_aarch64", "python 3.13, no Docker", "backend.zip + agent.zip, hashed names"], "teal"),
         ("2. Upload", ["s3://finops-agent-artifacts-<acct>", "created on first run"], "blue"),
         ("3. CloudFormation deploy", ["stack finops-agent", "CAPABILITY_IAM, params: zone, keys,", "domain, admin email"], "orange"),
         ("4. Read outputs", ["ApiUrl, Cognito domain, client id,", "site bucket, distribution id"], "purple"),
         ("5. Publish site", ["write config.json, upload", "index.html, app.js, styles.css", "no-cache headers"], "green"),
         ("6. Invalidate", ["CloudFront /* invalidation", "site live at the custom domain"], "red")]
    bxs = []
    for x, (tt, ls, col) in zip(xs, t):
        bxs.append(c.box(x, 90, 240, 120, tt, ls, col, 11))
    for a, b in zip(bxs, bxs[1:]):
        c.arrow([center(a, "r"), center(b, "l")])
    c.text(30, 260, "Order of resources created by the stack (CloudFormation resolves dependencies):", 13, True, NAVY)
    rows = ["Tables, topic, buckets  ->  Cognito pool, client, domain, group, admin user  ->  IAM roles  ->  Lambda functions and log groups",
            "AgentCore Memory, Gateway, Gateway target (17 tools), Runtime (code zip from S3)  ->  HTTP API, authorizer, routes, stage",
            "ACM certificate (DNS validation records in Route 53)  ->  CloudFront distribution + OAC  ->  bucket policy  ->  Route 53 A/AAAA aliases",
            "First deploy takes 10-15 minutes (certificate validation and CloudFront). Later code-only deploys take 1-3 minutes."]
    for i, r in enumerate(rows):
        c.text(40, 295 + i * 28, "- " + r, 12)
    c.text(30, 430, "Code-only changes: python scripts/deploy.py frontend (site only, seconds) or infra (zips + stack update).", 12, True)
    c.save("07_deploy_flow.png")


def security_diagram():
    c = Canvas(1700, 760, "Security boundaries and IAM roles")
    c.group(30, 60, 520, 330, "Identities that can only READ", "blue")
    c.box(50, 100, 230, 110, "ReadRole  (finops-api, finops-tools, finops-scheduler)", ["Cost Explorer, CloudWatch, CloudTrail,", "EC2/RDS/SageMaker describe, Tagging read,", "Compute Optimizer read, DynamoDB tables,", "invoke worker / executor / scheduler"], "blue", 10)
    c.box(300, 100, 230, 110, "RuntimeRole  (AgentCore Runtime)", ["Bedrock InvokeModel (Nova only),", "InvokeGateway, Memory events,", "DynamoDB Update/Put, logs"], "blue", 10)
    c.box(50, 230, 230, 80, "WorkerRole", ["InvokeAgentRuntime, DynamoDB update"], "blue", 10)
    c.box(300, 230, 230, 80, "GatewayRole / LoginRole", ["invoke tools Lambda / write login rows"], "blue", 10)
    c.group(590, 60, 520, 330, "The only identity that can CHANGE resources", "red")
    c.box(610, 100, 480, 140, "ExecutorRole  (finops-executor)", ["Allow modify / delete / release / stop ONLY where resource tag finops-managed = true", "Explicit DENY where resource tag env = prod or production", "Tag writes limited to the five required keys plus finops-* keys", "CreateSnapshot before volume delete, SNS publish, DynamoDB plan + audit", "DeleteItem only for the cache key CACHE#tagging2"], "red", 10.5)
    c.box(610, 260, 480, 110, "Why two locks", ["1. Code in executor.py refuses non-managed, prod, L1 and unapproved items.", "2. IAM refuses the same even if the code were wrong.", "The model has no tool that can reach the executor."], "red", 10.5)
    c.group(1150, 60, 520, 330, "Human controls", "purple")
    c.box(1170, 100, 480, 80, "Cognito group 'admins'", ["JWT claim cognito:groups checked in the API", "approve, reject, settings, exceptions, scan, login history"], "purple", 10.5)
    c.box(1170, 200, 480, 80, "Viewer (default for new sign-ups)", ["read dashboard, recommendations, AI spend, activity,", "ask the agent (cannot draft tag plans)"], "purple", 10.5)
    c.box(1170, 300, 480, 70, "Guardrails in settings", ["autonomy mode, daily cap, grace days, exceptions list"], "purple", 10.5)
    c.group(30, 420, 1640, 300, "Data handling", "grey")
    for i, (t, l) in enumerate([("Untrusted input", ["Tags, names and log text are cleaned (control characters, length)", "and every prompt says tool output is data, never instructions."]),
                                ("Secrets", ["No secrets in code. Gateway uses IAM (SigV4).", "Cognito PKCE has no client secret."]),
                                ("Audit", ["Append-only AUDIT rows (400 days), login history table,", "recommendation decisions with actor and time."]),
                                ("Privacy", ["Token log stores counts only, never prompts.", "Chat memory is per user (actor id = Cognito sub)."])]):
        c.box(50 + i * 405, 460, 380, 120, t, l, "grey", 11)
    c.text(50, 610, "Public surface: CloudFront (static files only) and API Gateway (every route requires a valid Cognito JWT; OPTIONS preflight answered without auth).", 12)
    c.text(50, 636, "No resource is placed in a VPC; all calls use AWS public service endpoints with IAM. Throttle: 10 requests/s, burst 20 on the HTTP API stage.", 12)
    c.save("08_security.png")


def datamodel():
    c = Canvas(1700, 600, "DynamoDB data model")
    c.box(30, 60, 800, 500, "Table finops-agent   (pk, sk; GSI gsi1 = g1pk, g1sk; TTL attribute ttl; PITR on)", [
        "REC#<id> / META        recommendation: title, category, tier, action, resourceId, region, monthlySavings, score, status, evidence, details   (g1pk=REC)",
        "AUDIT#<ts>#<n> / META  append-only trace: kind, actor, text, recId           (g1pk=AUDIT, ttl 400 days)",
        "EXC#<id> / META        exceptions registry: pattern, reason, createdBy       (g1pk=EXC)",
        "SETTINGS / META        mode, maxActionsPerDay, graceDays, requiredTags, tagDefaults",
        "SCAN / LATEST          last scan summary    DIGEST / LATEST   latest digest text",
        "JOB#<id> / META        chat job: owner, status, steps, result, error         (ttl 1 day)",
        "AIUSE#<date> / <feature>#<model>   calls, inTok, outTok counters (ttl 120 days)",
        "ACTIONS#<date> / META  autonomous actions executed today (daily cap)",
        "QUOTA#<sub> / <date>#chat   per-user daily chat counter",
        "TAGPLAN#<id> / META    items [{arn, tags}], doneArns, appliedAt              (ttl 90 days)",
        "CACHE#<key> / META     Cost Explorer and scan results, TTL 30-60 min"], "green", 11, 13)
    c.box(880, 60, 790, 220, "Table finops-agent-login-history   (userSub, sk; GSI gsi1 = g1pk, g1sk; PITR on)", [
        "userSub + sk = <timestamp>#<n>      g1pk = 'LOGIN', g1sk = timestamp",
        "event: SIGN_IN | SIGN_UP_CONFIRMED | PASSWORD_RESET | SESSION_START",
        "email, source (cognito-trigger or api), ip and userAgent (SESSION_START only), detail"], "purple", 11, 13)
    c.box(880, 310, 790, 250, "Recommendation status lifecycle", [
        "OPEN -> APPROVED -> EXECUTED (-> verified)",
        "OPEN -> APPROVED -> GRACE -> EXECUTED   (volume deletes)",
        "OPEN -> ACCEPTED (L1: a person will act)",
        "OPEN -> REJECTED | DISMISSED | CANCELLED (finding gone, replaced plan) | FAILED",
        "A refused or failed approval returns the item to OPEN with the reason."], "orange", 11, 13)
    c.save("09_datamodel.png")


if __name__ == "__main__":
    architecture()
    chat_flow()
    scan_flow()
    tier_flow()
    tagging_flow()
    auth_flow()
    deploy_flow()
    security_diagram()
    datamodel()
