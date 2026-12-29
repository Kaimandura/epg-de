"""Repair The Pet Collective only from the authenticated previous public feed."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from refresh_crimetime import fetch_public
from repair_exact_leading_gap import original_prefix, adequate

CID = "ThePetCollective.us@UK"


def records(root):
    return [p for p in root.findall("programme") if p.get("channel") == CID]


def names(root):
    channels = [c for c in root.findall("channel") if c.get("id") == CID]
    if len(channels) != 1:
        return set()
    return {(n.text or "").strip().casefold() for n in channels[0].findall("display-name")} - {""}


def repair(root, baseline, now):
    current = records(root)
    if adequate(current, now):
        return {"channel": CID, "status": "current_source_adequate", "added": 0}
    if not names(root) & names(baseline):
        raise ValueError("unverified Pet Collective channel identity")
    # Both versions use the exact same receiver ID. In the actual incident,
    # the new feed appends episode names after ' | ' to the original series
    # title; matching consecutive exact intervals guards against a different feed.
    bridge = original_prefix(current, records(baseline), now, delimiters=(" | ",))
    if not bridge:
        raise ValueError("no unambiguous original leading programme proof")
    root.extend(bridge)
    return {"channel": CID, "status": "retained_verified_public_prefix",
            "added": len(bridge), "records": [
                {"start":p.get("start"),"stop":p.get("stop"),"title":p.findtext("title")} for p in bridge]}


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
                raise ValueError("verified coverage expired before write")
            result["baseline_sha256"] = digest
            tmp = args.master.with_suffix(".pet-collective.tmp")
            ET.ElementTree(root).write(tmp, encoding="utf-8", xml_declaration=True)
            tmp.replace(args.master)
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
            result = {"channel":CID,"status":"deferred_for_final_gate","reason":str(exc)}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
