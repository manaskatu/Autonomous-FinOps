"""Remove the Autonomous FinOps Agent from the account you are signed in to.

Usage:  python scripts/teardown.py [--yes] [--app-name finops-agent] [--stack-name NAME] [--profile P] [--keep-artifacts]
Settings from the last deploy (build/deploy.settings.json) are used when options are omitted.

What it does (in order)
  1. empties the site bucket,
  2. deletes the CloudFormation stack and waits (15 to 25 minutes because of CloudFront),
  3. deletes the build artifact bucket created by deploy.py,
  4. deletes the ACM DNS validation record left in Route 53 and the CloudWatch log groups AgentCore created outside the stack.
It does NOT undo actions the agent already took (deleted volumes, tags added by approved plans); see DEPLOYMENT.md.
"""
import argparse
import json
import os
import sys

import boto3

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SETTINGS_FILE = os.path.join(ROOT, "build", "deploy.settings.json")


def empty_bucket(s3res, name):
    b = s3res.Bucket(name)
    b.object_versions.delete()
    b.objects.all().delete()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for k in ("app-name", "stack-name", "region", "profile"):
        ap.add_argument("--" + k)
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    ap.add_argument("--keep-artifacts", action="store_true", help="keep the build artifact bucket")
    a = ap.parse_args()
    cfg = json.load(open(SETTINGS_FILE)) if os.path.exists(SETTINGS_FILE) else {}
    for k, v in vars(a).items():
        if v is not None and k not in ("yes", "keep_artifacts"):
            cfg[k] = v
    app = cfg.get("app_name") or cfg.get("app-name") or "finops-agent"
    stack = cfg.get("stack_name") or cfg.get("stack-name") or app
    session = boto3.Session(profile_name=cfg.get("profile"), region_name=cfg.get("region"))
    region = session.region_name
    account = session.client("sts").get_caller_identity()["Account"]
    print(f"This will DELETE stack '{stack}' (app '{app}') in account {account}, region {region}, and its data.")
    if not a.yes and input("Type the stack name to continue: ").strip() != stack:
        sys.exit("Cancelled.")
    cfn, s3res = session.client("cloudformation"), session.resource("s3")
    try:
        out = {o["OutputKey"]: o["OutputValue"] for o in cfn.describe_stacks(StackName=stack)["Stacks"][0].get("Outputs", [])}
    except Exception as e:
        sys.exit(f"Stack not found: {e}")
    if out.get("SiteBucket"):
        print("Emptying", out["SiteBucket"])
        empty_bucket(s3res, out["SiteBucket"])
    print("Deleting stack (this takes a while)...")
    cfn.delete_stack(StackName=stack)
    cfn.get_waiter("stack_delete_complete").wait(StackName=stack, WaiterConfig={"Delay": 30, "MaxAttempts": 80})
    print("Stack deleted.")
    bucket = f"{app}-artifacts-{account}"
    if not a.keep_artifacts:
        try:
            empty_bucket(s3res, bucket)
            s3res.Bucket(bucket).delete()
            print("Deleted bucket", bucket)
        except Exception as e:
            print("Artifact bucket not deleted:", e)
    domain = (out.get("SiteUrl") or "").replace("https://", "").strip("/")
    if domain:   # ACM leaves its DNS validation record behind after the certificate is deleted
        r53 = session.client("route53")
        labels = domain.split(".")
        zone = None
        for i in range(1, len(labels) - 1):
            cand = ".".join(labels[i:]) + "."
            zs = r53.list_hosted_zones_by_name(DNSName=cand, MaxItems="1")["HostedZones"]
            if zs and zs[0]["Name"] == cand and not zs[0]["Config"]["PrivateZone"]:
                zone = zs[0]["Id"].split("/")[-1]
                break
        if zone:
            recs = r53.list_resource_record_sets(HostedZoneId=zone)["ResourceRecordSets"]
            stale = [r for r in recs if r["Type"] == "CNAME" and r["Name"].startswith("_") and r["Name"].rstrip(".").endswith(domain)
                     and any(v["Value"].rstrip(".").endswith("acm-validations.aws") for v in r.get("ResourceRecords", []))]
            for r in stale:
                r53.change_resource_record_sets(HostedZoneId=zone, ChangeBatch={"Changes": [{"Action": "DELETE", "ResourceRecordSet": r}]})
                print("Deleted validation record", r["Name"])
    logs = session.client("logs")
    for prefix in (f"/aws/bedrock-agentcore/runtimes/{app.replace('-', '_')}",):
        for page in logs.get_paginator("describe_log_groups").paginate(logGroupNamePrefix=prefix):
            for g in page["logGroups"]:
                logs.delete_log_group(logGroupName=g["logGroupName"])
                print("Deleted log group", g["logGroupName"])
    print("Done. Check for leftovers with the commands in DEPLOYMENT.md (section 'Tear down').")


if __name__ == "__main__":
    main()
