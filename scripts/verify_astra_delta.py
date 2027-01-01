"""Test-only exact Astra delta against the authenticated current public Master."""
import argparse
from datetime import datetime, timezone, timedelta
import gzip
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from refresh_new_astra import CHANNELS, refresh, logo_ok
from epg_schedule_quality import assess_schedule
import hashlib
from verify_deployed_release import download

TARGETS = set(CHANNELS)
BASE = "https://kaimandura.github.io/epg-de/"
MASTER = "DE-MASTER.xml.gz"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def baseline_manifest(data, release):
    manifest = json.loads(release)
    if manifest.get("schema") != 1:
        raise ValueError("unknown release manifest schema")
    origin = manifest.get("product_origins", {}).get(MASTER, "DE")
    if digest(data) != manifest["producers"][origin]["files"][MASTER]["sha256"]:
        raise ValueError("public master does not match release manifest")



def validate(old, new, now):
    def unrelated(root):
        return [ET.tostring(n) for n in root if n.get("id", n.get("channel")) not in TARGETS]
    if old.tag != "tv" or new.tag != "tv" or old.attrib != new.attrib or unrelated(old) != unrelated(new):
        raise ValueError("unrelated public XMLTV records changed")
    result = {}
    for cid, (name, brand, host, logo) in CHANNELS.items():
        channels = [c for c in new.findall("channel") if c.get("id") == cid]
        records = [p for p in new.findall("programme") if p.get("channel") == cid]
        if len(channels) != 1 or channels[0].findtext("display-name") != name or [
                i.get("src") for i in channels[0].findall("icon")] != [host+logo]:
            raise ValueError(f"{cid}: exact identity or logo mismatch")
        if any(not p.findtext("title", "").strip() for p in records):
            raise ValueError(f"{cid}: missing programme title")
        assessment = assess_schedule(records, now, 24, timedelta(0), minimum_contiguous_hours=24)
        if not assessment.adequate or any((assessment.gap_count, assessment.overlap_count,
                                          assessment.duplicate_count, assessment.invalid_count)):
            raise ValueError(f"{cid}: current 24h schedule gate failed")
        result[cid] = len(records)
    return result


def verify(directory, head, roundtrip=False):
    now = datetime.now(timezone.utc)
    if roundtrip:
        before = (directory/"public.xml.gz").read_bytes()
        release = (directory/"release.json").read_bytes()
        after = (directory/"candidate.xml.gz").read_bytes()
        proof = json.loads((directory/"proof.json").read_text())
        baseline_manifest(before, release)
        if proof["head"] != head or proof["test_only"] is not True or proof["baseline_sha256"] != digest(before) or proof["candidate_sha256"] != digest(after):
            raise ValueError("exact-head Astra proof mismatch")
        counts = validate(ET.fromstring(gzip.decompress(before)), ET.fromstring(gzip.decompress(after)), now)
        if proof["verified"] != counts:
            raise ValueError("source counts differ")
        for _, _, host, logo in CHANNELS.values():
            logo_ok(host+logo)
        return
    directory.mkdir(parents=True, exist_ok=False)
    release = download(BASE+"release.json")
    before = download(BASE+MASTER)
    baseline_manifest(before, release)
    old = ET.fromstring(gzip.decompress(before))
    new = ET.fromstring(gzip.decompress(before))
    reports = refresh(new, now, previous_fetch=lambda: (old, None))
    (directory/"source-report.json").write_text(json.dumps(reports, indent=2, ensure_ascii=False))
    if {r["channel"] for r in reports if r["status"] == "verified"} != TARGETS:
        raise ValueError(f"unverified Astra candidate: {reports}")
    counts = validate(old, new, datetime.now(timezone.utc))
    if download(BASE+"release.json") != release:
        raise ValueError("public baseline changed during admission")
    after = gzip.compress(ET.tostring(new, encoding="utf-8"), mtime=0)
    for name, blob in (("public.xml.gz", before), ("release.json", release), ("candidate.xml.gz", after)):
        (directory/name).write_bytes(blob)
    (directory/"proof.json").write_text(json.dumps({"head": head, "test_only": True, "baseline_sha256": digest(before),
        "candidate_sha256": digest(after), "verified": counts}, indent=2))
    print("Three exact Astra programme and logo deltas verified; all unrelated public records unchanged; test-only.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--roundtrip", action="store_true")
    args = p.parse_args()
    verify(args.directory, args.head, args.roundtrip)
