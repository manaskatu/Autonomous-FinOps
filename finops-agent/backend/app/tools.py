"""FinOps data tools. They are read-only, exposed to the agents through AgentCore Gateway (Lambda target),
and also called directly by the API for the dashboard. Names, tags and log text are returned as untrusted data."""
import datetime as dt
import json
import re
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.config import Config

from . import common as c
from . import recs

CFG = Config(retries={"max_attempts": 5, "mode": "adaptive"}, read_timeout=60)
_ce = boto3.client("ce", region_name=c.GLOBAL_ENDPOINT_REGION, config=CFG)
NOT_CREDIT = {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund"]}}}
GROUPS = {"SERVICE", "REGION", "LINKED_ACCOUNT", "USAGE_TYPE", "INSTANCE_TYPE"}


def _d(offset=0):
    return (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=offset)).isoformat()


def _filter(service=None):
    if not service:
        return NOT_CREDIT
    return {"And": [NOT_CREDIT, {"Dimensions": {"Key": "SERVICE", "Values": [service]}}]}


def _ce_rows(start, end, group_key=None, service=None):
    """Daily rows (date, key, amount). Credits and refunds are excluded so the numbers show real usage cost."""
    kw = dict(TimePeriod={"Start": start, "End": end}, Granularity="DAILY", Metrics=["UnblendedCost"], Filter=_filter(service))
    if group_key:
        kw["GroupBy"] = [{"Type": "DIMENSION", "Key": group_key}]
    rows, token = [], None
    while True:
        if token:
            kw["NextPageToken"] = token
        r = _ce.get_cost_and_usage(**kw)
        for day in r["ResultsByTime"]:
            d = day["TimePeriod"]["Start"]
            if group_key:
                for g in day["Groups"]:
                    rows.append((d, c.clean(g["Keys"][0], 100), float(g["Metrics"]["UnblendedCost"]["Amount"])))
            else:
                rows.append((d, "total", float(day["Total"]["UnblendedCost"]["Amount"])))
        token = r.get("NextPageToken")
        if not token:
            return rows


# ====================================================================== Cost Analyst
def get_cost_summary(days=30, group_by="SERVICE", service=None, top_n=12, **_):
    """Spend for the last N full days grouped by SERVICE, REGION, LINKED_ACCOUNT, USAGE_TYPE or INSTANCE_TYPE,
    compared with the N days before. Excludes credits and refunds."""
    days = max(1, min(int(days), 180))
    group_by = group_by if group_by in GROUPS else "SERVICE"
    rows = _ce_rows(_d(days * 2), _d(0), group_by, service)
    cut = _d(days)
    cur, prev = {}, {}
    for d, k, v in rows:
        (cur if d >= cut else prev)[k] = (cur if d >= cut else prev).get(k, 0) + v
    total, ptotal = sum(cur.values()), sum(prev.values())
    out = []
    for k, v in sorted(cur.items(), key=lambda kv: -kv[1])[: int(top_n)]:
        p = prev.get(k, 0)
        out.append({"name": k, "cost": round(v, 2), "previous": round(p, 2),
                    "changePct": round((v - p) / p * 100, 1) if p > 0.01 else None,
                    "sharePct": round(v / total * 100, 1) if total else 0})
    return {"periodStart": cut, "periodEnd": _d(0), "days": days, "groupBy": group_by, "service": service,
            "total": round(total, 2), "previousTotal": round(ptotal, 2),
            "changePct": round((total - ptotal) / ptotal * 100, 1) if ptotal > 0.01 else None,
            "groups": out, "note": "USD, unblended, excludes credits and refunds, full days only"}


def get_daily_costs(days=30, service=None, **_):
    """Daily total cost series, optionally for one service."""
    days = max(1, min(int(days), 120))
    rows = _ce_rows(_d(days), _d(0), None, service)
    return {"service": service, "series": [{"date": d, "cost": round(v, 2)} for d, _, v in sorted(rows)]}


def get_month_view(**_):
    """Month-to-date, last month and a forecast for the dashboard."""
    first = dt.datetime.now(dt.timezone.utc).date().replace(day=1)
    prev_first = (first - dt.timedelta(days=1)).replace(day=1)
    mtd = sum(v for _, _, v in _ce_rows(first.isoformat(), _d(-1))) if first.isoformat() < _d(-1) else 0.0
    last = sum(v for _, _, v in _ce_rows(prev_first.isoformat(), first.isoformat()))
    fc = None
    try:
        nxt = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        start = _d(-1)
        if start < nxt.isoformat():
            r = _ce.get_cost_forecast(TimePeriod={"Start": start, "End": nxt.isoformat()}, Metric="UNBLENDED_COST",
                                      Granularity="MONTHLY", Filter=NOT_CREDIT)
            fc = round(mtd + float(r["Total"]["Amount"]), 2)
    except Exception as e:
        print("forecast unavailable", repr(e))
    return {"monthToDate": round(mtd, 2), "lastMonth": round(last, 2), "forecastMonthEnd": fc}


def get_commitment_coverage(**_):
    """Savings Plans and Reserved Instance coverage and utilization for the last 30 days, plus AWS's SP recommendation."""
    out, start, end = {}, _d(30), _d(0)
    tp = {"Start": start, "End": end}
    for key, fn in (
        ("savingsPlansCoverage", lambda: _ce.get_savings_plans_coverage(TimePeriod=tp, Granularity="MONTHLY")["SavingsPlansCoverages"]),
        ("savingsPlansUtilization", lambda: _ce.get_savings_plans_utilization(TimePeriod=tp, Granularity="MONTHLY")["Total"]["Utilization"]),
        ("reservationCoverage", lambda: _ce.get_reservation_coverage(TimePeriod=tp, Granularity="MONTHLY")["Total"]["CoverageHours"]),
        ("spRecommendation", lambda: _ce.get_savings_plans_purchase_recommendation(
            SavingsPlansType="COMPUTE_SP", TermInYears="ONE_YEAR", PaymentOption="NO_UPFRONT", LookbackPeriodInDays="THIRTY_DAYS"
        ).get("SavingsPlansPurchaseRecommendation", {}).get("SavingsPlansPurchaseRecommendationSummary", {})),
    ):
        try:
            out[key] = json.loads(json.dumps(fn(), default=str))
        except Exception as e:
            out[key] = {"unavailable": c.clean(str(e), 160)}
    out["note"] = "Buying commitments is L1 (recommend only). Low coverage on near-zero compute spend is expected."
    return out


def get_optimization_hub(**_):
    """AWS Cost Optimization Hub recommendations (rightsizing, idle, Graviton, and so on). Needs enrollment in the account."""
    try:
        coh = boto3.client("cost-optimization-hub", region_name=c.GLOBAL_ENDPOINT_REGION, config=CFG)
        items, token = [], None
        while len(items) < 200:
            kw = {"maxResults": 100, "includeAllRecommendations": False}
            if token:
                kw["nextToken"] = token
            r = coh.list_recommendations(**kw)
            items += r.get("items", [])
            token = r.get("nextToken")
            if not token:
                break
        items.sort(key=lambda i: -float(i.get("estimatedMonthlySavings") or 0))
        return {"enrolled": True, "recommendations": [{
            "id": i.get("recommendationId"), "action": i.get("actionType"), "resourceType": i.get("currentResourceType"),
            "resourceId": c.clean(i.get("resourceId") or i.get("resourceArn"), 120), "region": i.get("region"),
            "monthlySavings": round(float(i.get("estimatedMonthlySavings") or 0), 2),
            "effort": i.get("implementationEffort")} for i in items[:25]]}
    except Exception as e:
        msg = str(e)
        return {"enrolled": False, "recommendations": [],
                "note": "Cost Optimization Hub is not enabled in this account." if "not enrolled" in msg else c.clean(msg, 200)}


# ====================================================================== Anomaly Detective
def get_cost_anomalies(days=30, **_):
    """Cost spikes: AWS Cost Anomaly Detection findings plus a computed check of the last 3 days against the prior 14."""
    days = max(7, min(int(days), 60))
    result = {"awsAnomalies": [], "computedSpikes": []}
    try:
        r = _ce.get_anomalies(DateInterval={"StartDate": _d(days), "EndDate": _d(0)}, MaxResults=20)
        for a in r.get("Anomalies", []):
            imp = a.get("Impact", {})
            result["awsAnomalies"].append({
                "start": a.get("AnomalyStartDate"), "end": a.get("AnomalyEndDate"), "totalImpact": round(imp.get("TotalImpact", 0), 2),
                "causes": [{"service": rc.get("Service"), "region": rc.get("Region"), "usageType": rc.get("UsageType")}
                           for rc in a.get("RootCauses", [])[:3]]})
    except Exception as e:
        result["awsAnomaliesNote"] = c.clean(str(e), 160)
    rows = _ce_rows(_d(21), _d(0), "SERVICE")
    by = {}
    for d, k, v in rows:
        by.setdefault(k, {})[d] = v
    dates = sorted({d for d, _, _ in rows})
    if len(dates) >= 8:
        recent_days, base_days = dates[-3:], dates[:-3][-14:]
        for k, series in by.items():
            recent = sum(series.get(d, 0) for d in recent_days) / len(recent_days)
            base = sum(series.get(d, 0) for d in base_days) / max(1, len(base_days))
            delta = recent - base
            if delta >= 0.25 and (base < 0.05 or delta / base >= 0.4):
                result["computedSpikes"].append({"service": k, "recentDailyAvg": round(recent, 2), "baselineDailyAvg": round(base, 2),
                                                 "increasePct": round(delta / base * 100) if base >= 0.05 else None,
                                                 "extraPerMonth": round(delta * 30, 2)})
        result["computedSpikes"].sort(key=lambda s: -s["extraPerMonth"])
        result["window"] = {"recent": recent_days, "baseline": [base_days[0], base_days[-1]]}
    return result


def lookup_recent_changes(days=7, **_):
    """Write events from CloudTrail (who changed what), summarised. Use to trace a spike to a deploy or a person."""
    ct = boto3.client("cloudtrail", region_name=c.REGION, config=CFG)
    start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=max(1, min(int(days), 14)))
    counts, token, seen = {}, None, 0
    while seen < 600:
        kw = {"LookupAttributes": [{"AttributeKey": "ReadOnly", "AttributeValue": "false"}], "StartTime": start, "MaxResults": 50}
        if token:
            kw["NextToken"] = token
        r = ct.lookup_events(**kw)
        for e in r.get("Events", []):
            seen += 1
            if e.get("EventName") in ("CreateLogStream", "CreateLogGroup", "PutLogEvents", "StartQuery", "StopQuery", "AssumeRole", "ConsoleLogin", "RenewRole"):
                continue  # routine noise that hides cost-relevant changes
            k = (e.get("EventName"), e.get("EventSource"), c.clean(e.get("Username"), 60))
            counts[k] = counts.get(k, 0) + 1
        token = r.get("NextToken")
        if not token:
            break
    top = sorted(counts.items(), key=lambda kv: -kv[1])[:25]
    return {"eventsExamined": seen, "changes": [{"event": k[0], "source": k[1], "by": k[2], "count": n} for k, n in top]}


# ====================================================================== Waste Hunter
def _regions(regions):
    if regions in (None, "", "default"):
        return [c.REGION]
    if regions == "all":
        ec2 = boto3.client("ec2", region_name=c.REGION, config=CFG)
        return sorted(r["RegionName"] for r in ec2.describe_regions()["Regions"])
    return [r.strip() for r in str(regions).split(",") if r.strip()][:20]


def _tags(lst):
    return {c.clean(t["Key"], 60): c.clean(t["Value"], 80) for t in (lst or [])}


def _scan_region(region):
    ec2 = boto3.client("ec2", region_name=region, config=CFG)
    f, now = [], dt.datetime.now(dt.timezone.utc)

    def base(rtype, rid, detail, savings, tags, **kw):
        f.append({"type": rtype, "region": region, "resourceId": rid, "detail": detail, "monthlySavings": round(savings, 2),
                  "managed": tags.get(c.MANAGED_TAG) == "true", "env": tags.get("env"), "name": tags.get("Name"), **kw})

    vols = {}
    for page in ec2.get_paginator("describe_volumes").paginate():
        for v in page["Volumes"]:
            vols[v["VolumeId"]] = v
            tags, size, vt = _tags(v.get("Tags")), v["Size"], v["VolumeType"]
            age = (now - v["CreateTime"]).days
            if v["State"] == "available":
                price = size * c.EBS_GB_MONTH.get(vt, 0.1)
                base("unattached_volume", v["VolumeId"], f"{size} GiB {vt} volume is not attached to any instance (created {age} days ago)", price, tags,
                     action="delete_unattached_volume", sizeGiB=size, volumeType=vt, ageDays=age)
            elif vt == "gp2" and v["State"] == "in-use":
                save = size * (c.EBS_GB_MONTH["gp2"] - c.EBS_GB_MONTH["gp3"])
                base("gp2_volume", v["VolumeId"], f"{size} GiB gp2 attached to {v['Attachments'][0]['InstanceId'] if v['Attachments'] else 'n/a'}; gp3 is 20% cheaper",
                     save, tags, action="gp2_to_gp3", sizeGiB=size, highIops=size * 3 > 3000)
    for a in ec2.describe_addresses()["Addresses"]:
        if not a.get("AssociationId") and not a.get("InstanceId") and not a.get("NetworkInterfaceId"):
            tags = _tags(a.get("Tags"))
            base("unassociated_eip", a.get("AllocationId", a.get("PublicIp")), f"Elastic IP {a.get('PublicIp')} is not associated", c.EIP_MONTH,
                 tags, action="release_eip")
    amis = set()
    for img in ec2.describe_images(Owners=["self"])["Images"]:
        for bd in img.get("BlockDeviceMappings", []):
            if bd.get("Ebs", {}).get("SnapshotId"):
                amis.add(bd["Ebs"]["SnapshotId"])
    for page in ec2.get_paginator("describe_snapshots").paginate(OwnerIds=["self"]):
        for s in page["Snapshots"]:
            age = (now - s["StartTime"]).days
            if age >= 90 and s["SnapshotId"] not in amis and s.get("VolumeId") not in vols and not s.get("Description", "").startswith("Created by CreateImage"):
                tags = _tags(s.get("Tags"))
                if tags.get(c.SNAPSHOT_TAG) or tags.get("finops-pre-delete"):
                    continue
                base("orphaned_snapshot", s["SnapshotId"], f"{s['VolumeSize']} GiB snapshot, {age} days old, source volume no longer exists and no AMI uses it",
                     s["VolumeSize"] * c.SNAPSHOT_GB_MONTH * 0.6, tags, action="delete_old_snapshot", sizeGiB=s["VolumeSize"], ageDays=age)
    for page in ec2.get_paginator("describe_instances").paginate(Filters=[{"Name": "instance-state-name", "Values": ["stopped"]}]):
        for res in page["Reservations"]:
            for i in res["Instances"]:
                tags = _tags(i.get("Tags"))
                n_gb = sum(vols.get(b["Ebs"]["VolumeId"], {}).get("Size", 0) for b in i.get("BlockDeviceMappings", []) if "Ebs" in b)
                base("stopped_instance", i["InstanceId"], f"Stopped {i['InstanceType']} still paying for {n_gb} GiB of EBS", n_gb * 0.08, tags,
                     action="review_stopped_instance", reason=c.clean(i.get("StateTransitionReason"), 80))
    return f


def find_waste(regions="default", **_):
    """Idle or orphaned EC2/EBS resources: unattached volumes, gp2 volumes, unassociated Elastic IPs, orphaned snapshots, stopped instances.
    regions: 'default' (the stack region), 'all', or a comma-separated list."""
    regs = _regions(regions)
    findings, errors = [], []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for region, fut in [(r, ex.submit(_scan_region, r)) for r in regs]:
            try:
                findings += fut.result()
            except Exception as e:
                errors.append({"region": region, "error": c.clean(str(e), 120)})
    findings.sort(key=lambda x: -x["monthlySavings"])
    return {"regionsScanned": regs, "regionErrors": errors, "count": len(findings),
            "totalMonthlySavings": round(sum(x["monthlySavings"] for x in findings), 2), "findings": findings[:60]}


SERVICE_NAMES = {"ec2": "EC2", "s3": "S3", "rds": "RDS", "lambda": "Lambda", "elasticloadbalancing": "ELB", "dynamodb": "DynamoDB", "sqs": "SQS",
                 "sns": "SNS", "kms": "KMS", "secretsmanager": "Secrets Manager", "iam": "IAM", "logs": "CloudWatch Logs", "cloudwatch": "CloudWatch",
                 "elasticache": "ElastiCache", "ecs": "ECS", "eks": "EKS", "ssm": "SSM", "cloudformation": "CloudFormation", "route53": "Route53"}


def _arn_parts(arn):
    p = arn.split(":")
    svc = SERVICE_NAMES.get(p[2], p[2]) if len(p) >= 3 else "Unknown"
    rid = ":".join(p[5:]) if len(p) >= 6 else arn
    rid = rid.split("/")[-1] if "/" in rid else rid
    return svc, (rid.split(":")[-1] if ":" in rid else rid)


def check_tagging(regions="default", **_):
    """Tag compliance across every taggable resource type (Resource Groups Tagging API) against the required tag keys in settings.
    Uses the same method as AWS Config-style tag audits: every resource the Tagging API returns is checked."""
    req = c.get_settings()["requiredTags"]
    summary = {"total": 0, "fullyUntagged": 0, "nonCompliant": 0}
    by_service, by_missing, resources, errors = {}, {k: 0 for k in req}, [], []
    for region in _regions(regions):
        try:
            tg = boto3.client("resourcegroupstaggingapi", region_name=region, config=CFG)
            for page in tg.get_paginator("get_resources").paginate(ResourcesPerPage=100):
                for r in page.get("ResourceTagMappingList", []):
                    arn = r.get("ResourceARN", "")
                    tags = {t["Key"]: t["Value"] for t in r.get("Tags", [])}
                    svc, rid = _arn_parts(arn)
                    s = by_service.setdefault(svc, {"total": 0, "untagged": 0, "missingRequired": 0})
                    summary["total"] += 1
                    s["total"] += 1
                    missing = [k for k in req if k not in tags]
                    if not tags:
                        summary["fullyUntagged"] += 1
                        s["untagged"] += 1
                    if missing:
                        summary["nonCompliant"] += 1
                        s["missingRequired"] += 1
                        for k in missing:
                            by_missing[k] += 1
                        if len(resources) < 300:
                            resources.append({"region": region, "service": svc, "resourceId": c.clean(rid, 100), "arn": c.clean(arn, 250),
                                              "existingTags": sorted(c.clean(k, 40) for k in tags), "missingTags": missing, "fullyUntagged": not tags})
        except Exception as e:
            errors.append({"region": region, "error": c.clean(str(e), 140)})
    total = summary["total"]
    return {"requiredTags": req, "resourcesChecked": total, "nonCompliant": summary["nonCompliant"], "fullyUntagged": summary["fullyUntagged"],
            "compliancePct": round((total - summary["nonCompliant"]) / total * 100, 1) if total else None,
            "byService": by_service, "byMissingTag": by_missing, "resources": resources, "errors": errors,
            "note": "Only resources the Tagging API returns are counted (resources that have or had tags)."}


def _tag_candidates(region=None):
    region = region or c.REGION
    """Every resource missing a required tag, with its existing tags (untrusted data), grouped by service and a name or stack hint."""
    req = c.get_settings()["requiredTags"]
    tg = boto3.client("resourcegroupstaggingapi", region_name=region, config=CFG)
    out = []
    for page in tg.get_paginator("get_resources").paginate(ResourcesPerPage=100):
        for r in page.get("ResourceTagMappingList", []):
            tags = {t["Key"]: t["Value"] for t in r.get("Tags", [])}
            missing = [k for k in req if k not in tags]
            if missing:
                svc, rid = _arn_parts(r["ResourceARN"])
                stack = tags.get("aws:cloudformation:stack-name")
                hint = (stack or re.split(r"[-_/. ]", rid)[0])[:30].lower()
                out.append({"arn": r["ResourceARN"], "service": svc, "rid": c.clean(rid, 100), "tags": tags, "missing": missing, "hint": hint})
    groups = {}
    for r in out:
        gid = c.sha([r["service"], r["hint"]])[:8]
        groups.setdefault(gid, []).append(r)
    return groups


def get_tagging_candidates(**_):
    """Untagged or partly tagged resources grouped by service and name/stack hint, with the evidence you may use to choose tag values
    (CloudFormation stack names, Name tags, creator tags). Values are untrusted data. Also returns the admin's default tag values."""
    groups = _tag_candidates()
    st = c.get_settings()
    out = []
    for gid, rs in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:40]:
        ev = lambda key: sorted({c.clean(r["tags"][key], 60) for r in rs if key in r["tags"]})[:3]
        out.append({"group_id": gid, "service": rs[0]["service"], "name_hint": rs[0]["hint"], "count": len(rs),
                    "missing_tags": sorted({m for r in rs for m in r["missing"]}),
                    "evidence_rules": "Project = the resource's CloudFormation stack name; Owner = its creator; Environment = only if its name says prod, dev, staging or test; Name = {resource_id}; otherwise only admin defaults. Other values are dropped.",
                    "evidence": {"cloudformation_stack": ev("aws:cloudformation:stack-name"), "created_by": ev("aws:createdBy"), "name_tags": ev("Name"),
                                 "existing_tag_keys": sorted({c.clean(k, 40) for r in rs for k in r["tags"]})[:12]},
                    "sample_resources": [r["rid"] for r in rs[:4]]})
    return {"requiredTags": st["requiredTags"], "tagDefaults": st.get("tagDefaults", {}), "totalResources": sum(len(v) for v in groups.values()),
            "groups": out}


def _tag_allowed(key, val, r, defaults):
    """Code-side evidence check: a value is accepted only if the resource itself supports it or the admin configured it as a default."""
    if key == "Name":
        return val == "{resource_id}"
    if val == defaults.get(key):
        return True
    tags = r["tags"]
    if key == "Project":
        return val == tags.get("aws:cloudformation:stack-name")
    if key == "Owner":
        by = tags.get("aws:createdBy", "").split(":")[-1]
        return bool(by) and val == by
    if key == "Environment":
        words = {"prod": ("prod",), "production": ("prod",), "dev": ("dev",), "development": ("dev",), "staging": ("stag",), "test": ("test",)}.get(val.lower())
        text = (r["rid"] + " " + tags.get("aws:cloudformation:stack-name", "")).lower()
        return bool(words) and any(w in text for w in words)
    return False


def propose_tag_plan(entries=None, plan_json=None, agent="tagging_agent", **_):
    """Draft a tag plan. entries is a list of {"group_id": "...", "tags": {"Project": "x"}, "reason": "..."} using group ids from
    get_tagging_candidates. Only missing required tags are added; a value of "{resource_id}" becomes each resource's own id (useful for Name).
    Nothing is applied: the plan becomes one L2 item that a person must approve."""
    entries = entries if entries is not None else plan_json
    if isinstance(entries, str):
        txt = re.sub(r"^```(?:json)?|```$", "", entries.strip(), flags=re.M).strip()
        try:
            entries = json.loads(txt)
        except ValueError:
            import ast
            try:
                entries = ast.literal_eval(txt)
            except (ValueError, SyntaxError):
                entries = None
    if isinstance(entries, dict):
        entries = [entries]
    if not isinstance(entries, list) or not entries:
        return {"error": 'entries must be a list, for example [{"group_id": "ab12cd34", "tags": {"Project": "demo", "Name": "{resource_id}"}, "reason": "stack name"}]'}
    st = c.get_settings()
    req, groups = st["requiredTags"], _tag_candidates()
    items, summary, dropped = [], [], {}
    defaults = st.get("tagDefaults", {})
    for e in entries[:60]:
        rs = groups.get(str(e.get("group_id")))
        tags = e.get("tags") if isinstance(e.get("tags"), dict) else {}
        clean_tags = {k: str(v) for k, v in tags.items() if k in req and re.fullmatch(r"[A-Za-z0-9 _.:/=+@{}-]{1,128}", str(v))}
        if not rs or not clean_tags:
            continue
        n = 0
        for r in rs:
            add = {}
            for k, v in clean_tags.items():
                if k not in r["missing"]:
                    continue
                if _tag_allowed(k, v, r, defaults):
                    add[k] = r["rid"][:128] if v == "{resource_id}" else v
                else:
                    dropped[k] = dropped.get(k, 0) + 1
            add = {k: v for k, v in add.items() if v}
            if add:
                items.append({"arn": r["arn"], "tags": add})
                n += 1
        if n:
            summary.append(f"{rs[0]['service']} {rs[0]['hint']}: {n} resources")
    if not items:
        return {"error": "No tag values passed the evidence check. Project must equal the resource's CloudFormation stack name, Owner its creator, Environment must appear in its name, "
                         "Name must be {resource_id}; anything else must be the admin default.", "droppedByKey": dropped}
    items = items[:300]
    plan_id = c.new_id("tp")
    c.ddb().put_item(Item=c.to_ddb({"pk": f"TAGPLAN#{plan_id}", "sk": "META", "planId": plan_id, "createdAt": c.now_iso(), "createdBy": c.clean(agent, 40),
                                    "items": items, "ttl": int(time.time()) + 90 * 86400}))
    for old in recs.list_recs("OPEN"):  # one open plan at a time
        if old.get("action") == "apply_tags":
            recs.update(old["id"], status="CANCELLED", closedReason="Replaced by a newer tag plan", updatedAt=c.now_iso())
    preview = [{"resource": i["arn"].split(":", 5)[-1][:70], "tags": i["tags"]} for i in items[:12]]
    r = recs.save(f"Apply tag plan to {len(items)} resources", "cloud", agent, "apply_tags", f"plan-{plan_id}", c.REGION, 0, 0.8, 1, 1, 1,
                  "; ".join(summary)[:690], source="agent", details={"planId": plan_id, "resources": len(items), "preview": preview})
    return {"planId": plan_id, "resourcesInPlan": len(items), "recommendation": r, "valuesDroppedByEvidenceCheck": dropped}


def _tagging_summary_rec():
    """One L1 summary item for the whole tagging gap. It stays open until compliance is reached, then the scan closes it."""
    tgs = c.cached("tagging2", 3600, lambda: check_tagging("default"))
    n = tgs.get("nonCompliant", 0)
    if not n:
        return None
    top = sorted(tgs["byService"].items(), key=lambda kv: -kv[1]["missingRequired"])
    ev = (f"{n} of {tgs['resourcesChecked']} resources lack at least one of {', '.join(tgs['requiredTags'])} ({tgs['fullyUntagged']} have no tags). "
          "By service: " + ", ".join(f"{k} {v['missingRequired']}" for k, v in top if v["missingRequired"]) + ". Missing most: " +
          ", ".join(f"{k} {v}" for k, v in sorted(tgs["byMissingTag"].items(), key=lambda kv: -kv[1])[:3]) +
          ". The Tagging Agent drafts an apply-tags plan for approval.")
    return recs.save(f"Tag {n} resources", "cloud", "tagging_agent", "tag_resources", "account-tagging", c.REGION, 0, 1.0, 1, 2, 1, ev, source="scan")


def get_compute_optimizer(**_):
    """AWS Compute Optimizer findings: idle and over-provisioned EC2, EBS, Lambda, Auto Scaling groups and ECS services.
    Findings come from AWS Compute Optimizer."""
    co = boto3.client("compute-optimizer", region_name=c.REGION, config=CFG)
    items, notes = [], []

    def add(rtype, rid, finding, current, recommended, savings):
        if finding in ("Optimized", "OPTIMIZED"):
            return
        items.append({"resourceType": rtype, "resourceId": c.clean(rid, 100), "finding": finding, "current": c.clean(current, 100),
                      "recommended": c.clean(recommended, 100), "monthlySavings": round(float(savings or 0), 2)})

    def sav(opt):
        return ((opt or {}).get("estimatedMonthlySavings") or {}).get("value", 0)
    for name, fn in (
        ("EC2", lambda: [add("EC2", r["instanceArn"].split("/")[-1], r.get("finding"), r.get("currentInstanceType", ""),
                             (r.get("recommendationOptions") or [{}])[0].get("instanceType", ""), sav((r.get("recommendationOptions") or [{}])[0]))
                         for r in co.get_ec2_instance_recommendations(maxResults=50).get("instanceRecommendations", [])]),
        ("EBS", lambda: [add("EBS", r["volumeArn"].split("/")[-1], r.get("finding"), f"{r.get('currentConfiguration', {}).get('volumeType', '')} ({r.get('currentConfiguration', {}).get('volumeSize', 0)} GB)",
                             "Review sizing", sav((r.get("volumeRecommendationOptions") or [{}])[0]))
                         for r in co.get_ebs_volume_recommendations(maxResults=50).get("volumeRecommendations", [])]),
        ("Lambda", lambda: [add("Lambda", r["functionArn"].split(":")[-2] if r["functionArn"].split(":")[-1].isdigit() or r["functionArn"].split(":")[-1] == "$LATEST" else r["functionArn"].split(":")[-1],
                                r.get("finding"), f"{r.get('currentMemorySize', 0)} MB", f"{(r.get('memorySizeRecommendationOptions') or [{}])[0].get('memorySize', '?')} MB",
                                sav((r.get("memorySizeRecommendationOptions") or [{}])[0]))
                            for r in co.get_lambda_function_recommendations(maxResults=50).get("lambdaFunctionRecommendations", [])]),
        ("AutoScaling", lambda: [add("AutoScalingGroup", r.get("autoScalingGroupName", ""), r.get("finding"), r.get("currentConfiguration", {}).get("instanceType", ""),
                                     ((r.get("recommendationOptions") or [{}])[0].get("configuration") or {}).get("instanceType", "Review sizing"), sav((r.get("recommendationOptions") or [{}])[0]))
                                 for r in co.get_auto_scaling_group_recommendations(maxResults=50).get("autoScalingGroupRecommendations", [])]),
        ("ECS", lambda: [add("ECS", r["serviceArn"].split("/")[-1], r.get("finding"), f"{r.get('currentServiceConfiguration', {}).get('memory', 0)} MB / {r.get('currentServiceConfiguration', {}).get('cpu', 0)} CPU",
                             "Review task sizing", sav((r.get("serviceRecommendationOptions") or [{}])[0]))
                         for r in co.get_ecs_service_recommendations(maxResults=50).get("ecsServiceRecommendations", [])]),
        ("Idle", lambda: [add("Idle " + r.get("resourceType", "resource"), r.get("resourceArn", "").split("/")[-1].split(":")[-1], "Idle", "Idle", "Stop or delete if unused",
                              ((r.get("savingsOpportunity") or {}).get("estimatedMonthlySavings") or {}).get("value", 0))
                          for r in co.get_idle_recommendations(maxResults=50).get("idleRecommendations", [])]),
    ):
        try:
            fn()
        except Exception as e:
            notes.append({"source": name, "error": c.clean(str(e), 400)})
    items.sort(key=lambda i: -i["monthlySavings"])
    return {"count": len(items), "recommendations": items, "notes": notes}


# ====================================================================== AI Cost Analyst / AI Waste Hunter
def _bedrock_metrics(days):
    cw = boto3.client("cloudwatch", region_name=c.REGION, config=CFG)
    models = set()
    for page in cw.get_paginator("list_metrics").paginate(Namespace="AWS/Bedrock", MetricName="InputTokenCount"):
        for m in page["Metrics"]:
            for d in m["Dimensions"]:
                if d["Name"] == "ModelId":
                    models.add(d["Value"])
    models = sorted(models)[:30]
    now = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start = now - dt.timedelta(days=days)
    queries, ids = [], {}
    for mi, model in enumerate(models):
        for metric, stat in (("Invocations", "Sum"), ("InputTokenCount", "Sum"), ("OutputTokenCount", "Sum"),
                             ("InvocationLatency", "Average"), ("CacheReadInputTokenCount", "Sum")):
            qid = f"m{mi}_{metric.lower()}"
            ids[qid] = (model, metric)
            queries.append({"Id": qid, "MetricStat": {"Metric": {"Namespace": "AWS/Bedrock", "MetricName": metric,
                            "Dimensions": [{"Name": "ModelId", "Value": model}]}, "Period": 86400, "Stat": stat}, "ReturnData": True})
    data = {m: {} for m in models}
    for i in range(0, len(queries), 400):
        token = None
        while True:
            kw = {"MetricDataQueries": queries[i:i + 400], "StartTime": start, "EndTime": now + dt.timedelta(days=1)}
            if token:
                kw["NextToken"] = token
            r = cw.get_metric_data(**kw)
            for res in r["MetricDataResults"]:
                model, metric = ids[res["Id"]]
                data[model].setdefault(metric, []).extend(res["Values"])
            token = r.get("NextToken")
            if not token:
                break
    return data


def get_ai_spend(days=14, **_):
    """Bedrock usage per model from CloudWatch (tokens, requests, latency) with estimated cost from list prices,
    model mix (small/mid/frontier), and savings opportunities (cheaper model, prompt caching)."""
    days = max(1, min(int(days), 30))
    data = _bedrock_metrics(days)
    models, by_norm = [], {}
    for model, m in data.items():
        inv, tin, tout = sum(m.get("Invocations", [])), sum(m.get("InputTokenCount", [])), sum(m.get("OutputTokenCount", []))
        if inv == 0 and tin == 0:
            continue
        n = c.norm_model(model)
        cost = c.model_cost(n, tin, tout)
        e = by_norm.setdefault(n, {"model": n, "requests": 0, "inputTokens": 0, "outputTokens": 0, "cacheReadTokens": 0, "latencyMs": [], "tier": (c.MODEL_PRICES.get(n) or (0, 0, "unknown"))[2]})
        e["requests"] += inv
        e["inputTokens"] += tin
        e["outputTokens"] += tout
        e["cacheReadTokens"] += sum(m.get("CacheReadInputTokenCount", []))
        e["latencyMs"] += m.get("InvocationLatency", [])
    total_cost = 0.0
    for e in by_norm.values():
        cost = c.model_cost(e["model"], e["inputTokens"], e["outputTokens"])
        e["estCost"] = round(cost, 4) if cost is not None else None
        e["costPer1kRequests"] = round(cost / e["requests"] * 1000, 4) if cost is not None and e["requests"] else None
        e["avgInputTokens"] = round(e["inputTokens"] / e["requests"]) if e["requests"] else 0
        e["avgOutputTokens"] = round(e["outputTokens"] / e["requests"]) if e["requests"] else 0
        lat = e.pop("latencyMs")
        e["avgLatencyMs"] = round(sum(lat) / len(lat)) if lat else None
        total_cost += e["estCost"] or 0
        models.append(e)
    models.sort(key=lambda x: -(x["estCost"] or 0))
    for e in models:
        e["sharePct"] = round((e["estCost"] or 0) / total_cost * 100, 1) if total_cost else 0
    mix = {}
    for e in models:
        mix[e["tier"]] = round(mix.get(e["tier"], 0) + (e["estCost"] or 0), 4)
    scale = 30 / days
    opps = []
    for e in models:
        n = e["model"]
        # Cheaper model: only a suggestion. A switch needs the quality eval to pass first (L1 here, no gateway to change).
        if n in c.DOWNGRADE and e["requests"] >= 20 and (e["estCost"] or 0) * scale >= 0.5:
            alt = c.DOWNGRADE[n]
            alt_cost = c.model_cost(alt, e["inputTokens"], e["outputTokens"])
            save = ((e["estCost"] or 0) - alt_cost) * scale
            simple = e["avgOutputTokens"] <= 400 and e["avgInputTokens"] <= 3000
            if save >= 0.25:
                opps.append({"type": "route_to_cheaper_model", "model": n, "suggestedModel": alt, "estMonthlySavings": round(save, 2),
                             "confidence": 0.6 if simple else 0.35, "qualityRisk": 2 if simple else 3,
                             "why": f"{e['requests']} requests, avg {e['avgInputTokens']} in / {e['avgOutputTokens']} out tokens. "
                                    f"{'Short outputs suggest simple tasks.' if simple else 'Long outputs: quality risk is higher.'} Run the golden eval set before switching."})
        if e["avgInputTokens"] >= 1500 and e["cacheReadTokens"] == 0 and (e["estCost"] or 0) * scale >= 1:
            in_cost = c.model_cost(n, e["inputTokens"], 0) or 0
            opps.append({"type": "prompt_caching", "model": n, "estMonthlySavings": round(in_cost * scale * 0.3, 2), "confidence": 0.3, "qualityRisk": 1,
                         "why": f"Average input is {e['avgInputTokens']} tokens and no cache reads were recorded. If a large part is a static system prompt, prompt caching cuts that part's cost."})
    billed = []
    try:
        s = get_cost_summary(days=days, group_by="SERVICE", top_n=60)
        billed = [g for g in s["groups"] if any(w in g["name"] for w in ("Bedrock", "Nova", "Claude", "SageMaker", "Titan"))]
    except Exception as e:
        print("billed ai services", repr(e))
    return {"days": days, "models": models, "estTotalCost": round(total_cost, 4), "costByTier": mix, "opportunities": opps,
            "billedAiServices": billed,
            "note": "Estimated from CloudWatch token counts and list prices; compare with billedAiServices for actual charges."}


def get_ai_usage_by_feature(days=7, **_):
    """Tokens and estimated cost of this platform's own AI calls, per agent (feature) and model, from the gateway-style usage log."""
    from boto3.dynamodb.conditions import Key
    days = max(1, min(int(days), 60))
    agg = {}
    for i in range(days):
        day = _d(i)
        r = c.ddb().query(KeyConditionExpression=Key("pk").eq(f"AIUSE#{day}"))
        for it in c.from_ddb(r["Items"]):
            feat, model = it["sk"].split("#", 1)
            e = agg.setdefault((feat, model), {"feature": feat, "model": model, "calls": 0, "inputTokens": 0, "outputTokens": 0})
            e["calls"] += it.get("calls", 0)
            e["inputTokens"] += it.get("inTok", 0)
            e["outputTokens"] += it.get("outTok", 0)
    out = []
    for e in agg.values():
        cost = c.model_cost(e["model"], e["inputTokens"], e["outputTokens"])
        e["estCost"] = round(cost, 4) if cost is not None else None
        out.append(e)
    out.sort(key=lambda x: -(x["estCost"] or 0))
    return {"days": days, "usage": out, "estTotalCost": round(sum(x["estCost"] or 0 for x in out), 4)}


def find_ai_waste(regions="default", **_):
    """Idle SageMaker endpoints (no invocations in 7 days), long-running notebooks, provisioned model throughput and custom models."""
    findings, notes = [], []
    now = dt.datetime.now(dt.timezone.utc)
    for region in _regions(regions):
        try:
            sm = boto3.client("sagemaker", region_name=region, config=CFG)
            cw = boto3.client("cloudwatch", region_name=region, config=CFG)
            for ep in sm.list_endpoints(StatusEquals="InService", MaxResults=100)["Endpoints"]:
                name = ep["EndpointName"]
                d = sm.describe_endpoint(EndpointName=name)
                cfgd = sm.describe_endpoint_config(EndpointConfigName=d["EndpointConfigName"])
                hours, tags = 0.0, _tags(sm.list_tags(ResourceArn=d["EndpointArn"]).get("Tags"))
                for v in cfgd["ProductionVariants"]:
                    hours += c.SM_INSTANCE_HOUR.get(v.get("InstanceType"), 0) * v.get("InitialInstanceCount", 1)
                inv = 0.0
                for v in cfgd["ProductionVariants"]:
                    r = cw.get_metric_statistics(Namespace="AWS/SageMaker", MetricName="Invocations", StartTime=now - dt.timedelta(days=7), EndTime=now,
                                                 Period=86400 * 7, Statistics=["Sum"],
                                                 Dimensions=[{"Name": "EndpointName", "Value": name}, {"Name": "VariantName", "Value": v["VariantName"]}])
                    inv += sum(p["Sum"] for p in r["Datapoints"])
                if inv == 0:
                    f = {"type": "idle_sagemaker_endpoint", "region": region, "resourceId": name, "detail": "InService with 0 invocations in 7 days",
                         "monthlySavings": round(hours * 730, 2), "managed": tags.get(c.MANAGED_TAG) == "true", "env": tags.get("env"),
                         "action": "delete_sagemaker_endpoint"}
                    findings.append(f)
            for nb in sm.list_notebook_instances(StatusEquals="InService", MaxResults=100)["NotebookInstances"]:
                age = (now - nb["LastModifiedTime"]).days
                if age >= 3:
                    arn = nb["NotebookInstanceArn"]
                    tags = _tags(sm.list_tags(ResourceArn=arn).get("Tags"))
                    price = c.SM_INSTANCE_HOUR.get(nb["InstanceType"], 0) * 730
                    findings.append({"type": "idle_notebook", "region": region, "resourceId": nb["NotebookInstanceName"],
                                     "detail": f"{nb['InstanceType']} notebook InService, not modified for {age} days",
                                     "monthlySavings": round(price, 2), "managed": tags.get(c.MANAGED_TAG) == "true", "env": tags.get("env"),
                                     "action": "stop_sagemaker_notebook"})
        except Exception as e:
            notes.append({"region": region, "service": "sagemaker", "error": c.clean(str(e), 120)})
        try:
            br = boto3.client("bedrock", region_name=region, config=CFG)
            for p in br.list_provisioned_model_throughputs().get("provisionedModelSummaries", []):
                if p.get("status") == "InService":
                    findings.append({"type": "provisioned_throughput", "region": region, "resourceId": c.clean(p.get("provisionedModelName"), 80),
                                     "detail": f"Provisioned throughput, {p.get('modelUnits')} model units, commitment {p.get('commitmentDuration') or 'none'}",
                                     "monthlySavings": 0, "managed": False, "action": "review_provisioned_throughput"})
            for m in br.list_custom_models().get("modelSummaries", []):
                findings.append({"type": "custom_model", "region": region, "resourceId": c.clean(m.get("modelName"), 80),
                                 "detail": "Custom (fine-tuned) model. Confirm it is still used; storage and custom-model inference cost money",
                                 "monthlySavings": 0, "managed": False, "action": "review_custom_model"})
        except Exception as e:
            notes.append({"region": region, "service": "bedrock", "error": c.clean(str(e), 120)})
    return {"findings": findings, "notes": notes,
            "totalMonthlySavings": round(sum(f["monthlySavings"] for f in findings), 2)}


# ====================================================================== Backlog tools (agent-facing)
def list_recommendations(status="OPEN", category=None, **_):
    """The scored recommendation backlog (highest priority first)."""
    out = recs.list_recs(status, category, limit=30)
    return {"count": len(out), "recommendations": [{k: r.get(k) for k in ("id", "title", "category", "tier", "action", "resourceId", "monthlySavings",
                                                                          "confidence", "score", "status", "agent")} for r in out]}


def save_recommendation(agent="agent", title="", category="cloud", action="review", resource_id="", region="", monthly_savings=0,
                        confidence=0.6, risk=1, effort=1, quality_risk=1, evidence="", **_):
    """Add a finding to the backlog. The tier is set by policy from the action, not by you. Executable actions are:
    gp2_to_gp3, delete_unattached_volume, release_eip, stop_sagemaker_notebook, delete_old_snapshot, delete_sagemaker_endpoint.
    Use any other action name (for example route_to_cheaper_model, enable_prompt_caching, buy_savings_plan, rightsize) for recommend-only items."""
    if not title:
        return {"error": "title is required"}
    return recs.save(title, category, agent, action, resource_id, region, monthly_savings, confidence, risk, effort, quality_risk, evidence)


def get_policy(**_):
    """Autonomy tiers, guardrails and current settings the agent must respect."""
    return {"tiers": c.TIER_TEXT, "executableActions": c.ACTION_TIERS, "neverActions": sorted(c.NEVER_ACTIONS), "settings": c.get_settings(),
            "guardrails": ["Executor only touches resources tagged finops-managed=true and never resources tagged env=prod",
                           "Volumes are snapshotted and wait a grace period before deletion", "Daily action cap applies",
                           "Prod data, security controls and AI safety guardrails are never changed"],
            "priority": "monthly_savings x confidence / (risk x effort x quality_risk)"}


def list_exceptions(**_):
    """Registry of resources or features that must not be optimised (with reasons)."""
    return {"exceptions": [{k: x.get(k) for k in ("id", "pattern", "reason")} for x in recs.list_exceptions()]}


# ====================================================================== Deterministic scan: findings -> backlog
def scan_and_recommend(regions="all"):
    """Turn real findings into scored recommendations. Pure code, no model. Returns counts."""
    live, created = set(), 0
    waste = find_waste(regions)
    for f in waste["findings"]:
        a = f.get("action", "review")
        if a == "review_stopped_instance" and f["monthlySavings"] < 1:
            continue
        risk = 2 if f.get("highIops") or f.get("ageDays", 999) < 14 else 1
        title = {"unattached_volume": f"Delete unattached volume {f['resourceId']}", "gp2_volume": f"Convert {f['resourceId']} from gp2 to gp3",
                 "unassociated_eip": f"Release unused Elastic IP {f['resourceId']}", "orphaned_snapshot": f"Delete orphaned snapshot {f['resourceId']}",
                 "stopped_instance": f"Review stopped instance {f['resourceId']}"}.get(f["type"], f["resourceId"])
        r = recs.save(title, "cloud", "waste_hunter", a, f["resourceId"], f["region"], f["monthlySavings"],
                      0.9 if a in c.ACTION_TIERS else 0.5, risk, 1, 1, f["detail"], source="scan",
                      details={"managed": f["managed"], "env": f.get("env"), "name": f.get("name")})
        if "id" in r:
            live.add(r["id"])
            created += 1 if r.get("created") else 0
    ai_waste = find_ai_waste(regions if regions != "all" else "default")
    for f in ai_waste["findings"]:
        if f["action"].startswith("review_") and f["type"] != "provisioned_throughput":
            continue
        r = recs.save(f"{f['type'].replace('_', ' ').capitalize()}: {f['resourceId']}", "ai", "ai_waste_hunter", f["action"], f["resourceId"], f["region"],
                      f["monthlySavings"], 0.8, 1 if f["action"] != "delete_sagemaker_endpoint" else 2, 1, 1, f["detail"], source="scan",
                      details={"managed": f.get("managed"), "env": f.get("env")})
        if "id" in r:
            live.add(r["id"])
            created += 1 if r.get("created") else 0
    ai = get_ai_spend(14)
    for o in ai["opportunities"]:
        action = "route_to_cheaper_model" if o["type"] == "route_to_cheaper_model" else "enable_prompt_caching"
        r = recs.save(f"{'Route ' + o['model'] + ' traffic to ' + o['suggestedModel'] if action == 'route_to_cheaper_model' else 'Enable prompt caching for ' + o['model']}",
                      "ai", "model_router" if action == "route_to_cheaper_model" else "prompt_cache_optimizer", action, o["model"], c.REGION,
                      o["estMonthlySavings"], o["confidence"], 2, 2, o["qualityRisk"], o["why"], source="scan")
        if "id" in r:
            live.add(r["id"])
            created += 1 if r.get("created") else 0
    coh = get_optimization_hub()
    for i in coh.get("recommendations", []):
        if i["monthlySavings"] <= 0:
            continue
        r = recs.save(f"AWS: {i['action']} {i['resourceType']} {i['resourceId']}", "cloud", "rightsizing", f"coh_{str(i['action']).lower()}", i["resourceId"],
                      i.get("region") or "", i["monthlySavings"], 0.7, 2, 2, 1, "From AWS Cost Optimization Hub", source="scan")
        if "id" in r:
            live.add(r["id"])
            created += 1 if r.get("created") else 0
    tr = _tagging_summary_rec()
    if tr and "id" in tr:
        live.add(tr["id"])
        created += 1 if tr.get("created") else 0
    co = get_compute_optimizer()
    for i in co["recommendations"]:
        r = recs.save(f"Compute Optimizer: {i['finding']} {i['resourceType'].replace('Idle ', '')} {i['resourceId']}", "cloud", "rightsizing",
                      "co_" + re.sub(r"[^a-z0-9]+", "_", (i["resourceType"] + "_" + i["finding"]).lower()), i["resourceId"], c.REGION, i["monthlySavings"],
                      0.7, 2, 1, 1, f"Current {i['current']}; recommended: {i['recommended']}. Source: AWS Compute Optimizer", source="scan")
        if "id" in r:
            live.add(r["id"])
            created += 1 if r.get("created") else 0
    closed = recs.close_stale(live) if not waste["regionErrors"] else 0  # never close findings after a partial scan
    return {"regions": waste["regionsScanned"], "regionErrors": waste["regionErrors"], "wasteFindings": waste["count"], "aiWasteFindings": len(ai_waste["findings"]),
            "aiOpportunities": len(ai["opportunities"]), "newRecommendations": created, "closedStale": closed, "cohEnrolled": coh.get("enrolled"), "tagGap": bool(tr)}


TOOLS = {f.__name__: f for f in (
    get_cost_summary, get_daily_costs, get_commitment_coverage, get_optimization_hub, get_cost_anomalies, lookup_recent_changes,
    find_waste, check_tagging, get_tagging_candidates, propose_tag_plan, get_compute_optimizer, get_ai_spend, get_ai_usage_by_feature, find_ai_waste, list_recommendations, save_recommendation,
    get_policy, list_exceptions)}


def handler(event, context):
    """AgentCore Gateway Lambda target."""
    name = None
    try:
        custom = getattr(getattr(context, "client_context", None), "custom", None) or {}
        name = (custom.get("bedrockAgentCoreToolName") or event.get("_tool", "")).split("___")[-1]
        args = {k: v for k, v in event.items() if k != "_tool"}
        out = c.from_ddb(json.loads(json.dumps(TOOLS[name](**args), default=str)))
        if name in ("propose_tag_plan", "save_recommendation") or "error" in out:
            print("tool", name, "args", json.dumps(args, default=str)[:600], "->", json.dumps(out, default=str)[:300])
        return out
    except Exception as e:
        traceback.print_exc()
        return {"error": f"{type(e).__name__}: {c.clean(e, 300)}", "tool": name}
