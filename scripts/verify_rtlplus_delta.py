"""Read-only admission proof: exact public baseline, real source data, untouched other channels."""
import argparse
import gzip
import hashlib
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
import xml.etree.ElementTree as ET

from refresh_rtlplus_themes import THEMES as MAGENTA, refresh as magenta_refresh, load_logo_urls
from refresh_free_rtlplus import THEMES as FREE, refresh as free_refresh
from epg_schedule_quality import assess_schedule
from verify_deployed_release import download

TARGETS = set(MAGENTA) | set(FREE)
BASE = "https://kaimandura.github.io/epg-de/"
MASTER = "DE-MASTER.xml.gz"

def digest(data):
    return hashlib.sha256(data).hexdigest()

def validate(old, new, now):
    def unrelated(root):
        return [ET.tostring(node) for node in root if node.get("id", node.get("channel")) not in TARGETS]
    if old.tag != "tv" or new.tag != "tv" or old.attrib != new.attrib or unrelated(old) != unrelated(new):
        raise ValueError("unrelated public XMLTV records changed")
    result = {}
    for cid in sorted(TARGETS):
        channels = [c for c in new.findall("channel") if c.get("id") == cid]
        records = [p for p in new.findall("programme") if p.get("channel") == cid]
        if len(channels) != 1 or not channels[0].findtext("display-name") or not any(
                n.get("src", "").startswith("https://") for n in channels[0].findall("icon")):
            raise ValueError(f"{cid}: incomplete or duplicate channel")
        assessment = assess_schedule(records, now, 24, timedelta(0), minimum_contiguous_hours=24)
        if not assessment.adequate or assessment.gap_count or assessment.overlap_count or assessment.duplicate_count or assessment.invalid_count:
            raise ValueError(f"{cid}: current 24-hour schedule gate failed")
        result[cid] = len(records)
    return result

def baseline_manifest(data, release):
    manifest = json.loads(release)
    if manifest.get("schema") != 1:
        raise ValueError("unknown release manifest schema")
    origin = manifest.get("product_origins", {}).get(MASTER, "DE")
    expected = manifest["producers"][origin]["files"][MASTER]["sha256"]
    if digest(data) != expected:
        raise ValueError("public master does not match release manifest")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--epg-root", type=Path)
    parser.add_argument("--roundtrip", action="store_true")
    args = parser.parse_args()
    d = args.directory
    now = datetime.now(timezone.utc)
    if args.roundtrip:
        before = (d/"public.xml.gz").read_bytes()
        release = (d/"release.json").read_bytes()
        after = (d/"candidate.xml.gz").read_bytes()
        baseline_manifest(before, release)
        proof = json.loads((d/"proof.json").read_text())
        if proof["baseline_sha256"] != digest(before) or proof["candidate_sha256"] != digest(after):
            raise ValueError("candidate roundtrip bytes changed")
        if set(proof["verified"]) != TARGETS:
            raise ValueError("incomplete exact source evidence")
        validate(ET.fromstring(gzip.decompress(before)), ET.fromstring(gzip.decompress(after)), now)
        print("Exact public baseline and candidate roundtrip passed.")
        return
    if not args.epg_root:
        parser.error("--epg-root is required for a live admission")
    d.mkdir(parents=True, exist_ok=False)
    release = download(BASE+"release.json")
    before = download(BASE+MASTER)
    baseline_manifest(before, release)
    old = ET.fromstring(gzip.decompress(before))
    new = ET.fromstring(gzip.decompress(before))
    reports = magenta_refresh(new, now, args.epg_root, load_logo_urls(Path("config/rtlplus-theme-logos.json")), public_snapshot=lambda:old)
    reports += free_refresh(new, now, public_snapshot=lambda:old)
    (d/"source-report.json").write_text(json.dumps(reports, indent=2, ensure_ascii=False))
    if {r["channel"] for r in reports if r["status"] == "verified"} != TARGETS:
        failed = sorted(TARGETS - {r["channel"] for r in reports if r["status"] == "verified"})
        print("Failed RTL candidates: " + ", ".join(failed), flush=True)
        print(json.dumps([r for r in reports if r["channel"] in failed], ensure_ascii=False, indent=2), flush=True)
        raise ValueError("one or more exact new candidates did not pass source/logo gate")
    counts = validate(old, new, datetime.now(timezone.utc))
    if download(BASE+"release.json") != release:
        raise ValueError("public baseline changed during admission")
    after = gzip.compress(ET.tostring(new, encoding="utf-8"), mtime=0)
    (d/"public.xml.gz").write_bytes(before)
    (d/"release.json").write_bytes(release)
    (d/"candidate.xml.gz").write_bytes(after)
    (d/"proof.json").write_text(json.dumps({"baseline_sha256":digest(before), "candidate_sha256":digest(after), "verified":counts}, indent=2))
    print("All seven independently verified; unchanged existing master records; test-only.")

if __name__ == "__main__":
    main()
