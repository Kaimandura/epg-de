"""Prove a single independent exact-head producer against authenticated public siblings."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from release_policy import PRODUCT_SCOPES
from release_bundle import policy_digest,verify
from stage_release import API
from stage_split_release import published_origins, inventory
from verify_magenta_split_candidate import fetch_candidate
from verify_deployed_release import download
from prepare_independent_product import verify_retention

SCOPES=tuple(s for s in PRODUCT_SCOPES if s!="CH")

def check(directory):
    proof=json.loads((directory/"proof.json").read_text())
    previous=json.loads((directory/"public-release.json").read_text())
    origins=published_origins(previous)
    scope=proof["scope"]
    if scope not in SCOPES or set(proof["manifests"]) != {scope}:
        raise ValueError("proof must contain exactly one approved producer")
    name=next(iter(PRODUCT_SCOPES[scope]))
    inventories={}
    for product_scope in SCOPES:
        product=next(iter(PRODUCT_SCOPES[product_scope]))
        old=directory/product
        expected=previous["producers"][origins[product]]["files"][product]["sha256"]
        if hashlib.sha256(old.read_bytes()).hexdigest()!=expected:
            raise ValueError("untrusted baseline "+product)
        inventories[product]=inventory(old)
    actual=verify(directory/scope,scope,{"source_sha":proof["head"],"test_only":proof["test_only"]})
    if actual!=proof["manifests"][scope]:
        raise ValueError("artifact roundtrip mismatch "+scope)
    current=directory/scope/name
    verify_retention(directory/name,current,directory/"DE-SAMSUNG.xml.gz" if scope=="DE_MASTER" else None)
    new=inventory(current)
    for other,ids in inventories.items():
        if other==name or other.split("-")[0]!=name.split("-")[0]:
            continue
        common=set(new)&set(ids)
        if common and name.startswith("USA-"):
            raise ValueError("USA category ownership conflict")
        if name.startswith("DE-"):
            if "DE-MASTER.xml.gz" not in {name,other} and common-set(inventories[name]):
                raise ValueError("new standalone DE provider duplicate")
            if any(not new[cid]&ids[cid] for cid in common):
                raise ValueError("shared DE identity conflict")
    print(scope, "exact artifact and retained receiver IDs verified; no sibling candidate needed")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory",type=Path,required=True)
    parser.add_argument("--head")
    parser.add_argument("--branch")
    parser.add_argument("--roundtrip",action="store_true")
    parser.add_argument("--scope",choices=SCOPES)
    args=parser.parse_args()
    d=args.directory
    if args.roundtrip:
        check(d)
        return
    if args.branch not in {"main","feature/independent-epg-addresses-v2","repair/channel-lifecycle-20261229"} or not args.head or not args.scope:
        parser.error("approved branch and exact head required")
    repo=os.environ["GITHUB_REPOSITORY"]; api=API(repo,os.environ["GH_TOKEN"])
    d.mkdir(parents=True,exist_ok=False)
    policy=policy_digest(Path.cwd())
    manifests={args.scope:fetch_candidate(api,repo,args.branch,args.head,args.scope,d/args.scope,policy)}
    owner,name=repo.split("/")
    base=f"https://{owner.lower()}.github.io/{name}/"
    previous=download(base+"release.json")
    (d/"public-release.json").write_bytes(previous)
    for scope in SCOPES:
        name=next(iter(PRODUCT_SCOPES[scope]))
        (d/name).write_bytes(download(base+name))
    if download(base+"release.json")!=previous:
        raise ValueError("public baseline changed; retry migration proof")
    (d/"proof.json").write_text(json.dumps({"head":args.head,"scope":args.scope,"test_only":args.branch!="main","manifests":manifests},indent=2))
    check(d)

if __name__=="__main__":
    main()

