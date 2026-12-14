#!/usr/bin/env python3
"""Stage lossless exact XMLTV duplicate repairs; report ambiguous channel names."""
import argparse
import gzip
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from copy import deepcopy

PRODUCTS = ("de", "samsung", "magenta", "pluto", "amazon", "usa", "usa-local", "usa-fast", "usa-sports")

def signature(node):
    return (node.tag, tuple(sorted(node.attrib.items())), (node.text or "").strip(),
            tuple(signature(child) for child in node))

def name_key(value):
    return " ".join(re.sub(r"^de\s*[-:|]\s*", "", unicodedata.normalize("NFKC", value).casefold()).split())

def repair(root):
    if root.tag != "tv":
        raise ValueError("Expected XMLTV root")
    channels = {}
    removed_channels = 0
    removed_programmes = 0
    seen = set()
    for node in list(root.findall("channel")):
        cid = node.get("id", "").strip()
        if not cid:
            raise ValueError("Empty channel ID")
        if cid in channels:
            target = channels[cid]
            if signature(target) != signature(node):
                raise ValueError("Conflicting repeated channel ID: " + cid)
            root.remove(node)
            removed_channels += 1
        else:
            channels[cid] = node
    for node in list(root.findall("programme")):
        if node.get("channel") not in channels:
            raise ValueError("Orphan programme: " + str(node.get("channel")))
        key = signature(node)
        if key in seen:
            root.remove(node)
            removed_programmes += 1
        else:
            seen.add(key)
    names = defaultdict(set)
    for cid, node in channels.items():
        for display in node.findall("display-name"):
            key = name_key(display.text or "")
            if key:
                names[key].add(cid)
    return {"channels": len(channels), "programmes": len(seen),
            "removed_exact_channels": removed_channels,
            "removed_exact_programmes": removed_programmes,
            "ambiguous_names": {name: sorted(ids) for name, ids in sorted(names.items()) if len(ids) > 1}}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        raise ValueError("Output must be isolated from production")
    args.output.mkdir(parents=True, exist_ok=True)
    report = {}
    for product in PRODUCTS:
        source = args.input / (product + ".xml.gz")
        if not source.exists() and product == "amazon":
            report[product] = {"status": "optional_absent"}
            continue
        with gzip.open(source, "rb") as stream:
            root = ET.parse(stream).getroot()
        report[product] = repair(root)
        payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        target = args.output / source.name
        target.write_bytes(gzip.compress(payload, mtime=0))
        with gzip.open(target, "rb") as stream:
            assert signature(ET.parse(stream).getroot()) == signature(root)
    (args.output / "duplicate-evidence.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
