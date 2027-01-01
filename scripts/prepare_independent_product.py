"""Reconcile and validate exactly one real product against authenticated public LKG."""
from __future__ import annotations
import argparse
import csv
import gzip
import json
import shutil
import subprocess
import sys
from pathlib import Path
from datetime import datetime, timezone

from release_policy import PRODUCT_SCOPES, inspect
from reconcile_release import reconcile, compare_lkg
from release_bundle import sha256
from stage_split_release import published_origins, inventory
from audit_usa_epgs import playlist_ids, audit_xml
from stage_core_release import check_core
from verify_deployed_release import download

THRESHOLDS = {
    "DE_MASTER": (25,100), "DE_SAMSUNG": (20,1000), "DE_PLUTO": (50,1000),
    "DE_AMAZON": (10,1500), "MAGENTA": (150,10000),
    "USA_MASTER": (100,5000), "USA_FAST": (100,5000),
    "USA_SPORTS": (100,5000), "USA_LOCAL": (1000,100000),
}
PREFIXES={"DE_SAMSUNG":"SamsungTVPlus.","DE_PLUTO":"PlutoTV.","DE_AMAZON":"AmazonPrime.de."}
CATEGORIES={"USA_MASTER":"main","USA_FAST":"fast","USA_LOCAL":"local","USA_SPORTS":"sports"}

def verify_retention(old, new):
    before, after=inventory(old), inventory(new)
    missing=set(before)-set(after)
    if missing:
        raise ValueError("published receiver IDs missing: "+repr(sorted(missing)[:30]))
    for cid in before:
        if not before[cid]&after[cid]:
            raise ValueError("receiver identity changed: "+cid)

def fetch_baseline(base, name, stem, directory, fetch=download):
    directory.mkdir(parents=True,exist_ok=True)
    manifest=json.loads(fetch(base+"release.json"))
    origin=published_origins(manifest)[name]
    dest=directory/stem
    dest.write_bytes(fetch(base+name))
    if sha256(dest)!=manifest["producers"][origin]["files"][name]["sha256"]:
        raise ValueError("public baseline hash mismatch: "+name)
    return dest

def validate_mapping(scope, output, mapping, playlist, old, baseline_mapping=None):
    cat=CATEGORIES[scope]
    xml=output/next(iter(PRODUCT_SCOPES[scope].values())).removesuffix(".gz")
    stats, ids, errors=audit_xml(xml)
    if errors:
        raise ValueError("USA product XML audit failed: "+repr(errors[:10]))
    official=playlist_ids(playlist)
    with (output/"usa-channel-mapping.csv").open(newline="",encoding="utf-8") as f:
        rows=list(csv.DictReader(f))
    seen=set()
    for row in rows:
        cid=row["xmltv_id"]
        if cid in seen or cid not in official or row["category"]!=cat or row["canonical_xmltv_id"] not in ids or int(row["programme_count"])<1:
            raise ValueError("USA invalid category mapping: "+repr(row))
        seen.add(cid)
    # Existing official playlist IDs per category cannot disappear; the
    # aggregate mapping threshold is no longer a shared release dependency.
    old_official=set(inventory(old))&official
    if not old_official <= ids or len(seen| (ids&official))<len(old_official):
        raise ValueError("USA category playlist coverage regressed")
    with (output/"usa-coverage.csv").open(newline="",encoding="utf-8") as f:
        coverage=list(csv.DictReader(f))
    if len(coverage)!=1 or coverage[0]["category"]!=cat or int(coverage[0]["channel_count"])!=stats["channels"] or int(coverage[0]["programme_count"])!=stats["programmes"]:
        raise ValueError("USA category coverage evidence mismatch")

def prepare(scope, raw, output, baseline, mapping=None, playlist=None):
    name,stem=next(iter(PRODUCT_SCOPES[scope].items()))
    if scope not in THRESHOLDS:
        raise ValueError("unsupported new producer scope")
    # Use the existing identity reconciliation; no sibling product inputs.
    report=reconcile({name:raw},output,scope,mapping)
    before=reconcile({name:baseline},output/"baseline",scope)
    migrations=compare_lkg(report,before,scope)
    result=output/stem
    verify_retention(baseline,result)
    channels,programmes=THRESHOLDS[scope]
    xml=output/stem.removesuffix(".gz")
    baseline_xml=output/"baseline-original.xml"
    with gzip.open(baseline,"rb") as source,baseline_xml.open("wb") as target:
        shutil.copyfileobj(source,target)
    args=[sys.executable,"scripts/validate_epg.py",str(xml),"--gzip",str(result),
          "--skip-pre-validation-cleanup","--min-channels",str(channels),
          "--min-programmes",str(programmes),"--require-display-names",
          "--require-programme-titles","--reject-empty-icons","--baseline",str(baseline_xml),
          "--min-baseline-programme-ratio","0.55" if scope.startswith("USA_") else "0.60",
          "--min-baseline-active-channel-ratio","0.65" if scope.startswith("USA_") else "0.70"]
    # The validator checks the existing gzip roundtrip without modifying it.
    before_hash=sha256(result)
    subprocess.run(args,check=True)
    if sha256(result)!=before_hash:
        raise ValueError("validation modified reconciled product data")
    if scope in PREFIXES:
        subprocess.run([sys.executable,"scripts/validate_channel_namespace.py",str(xml),"--require-prefix",PREFIXES[scope]],check=True)
    if scope=="DE_AMAZON":
        cfg=json.loads(Path("config/amazon-prime-de.json").read_text())
        ids=set(inventory(result))
        missing={cfg["namespace"]+"."+r["key"] for r in cfg["channels"] if r.get("required")}-ids
        if missing:
            raise ValueError("Amazon required IDs missing: "+repr(sorted(missing)))
    if scope in CATEGORIES:
        if mapping is None or playlist is None:
            raise ValueError("USA product requires official mapping evidence")
        validate_mapping(scope,output,mapping,playlist,baseline)
    report["lkg"]={"status":"passed","baseline_outputs":before["outputs"],"ownership_migrations":migrations,"retained_ids":sorted(inventory(baseline))}
    (output/"reconciliation.json").write_text(json.dumps(report,indent=2))
    print("Individually reconciled and preserved",scope,len(inventory(result)))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope",choices=sorted(THRESHOLDS),required=True)
    parser.add_argument("--raw",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--baseline-dir",type=Path,required=True)
    parser.add_argument("--base-url",required=True)
    parser.add_argument("--mapping",type=Path)
    parser.add_argument("--playlist",type=Path)
    args=parser.parse_args()
    name,stem=next(iter(PRODUCT_SCOPES[args.scope].items()))
    old=fetch_baseline(args.base_url,name,stem,args.baseline_dir)
    prepare(args.scope,args.raw,args.output,old,args.mapping,args.playlist)


if __name__=="__main__":
    main()

