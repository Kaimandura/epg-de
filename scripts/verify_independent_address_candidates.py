"""One-time migration proof: all nine independent exact-head real producer artifacts."""
import argparse
from concurrent.futures import ThreadPoolExecutor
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
    new={}
    for scope in SCOPES:
        name=next(iter(PRODUCT_SCOPES[scope]))
        old=directory/name
        expected=previous["producers"][origins[name]]["files"][name]["sha256"]
        if hashlib.sha256(old.read_bytes()).hexdigest()!=expected:
            raise ValueError("untrusted baseline "+name)
        actual=verify(directory/scope,scope,{"source_sha":proof["head"],"test_only":proof["test_only"]})
        if actual!=proof["manifests"][scope]:
            raise ValueError("artifact roundtrip mismatch "+scope)
        current=directory/scope/name
        verify_retention(old,current)
        new[name]=inventory(current)
    for left,ids in new.items():
        for right,other in new.items():
            if left>=right or left.split("-")[0]!=right.split("-")[0]:
                continue
            common=set(ids)&set(other)
            if common and left.startswith("USA-"):
                raise ValueError("USA category ownership conflict")
            if left.startswith("DE-") and any(not ids[cid]&other[cid] for cid in common):
                raise ValueError("shared DE identity conflict")
    print("All nine product artifacts and all published receiver IDs verified")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory",type=Path,required=True)
    parser.add_argument("--head")
    parser.add_argument("--branch")
    parser.add_argument("--roundtrip",action="store_true")
    args=parser.parse_args()
    d=args.directory
    if args.roundtrip:
        check(d)
        return
    if args.branch not in {"main","feature/independent-epg-addresses"} or not args.head:
        parser.error("approved branch and exact head required")
    repo=os.environ["GITHUB_REPOSITORY"]; api=API(repo,os.environ["GH_TOKEN"])
    d.mkdir(parents=True,exist_ok=False)
    policy=policy_digest(Path.cwd())
    def candidate(scope):
        return scope,fetch_candidate(api,repo,args.branch,args.head,scope,d/scope,policy)
    with ThreadPoolExecutor(max_workers=9) as pool:
        manifests=dict(pool.map(candidate,SCOPES))
    owner,name=repo.split("/")
    base=f"https://{owner.lower()}.github.io/{name}/"
    previous=download(base+"release.json")
    (d/"public-release.json").write_bytes(previous)
    for scope in SCOPES:
        name=next(iter(PRODUCT_SCOPES[scope]))
        (d/name).write_bytes(download(base+name))
    if download(base+"release.json")!=previous:
        raise ValueError("public baseline changed; retry migration proof")
    (d/"proof.json").write_text(json.dumps({"head":args.head,"test_only":args.branch!="main","manifests":manifests},indent=2))
    check(d)

if __name__=="__main__":
    main()
