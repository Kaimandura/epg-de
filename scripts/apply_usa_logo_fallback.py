"""Replace missing or unavailable USA icons without altering schedules."""
import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from audit_public_logo_decode import check_url
from enrich_epg_logos import write_xml_and_gzip, load_logos, split_feed_id

FALLBACK = "https://raw.githubusercontent.com/Kaimandura/epg-de/d8cf0488de1277a1d7b4553d76a94b228bcd71f8/assets/us-tv.svg"
STEMS = ("usa", "usa-local", "usa-fast", "usa-sports")

def repair(root, checks, candidates):
    changes = []
    for channel in root.findall("channel"):
        cid = channel.get("id")
        icons = channel.findall("icon")
        original = [i.get("src", "").strip() for i in icons]
        base, feed = split_feed_id(cid)
        alternatives = candidates.get((base, feed), []) + candidates.get((base, ""), [])
        options = list(dict.fromkeys([u for u in original if u and u != FALLBACK] +
                                     [c.url for c in alternatives if c.url != FALLBACK]))
        valid = [u for u in original if u != FALLBACK and checks(u)]
        if valid and len(valid) == len(original):
            continue
        selected = next((u for u in options if checks(u)), FALLBACK)
        for icon in icons:
            channel.remove(icon)
        channel.append(ET.Element("icon", {"src": selected}))
        changes.append({"channel": cid, "previous": original, "selected": selected,
                        "generic_fallback": selected == FALLBACK})
    return changes

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--logos-csv", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if not check_url(FALLBACK)["ok"]:
        raise RuntimeError("generic US TV asset is not reachable")
    candidates = load_logos(args.logos_csv)
    roots = {stem: ET.parse(args.directory / (stem + ".xml")).getroot() for stem in STEMS}
    urls = {i.get("src", "").strip() for root in roots.values()
            for ch in root.findall("channel") for i in ch.findall("icon")}
    urls.discard("")
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = dict(zip(sorted(urls), pool.map(check_url, sorted(urls))))
    def checks(url):
        if not url:
            return False
        if url not in results:
            results[url] = check_url(url)
        return results[url]["ok"]
    report = {}
    for stem, root in roots.items():
        report[stem] = repair(root, checks, candidates)
        write_xml_and_gzip(root, args.directory / (stem + ".xml"))
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

if __name__ == "__main__":
    main()
