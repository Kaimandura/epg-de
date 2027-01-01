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
# Incident 53137654427: overlapping expired source rows prevent the
# intact current schedule from reaching the existing strict quality gate.
EXPIRED_OVERLAP_REPAIR = {
    "SamsungTVPlus.at.AT4100001P2": "Mark Rober TV",
    "SamsungTVPlus.de.DE4100001GN": "Mark Rober TV",
    "SamsungTVPlus.de.DE2000007B5": "Tennis+",
}

def recover_current_schedule(cid, nodes, channel, now, assessment):
    """Quarantine expired records only; never choose between live conflicts."""
    expected = EXPIRED_OVERLAP_REPAIR.get(cid)
    if (expected is None or channel is None
            or [n.text for n in channel.findall("display-name")] != [expected]
            or assessment.invalid_count or not (assessment.overlap_count or assessment.duplicate_count)):
        return None
    expired = [p for p in nodes if parse_xmltv_time(p.get("stop")) <= now]
    current = [p for p in nodes if parse_xmltv_time(p.get("stop")) > now]
    if not expired:
        return None
    result = assess_schedule(current, now, 4, timedelta(0), minimum_contiguous_hours=4)
    if not result.adequate:
        return None
    return current, result, [ET.tostring(p, encoding="unicode") for p in expired]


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
        quarantined = []
        if not assessment.adequate:
            # The normal source check is unchanged. For the three reviewed
            # identities only, isolate historical conflicts and independently
            # revalidate every record that can still appear in the EPG.
            unique = sum(c.get("id") == raw_id for c in sources[region].findall("channel")) == 1
            recovered = recover_current_schedule(cid, nodes, channel.get(raw_id), now, assessment) if unique else None
            if recovered is None:
                evidence["not_refreshed"].append({"id":cid,"reason":"source_quality_failed"})
                continue
            nodes, assessment, quarantined = recovered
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
        record = {"id":cid,"source":expected,"programmes":len(nodes),
                  "contiguous_until":assessment.contiguous_until.isoformat()}
        if quarantined:
            record["quarantined_expired_source_xml"] = quarantined
        evidence["refreshed"].append(record)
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
