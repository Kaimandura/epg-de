#!/usr/bin/env python3
"""Separate Pluto source candidates without dropping shared non-Pluto schedules."""
import argparse
import json
import gzip
import xml.etree.ElementTree as ET
from pathlib import Path
from isolate_platform_candidates import write_channels_xml

def is_pluto_source(candidate):
    attrs = candidate.get("attrs", {})
    site = attrs.get("site")
    # Upstream i.mjh.nz explicitly uses PlutoTV/<region>#<id> for Pluto.
    # Do not exclude SamsungTVPlus, Plex, or any other provider on this host.
    return site == "pluto.tv" or (
        site == "i.mjh.nz" and str(attrs.get("site_id", "")).startswith("PlutoTV/")
    )

def partition(channels):
    core, pluto, withheld = {}, {}, {}
    for cid, candidates in channels.items():
        if cid.startswith("PlutoTV."):
            pluto[cid] = candidates
            continue
        keep = [c for c in candidates if not is_pluto_source(c)]
        dropped = [c for c in candidates if is_pluto_source(c)]
        if keep:
            core[cid] = keep
        if dropped:
            withheld[cid] = dropped
    return core, pluto, withheld

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates", type=Path, required=True)
    parser.add_argument("--channels", type=Path, required=True)
    parser.add_argument("--baseline-master", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    payload = json.loads(args.candidates.read_text())
    core, pluto, withheld = partition(payload["channels"])
    if "Silverline.de" not in core:
        raise ValueError("core partition lost Silverline")
    args.evidence.mkdir(parents=True, exist_ok=True)
    with gzip.open(args.baseline_master,"rb") as stream:
        baseline=ET.parse(stream).getroot()
    known=sorted(c.get("id") for c in baseline.findall("channel") if c.get("id","").startswith("PlutoTV."))
    (args.evidence/"previous-master-pluto-ids.json").write_text(json.dumps(known, indent=2))
    (args.evidence/"pluto-candidates.json").write_text(json.dumps({**payload, "channels": pluto}, indent=2))
    (args.evidence/"pluto-unisolated-source-rows.json").write_text(json.dumps(withheld, indent=2))
    payload["channels"] = core
    payload.setdefault("meta", {})["selected_xmltv_ids"] = len(core)
    args.candidates.write_text(json.dumps(payload, indent=2))
    write_channels_xml(args.channels, core)
    print(f"Core {len(core)} IDs; independently retained Pluto {len(pluto)} IDs; withheld Pluto source rows on {len(withheld)} shared IDs")

if __name__ == "__main__":
    main()
