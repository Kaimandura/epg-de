"""Stage a scoped Germany core update; preserve previously published Pluto/USA bytes.

Only successful same-repository main producer artifacts are accepted.
Legacy products are not refreshed or certified as current by this operation.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import gzip
import xml.etree.ElementTree as ET

from stage_release import API, trusted_run, select_run, extract_bundle
from release_bundle import policy_digest, verify, sha256
from release_policy import FILES, PRODUCT_SCOPES, RELEASE_SCOPES, audit
from audit_all_epg_products import inspect as inspect_product
from audit_programme_freshness import audit_file
from audit_logo_reachability import check_url
from audit_public_logo_decode import decode_image
from verify_deployed_release import download

CORE_WORKFLOW = "update-de-core.yml"
CH_WORKFLOW = "update-ch-master.yml"
OLD_WORKFLOWS = {"DE": "update-epg.yml", "USA": "update-usa-epg.yml"}

def fetch_bundle(api, repository, run, region, workflow, dest, required_policy):
    if not trusted_run(run, repository, workflow):
        raise ValueError(f"untrusted {region} producer")
    prefix = {"DE_CORE":"de-core", "DE_MASTER_CORE":"de-master-core"}.get(region, region.lower().replace("_","-"))
    name = f"epg-{prefix}-{run['id']}-{run['run_attempt']}"
    artifacts = api.get(f"/actions/runs/{run['id']}/artifacts?per_page=100")["artifacts"]
    matches = [a for a in artifacts if a["name"] == name and not a["expired"]]
    if len(matches) != 1:
        raise ValueError(f"missing/ambiguous immutable producer artifact {name}")
    artifact = matches[0]
    data = api.get(f"/actions/artifacts/{artifact['id']}/zip", binary=True)
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    if artifact.get("digest") != digest:
        raise ValueError(f"artifact digest mismatch: {name}")
    extract_bundle(data, dest, region)
    m = verify(dest, region, {"repository": repository, "source_sha": run["head_sha"],
                             "run_id": run["id"], "run_attempt": run["run_attempt"],
                             "policy_sha256": required_policy, "test_only": False})
    return {**m, "artifact_id": artifact["id"], "artifact_digest": digest}

def check_core(paths, now):
    details = {}
    urls = set()
    for name, path in paths.items():
        structure = inspect_product(path)
        if structure["issues"]:
            raise ValueError(f"{name}: XMLTV/logo structure failed: {structure['issues'][:5]}")
        fresh = audit_file(path, now, 24 if name.startswith("USA-") else 4, require_silverline=name == "DE-MASTER.xml.gz")
        if fresh["status"] != "passed":
            raise ValueError(f"{name}: freshness has not passed")
        details[name] = fresh
        with gzip.open(path, "rb") as stream:
            root = ET.parse(stream).getroot()
        for channel in root.findall("channel"):
            urls.update(n.get("src") for n in channel.findall("icon") if n.get("src"))
    with ThreadPoolExecutor(max_workers=12) as pool:
        logos = list(pool.map(lambda url: check_url(url, decode_image=decode_image), sorted(urls)))
    if any(not entry["ok"] for entry in logos):
        raise ValueError("core live logo audit failed: " + json.dumps([x for x in logos if not x["ok"]])[:5000])
    # Re-evaluate time after network logo checks; an earlier green report
    # cannot authorize a now-stale programme file.
    current_time = datetime.now(timezone.utc)
    for name, path in paths.items():
        result = audit_file(path, current_time, 24 if name.startswith("USA-") else 4, require_silverline=name == "DE-MASTER.xml.gz")
        if result["status"] != "passed":
            raise ValueError(f"{name}: coverage expired during logo validation")
        details[name] = result
    return {"products": details, "logos": logos}

def stage_core(api, repository, output, workspace, policy_hash, fetch=download,
               check=check_core, scope="DE_CORE"):
    if output.exists() or workspace.exists():
        raise ValueError("staging destinations must be new")
    owner, repo = repository.split("/")
    base = f"https://{owner.lower()}.github.io/{repo}/"
    previous_bytes = fetch(base + "release.json")
    previous = json.loads(previous_bytes)
    if previous.get("schema") != 1:
        raise ValueError("unrecognized previous release")
    if scope in (set(PRODUCT_SCOPES)-{"CH"}) or scope == "DE_MASTER_CORE" or (set(PRODUCT_SCOPES)-{"CH"} | {"DE_MASTER_CORE"}) & set(previous["producers"]):
        from stage_split_release import stage_split
        return stage_split(api, repository, output, workspace, policy_hash, fetch, check,
                           scope, previous_bytes)
    workspace.mkdir(parents=True)
    (workspace/"previous-release.json").write_bytes(previous_bytes)
    if scope not in {"DE_CORE", "CH", "USA", "DE_PROVIDER"}:
        raise ValueError(f"unknown deployment scope: {scope}")
    manifests, paths, current, retained, origins = {}, {}, {}, {}, {}
    scopes = {"DE_CORE": CORE_WORKFLOW, "CH": CH_WORKFLOW}
    for region, workflow in scopes.items():
        if region == scope:
            run = select_run(api.get(f"/actions/workflows/{workflow}/runs?branch=main&status=success&per_page=100")["workflow_runs"],
                             repository, workflow)
            if region in previous["producers"] and int(run["id"]) < int(previous["producers"][region]["run_id"]):
                raise ValueError(f"refusing {region} producer rollback")
            manifest = fetch_bundle(api, repository, run, region, workflow, workspace/region, policy_hash)
        elif region in previous["producers"]:
            old = previous["producers"][region]
            run = api.get(f"/actions/runs/{int(old['run_id'])}")
            manifest = fetch_bundle(api, repository, run, region, workflow, workspace/region, old["policy_sha256"])
            if manifest != old:
                raise ValueError(f"previous {region} manifest not identical to trusted artifact")
        elif region == "DE_CORE":
            raise ValueError("non-core deployment requires published, independently scoped DE_CORE")
        else:
            # CH may not yet be ready; it must not block first DE_CORE release.
            continue
        manifests[region] = manifest
        for name in RELEASE_SCOPES[region]:
            candidate = workspace/region/name
            if region == scope:
                current[name] = candidate
            else:
                if hashlib.sha256(fetch(base+name)).hexdigest() != sha256(candidate):
                    raise ValueError(f"retained live bytes differ from trusted artifact: {name}")
                retained[name] = sha256(candidate)
            paths[name] = candidate
            origins[name] = region
    for region, workflow in OLD_WORKFLOWS.items():
        old = previous["producers"][region]
        selected = (scope == "USA" and region == "USA") or (scope == "DE_PROVIDER" and region == "DE")
        if selected:
            run = select_run(api.get(f"/actions/workflows/{workflow}/runs?branch=main&status=success&per_page=100")["workflow_runs"],
                             repository, workflow)
            if int(run["id"]) < int(old["run_id"]):
                raise ValueError(f"refusing {region} producer rollback")
            m = fetch_bundle(api, repository, run, region, workflow, workspace/region, policy_hash)
        else:
            run = api.get(f"/actions/runs/{int(old['run_id'])}")
            m = fetch_bundle(api, repository, run, region, workflow, workspace/region, old["policy_sha256"])
            if m != old:
                raise ValueError(f"previous {region} manifest not identical to trusted artifact")
        if selected and region == "DE" and "DE-AMAZON.xml.gz" in old["files"] and "DE-AMAZON.xml.gz" not in m["files"]:
            raise ValueError("refusing removal of published Amazon product")
        manifests[region] = m
        wanted = ({"DE-PLUTO.xml.gz"} | ({"DE-AMAZON.xml.gz"} if "DE-AMAZON.xml.gz" in m["files"] else set())) if region == "DE" else set(FILES["USA"])
        for name in sorted(wanted):
            candidate = workspace/region/name
            if selected:
                current[name] = candidate
            else:
                public = fetch(base + name)
                if hashlib.sha256(public).hexdigest() != sha256(candidate):
                    raise ValueError(f"retained live bytes differ from trusted artifact: {name}")
                retained[name] = sha256(candidate)
            paths[name] = candidate
            origins[name] = region
    # Retained programmes are structurally checked with the new core, not
    # advertised as freshly verified. In particular cross-scope duplicates
    # remain a hard failure, rather than silently changing ownership.
    aliases = []
    for region in manifests:
        aliases.extend(json.loads((workspace/region/"audit.json").read_text())["aliases"])
    # Validate active-region identity relationships; retained foreign-country
    # bytes have already been authenticated and are not newly certified.
    country = "USA-" if scope == "USA" else "CH-" if scope == "CH" else "DE-"
    active_paths = {name: path for name, path in paths.items() if name.startswith(country)}
    combined = audit(active_paths, aliases)
    if combined["status"] != "passed":
        raise ValueError("active-region identity audit failed: " + json.dumps(combined)[:5000])
    if not current:
        raise ValueError("selected scope has no fresh products")
    fresh = check(current, datetime.now(timezone.utc))
    if fetch(base + "release.json") != previous_bytes:
        raise ValueError("public release changed during staging")
    output.mkdir()
    for name, path in paths.items():
        shutil.copyfile(path, output/name)
    for region in manifests:
        shutil.copyfile(workspace/region/"migration.json", output/f"{region}-migration.json")
    (output/".nojekyll").touch()
    (output/"epg-urls.txt").write_text("".join(base+name+"\n" for name in sorted(paths)))
    (output/"release.json").write_text(json.dumps({
        "schema": 1, "producers": manifests, "audit": combined,
        "scope": scope, "product_origins": origins, "fresh_scope": sorted(current),
        "retained_unchanged_not_validated_for_freshness": retained,
        "previous_release_sha256": hashlib.sha256(previous_bytes).hexdigest(),
        "core_live_validation": fresh,
    }, indent=2, sort_keys=True)+"\n")
    return retained

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--scope", choices=sorted(set(PRODUCT_SCOPES) | {"DE_CORE", "DE_MASTER_CORE", "USA", "DE_PROVIDER"}), default="DE_CORE")
    args=parser.parse_args()
    repository=os.environ["GITHUB_REPOSITORY"]
    stage_core(API(repository,os.environ["GH_TOKEN"]),repository,args.output,args.workspace,policy_digest(Path.cwd()),scope=args.scope)

if __name__=="__main__":
    main()


