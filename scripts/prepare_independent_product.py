"""Reconcile and validate exactly one real product against authenticated public LKG."""
from __future__ import annotations
import argparse
import csv
import gzip
import hashlib
import re
import json
import shutil
import subprocess
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta
import xml.etree.ElementTree as ET
from collections import defaultdict
from zoneinfo import ZoneInfo
from urllib.parse import urlparse
from refresh_verified_de_programmes import JsonLd, fetch as fetch_schedule, programme
from audit_programme_freshness import stamp
from epg_schedule_quality import assess_schedule
from release_policy import DETACHED_MASTER_IDS, RETIRED_2027_MASTER_IDS
from country_scope import is_swiss_id

from release_policy import PRODUCT_SCOPES, inspect
from reconcile_release import reconcile, compare_lkg
from release_bundle import sha256
from stage_split_release import published_origins, inventory, verify_receiver_continuity, verify_samsung_master_migration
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

def verify_retention(old, new, samsung_baseline=None):
    return verify_receiver_continuity(inventory(old),inventory(new),
        inventory(samsung_baseline) if samsung_baseline is not None else None)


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

def recover_missing_current_master(raw, baseline, destination, now):
    """Reuse only unmodified, still-current original published records.

    Both dates and titles remain untouched. Unavailable or stale records
    remain missing and the unchanged retention gate rejects the candidate.
    A verified public baseline is required by the production caller.
    """
    with gzip.open(raw, "rb") as stream:
        candidate=ET.parse(stream).getroot()
    with gzip.open(baseline, "rb") as stream:
        previous=ET.parse(stream).getroot()
    if candidate.tag != "tv" or previous.tag != "tv":
        raise ValueError("receiver recovery requires XMLTV roots")
    current={c.get("id") for c in candidate.findall("channel")}
    missing={c.get("id"):c for c in previous.findall("channel")
             if c.get("id") not in current and c.get("id") not in DETACHED_MASTER_IDS
             and not is_swiss_id(c.get("id"))}
    rows=defaultdict(list)
    for node in previous.findall("programme"):
        if node.get("channel") in missing:
            rows[node.get("channel")].append(node)
    restored=[]
    for cid,channel in sorted(missing.items()):
        hours=24 if cid=="Silverline.de" else 4
        assessment=assess_schedule(rows[cid],now,hours,timedelta(0),
                                   minimum_contiguous_hours=hours)
        if not assessment.adequate:
            continue
        candidate.insert(0,channel)
        candidate.extend(rows[cid])
        restored.append({"id":cid,"programmes":len(rows[cid]),
                         "contiguous_until":assessment.contiguous_until.isoformat()})
    if restored:
        destination.parent.mkdir(parents=True,exist_ok=True)
        with destination.open("wb") as target, gzip.GzipFile(filename="",fileobj=target,mode="wb",mtime=0) as stream:
            ET.ElementTree(candidate).write(stream,encoding="utf-8",xml_declaration=True)
        return destination,restored
    return raw,restored


ONET_1LIVE = "https://programtv.onet.pl/program-tv/einslive-427"
WDR_1LIVE = "WDR1Live.de@SD"
WARSAW = ZoneInfo("Europe/Warsaw")

def onet_1live_day(body, day):
    """Existing exact upstream receiver; accept only this dated complete list."""
    html=body.decode("utf-8")
    if len(re.findall(r'<h1>\s*Program EinsLive\s*</h1>',html))!=1:
        raise ValueError("unexpected EinsLive station identity")
    canonical=re.findall(r'<link\s+rel="canonical"\s+href="([^"]+)"',html)
    if len(canonical)!=1 or canonical[0].split("?",1)[0]!=ONET_1LIVE:
        raise ValueError("unexpected EinsLive canonical identity")
    dates=re.findall(r'<span class="date">[^<]*<span>(\d{4}-\d{2}-\d{2})</span>',html)
    if dates!=[day.isoformat()]:
        raise ValueError("EinsLive page date mismatch")
    parser=JsonLd()
    parser.feed(html)
    lists=[doc["itemListElement"] for doc in parser.documents
           if isinstance(doc,dict) and doc.get("@type")=="ItemList" and isinstance(doc.get("itemListElement"),list)]
    if len(lists)!=1 or not lists[0]:
        raise ValueError("EinsLive schedule is empty or ambiguous")
    rows=[]
    for position,row in enumerate(lists[0],1):
        item=row["item"]
        if row.get("position")!=position or item.get("@type")!="BroadcastEvent":
            raise ValueError("EinsLive schedule row mismatch")
        url=urlparse(item["url"])
        if url.scheme!="https" or url.hostname!="programtv.onet.pl" or not url.path.startswith("/tv/"):
            raise ValueError("unexpected broadcast event identity")
        dt=datetime.fromisoformat(item["startDate"])
        title=item["name"].strip()
        if not title or dt.tzinfo is None or dt.astimezone(WARSAW).date() not in {day,day+timedelta(days=1)}:
            raise ValueError("invalid EinsLive start/title")
        rows.append((dt.astimezone(timezone.utc),title))
    if rows!=sorted(rows) or len({dt for dt,_ in rows})!=len(rows):
        raise ValueError("EinsLive starts must be strictly increasing")
    if rows[0][0].astimezone(WARSAW).date()!=day or rows[-1][0].astimezone(WARSAW).date()!=day+timedelta(days=1):
        raise ValueError("EinsLive day has no verified midnight boundary")
    return rows

def onet_1live_grid(now, fetch=fetch_schedule):
    # The upstream Onet parser defaults the last daily row to one hour, which
    # truncates Die junge Nacht der ARD. Derive stops solely from the following
    # explicitly dated start in consecutive source pages; omit the terminal row.
    today=now.astimezone(WARSAW).date()
    starts=[]
    evidence=[]
    for offset in (-1,0,1,2):
        day=today+timedelta(days=offset)
        url=ONET_1LIVE+"?dzien="+str(offset)
        body=fetch(url)
        rows=onet_1live_day(body,day)
        if starts and rows[0][0]<=starts[-1][0]:
            raise ValueError("EinsLive day boundaries conflict")
        starts.extend(rows)
        evidence.append({"url":url,"day":day.isoformat(),"sha256":hashlib.sha256(body).hexdigest(),
                         "start_count":len(rows)})
    programmes=[programme(WDR_1LIVE,a.isoformat(),b.isoformat(),title)
                for (a,title),(b,_) in zip(starts,starts[1:])]
    return programmes,evidence

def refresh_1live(raw, baseline, destination, now, fetch=fetch_schedule):
    """Target only already-published 1LIVE; never manufacture missing times."""
    with gzip.open(raw,"rb") as stream:
        candidate=ET.parse(stream).getroot()
    with gzip.open(baseline,"rb") as stream:
        previous=ET.parse(stream).getroot()
    old_channels=[c for c in previous.findall("channel") if c.get("id")==WDR_1LIVE]
    if len(old_channels)!=1:
        return raw,{"status":"not_in_public_baseline"}
    channels=[c for c in candidate.findall("channel") if c.get("id")==WDR_1LIVE]
    if len(channels)>1:
        raise ValueError("ambiguous 1LIVE candidate identity")
    def names(c):
        return {(n.text or "").strip().casefold() for n in c.findall("display-name")}
    if channels and not names(channels[0])&names(old_channels[0]):
        raise ValueError("1LIVE receiver identity differs from baseline")
    old=[p for p in candidate.findall("programme") if p.get("channel")==WDR_1LIVE]
    existing=assess_schedule(old,now,12,timedelta(0),minimum_contiguous_hours=12)
    if channels and existing.adequate:
        return raw,{"status":"retained_adequate_current_source","contiguous_until":existing.contiguous_until.isoformat()}
    try:
        source,evidence=onet_1live_grid(now,fetch)
        assessment=assess_schedule(source,now,24,timedelta(0),minimum_contiguous_hours=24)
        if not assessment.adequate:
            raise ValueError("1LIVE source not continuously adequate")
        # Require time/title corroboration against already authenticated
        # records. Generic source titles are matched to original title prefix.
        baseline_rows=[p for p in previous.findall("programme") if p.get("channel")==WDR_1LIVE]
        timed={(stamp(p.get("start")),p.findtext("title","").split(" : ",1)[0].strip().casefold())
               for p in baseline_rows+old}
        matches={(stamp(p.get("start")),p.findtext("title","").strip().casefold())
                 for p in source}&timed
        if len(matches)<3:
            raise ValueError("1LIVE source lacks exact timed title corroboration")
        first=stamp(source[0].get("start")); last=stamp(source[-1].get("stop"))
        # Keep richer original metadata only where both original times and
        # title agree with the verified source. A truncated row never matches.
        def identity(p):
            return (stamp(p.get("start")),stamp(p.get("stop")),
                    p.findtext("title","").split(" : ",1)[0].strip().casefold())
        known={identity(p):p for p in baseline_rows+old}
        confirmed=[known.get(identity(p),p) for p in source]
        # Preserve source rows outside the verified grid, never clip a row.
        # The old terminal row at the last announced start is not certified.
        keep=[p for p in old if stamp(p.get("stop"))<=first or stamp(p.get("start"))>last]
        if not channels:
            candidate.insert(0,old_channels[0])
        for p in old:
            candidate.remove(p)
        candidate.extend(keep+confirmed)
        destination.parent.mkdir(parents=True,exist_ok=True)
        with destination.open("wb") as target, gzip.GzipFile(filename="",fileobj=target,mode="wb",mtime=0) as stream:
            ET.ElementTree(candidate).write(stream,encoding="utf-8",xml_declaration=True)
        return destination,{"status":"verified_exact_source","source":evidence,
                            "programme_count":len(source),"exact_timed_title_matches":len(matches),
                            "unchanged_original_matches":sum(identity(p) in known for p in source),
                            "contiguous_until":assessment.contiguous_until.isoformat(),
                            "stop_basis":"next explicitly dated start; terminal omitted"}
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:
        # Keep existing bytes, and never bypass the final strict gate.
        return raw,{"status":"source_not_verified","reason":str(exc)}

def archive_master_retirements(baseline, destination):
    """Preserve exact previously published XML nodes, including original times."""
    with gzip.open(baseline,"rb") as stream:
        root=ET.parse(stream).getroot()
    archive=ET.Element("tv", root.attrib)
    counts={}
    for node in root:
        cid=node.get("id") if node.tag=="channel" else node.get("channel")
        if cid not in RETIRED_2027_MASTER_IDS:
            continue
        archive.append(node)
        if node.tag=="programme":
            counts[cid]=counts.get(cid,0)+1
        else:
            counts.setdefault(cid,0)
    if counts:
        with destination.open("wb") as target, gzip.GzipFile(filename="",fileobj=target,mode="wb",mtime=0) as stream:
            ET.ElementTree(archive).write(stream,encoding="utf-8",xml_declaration=True)
        return {"sha256":sha256(destination),"file":destination.name,"programme_counts":counts}
    return {}

def master_only_baseline(baseline, samsung, destination):
    before=inventory(baseline)
    moved=verify_samsung_master_migration(before,{},inventory(samsung))
    with gzip.open(baseline,"rb") as stream:
        root=ET.parse(stream).getroot()
    for node in list(root):
        cid=node.get("id") if node.tag=="channel" else node.get("channel")
        if cid in moved or cid in RETIRED_2027_MASTER_IDS:
            root.remove(node)
    destination.parent.mkdir(parents=True,exist_ok=True)
    with destination.open("wb") as target, gzip.GzipFile(filename="",fileobj=target,mode="wb",mtime=0) as stream:
        ET.ElementTree(root).write(stream,encoding="utf-8",xml_declaration=True)
    return destination,sorted(moved)


def prepare(scope, raw, output, baseline, mapping=None, playlist=None, samsung_baseline=None):
    name,stem=next(iter(PRODUCT_SCOPES[scope].items()))
    if scope not in THRESHOLDS:
        raise ValueError("unsupported new producer scope")
    # Use the existing identity reconciliation; no sibling product inputs.
    public_baseline=baseline
    moved=[]
    if scope=="DE_MASTER" and samsung_baseline is not None:
        baseline,moved=master_only_baseline(baseline,samsung_baseline,output.parent/(output.name+"-master-baseline.xml.gz"))
    prior_ids = frozenset(inventory(baseline))
    original_raw=raw
    recovered=[]
    wdr_refresh={}
    if scope == "DE_MASTER":
        raw,recovered=recover_missing_current_master(raw,baseline,
            output.parent/(output.name+"-recovered-input.xml.gz"),datetime.now(timezone.utc))
        raw,wdr_refresh=refresh_1live(raw,baseline,output.parent/(output.name+"-1live-source.xml.gz"),datetime.now(timezone.utc))
    report=reconcile({name:raw},output,scope,mapping,preferred_ids=prior_ids)
    report["wdr_1live_source_repair"]=wdr_refresh
    report["current_baseline_recovery"]={"original_candidate_sha256":sha256(original_raw),
        "authenticated_baseline_sha256":sha256(public_baseline),"restored":recovered}
    if samsung_baseline is not None:
        report["samsung_ownership_migration"]={"receiver_ids":moved,"destination":"DE-SAMSUNG.xml.gz",
            "public_master_sha256":sha256(public_baseline),"retained_samsung_sha256":sha256(samsung_baseline)}
        report["official_2027_retirements"]={"receiver_ids":sorted(set(inventory(public_baseline))&RETIRED_2027_MASTER_IDS),
            "sources":["https://hilfe.ard.de/artikel/abschaltung-fernsehprogramme/",
                       "https://www.lilotv.de/abschaltung/",
                       "https://www.rijksoverheid.nl/actueel/nieuws/2026/04/30/definitief-besluit-beeindiging-npo-campus-radio-en-npo-soul--jazz-npo-2-extra-bvn-en-bvn-online"],
            "public_records_archive":archive_master_retirements(public_baseline,output/"official-retired-public.xml.gz")}
    (output/"reconciliation.json").write_text(json.dumps(report,indent=2))
    before=reconcile({name:baseline},output/"baseline",scope,preferred_ids=prior_ids)
    migrations=compare_lkg(report,before,scope)
    result=output/stem
    verify_retention(public_baseline,result,samsung_baseline if scope=="DE_MASTER" else None)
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
    samsung=fetch_baseline(args.base_url,"DE-SAMSUNG.xml.gz","samsung.xml.gz",args.baseline_dir) if args.scope=="DE_MASTER" else None
    prepare(args.scope,args.raw,args.output,old,args.mapping,args.playlist,samsung)


if __name__=="__main__":
    main()

