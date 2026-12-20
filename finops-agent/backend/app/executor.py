"""Executor and Verifier. Separate Lambda with its own tightly scoped IAM role.

Rules enforced here in code and again by IAM:
- only resources tagged finops-managed=true (a person can grant the tag when approving an L2/L3 item)
- never resources tagged env=prod
- L1 items have no executor at all
- volumes are snapshotted and wait out a grace period before deletion
- autonomous (L3) runs obey the daily action cap and the settings mode
"""
import datetime as dt
import json
import time
import traceback

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from . import common as c
from . import recs

CFG = Config(retries={"max_attempts": 4, "mode": "adaptive"})


def _ec2(region):
    return boto3.client("ec2", region_name=region, config=CFG)


def _sm(region):
    return boto3.client("sagemaker", region_name=region, config=CFG)


class Refused(Exception):
    pass


def _tags_dict(lst):
    return {t["Key"]: t["Value"] for t in (lst or [])}


def _inspect(action, rid, region):
    """Return (current_state_dict, tags, tag_fn) for the target, read fresh from AWS."""
    if action in ("gp2_to_gp3", "delete_unattached_volume"):
        v = _ec2(region).describe_volumes(VolumeIds=[rid])["Volumes"][0]
        return v, _tags_dict(v.get("Tags")), lambda t: _ec2(region).create_tags(Resources=[rid], Tags=t)
    if action == "release_eip":
        a = _ec2(region).describe_addresses(AllocationIds=[rid])["Addresses"][0]
        return a, _tags_dict(a.get("Tags")), lambda t: _ec2(region).create_tags(Resources=[rid], Tags=t)
    if action == "delete_old_snapshot":
        s = _ec2(region).describe_snapshots(SnapshotIds=[rid])["Snapshots"][0]
        return s, _tags_dict(s.get("Tags")), lambda t: _ec2(region).create_tags(Resources=[rid], Tags=t)
    if action == "stop_sagemaker_notebook":
        n = _sm(region).describe_notebook_instance(NotebookInstanceName=rid)
        return n, _tags_dict(_sm(region).list_tags(ResourceArn=n["NotebookInstanceArn"])["Tags"]), \
            lambda t: _sm(region).add_tags(ResourceArn=n["NotebookInstanceArn"], Tags=t)
    if action == "delete_sagemaker_endpoint":
        e = _sm(region).describe_endpoint(EndpointName=rid)
        return e, _tags_dict(_sm(region).list_tags(ResourceArn=e["EndpointArn"])["Tags"]), \
            lambda t: _sm(region).add_tags(ResourceArn=e["EndpointArn"], Tags=t)
    raise Refused(f"No executor exists for '{action}'")


def _bump_daily():
    r = c.ddb().update_item(Key={"pk": f"ACTIONS#{c.today()}", "sk": "META"}, UpdateExpression="ADD n :one SET #t = :ttl",
                            ExpressionAttributeNames={"#t": "ttl"}, ExpressionAttributeValues={":one": 1, ":ttl": int(time.time()) + 3 * 86400},
                            ReturnValues="UPDATED_NEW")
    return int(r["Attributes"]["n"])


def _actions_today():
    r = c.ddb().get_item(Key={"pk": f"ACTIONS#{c.today()}", "sk": "META"}).get("Item")
    return int(r["n"]) if r else 0


def execute(rec_id, actor, via, allow_tag=False):
    rec = recs.get(rec_id)
    if not rec:
        return {"ok": False, "error": "Recommendation not found"}
    action, rid, region, tier = rec["action"], rec["resourceId"], rec.get("region") or c.REGION, rec["tier"]
    settings = c.get_settings()
    try:
        if tier not in ("L2", "L3") or action not in c.ACTION_TIERS:
            raise Refused("L1 items are recommend-only. The agent has no way to execute them.")
        if via == "autonomy":
            if tier != "L3":
                raise Refused("Only L3 items run autonomously")
            if settings["mode"] != "autonomous_l3":
                raise Refused("Autonomy is switched to recommend-only")
            if rec["status"] != "OPEN":
                raise Refused(f"Status is {rec['status']}")
            if _actions_today() >= settings["maxActionsPerDay"]:
                raise Refused("Daily action cap reached")
        elif rec["status"] != "APPROVED":
            raise Refused("A person must approve this item first")
        is_tagging = action == "apply_tags"  # acts on a stored plan of resources, not one managed resource
        state, tags, tag_fn = ({}, {}, None) if is_tagging else _inspect(action, rid, region)
        if not is_tagging and tags.get("env", "").lower() in ("prod", "production"):
            raise Refused("Resource is tagged env=prod. Production is never changed by the agent.")
        if not is_tagging and tags.get(c.MANAGED_TAG) != "true":
            if allow_tag and via == "approval":
                tag_fn([{"Key": c.MANAGED_TAG, "Value": "true"}])
                c.audit("action", actor, f"{rid} tagged {c.MANAGED_TAG}=true by approver", recId=rec_id)
            else:
                raise Refused(f"Resource is not tagged {c.MANAGED_TAG}=true")
        if via == "autonomy":
            _bump_daily()
        result = _ACTIONS[action](rec, state, tag_fn, settings)
        if result.get("grace"):
            recs.update(rec_id, status="GRACE", deleteAfter=result["deleteAfter"], snapshotId=result["snapshotId"], updatedAt=c.now_iso(), executedBy=actor, via=via)
        else:
            recs.update(rec_id, status="EXECUTED", executedAt=c.now_iso(), executedBy=actor, via=via, result=result["message"],
                        previous=result.get("previous"), verified=False)
        c.audit("action", actor, f"{via}: {action} on {rid}: {result['message']}", recId=rec_id)
        c.notify(f"FinOps agent: {action} on {rid}", f"{result['message']}\nRecommendation {rec_id}: {rec['title']}\nExpected saving: ${rec.get('monthlySavings')}/month. Executed by {actor} via {via}.")
        return {"ok": True, "message": result["message"], "status": "GRACE" if result.get("grace") else "EXECUTED"}
    except Refused as e:
        c.audit("refused", actor, f"{action} on {rid} refused: {e}", recId=rec_id)
        return {"ok": False, "error": str(e)}
    except Exception as e:
        traceback.print_exc()
        msg = c.clean(f"{type(e).__name__}: {e}", 300)
        if isinstance(e, ClientError) and e.response["Error"]["Code"] in ("InvalidVolume.NotFound", "InvalidAllocationID.NotFound", "InvalidSnapshot.NotFound", "ValidationException"):
            recs.update(rec_id, status="CANCELLED", closedReason="Resource no longer exists", updatedAt=c.now_iso())
        else:
            recs.update(rec_id, status="FAILED", error=msg, updatedAt=c.now_iso())
        c.audit("failed", actor, f"{action} on {rid} failed: {msg}", recId=rec_id)
        return {"ok": False, "error": msg}


# ---------------------------------------------------------------- actions
def _gp2_to_gp3(rec, v, tag_fn, settings):
    if v["VolumeType"] != "gp2":
        raise Refused(f"Volume is already {v['VolumeType']}")
    kw = {"VolumeId": v["VolumeId"], "VolumeType": "gp3"}
    baseline = min(16000, max(100, v["Size"] * 3))
    if baseline > 3000:
        kw["Iops"] = baseline  # keep the performance the gp2 volume had
    _ec2(rec["region"]).modify_volume(**kw)
    return {"message": f"Volume {v['VolumeId']} is being converted from gp2 to gp3 online" + (f" (IOPS kept at {baseline})" if "Iops" in kw else ""),
            "previous": {"volumeType": "gp2"}}


def _delete_unattached(rec, v, tag_fn, settings):
    if v["State"] != "available":
        raise Refused(f"Volume is {v['State']}, not unattached")
    region = rec["region"]
    snap = _ec2(region).create_snapshot(VolumeId=v["VolumeId"], Description=f"finops-agent backup before deleting {v['VolumeId']}",
                                        TagSpecifications=[{"ResourceType": "snapshot", "Tags": [{"Key": "finops-pre-delete", "Value": v["VolumeId"]}]}])
    after = (dt.date.today() + dt.timedelta(days=settings["graceDays"])).isoformat()
    tag_fn([{"Key": c.GRACE_TAG, "Value": after}, {"Key": c.SNAPSHOT_TAG, "Value": snap["SnapshotId"]}])
    return {"grace": True, "deleteAfter": after, "snapshotId": snap["SnapshotId"],
            "message": f"Snapshot {snap['SnapshotId']} started. Volume {v['VolumeId']} will be deleted on {after} if it is still unattached."}


def _release_eip(rec, a, tag_fn, settings):
    if a.get("AssociationId") or a.get("InstanceId") or a.get("NetworkInterfaceId"):
        raise Refused("Elastic IP is now associated")
    _ec2(rec["region"]).release_address(AllocationId=a["AllocationId"])
    return {"message": f"Elastic IP {a['PublicIp']} released"}


def _delete_snapshot(rec, s, tag_fn, settings):
    region = rec["region"]
    if (dt.datetime.now(dt.timezone.utc) - s["StartTime"]).days < 90:
        raise Refused("Snapshot is younger than 90 days")
    for img in _ec2(region).describe_images(Owners=["self"], Filters=[{"Name": "block-device-mapping.snapshot-id", "Values": [s["SnapshotId"]]}])["Images"]:
        raise Refused(f"Snapshot is used by AMI {img['ImageId']}")
    _ec2(region).delete_snapshot(SnapshotId=s["SnapshotId"])
    return {"message": f"Snapshot {s['SnapshotId']} deleted"}


def _stop_notebook(rec, n, tag_fn, settings):
    if n["NotebookInstanceStatus"] != "InService":
        raise Refused(f"Notebook is {n['NotebookInstanceStatus']}")
    _sm(rec["region"]).stop_notebook_instance(NotebookInstanceName=n["NotebookInstanceName"])
    return {"message": f"Notebook {n['NotebookInstanceName']} is stopping (data on its volume is kept; start it again any time)"}


def _delete_endpoint(rec, e, tag_fn, settings):
    _sm(rec["region"]).delete_endpoint(EndpointName=e["EndpointName"])
    return {"message": f"Endpoint {e['EndpointName']} deleted. Its endpoint config and model are kept, so it can be recreated.",
            "previous": {"endpointConfig": e.get("EndpointConfigName")}}


def _chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _apply_tags(rec, settings):
    """Apply an approved tag plan. Adds only keys the resource still lacks; existing tag values are never changed."""
    plan = c.from_ddb(c.ddb().get_item(Key={"pk": f"TAGPLAN#{rec['details']['planId']}", "sk": "META"}).get("Item") or {})
    items = plan.get("items") or []
    if not items:
        raise Refused("The tag plan is empty or has expired")
    tg = boto3.client("resourcegroupstaggingapi", region_name=c.REGION, config=CFG)
    current = {}
    for ch in _chunks([i["arn"] for i in items], 100):
        for m in tg.get_resources(ResourceARNList=ch)["ResourceTagMappingList"]:
            current[m["ResourceARN"]] = {t["Key"] for t in m.get("Tags", [])}
    groups, skipped = {}, 0
    for i in items:
        have = current.get(i["arn"])
        need = {k: v for k, v in i["tags"].items() if have is not None and k not in have and not k.startswith("aws:")}
        if not need:
            skipped += 1
            continue
        groups.setdefault(json.dumps(need, sort_keys=True), []).append(i["arn"])
    done, failed = [], {}
    for key, arns in groups.items():
        for ch in _chunks(arns, 20):
            fm = tg.tag_resources(ResourceARNList=ch, Tags=json.loads(key)).get("FailedResourcesMap", {})
            failed.update({a: c.clean(v.get("ErrorMessage", ""), 120) for a, v in fm.items()})
            done += [a for a in ch if a not in fm]
    c.ddb().update_item(Key={"pk": f"TAGPLAN#{plan['planId']}", "sk": "META"}, UpdateExpression="SET doneArns = :d, appliedAt = :t",
                        ExpressionAttributeValues={":d": done, ":t": c.now_iso()})
    if not done:
        reasons = sorted(set(failed.values()))[:2]
        raise Refused(f"No resources were tagged ({skipped} skipped, {len(failed)} failed). {'; '.join(reasons)}")
    try:  # compliance numbers must not show the old state; a cache failure must not fail the action
        c.ddb().delete_item(Key={"pk": "CACHE#tagging2", "sk": "META"})
    except Exception as e:
        print("cache clear failed", repr(e))
    msg = f"Tagged {len(done)} of {len(items)} resources ({skipped} skipped because already tagged or gone, {len(failed)} could not be tagged)."
    return {"message": msg}


_ACTIONS = {"apply_tags": lambda rec, state, tag_fn, settings: _apply_tags(rec, settings), "gp2_to_gp3": _gp2_to_gp3, "delete_unattached_volume": _delete_unattached, "release_eip": _release_eip,
            "delete_old_snapshot": _delete_snapshot, "stop_sagemaker_notebook": _stop_notebook, "delete_sagemaker_endpoint": _delete_endpoint}


# ---------------------------------------------------------------- grace-period deletes
def process_grace():
    done = []
    for r in recs.list_recs("GRACE"):
        if r.get("action") != "delete_unattached_volume" or str(r.get("deleteAfter", "9999")) > c.today():
            continue
        rid, region = r["resourceId"], r.get("region") or c.REGION
        try:
            ec2 = _ec2(region)
            v = ec2.describe_volumes(VolumeIds=[rid])["Volumes"][0]
            tags = _tags_dict(v.get("Tags"))
            if v["State"] != "available" or tags.get(c.MANAGED_TAG) != "true" or tags.get("env", "").lower() in ("prod", "production"):
                recs.update(r["id"], status="CANCELLED", closedReason="Volume was attached or retagged during the grace period", updatedAt=c.now_iso())
                c.audit("action", "executor", f"Delete of {rid} cancelled: state changed during grace period", recId=r["id"])
                continue
            snap = ec2.describe_snapshots(SnapshotIds=[r["snapshotId"]])["Snapshots"][0]
            if snap["State"] != "completed":
                continue  # backup not ready yet; try again on the next run
            ec2.delete_volume(VolumeId=rid)
            recs.update(r["id"], status="EXECUTED", executedAt=c.now_iso(), result=f"Volume deleted after grace period. Backup snapshot {r['snapshotId']} kept.", verified=False)
            c.audit("action", "executor", f"Deleted {rid} after grace period (backup {r['snapshotId']})", recId=r["id"])
            c.notify(f"FinOps agent deleted volume {rid}", f"Grace period ended. Backup snapshot {r['snapshotId']} is kept; restore from it if needed.")
            done.append(rid)
        except Exception as e:
            code = e.response["Error"]["Code"] if isinstance(e, ClientError) else ""
            if code == "InvalidVolume.NotFound":
                recs.update(r["id"], status="EXECUTED", executedAt=c.now_iso(), result="Volume was already gone", verified=True, verifiedAt=c.now_iso())
            else:
                c.audit("failed", "executor", f"Grace delete of {rid} failed: {c.clean(e, 200)}", recId=r["id"])
    return done


# ---------------------------------------------------------------- verifier
def verify_executed():
    """Confirm the state change really happened. Dollar savings are verified later from the next billing data."""
    out = []
    for r in recs.list_recs("EXECUTED"):
        if r.get("verified"):
            continue
        action, rid, region = r["action"], r["resourceId"], r.get("region") or c.REGION
        try:
            ok = False
            if action == "gp2_to_gp3":
                v = _ec2(region).describe_volumes(VolumeIds=[rid])["Volumes"][0]
                m = _ec2(region).describe_volumes_modifications(VolumeIds=[rid])["VolumesModifications"]
                ok = v["VolumeType"] == "gp3" or (m and m[-1].get("TargetVolumeType") == "gp3" and m[-1]["ModificationState"] in ("modifying", "optimizing", "completed"))
            elif action in ("delete_unattached_volume",):
                try:
                    _ec2(region).describe_volumes(VolumeIds=[rid])
                except ClientError as e:
                    ok = e.response["Error"]["Code"] == "InvalidVolume.NotFound"
            elif action == "release_eip":
                try:
                    _ec2(region).describe_addresses(AllocationIds=[rid])
                except ClientError as e:
                    ok = "NotFound" in e.response["Error"]["Code"]
            elif action == "delete_old_snapshot":
                try:
                    _ec2(region).describe_snapshots(SnapshotIds=[rid])
                except ClientError as e:
                    ok = "NotFound" in e.response["Error"]["Code"]
            elif action == "stop_sagemaker_notebook":
                ok = _sm(region).describe_notebook_instance(NotebookInstanceName=rid)["NotebookInstanceStatus"] in ("Stopping", "Stopped")
            elif action == "apply_tags":
                plan = c.from_ddb(c.ddb().get_item(Key={"pk": f"TAGPLAN#{r['details']['planId']}", "sk": "META"}).get("Item") or {})
                want = {i["arn"]: i["tags"] for i in plan.get("items", [])}
                tg = boto3.client("resourcegroupstaggingapi", region_name=c.REGION, config=CFG)
                sample = (plan.get("doneArns") or [])[:50]
                got = {m["ResourceARN"]: {t["Key"] for t in m.get("Tags", [])} for m in tg.get_resources(ResourceARNList=sample)["ResourceTagMappingList"]} if sample else {}
                ok = bool(sample) and all(set(want.get(a, {})) <= got.get(a, set()) for a in sample)
            elif action == "delete_sagemaker_endpoint":
                try:
                    _sm(region).describe_endpoint(EndpointName=rid)
                except ClientError:
                    ok = True
            if ok:
                recs.update(r["id"], verified=True, verifiedAt=c.now_iso())
                c.audit("verify", "verifier", f"Verified {action} on {rid}: resource is in the expected state", recId=r["id"])
                out.append(r["id"])
        except Exception as e:
            print("verify failed", rid, repr(e))
    return out


def handler(event, context):
    op = event.get("op")
    if op == "execute":
        return execute(event["recId"], event.get("actor", "unknown"), event.get("via", "approval"), bool(event.get("allowTag")))
    if op == "grace":
        return {"deleted": process_grace()}
    if op == "verify":
        return {"verified": verify_executed()}
    return {"error": "unknown op"}
