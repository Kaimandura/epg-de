#!/usr/bin/env python3
"""Read-only Commons candidate discovery for unresolved XMLTV logos.
Never assign a logo based on a filename alone. Evidence is reviewed before
adding an explicit channel-ID override.
"""
import argparse
import gzip
import json
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from audit_all_epg_products import PRODUCTS
from enrich_epg_logos import normalized_name

API = "https://commons.wikimedia.org/w/api.php"
CATEGORIES = {"DE": ["Category:SVG logos of television channels of Germany"],
              "USA": ["Category:SVG logos of television channels in the United States",
                      "Category:SVG logos of television stations in the United States"]}

def api(params):
    url = API + "?" + urllib.parse.urlencode({"format": "json", "formatversion": 2, **params})
    req = urllib.request.Request(url, headers={"User-Agent": "EPG-DE-LogoAudit/1.0 (https://github.com/Kaimandura/epg-de)"})
    with urllib.request.urlopen(req, timeout=30) as response:
        data = json.load(response)
    if "error" in data:
        raise RuntimeError(str(data["error"]))
    return data

def category_files(categories):
    pending = list(categories)
    visited = set()
    files = set()
    while pending:
        category = pending.pop()
        if category in visited:
            continue
        visited.add(category)
        if len(visited) > 100:
            raise RuntimeError("Category traversal limit exceeded")
        params = {"action": "query", "list": "categorymembers", "cmtitle": category,
                  "cmtype": "file|subcat", "cmlimit": 500}
        while True:
            result = api(params)
            for item in result["query"]["categorymembers"]:
                if item["ns"] == 14:
                    pending.append(item["title"])
                elif item["ns"] == 6:
                    files.add(item["title"])
            if "continue" not in result:
                break
            params.update(result["continue"])
            time.sleep(0.2)
        time.sleep(0.2)
    return sorted(files)

def missing(directory):
    for stem, label in PRODUCTS.items():
        path = directory / (stem + ".xml.gz")
        if not path.exists():
            continue
        with gzip.open(path, "rb") as stream:
            for _, node in ET.iterparse(stream, events=("end",)):
                if node.tag == "programme":
                    break
                if node.tag != "channel":
                    continue
                if not any((i.get("src") or "").strip() for i in node.findall("icon")):
                    yield label, node.get("id"), [n.text for n in node.findall("display-name") if n.text]
                node.clear()

def details(title):
    result = api({"action": "query", "titles": title, "prop": "imageinfo",
                  "iiprop": "url|mime|extmetadata", "iiurlwidth": 320})
    info = result["query"]["pages"][0]["imageinfo"][0]
    meta = info.get("extmetadata", {})
    return {"file": title, "description_url": info.get("descriptionurl"),
            "image_url": info.get("url"), "png_preview": info.get("thumburl"),
            "mime": info.get("mime"),
            "license": meta.get("LicenseShortName", {}).get("value"),
            "license_url": meta.get("LicenseUrl", {}).get("value"),
            "artist": meta.get("Artist", {}).get("value"),
            "status": "manual_identity_and_rights_review_required"}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    indexes = {}
    for region, categories in CATEGORIES.items():
        indexes[region] = {title: normalized_name(title.removeprefix("File:").rsplit(".", 1)[0])
                           for title in category_files(categories)}
    cache = {}
    report = []
    for product, cid, names in missing(args.directory):
        keys = {normalized_name(n) for n in names}
        keys = {k for k in keys if len(k) >= 3}
        matches = [title for title, key in indexes['USA' if product.startswith('USA-') else 'DE'].items()
                   if any(" " + k + " " in " " + key + " " for k in keys)]
        candidates = []
        for title in matches[:10]:
            if title not in cache:
                cache[title] = details(title)
                time.sleep(0.2)
            candidates.append(cache[title])
        report.append({"product": product, "channel_id": cid, "names": names,
                       "candidate_count": len(matches), "candidates": candidates})
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps({"categories": CATEGORIES, "files_indexed": {region: len(index) for region, index in indexes.items()},
                                       "channels": report}, ensure_ascii=False, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
