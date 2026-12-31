#!/usr/bin/env python3
"""Refresh Samsung schedules immediately before platform export from exact upstream IDs."""
import argparse
import copy
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
import xml.etree.ElementTree as ET
from epg_schedule_quality import assess_schedule
from audit_epg_quality import parse_xmltv_time

REGIONS = ("de", "at", "ch")

# 31 Dec 2026: the three exact CNN regional source IDs deliver overlapping
# listings; do not infer which conflicting programme is correct.
CNN_IDS = {"SamsungTVPlus.at.ATBD800001VA", "SamsungTVPlus.de.DEBD800001S4",
           "SamsungTVPlus.ch.CHBD800001D0"}


def cnn_unambiguous_window(nodes, now):
    """Retain only a genuine continuous window disjoint from every conflict."""
    timed = [(parse_xmltv_time(p.get("start")), parse_xmltv_time(p.get("stop")), p) for p in nodes]
    if any(a is None or b is None or a >= b for a,b,_ in timed):
        return []
    timed.sort(key=lambda t:(t[0],t[1]))
    conflict = set()
    for i,(start,stop,_) in enumerate(timed):
        for j in range(i+1,len(timed)):
            if timed[j][0] >= stop:
                break
            conflict.update((i,j))
    runs = []
    current = []
    for i,(start,stop,p) in enumerate(timed):
        if i in conflict or (current and current[-1][1] != start):
            if current:
                runs.append(current)
            current = []
        if i not in conflict:
            current.append((start,stop,p))
    if current:
        runs.append(current)
    for run in runs:
        if run[0][0] <= now < run[-1][1]:
            return [p for _,_,p in run]
    return []


def refresh(root, candidates, sources, now):
    old_channels = {c.get("id"): c for c in root.findall("channel")}
    replacements = {}
    evidence = {"refreshed": [], "not_refreshed": []}
    by_region = {}
    for region, src in sources.items():
        channels = {c.get("id"): c for c in src.findall("channel")}
        programmes = defaultdict(list)
        for p in src.findall("programme"):
            programmes[p.get("channel")].append(p)
        by_region[region] = channels, programmes
    for cid, rows in candidates.items():
        if not cid.startswith("SamsungTVPlus."):
            continue
        parts = cid.split(".", 2)
        if len(parts) != 3 or parts[1] not in REGIONS:
            continue
        _, region, raw_id = parts
        expected = f"SamsungTVPlus/{region}#{raw_id}"
        exact = [r for r in rows if r.get("xmltv_id") == cid
                 and r.get("attrs",{}).get("xmltv_id") == cid
                 and r.get("attrs",{}).get("site") == "i.mjh.nz"
                 and r.get("attrs",{}).get("site_id") == expected
                 and r.get("source_file")
                 and "auto_name_match" not in r.get("reasons",[])]
        if not exact:
            evidence["not_refreshed"].append({"id":cid,"reason":"no_exact_source"})
            continue
        channel, programmes = by_region[region]
        nodes = programmes.get(raw_id, [])
        if raw_id not in channel or not nodes:
            evidence["not_refreshed"].append({"id":cid,"reason":"missing_source_schedule"})
            continue
        assessment = assess_schedule(nodes, now, 4, timedelta(0), minimum_contiguous_hours=4)
        excluded = []
        if (not assessment.adequate and cid in CNN_IDS and assessment.overlap_count
                and not assessment.invalid_count and not assessment.duplicate_count):
            window = cnn_unambiguous_window(nodes, now)
            candidate = assess_schedule(window, now, 4, timedelta(0), minimum_contiguous_hours=4)
            if candidate.adequate:
                chosen = set(window)
                excluded = [ET.tostring(p, encoding="unicode") for p in nodes if p not in chosen]
                nodes, assessment = window, candidate
        if not assessment.adequate:
            evidence["not_refreshed"].append({"id":cid,"reason":"source_quality_failed"})
            continue
        if cid not in old_channels:
            ch = copy.deepcopy(channel[raw_id])
            ch.set("id",cid)
            if not any((n.text or "").strip() for n in ch.findall("display-name")):
                evidence["not_refreshed"].append({"id":cid,"reason":"missing_display_name"})
                continue
            root.insert(0,ch)
        replacements[cid] = []
        for p in nodes:
            row = copy.deepcopy(p)
            row.set("channel",cid)
            replacements[cid].append(row)
        evidence["refreshed"].append({"id":cid,"source":expected,"programmes":len(nodes),
                                     "contiguous_until":assessment.contiguous_until.isoformat()})
        if excluded:
            evidence["refreshed"][-1].update(
                mode="exact_conflict_free_window", excluded_original_records=excluded)
    for p in root.findall("programme"):
        if p.get("channel") in replacements:
            root.remove(p)
    for cid in sorted(replacements):
        root.extend(replacements[cid])
    return evidence

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master",type=Path,required=True)
    parser.add_argument("--candidates",type=Path,required=True)
    parser.add_argument("--source-dir",type=Path,required=True)
    parser.add_argument("--report",type=Path,required=True)
    args=parser.parse_args()
    tree=ET.parse(args.master)
    paths={r:args.source_dir/f"{r}.xml" for r in REGIONS}
    sources={r:ET.parse(p).getroot() for r,p in paths.items()}
    for root in sources.values():
        if root.tag!="tv":
            raise ValueError("unexpected source XML")
    candidates=json.loads(args.candidates.read_text())["channels"]
    now=datetime.now(timezone.utc)
    result=refresh(tree.getroot(),candidates,sources,now)
    result["time"]=now.isoformat()
    result["source_sha256"]={r:hashlib.sha256(p.read_bytes()).hexdigest() for r,p in paths.items()}
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(result,indent=2))
    if not result["refreshed"]:
        raise ValueError("no verified Samsung programmes refreshed")
    temp=args.master.with_suffix(".refresh.tmp")
    tree.write(temp,encoding="utf-8",xml_declaration=True)
    temp.replace(args.master)
    print(f"Samsung exact refresh: {len(result['refreshed'])} refreshed; {len(result['not_refreshed'])} not refreshed")

if __name__=="__main__":
    main()

