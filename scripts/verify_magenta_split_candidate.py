"""Read-only, exact-head live proof for the two independent production scopes."""
import argparse
import hashlib
import json
import os
import time
from pathlib import Path
from urllib.parse import urlencode

from release_bundle import policy_digest, verify
from release_policy import RELEASE_SCOPES
from stage_release import API, extract_bundle
from stage_split_release import inventory, verify_magenta_overlap, published_origins, WORKFLOWS, MASTER, MAGENTA
from verify_deployed_release import download

REGIONS=("DE_MASTER_CORE","MAGENTA")
BRANCH="feature/magenta-independent-publication"

def fetch_candidate(api, repository, branch, head, region, output, policy_hash, wait_seconds=18000):
    if branch not in {BRANCH,"main","feature/independent-epg-addresses-v2","repair/channel-lifecycle-20261229"}:
        raise ValueError("unapproved scope candidate branch")
    workflow=WORKFLOWS[region]
    query=urlencode({"branch":branch,"event":"push","head_sha":head,"per_page":100})
    until=time.monotonic()+wait_seconds
    while True:
        rows=api.get(f"/actions/workflows/{workflow}/runs?{query}")["workflow_runs"]
        matches=[r for r in rows if r.get("head_sha")==head and r.get("head_branch")==branch
                 and r.get("event")=="push" and r.get("path")==f".github/workflows/{workflow}"
                 and r.get("repository",{}).get("full_name")==repository
                 and r.get("head_repository",{}).get("full_name")==repository]
        if matches:
            run=max(matches,key=lambda r:r["id"])
            if run["status"]=="completed":
                if run["conclusion"]!="success":
                    raise ValueError(f"{region}: exact candidate failed: {run['id']} ({run['conclusion']})")
                break
        if time.monotonic()>=until:
            raise TimeoutError(f"{region}: no completed exact-head producer")
        time.sleep(20)
    prefix={"DE_MASTER_CORE":"de-master-core","MAGENTA":"magenta"}.get(region,region.lower().replace("_","-"))
    name=f"epg-{prefix}-{run['id']}-{run['run_attempt']}"
    artifacts=api.get(f"/actions/runs/{run['id']}/artifacts?per_page=100")["artifacts"]
    found=[a for a in artifacts if a["name"]==name and not a["expired"]]
    if len(found)!=1:
        raise ValueError(f"{region}: missing exact candidate artifact")
    a=found[0]
    data=api.get(f"/actions/artifacts/{a['id']}/zip",binary=True)
    if "sha256:"+hashlib.sha256(data).hexdigest()!=a["digest"]:
        raise ValueError(f"{region}: candidate archive digest mismatch")
    extract_bundle(data,output,region)
    return verify(output,region,{"repository":repository,"source_sha":head,"run_id":run["id"],
        "run_attempt":run["run_attempt"],"policy_sha256":policy_hash,"test_only":branch!="main"})

def validate_overlap(directory):
    report=json.loads((directory/"proof.json").read_text())
    previous=json.loads((directory/"public-release.json").read_text())
    origins=published_origins(previous)
    for name in (MASTER,MAGENTA):
        expected=previous["producers"][origins[name]]["files"][name]["sha256"]
        if hashlib.sha256((directory/name).read_bytes()).hexdigest()!=expected:
            raise ValueError("public baseline hash mismatch: "+name)
    old_master=inventory(directory/MASTER)
    old_magenta=inventory(directory/MAGENTA)
    new_master=inventory(directory/"DE_MASTER_CORE"/MASTER)
    new_magenta=inventory(directory/"MAGENTA"/MAGENTA)
    for scope in REGIONS:
        verify_magenta_overlap(old_master,old_magenta,new_master,new_magenta,scope)
    for region in REGIONS:
        manifest=report[region]
        if verify(directory/region,region,{"source_sha":report["head"],"test_only":report["test_only"]})!=manifest:
            raise ValueError("candidate roundtrip provenance mismatch")
    print("Both independent scope artifacts and every shared public receiver ID verified.")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory",type=Path,required=True)
    parser.add_argument("--head")
    parser.add_argument("--branch")
    parser.add_argument("--roundtrip",action="store_true")
    args=parser.parse_args()
    if args.roundtrip:
        validate_overlap(args.directory)
        return
    if not args.head or not args.branch:
        parser.error("--head and --branch are required")
    repo=os.environ["GITHUB_REPOSITORY"]
    api=API(repo,os.environ["GH_TOKEN"])
    d=args.directory
    d.mkdir(parents=True,exist_ok=False)
    report={"head":args.head,"test_only":args.branch!="main"}
    for region in REGIONS:
        report[region]=fetch_candidate(api,repo,args.branch,args.head,region,d/region,policy_digest(Path.cwd()))
    owner,name=repo.split("/")
    base=f"https://{owner.lower()}.github.io/{name}/"
    release=download(base+"release.json")
    (d/"public-release.json").write_bytes(release)
    for name in (MASTER,MAGENTA):
        (d/name).write_bytes(download(base+name))
    if download(base+"release.json")!=release:
        raise ValueError("public baseline changed; retry")
    (d/"proof.json").write_text(json.dumps(report,indent=2))
    validate_overlap(d)

if __name__=="__main__":
    main()

