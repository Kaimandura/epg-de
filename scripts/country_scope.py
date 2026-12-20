"""Explicit XMLTV country ownership, independent of source host or language."""
import argparse
import gzip
import json
import re
from pathlib import Path
import xml.etree.ElementTree as ET

from isolate_platform_candidates import write_channels_xml

_PLATFORM_CH = re.compile(r"^(?:SamsungTVPlus|PlutoTV|AmazonPrime|MagentaTV)\.ch\.[^@]+$", re.I)
_NATIVE_CH = re.compile(r"^[^@]+\.ch(?:@[^@]+)?$", re.I)

def is_swiss_id(cid):
    return bool(_NATIVE_CH.fullmatch(cid) or _PLATFORM_CH.fullmatch(cid))

def partition_candidates(channels, scope):
    swiss = {cid: rows for cid, rows in channels.items() if is_swiss_id(cid)}
    if scope == "CH":
        return swiss, {cid: rows for cid, rows in channels.items() if cid not in swiss}
    # Samsung platform remains a standalone provider product, including CH.
    retained = {cid: rows for cid, rows in channels.items()
                if cid not in swiss or cid.startswith("SamsungTVPlus.ch.")
                or any(row.get("attrs", {}).get("site") in {"web.magentatv.de", "www.magenta.tv"}
                       for row in rows)}
    return retained, swiss

def filter_guide(source, destination, swiss=True):
    """Retain exact IDs, channel elements, and programme elements."""
    opener = gzip.open if source.suffix == ".gz" else open
    with opener(source, "rb") as stream:
        root = ET.parse(stream).getroot()
    if root.tag != "tv":
        raise ValueError("not XMLTV")
    ids = {c.get("id") for c in root.findall("channel")
           if is_swiss_id(c.get("id", "")) == swiss}
    for node in list(root):
        if node.tag in {"channel", "programme"}:
            cid = node.get("id") if node.tag == "channel" else node.get("channel")
            if cid not in ids:
                root.remove(node)
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    if destination.suffix == ".gz":
        destination.write_bytes(gzip.compress(data, mtime=0))
    else:
        destination.write_bytes(data)
    return ids

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    candidates = sub.add_parser("candidates")
    candidates.add_argument("--scope", choices=["DE", "CH"], required=True)
    candidates.add_argument("--candidates", type=Path, required=True)
    candidates.add_argument("--channels", type=Path, required=True)
    candidates.add_argument("--evidence", type=Path, required=True)
    guide = sub.add_parser("guide")
    guide.add_argument("--source", type=Path, required=True)
    guide.add_argument("--output", type=Path, required=True)
    guide.add_argument("--allow-empty", action="store_true")
    guide.add_argument("--scope", choices=["DE", "CH"], required=True)
    args = parser.parse_args()
    if args.action == "guide":
        ids = filter_guide(args.source, args.output, args.scope == "CH")
        print(f"{args.scope} country partition: {len(ids)} IDs")
        if not ids and not args.allow_empty:
            raise ValueError("country partition is empty")
        return
    payload = json.loads(args.candidates.read_text())
    selected, separated = partition_candidates(payload["channels"], args.scope)
    if not selected or (args.scope == "DE" and "Silverline.de" not in selected):
        raise ValueError("country partition lost required inventory")
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps({**payload, "channels": separated}, indent=2))
    payload["channels"] = selected
    payload.setdefault("meta", {})["selected_xmltv_ids"] = len(selected)
    args.candidates.write_text(json.dumps(payload, indent=2))
    write_channels_xml(args.channels, selected)
    print(f"{args.scope} selected {len(selected)}; separately recorded {len(separated)} IDs")

if __name__ == "__main__":
    main()
