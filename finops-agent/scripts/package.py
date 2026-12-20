"""Builds the portable build zip and checks that it contains no account specific values.

Usage:  python scripts/package.py [--forbid TEXT ...]
Output: dist/finops-agent-<version>.zip and dist/finops-agent-<version>.zip.sha256

The check fails (and no zip is written) when a file contains a 12-digit number, an e-mail address that is not example.com/org,
a Cognito user pool id or CloudFront/API ids, a Windows user path, a hosted zone id, or any text given with --forbid
(use it for your own account id, domain and e-mail).
"""
import argparse
import hashlib
import os
import re
import sys
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
VERSION = open(os.path.join(ROOT, "VERSION")).read().strip()
INCLUDE_FILES = ["README.md", "DEPLOYMENT.md", "VERSION", ".gitignore", "deploy.config.example.json", "docs/diagrams.py"]
INCLUDE_DIRS = ["infra", "scripts", "backend", "agent", "frontend", "docs/img"]
SKIP_PARTS = {"__pycache__", "build", "dist", "node_modules", ".git"}
TEXT_EXT = {".py", ".yaml", ".yml", ".js", ".html", ".css", ".md", ".json", ".txt", ".gitignore"}
ALLOWED_CONSTANTS = {"Z2FDTNDATAQYW2"}          # CloudFront alias hosted zone id (an AWS constant)
CHECKS = [
    ("12-digit number (AWS account id?)", re.compile(r"(?<![\d.])\d{12}(?![\d.])")),
    ("e-mail address", re.compile(r"[A-Za-z0-9._%+-]+@(?!example\.(com|org)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("Cognito user pool id", re.compile(r"\b[a-z]{2}-[a-z]+-\d_[A-Za-z0-9]{9}\b")),
    ("API Gateway / execute-api host", re.compile(r"[a-z0-9]{10}\.execute-api\.")),
    ("Windows user path", re.compile(r"[A-Za-z]:\\Users\\", re.I)),
    ("Route 53 hosted zone id", re.compile(r"\bZ[0-9A-Z]{12,20}\b")),
    ("access key id", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
]


def files():
    for rel in INCLUDE_FILES:
        p = os.path.join(ROOT, rel)
        if os.path.exists(p):
            yield rel
    for d in INCLUDE_DIRS:
        for base, dirs, fs in os.walk(os.path.join(ROOT, d)):
            dirs[:] = [x for x in dirs if x not in SKIP_PARTS]
            for f in sorted(fs):
                if f.endswith((".pyc", ".docx", ".zip")) or f in ("tokens.json", "outputs.json"):
                    continue
                yield os.path.relpath(os.path.join(base, f), ROOT).replace("\\", "/")


def scan(rels, forbid):
    problems = []
    for rel in rels:
        if os.path.splitext(rel)[1].lower() not in TEXT_EXT and not rel.endswith(".gitignore"):
            continue
        text = open(os.path.join(ROOT, rel), encoding="utf-8", errors="replace").read()
        for label, rx in CHECKS:
            for m in rx.finditer(text):
                if m.group(0) in ALLOWED_CONSTANTS:
                    continue
                line = text.count("\n", 0, m.start()) + 1
                problems.append(f"{rel}:{line}: {label}: {m.group(0)}")
        for word in forbid:
            if word.lower() in text.lower():
                problems.append(f"{rel}: contains forbidden text '{word}'")
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--forbid", nargs="*", default=[], help="extra strings that must not appear (your account id, domain, e-mail)")
    a = ap.parse_args()
    rels = sorted(set(files()))
    # syntax check of what ships
    import ast
    for rel in rels:
        if rel.endswith(".py"):
            ast.parse(open(os.path.join(ROOT, rel), encoding="utf-8").read(), rel)
    problems = scan(rels, a.forbid)
    if problems:
        print("Hard-coded values found:")
        print("\n".join("  " + p for p in problems))
        sys.exit(1)
    os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
    out = os.path.join(ROOT, "dist", f"finops-agent-{VERSION}.zip")
    top = f"finops-agent-{VERSION}/"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in rels:
            z.write(os.path.join(ROOT, rel), top + rel)
    sha = hashlib.sha256(open(out, "rb").read()).hexdigest()
    open(out + ".sha256", "w").write(f"{sha}  {os.path.basename(out)}\n")
    print(f"{len(rels)} files -> {out} ({os.path.getsize(out) / 1024:.0f} KB)\nsha256 {sha}\nNo hard-coded values found.")


if __name__ == "__main__":
    main()
