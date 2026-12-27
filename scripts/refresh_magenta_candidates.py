"""Individually refresh existing Magenta receivers; never manufacture schedules."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from refresh_exact_de_providers import refresh
from refresh_verified_de_programmes import evaluate
from release_bundle import sha256
from audit_logo_reachability import check_url
from audit_public_logo_decode import decode_image
from stage_split_release import MAGENTA, published_origins, inventory

TARGETS = ("TOPSERIEN.de@HD", "RennsteigTV.de@SD")


def index(root):
    channels, records = {}, {}
    for c in root.findall("channel"):
        cid = c.get("id")
        if not cid or cid in channels:
            raise ValueError(f"Ambiguous channel ID: {cid}")
        channels[cid] = c
        records[cid] = []
    for p in root.findall("programme"):
        cid = p.get("channel")
        if cid not in channels:
            raise ValueError(f"Orphan programme: {cid}")
        records[cid].append(p)
    return channels, records


def repair(root, baseline, now, epg_root, refresh_source=refresh):
    current, programmes = index(root)
    previous, old_programmes = index(baseline)
    report = []
    for cid in TARGETS:
        if cid not in previous:
            raise ValueError(f"Previously published receiver absent from baseline: {cid}")
        candidate = ET.Element("tv")
        candidate.append(deepcopy(current.get(cid, previous[cid])))
        candidate.extend(deepcopy(programmes.get(cid, [])))
        source = []
        if cid == TARGETS[0]:
            try:
                source = refresh_source(candidate, now, epg_root)
            except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
                source = [{"error": str(exc)}]
        new = candidate.findall("programme")
        # Never pass another receiver's schedule into this candidate's gate.
        if any(p.get("channel") != cid for p in new):
            raise ValueError(f"Source identity mismatch: {cid}")
        if evaluate(cid, new, now).adequate:
            status = "current_or_verified_source"
        elif evaluate(cid, old_programmes[cid], now).adequate:
            candidate = ET.Element("tv")
            candidate.append(deepcopy(previous[cid]))
            candidate.extend(deepcopy(old_programmes[cid]))
            status = "retained_verified_public_records"
        else:
            report.append({"channel": cid, "status": "deferred_no_adequate_schedule", "source": source})
            continue
        if cid in current:
            root.remove(current[cid])
        for p in programmes.get(cid, []):
            root.remove(p)
        root.insert(0, candidate.find("channel"))
        root.extend(candidate.findall("programme"))
        report.append({"channel": cid, "status": status, "source": source,
                       "programmes": len(candidate.findall("programme"))})
    return report


def audit_candidates(root, now, logo_check=lambda url: check_url(url, decode_image=decode_image)):
    channels, programmes = index(root)
    results = []
    for cid in TARGETS:
        channel = channels.get(cid)
        schedule_ok = channel is not None and evaluate(cid, programmes[cid], now).adequate
        urls = [node.get("src") for node in channel.findall("icon") if node.get("src")] if channel is not None else []
        logos = [logo_check(url) for url in urls]
        results.append({"channel": cid, "schedule_ok": schedule_ok, "logos": logos,
                        "status": "passed" if schedule_ok and logos and all(logo["ok"] for logo in logos) else "failed"})
    return results


def assert_retained(baseline, candidate):
    old_ids, new_ids = set(inventory(baseline)), set(inventory(candidate))
    if old_ids - new_ids:
        raise ValueError("Magenta receiver IDs missing after reconciliation: " + repr(sorted(old_ids - new_ids)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--release-manifest", type=Path)
    parser.add_argument("--epg-root", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--verify-retained", type=Path)
    parser.add_argument("--audit-candidates", type=Path)
    args = parser.parse_args()
    if args.audit_candidates:
        if not args.report:
            parser.error("--audit-candidates requires --report")
        with gzip.open(args.audit_candidates, "rb") as stream:
            rows = audit_candidates(ET.parse(stream).getroot(), datetime.now(timezone.utc))
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(rows, indent=2))
        print(json.dumps(rows))
        if any(row["status"] != "passed" for row in rows):
            raise SystemExit(1)
        return
    if args.verify_retained:
        assert_retained(args.baseline, args.verify_retained)
        return
    if not all((args.master, args.release_manifest, args.epg_root, args.report)):
        parser.error("repair requires master, release-manifest, epg-root and report")
    previous = json.loads(args.release_manifest.read_text())
    origin = published_origins(previous)[MAGENTA]
    if sha256(args.baseline) != previous["producers"][origin]["files"][MAGENTA]["sha256"]:
        raise ValueError("Magenta baseline does not match published provenance")
    root = ET.parse(args.master).getroot()
    with gzip.open(args.baseline, "rb") as stream:
        baseline = ET.parse(stream).getroot()
    report = repair(root, baseline, datetime.now(timezone.utc), args.epg_root)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    temp = args.master.with_suffix(".candidate-refresh.xml")
    ET.ElementTree(root).write(temp, encoding="utf-8", xml_declaration=True)
    temp.replace(args.master)


if __name__ == "__main__":
    main()
