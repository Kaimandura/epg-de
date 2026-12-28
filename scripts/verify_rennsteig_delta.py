"""Test-only snapshot delta; never edits epg/ or publishes a product."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from audit_all_epg_products import inspect
from audit_logo_reachability import check_url
from audit_public_logo_decode import decode_image
from verify_deployed_release import download

BASE = "https://kaimandura.github.io/epg-de/"
TARGET = "RennsteigTV.de@SD"
LOGO = "https://www.tlm.de/assets/uploads/general/Sonstiges/LogoExt/_500xAUTO_crop_center-center_none/21Rennsteig_Logo.jpg"
PRODUCTS = ("DE-MASTER.xml.gz", "DE-MAGENTA.xml.gz")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def authenticate(data, manifest, name):
    origin = manifest["product_origins"][name]
    if manifest["schema"] != 1 or manifest["producers"][origin]["files"][name]["sha256"] != digest(data):
        raise ValueError(f"{name}: public baseline mismatch")


def replace_logo(data):
    root = ET.fromstring(gzip.decompress(data))
    targets = [c for c in root.findall("channel") if c.get("id") == TARGET]
    if root.tag != "tv" or len(targets) != 1:
        raise ValueError("missing or ambiguous Rennsteig receiver")
    icons = targets[0].findall("icon")
    if len(icons) != 1 or not icons[0].get("src"):
        raise ValueError("unexpected Rennsteig icon structure")
    icons[0].set("src", LOGO)
    return gzip.compress(ET.tostring(root, encoding="utf-8"), mtime=0)


def verify_delta(before, after):
    expected = ET.fromstring(gzip.decompress(replace_logo(before)))
    actual = ET.fromstring(gzip.decompress(after))
    if ET.tostring(expected) != ET.tostring(actual):
        raise ValueError("non-Rennsteig logo data changed")
    return {i.get("src") for c in actual.findall("channel") for i in c.findall("icon")}


def check_snapshot(directory, head, *, roundtrip=False, fetch=download):
    if not roundtrip:
        directory.mkdir(parents=True, exist_ok=False)
        (directory / "release.json").write_bytes(fetch(BASE + "release.json"))
    manifest_bytes = (directory / "release.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    results, urls = {}, set()
    for name in PRODUCTS:
        before_path = directory / ("public-" + name)
        candidate = directory / name
        if not roundtrip:
            before_path.write_bytes(fetch(BASE + name))
        before = before_path.read_bytes()
        authenticate(before, manifest, name)
        if not roundtrip:
            candidate.write_bytes(replace_logo(before))
        after = candidate.read_bytes()
        urls.update(verify_delta(before, after))
        quality = inspect(candidate)
        if quality["issues"]:
            raise ValueError(f"{name}: inventory failed: {quality['issues'][:10]}")
        results[name] = {"baseline": digest(before), "candidate": digest(after),
                         "channels": quality["channels"], "programmes": quality["programmes"]}
    proof = {"head": head, "test_only": True, "manifest": digest(manifest_bytes), "products": results}
    path = directory / "proof.json"
    if roundtrip:
        evidence = json.loads(path.read_text())
        logos = evidence.pop("logos")
        if evidence != proof or len(logos) != len(urls) or {r["url"] for r in logos} != urls or not all(r["ok"] is True for r in logos):
            raise ValueError("snapshot artifact or complete logo evidence changed")
    else:
        with ThreadPoolExecutor(max_workers=12) as pool:
            logos = list(pool.map(lambda url: check_url(url, decode_image=decode_image), sorted(urls)))
        if any(not entry["ok"] for entry in logos):
            raise ValueError("affected-product logo audit failed: " + json.dumps([r for r in logos if not r["ok"]])[:5000])
        if fetch(BASE + "release.json") != manifest_bytes:
            raise ValueError("public baseline changed during proof")
        path.write_text(json.dumps({**proof, "logos": logos}, indent=2))
    print("Rennsteig exact snapshot delta, complete affected-product inventory and decoded logos passed (test-only).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--roundtrip", action="store_true")
    args = parser.parse_args()
    check_snapshot(args.directory, args.head, roundtrip=args.roundtrip)
