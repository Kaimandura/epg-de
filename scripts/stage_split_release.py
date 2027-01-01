"""Authenticated atomic publication with independent Magenta and Master scopes.

Older DE_CORE manifests stay readable until their last retained product moves.
A current producer can replace only its own product bytes. Shared Magenta IDs
remain in the master; different refresh times are not schedule contradictions.
"""
from __future__ import annotations
import gzip
import hashlib
import json
import shutil
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from release_bundle import sha256
from release_policy import FILES, PRODUCT_SCOPES, RELEASE_SCOPES, audit, name_key, RETIRED_2027_MASTER_IDS
from stage_release import select_run

WORKFLOWS = {
    "DE": "update-epg.yml",
    "DE_CORE": "update-de-core.yml",
    "DE_MASTER_CORE": "update-de-core.yml",
    "MAGENTA": "update-magenta.yml",
    "USA": "update-usa-epg.yml",
    "CH": "update-ch-master.yml",
}
WORKFLOWS.update({scope: "update-product-" + scope.lower().replace("_", "-") + ".yml"
                  for scope in PRODUCT_SCOPES if scope not in {"MAGENTA","CH"}})
MASTER = "DE-MASTER.xml.gz"
MAGENTA = "DE-MAGENTA.xml.gz"

def inventory(path):
    with gzip.open(path, "rb") as stream:
        context = ET.iterparse(stream, events=("start", "end"))
        _, root = next(context)
        if root.tag != "tv":
            raise ValueError("not XMLTV")
        out = {}
        for event, node in context:
            if event != "end":
                continue
            if node.tag == "programme":
                root.remove(node)
                continue
            if node.tag == "channel":
                cid = node.get("id")
                if not cid or cid in out:
                    raise ValueError("duplicate or empty channel ID")
                out[cid] = {name_key(n.text or "") for n in node.findall("display-name")} - {""}
                root.remove(node)
        return out

def verify_samsung_master_migration(before, after, samsung):
    """User-approved ownership move, never a generic missing-ID exemption.

    Every historical Samsung receiver must be present in the authenticated
    retained DE-SAMSUNG inventory with unchanged identity. No current
    Samsung schedule or successful new Samsung producer is required.
    """
    moved={cid for cid in before if cid.startswith("SamsungTVPlus.")}
    if any(cid.startswith("SamsungTVPlus.") for cid in after):
        raise ValueError("Samsung receiver IDs must only be in DE-SAMSUNG")
    for cid in sorted(moved):
        if cid not in samsung or not before[cid]&samsung[cid]:
            raise ValueError("unproven Samsung ownership migration: "+cid)
    return moved

def verify_receiver_continuity(before, after, samsung=None):
    moved=verify_samsung_master_migration(before,after,samsung) if samsung is not None else set()
    retired=(set(before)&RETIRED_2027_MASTER_IDS) if samsung is not None else set()
    if samsung is not None and set(after)&RETIRED_2027_MASTER_IDS:
        raise ValueError("officially retired 2027 channel still in Master")
    missing=set(before)-set(after)-moved-retired
    if missing:
        raise ValueError("published receiver IDs missing: "+repr(sorted(missing)[:30])+f" (total: {len(missing)})")
    for cid in set(before)&set(after):
        if not before[cid]&after[cid]:
            raise ValueError("receiver identity changed: "+cid)
    return sorted(moved)


def verify_magenta_overlap(before_master, before_magenta, new_master, new_magenta, scope):
    # The previously shared receiver IDs are an explicit preservation contract.
    old_overlap = set(before_master) & set(before_magenta)
    if scope in {"DE_MASTER_CORE","DE_MASTER"}:
        required=old_overlap-RETIRED_2027_MASTER_IDS if scope=="DE_MASTER" else old_overlap
        if required-set(new_master):
            raise ValueError("Master would lose previously shared Magenta IDs: " + repr(sorted(required-set(new_master))[:20]))
    if scope == "MAGENTA" and set(before_magenta) - set(new_magenta):
        raise ValueError("Magenta would lose previously published receiver IDs: " + repr(sorted(set(before_magenta)-set(new_magenta))[:20]))
    for cid in set(new_master) & set(new_magenta):
        if not new_master[cid] & new_magenta[cid]:
            raise ValueError(f"shared Master/Magenta ID has conflicting identity: {cid}")
    return sorted(old_overlap)

def published_origins(previous):
    if previous.get("product_origins"):
        origins=dict(previous["product_origins"])
    else:
        origins={}
        for region in ("DE","DE_CORE","DE_MASTER_CORE","USA",*PRODUCT_SCOPES):
            manifest=previous["producers"].get(region)
            if manifest:
                origins.update({name:region for name in RELEASE_SCOPES[region] if name in manifest["files"]})
    required=set(FILES["USA"])|set(RELEASE_SCOPES["DE_MASTER_CORE"])|{MAGENTA,"DE-PLUTO.xml.gz"}
    for m in previous["producers"].values():
        required.update(name for name in ("DE-AMAZON.xml.gz","CH-MASTER.xml.gz") if name in m["files"])
    if not required <= set(origins):
        raise ValueError("public product origins omit required retained files")
    for name, region in origins.items():
        if region not in WORKFLOWS or name not in RELEASE_SCOPES[region] or name not in previous["producers"][region]["files"]:
            raise ValueError("invalid retained product origin")
    return origins

def stage_split(api, repository, output, workspace, policy_hash, fetch, check, scope, previous_bytes):
    from stage_core_release import fetch_bundle
    previous=json.loads(previous_bytes)
    if scope=="DE_CORE":
        scope="DE_MASTER_CORE"
    region="DE" if scope=="DE_PROVIDER" else scope
    if region not in set(PRODUCT_SCOPES) | {"DE","DE_MASTER_CORE","USA"}:
        raise ValueError("unknown split scope")
    workspace.mkdir(parents=True)
    (workspace/"previous-release.json").write_bytes(previous_bytes)
    owner,repo=repository.split("/")
    base=f"https://{owner.lower()}.github.io/{repo}/"
    origins=published_origins(previous)
    if MASTER not in origins or MAGENTA not in origins:
        raise ValueError("missing public Master/Magenta baseline")
    workflow=WORKFLOWS[region]
    run=select_run(api.get(f"/actions/workflows/{workflow}/runs?branch=main&status=success&per_page=100")["workflow_runs"],repository,workflow)
    selected_dir=workspace/"selected"
    manifest=fetch_bundle(api,repository,run,region,workflow,selected_dir,policy_hash)
    wanted=set(RELEASE_SCOPES[region]) & set(manifest["files"])
    if scope=="DE_PROVIDER":
        wanted &= {"DE-PLUTO.xml.gz","DE-AMAZON.xml.gz"}
    if region not in PRODUCT_SCOPES and any(origins.get(name) in PRODUCT_SCOPES for name in wanted):
        raise ValueError("grouped publication cannot overwrite individually migrated products")
    if not wanted or (scope=="DE_PROVIDER" and "DE-AMAZON.xml.gz" in origins and "DE-AMAZON.xml.gz" not in wanted):
        raise ValueError("selected scope would remove published products")
    for name in wanted & set(origins):
        if (int(run["id"]),int(run["run_attempt"])) < (int(previous["producers"][origins[name]]["run_id"]),int(previous["producers"][origins[name]]["run_attempt"])):
            raise ValueError("refusing producer rollback: "+name)
    current={name:selected_dir/name for name in wanted}
    retained={}
    paths=dict(current)
    manifests={region:manifest}
    directories={region:selected_dir}
    # Authenticate retained artifacts by their own original policies; never
    # substitute another region's new producer or revalidate its freshness.
    for name,old_region in origins.items():
        if name in current:
            continue
        if old_region==region:
            raise ValueError("new producer would silently discard a retained product")
        if old_region not in directories:
            old=previous["producers"][old_region]
            old_run=api.get(f"/actions/runs/{int(old['run_id'])}")
            dest=workspace/old_region
            verified=fetch_bundle(api,repository,old_run,old_region,WORKFLOWS[old_region],dest,old["policy_sha256"])
            if verified!=old:
                raise ValueError("retained producer manifest changed")
            directories[old_region]=dest
            manifests[old_region]=verified
        candidate=directories[old_region]/name
        if hashlib.sha256(fetch(base+name)).hexdigest()!=sha256(candidate):
            raise ValueError("retained live bytes differ from trusted artifact: "+name)
        paths[name]=candidate
        retained[name]=sha256(candidate)
    old_shared=[]
    samsung_migrations=[]
    retired_master_ids=[]
    if region in PRODUCT_SCOPES:
        for name,path in current.items():
            old_ids={}
            if name in origins:
                data=fetch(base+name)
                old_manifest=previous["producers"][origins[name]]
                if hashlib.sha256(data).hexdigest()!=old_manifest["files"][name]["sha256"]:
                    raise ValueError("public product baseline differs from provenance: "+name)
                old_path=workspace/("previous-"+name)
                old_path.write_bytes(data)
                old_ids,new_ids=inventory(old_path),inventory(path)
                moved=verify_receiver_continuity(old_ids,new_ids,
                    inventory(paths["DE-SAMSUNG.xml.gz"]) if scope=="DE_MASTER" else None)
                if scope=="DE_MASTER":
                    samsung_migrations=moved
                    retired_master_ids=sorted(set(old_ids)&RETIRED_2027_MASTER_IDS)
            # Other products are not checked for current programmes/logos.
            # Only exact ID ownership/identity is checked across retained bytes.
            own_ids=inventory(path)
            for other,other_path in paths.items():
                if other==name or other.split("-")[0]!=name.split("-")[0]:
                    continue
                other_ids=inventory(other_path)
                common=set(own_ids)&set(other_ids)
                if common and name.startswith("USA-"):
                    raise ValueError("USA category ownership conflict: "+repr(sorted(common)[:20]))
                if name.startswith("DE-"):
                    if MASTER not in {name,other} and common-set(old_ids):
                        raise ValueError("new duplicate across standalone DE providers: "+repr(sorted(common-set(old_ids))[:20]))
                    for cid in common:
                        if not own_ids[cid]&other_ids[cid]:
                            raise ValueError("shared receiver identity conflict: "+cid)
    if scope in {"DE_MASTER_CORE","MAGENTA","DE_MASTER"}:
        old_inventories={}
        for name in (MASTER,MAGENTA):
            data=fetch(base+name)
            old_manifest=previous["producers"][origins[name]]
            if hashlib.sha256(data).hexdigest()!=old_manifest["files"][name]["sha256"]:
                raise ValueError("published overlap baseline differs from provenance")
            old_path=workspace/("previous-"+name)
            old_path.write_bytes(data)
            old_inventories[name]=inventory(old_path)
        old_shared=verify_magenta_overlap(old_inventories[MASTER],old_inventories[MAGENTA],
                                          inventory(paths[MASTER]),inventory(paths[MAGENTA]),scope)
    aliases=[]
    for directory in ([selected_dir] if region in PRODUCT_SCOPES else directories.values()):
        aliases.extend(json.loads((directory/"audit.json").read_text())["aliases"])
    audit_paths=current
    if scope in {"DE_MASTER_CORE","DE_PROVIDER"}:
        audit_paths={name:path for name,path in paths.items() if name.startswith("DE-") and name!=MAGENTA}
    active=audit(audit_paths,aliases)
    if active["status"]!="passed":
        raise ValueError("selected scope identity audit failed: "+json.dumps(active)[:5000])
    strict=check(current,datetime.now(timezone.utc))
    if fetch(base+"release.json")!=previous_bytes:
        raise ValueError("public release changed during staging")
    output.mkdir()
    new_origins={name:region if name in current else origins[name] for name in paths}
    for name,path in paths.items():
        shutil.copyfile(path,output/name)
    for r,directory in directories.items():
        shutil.copyfile(directory/"migration.json",output/f"{r}-migration.json")
    (output/".nojekyll").touch()
    (output/"epg-urls.txt").write_text("".join(base+n+"\n" for n in sorted(paths)))
    (output/"release.json").write_text(json.dumps({
        "schema":1,"producers":manifests,"audit":active,"scope":scope,
        "product_origins":new_origins,"fresh_scope":sorted(current),
        "retained_unchanged_not_validated_for_freshness":retained,
        "previous_release_sha256":hashlib.sha256(previous_bytes).hexdigest(),
        "core_live_validation":strict,
        "previously_shared_magenta_receiver_ids":old_shared,
        "master_samsung_ownership_migrations":samsung_migrations,
        "master_officially_retired_2027_ids":retired_master_ids,
    },sort_keys=True,indent=2)+"\n")
    return retained

