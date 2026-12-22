"""Build (no Docker), upload and deploy the Autonomous FinOps Agent into ANY AWS account.

Nothing account specific is stored in the project. Everything comes from the AWS credentials you are using and from
the options below (or from deploy.config.json, see deploy.config.example.json).

Usage
  python scripts/deploy.py --domain finops.example.com --admin-email you@example.com
  python scripts/deploy.py frontend            # re-publish the site only (uses the saved settings)
  python scripts/deploy.py infra               # rebuild zips and update the stack

Options
  --domain             site host name, inside a public Route 53 hosted zone you own            (required first time)
  --admin-email        first administrator, receives the temporary password                  (required first time)
  --hosted-zone-id     zone id; if omitted the zone is found by walking up the domain name
  --app-name           prefix for all named resources, default finops-agent
  --stack-name         CloudFormation stack name, default = app name
  --region             must be us-east-1 (the CloudFront certificate is created in the stack region)
  --profile            AWS CLI / boto3 profile to use
  --daily-chat-limit   questions per user per day, default 100
  --gateway-name       only to keep the name of an existing AgentCore Gateway (names cannot change); normally leave unset
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

import boto3

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BUILD = os.path.join(ROOT, "build")
SETTINGS_FILE = os.path.join(BUILD, "deploy.settings.json")
CONFIG_FILE = os.path.join(ROOT, "deploy.config.json")
PY_VERSION, PIP_PLATFORM = "3.13", "manylinux2014_aarch64"   # Lambda / AgentCore arm64 build target
REQUIRED_REGION = "us-east-1"
INFERENCE_PREFIX = {"us": "us", "eu": "eu", "ap": "apac"}


def parse():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("steps", nargs="*", choices=["infra", "frontend"], help="default: both")
    for k in ("domain", "admin-email", "hosted-zone-id", "app-name", "stack-name", "region", "profile", "daily-chat-limit", "gateway-name"):
        ap.add_argument("--" + k)
    args = ap.parse_args()
    cfg = {}
    for path in (CONFIG_FILE, SETTINGS_FILE):          # config file < last run < command line
        if os.path.exists(path):
            cfg.update(json.load(open(path)))
    for k, v in vars(args).items():
        if k != "steps" and v is not None:
            cfg[k.replace("-", "_")] = v
    cfg.setdefault("app_name", "finops-agent")
    cfg.setdefault("daily_chat_limit", "100")
    return args.steps or ["infra", "frontend"], cfg


def run(cmd, **kw):
    print(">", " ".join(cmd) if isinstance(cmd, list) else cmd)
    subprocess.run(cmd, check=True, **kw)


def build_zip(name, src_dirs, requirements):
    out_dir = os.path.join(BUILD, name)
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir)
    run([sys.executable, "-m", "pip", "install", "-r", requirements, "--target", out_dir, "--platform", PIP_PLATFORM,
         "--python-version", PY_VERSION, "--implementation", "cp", "--only-binary=:all:", "--upgrade", "--quiet"])
    for src, dest in src_dirs:
        target = os.path.join(out_dir, dest) if dest else out_dir
        if os.path.isdir(src):
            shutil.copytree(src, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            shutil.copy(src, target)
    zpath = os.path.join(BUILD, f"{name}.zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for base, dirs, files in os.walk(out_dir):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in sorted(files):
                full = os.path.join(base, f)
                z.write(full, os.path.relpath(full, out_dir))
    h = hashlib.sha256(open(zpath, "rb").read()).hexdigest()[:12]
    key = f"{name}-{h}.zip"
    print(f"{name}.zip {os.path.getsize(zpath) / 1e6:.1f} MB -> {key}")
    return zpath, key


def find_zone(route53, domain, zone_id):
    if zone_id:
        z = route53.get_hosted_zone(Id=zone_id)["HostedZone"]
        return z["Id"].split("/")[-1], z["Name"]
    labels = domain.strip(".").split(".")
    for i in range(1, len(labels) - 1):
        cand = ".".join(labels[i:]) + "."
        for z in route53.list_hosted_zones_by_name(DNSName=cand, MaxItems="1")["HostedZones"]:
            if z["Name"] == cand and not z["Config"]["PrivateZone"]:
                return z["Id"].split("/")[-1], z["Name"]
    sys.exit(f"No public Route 53 hosted zone found for {domain}. Create one or pass --hosted-zone-id.")


def main():
    steps, cfg = parse()
    if "infra" in steps and not (cfg.get("domain") and cfg.get("admin_email")):
        sys.exit("--domain and --admin-email are required for the first deployment (see --help).")
    session = boto3.Session(profile_name=cfg.get("profile"), region_name=cfg.get("region"))
    region = session.region_name or os.environ.get("AWS_DEFAULT_REGION") or REQUIRED_REGION
    if region != REQUIRED_REGION:
        sys.exit(f"Region {region}: this template creates the CloudFront certificate in the stack region, so it must be {REQUIRED_REGION}.")
    cfg["region"] = region
    session = boto3.Session(profile_name=cfg.get("profile"), region_name=region)
    os.environ["AWS_DEFAULT_REGION"] = region
    if cfg.get("profile"):
        os.environ["AWS_PROFILE"] = cfg["profile"]
    account = session.client("sts").get_caller_identity()["Account"]
    app = cfg["app_name"]
    stack = cfg.get("stack_name") or app
    app_id = app.replace("-", "_")
    artifact_bucket = f"{app}-artifacts-{account}"
    cfn, s3 = session.client("cloudformation"), session.client("s3")
    print(f"Account {account}  region {region}  stack {stack}  app {app}")

    def outputs():
        st = cfn.describe_stacks(StackName=stack)["Stacks"][0]
        return {o["OutputKey"]: o["OutputValue"] for o in st.get("Outputs", [])}

    out = None
    if "infra" in steps:
        try:
            s3.head_bucket(Bucket=artifact_bucket)
        except Exception:
            s3.create_bucket(Bucket=artifact_bucket)
            s3.put_public_access_block(Bucket=artifact_bucket, PublicAccessBlockConfiguration={
                "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
            s3.put_bucket_encryption(Bucket=artifact_bucket, ServerSideEncryptionConfiguration={
                "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
        zone_id, zone_name = find_zone(session.client("route53"), cfg["domain"], cfg.get("hosted_zone_id"))
        if not cfg["domain"].strip(".").endswith(zone_name.strip(".")):
            sys.exit(f"{cfg['domain']} is not inside hosted zone {zone_name}")
        print(f"Hosted zone {zone_name} ({zone_id})")
        bz, bkey = build_zip("backend", [(os.path.join(ROOT, "backend", "app"), "app")], os.path.join(ROOT, "backend", "requirements.txt"))
        agent_dir = os.path.join(ROOT, "agent")
        az, akey = build_zip("agent", [(os.path.join(agent_dir, f), "") for f in os.listdir(agent_dir) if f.endswith(".py")],
                             os.path.join(agent_dir, "requirements.txt"))
        for z, k in ((bz, bkey), (az, akey)):
            s3.upload_file(z, artifact_bucket, k)
        prefix = INFERENCE_PREFIX.get(region.split("-")[0], "us")
        run(["aws", "cloudformation", "deploy", "--region", region, "--stack-name", stack,
             "--template-file", os.path.join(ROOT, "infra", "template.yaml"), "--capabilities", "CAPABILITY_IAM",
             "--no-fail-on-empty-changeset", "--parameter-overrides",
             f"DomainName={cfg['domain']}", f"HostedZoneId={zone_id}", f"AdminEmail={cfg['admin_email']}", f"AppName={app}", f"AppId={app_id}",
             f"InferencePrefix={prefix}", f"ArtifactBucket={artifact_bucket}", f"BackendKey={bkey}", f"AgentKey={akey}",
             f"DailyChatLimit={cfg['daily_chat_limit']}", f"GatewayName={cfg.get('gateway_name') or ''}"])
    out = outputs()
    os.makedirs(BUILD, exist_ok=True)
    json.dump({"domain": cfg.get("domain"), "admin_email": cfg.get("admin_email"), "hosted_zone_id": cfg.get("hosted_zone_id"), "app_name": app,
               "stack_name": stack, "region": region, "profile": cfg.get("profile"), "daily_chat_limit": cfg["daily_chat_limit"], "gateway_name": cfg.get("gateway_name")},
              open(SETTINGS_FILE, "w"), indent=1)
    if "frontend" in steps:
        fe = os.path.join(ROOT, "frontend")
        site_cfg = {"apiUrl": "",  # same origin: CloudFront sends /api/* to API Gateway
                    "directApiUrl": out["ApiUrl"], "cognitoDomain": out["CognitoDomain"], "clientId": out["UserPoolClientId"], "region": region, "account": account}
        cfg_path = os.path.join(BUILD, "config.json")
        json.dump(site_cfg, open(cfg_path, "w"), indent=1)
        site = f"s3://{out['SiteBucket']}"
        nocache = "no-cache, no-store, must-revalidate"
        for f, ctype in (("index.html", "text/html; charset=utf-8"), ("app.js", "application/javascript; charset=utf-8"), ("styles.css", "text/css; charset=utf-8")):
            run(["aws", "s3", "cp", os.path.join(fe, f), f"{site}/{f}", "--region", region, "--content-type", ctype, "--cache-control", nocache])
        run(["aws", "s3", "cp", cfg_path, f"{site}/config.json", "--region", region, "--content-type", "application/json", "--cache-control", nocache])
        session.client("cloudfront").create_invalidation(
            DistributionId=out["DistributionId"],
            InvalidationBatch={"Paths": {"Quantity": 1, "Items": ["/*"]}, "CallerReference": f"deploy-{time.time_ns()}"})
        print("Site:", out["SiteUrl"])
    json.dump(out, open(os.path.join(BUILD, "outputs.json"), "w"), indent=1)
    print(json.dumps(out, indent=1))
    if "infra" in steps:
        print("\nNext: confirm the SNS subscription email, then sign in with the temporary password Cognito emailed to", cfg["admin_email"])


if __name__ == "__main__":
    main()
