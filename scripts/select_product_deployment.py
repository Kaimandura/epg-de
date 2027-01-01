"""Map a successful individual producer or staggered retry tick to its own address."""
import argparse
import json
import os
import hashlib
from pathlib import Path

from release_policy import PRODUCT_SCOPES
from stage_split_release import WORKFLOWS, published_origins
from stage_release import API, select_run
from verify_deployed_release import download

SCOPES = tuple(scope for scope in PRODUCT_SCOPES if scope != "CH")
TIMES = {f"{i*6+1} * * * *":scope for i,scope in enumerate(SCOPES)}
NAMES = {f"Update product {scope}":scope for scope in SCOPES if scope!="MAGENTA"}
NAMES["Update independent Magenta EPG"]="MAGENTA"

def choose(event, producer="", manual="", schedule=""):
    if event=="workflow_run":
        return NAMES[producer]
    if event=="workflow_dispatch" and manual in SCOPES:
        return manual
    if event=="schedule":
        return TIMES[schedule]
    raise ValueError("unapproved individual deployment event")

def pending(api, repository, scope, base, fetch=download):
    previous=json.loads(fetch(base+"release.json"))
    name=next(iter(PRODUCT_SCOPES[scope]))
    origins=published_origins(previous)
    workflow=WORKFLOWS[scope]
    rows=api.get(f"/actions/workflows/{workflow}/runs?branch=main&status=success&per_page=100")["workflow_runs"]
    try:
        run=select_run(rows,repository,workflow)
    except ValueError:
        return False
    old=previous["producers"][origins[name]]
    key=lambda row:(int(row["run_id"]),int(row["run_attempt"]))
    candidate={"run_id":run["id"],"run_attempt":run["run_attempt"]}
    if key(candidate)>key(old):
        return True
    if key(candidate)==key(old):
        return hashlib.sha256(fetch(base+name)).hexdigest()!=old["files"][name]["sha256"]
    return False

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event",required=True)
    parser.add_argument("--producer",default="")
    parser.add_argument("--manual",default="")
    parser.add_argument("--schedule",default="")
    args=parser.parse_args()
    scope=choose(args.event,args.producer,args.manual,args.schedule)
    repo=os.environ["GITHUB_REPOSITORY"]
    owner,name=repo.split("/")
    base=f"https://{owner.lower()}.github.io/{name}/"
    api=API(repo,os.environ["GH_TOKEN"])
    ready=pending(api,repo,scope,base)
    with open(os.environ["GITHUB_OUTPUT"],"a") as f:
        f.write(f"scope={scope}\nready={'true' if ready else 'false'}\n")
    print(scope, "has a new candidate" if ready else "no newer successful candidate")
if __name__=="__main__":
    main()

