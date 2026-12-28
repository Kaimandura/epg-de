"""Repair only CrimeTime's leading source gap with authenticated original public events."""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from epg_schedule_quality import assess_schedule
from audit_epg_quality import parse_xmltv_time
from verify_deployed_release import download

CID = "CrimeTime.de@SD"
MASTER = "DE-MASTER.xml.gz"
BASE = "https://kaimandura.github.io/epg-de/"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def records(root):
    return [p for p in root.findall("programme") if p.get("channel") == CID]


def adequate(rows, now):
    return assess_schedule(rows, now, 4, timedelta(0), minimum_contiguous_hours=4).adequate


def interval(p):
    return (parse_xmltv_time(p.get("start", "")), parse_xmltv_time(p.get("stop", "")))


def fingerprint(p):
    return (*interval(p), (p.findtext("title") or "").strip().casefold())


def repair(root, baseline, now):
    current = records(root)
    if adequate(current, now):
        return {"channel": CID, "status": "current_source_adequate", "added": 0}
    old = records(baseline)
    def names(r):
        channels = [c for c in r.findall("channel") if c.get("id") == CID]
        if len(channels) != 1:
            raise ValueError("ambiguous or absent CrimeTime receiver")
        return {(n.text or "").strip().casefold() for n in channels[0].findall("display-name")} - {""}
    if not names(root) & names(baseline):
        raise ValueError("CrimeTime receiver identity differs")
    if not adequate(old, now):
        raise ValueError("public CrimeTime original schedule is no longer adequate")
    if not assess_schedule(current, now, 4, timedelta(0)).valid:
        raise ValueError("new CrimeTime records structurally invalid")
    future = [p for p in current if interval(p)[1] > now]
    if not future:
        raise ValueError("no current source horizon to corroborate")
    first = min(interval(p)[0] for p in future)
    if first <= now:
        raise ValueError("not a leading source gap")
    # Prove same feed with several exact upcoming timed titles; never bridge
    # a gap from a schedule that disagrees with the refreshed source.
    upcoming = {fingerprint(p) for p in future if interval(p)[0] < first + timedelta(hours=12)}
    known = {fingerprint(p) for p in old}
    if len(upcoming & known) < 3 or not upcoming <= known:
        raise ValueError("no matching future original schedule proof")
    bridge = [p for p in old if interval(p)[1] > now and interval(p)[1] <= first]
    if not bridge or not adequate(current + bridge, now):
        raise ValueError("original public records cannot close the leading gap")
    # All original intervals and metadata are retained literally. No retiming.
    root.extend(deepcopy(p) for p in bridge)
    return {"channel": CID, "status": "retained_verified_public_prefix",
            "added": len(bridge), "matched_future_records": len(upcoming),
            "records": [{"start": p.get("start"), "stop": p.get("stop"),
                         "title": p.findtext("title")} for p in bridge]}


def fetch_public(fetch=download):
    manifest_bytes = fetch(BASE + "release.json")
    data = fetch(BASE + MASTER)
    manifest = json.loads(manifest_bytes)
    if manifest["schema"] != 1:
        raise ValueError("unrecognized public release manifest")
    # Legacy schema-1 Pages manifests have no product_origins. The Master
    # belonged to DE; an explicit modern mapping must still resolve exactly.
    origin = manifest["product_origins"][MASTER] if "product_origins" in manifest else "DE"
    if sha(data) != manifest["producers"][origin]["files"][MASTER]["sha256"]:
        raise ValueError("public CrimeTime baseline provenance mismatch")
    if fetch(BASE + "release.json") != manifest_bytes:
        raise ValueError("public baseline changed during fetch")
    return ET.fromstring(gzip.decompress(data)), sha(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    root = ET.parse(args.master).getroot()
    now = datetime.now(timezone.utc)
    if adequate(records(root), now):
        result = {"channel": CID, "status": "current_source_adequate", "added": 0}
    else:
        try:
            baseline, digest = fetch_public()
            result = repair(root, baseline, now)
            if not adequate(records(root), datetime.now(timezone.utc)):
                raise ValueError("CrimeTime coverage expired during repair")
            result["baseline_sha256"] = digest
            tmp = args.master.with_suffix(".crimetime.tmp")
            ET.ElementTree(root).write(tmp, encoding="utf-8", xml_declaration=True)
            tmp.replace(args.master)
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
            result = {"channel": CID, "status": "deferred_for_final_gate", "reason": str(exc)}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))
    # A deferred repair never waives the existing final product gate.


if __name__ == "__main__":
    main()
