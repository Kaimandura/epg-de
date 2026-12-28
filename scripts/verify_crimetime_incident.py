"""Replay a durable, hash-verified excerpt of the actual failed production snapshot.

The fixture contains every original CrimeTime and Silverline channel/programme
element from the two authenticated incident archives, rather than generated
schedules. Full archives are not required by CI after their retention expires.
Use --verify-source-archives with the two original ZIPs (candidate, public)
to independently check the extraction against the full source bytes.
"""
import argparse
import base64
from datetime import datetime, timezone
import gzip
import io
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

from refresh_crimetime import CID, adequate, records, repair, sha

FILES = (
    (18060479408, "d2296eed226b4bbab1ca9980d4eb77d3e1bf49cdc4194b0c3303d1b7be55586a",
     "validated-input-de/de.xml.gz", "2b66b5c121aba1c56a95a20384c7cfab54147cbfdaff6d23e60fd5821e7bc21c", "candidate.gz"),
    (17973472590, "62d08164571c4826cab43b7a1070ff8ce086a1e3f180b7410abc4cd0cfbd17d8",
     "DE-MASTER.xml.gz", "9aaa69b907d92febef21a3fa80686e652070e73079e339275cbb4297e27c9150", "public.gz"),
)
WHEN = datetime(2026, 12, 28, 15, 22, 5, tzinfo=timezone.utc)
IDS = {CID, "Silverline.de"}
FIXTURE = Path(__file__).resolve().parents[1] / "tests/fixtures/crimetime-incident.json"
FIXTURE_SHA256 = "97dac325e79e5ca15c8a36e3142c72cbbb5176d40a10a3ecbd12ce1e6793580d"


def extract(source):
    root = ET.fromstring(gzip.decompress(source))
    selected = ET.Element(root.tag, root.attrib)
    selected.text = root.text
    for node in root:
        if ((node.tag == "channel" and node.get("id") in IDS)
                or (node.tag == "programme" and node.get("channel") in IDS)):
            selected.append(node)
    return ET.tostring(selected, encoding="utf-8")


def load_fixture():
    raw = FIXTURE.read_bytes()
    if sha(raw) != FIXTURE_SHA256:
        raise ValueError("durable incident fixture changed")
    fixture = json.loads(raw)
    if fixture["schema"] != 1 or fixture["incident_run"] != 52318073432 or set(fixture["ids"]) != IDS:
        raise ValueError("invalid incident fixture identity")
    data = {}
    for aid, archive_hash, member, member_hash, name in FILES:
        entry = fixture["sources"][name]
        if (entry["artifact_id"], entry["archive_sha256"], entry["member"], entry["member_sha256"]) != (aid, archive_hash, member, member_hash):
            raise ValueError("durable fixture provenance mismatch")
        blob = base64.b64decode(entry["gzip_base64"], validate=True)
        if sha(blob) != entry["gzip_sha256"] or sha(gzip.decompress(blob)) != entry["xml_sha256"]:
            raise ValueError("durable fixture XML bytes changed")
        root = ET.fromstring(gzip.decompress(blob))
        if {c.get("id") for c in root.findall("channel")} != IDS:
            raise ValueError("fixture receiver identities changed")
        data[name] = blob
    return data


def verify_source_archives(paths, fixture):
    for path, (_, archive_hash, member, member_hash, name) in zip(paths, FILES):
        raw = path.read_bytes()
        if sha(raw) != archive_hash:
            raise ValueError("incident artifact ZIP differs from recorded digest")
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            source = archive.read(member)
        if sha(source) != member_hash or extract(source) != gzip.decompress(fixture[name]):
            raise ValueError("fixture differs from the original authenticated source")


def replay(directory, head, roundtrip=False, archives=None):
    data = load_fixture()
    if archives:
        verify_source_archives(archives, data)
    if not roundtrip:
        directory.mkdir(parents=True, exist_ok=False)
        for name, blob in data.items():
            (directory / name).write_bytes(blob)
    roots = []
    for _, _, _, _, name in FILES:
        blob = (directory / name).read_bytes()
        if blob != data[name]:
            raise ValueError("incident artifact roundtrip bytes changed")
        roots.append(ET.fromstring(gzip.decompress(blob)))
    candidate, public = roots
    before = [ET.tostring(node) for node in candidate]
    if adequate(records(candidate), WHEN):
        raise ValueError("incident no longer reproduces recorded failure")
    evidence = repair(candidate, public, WHEN)
    if not adequate(records(candidate), WHEN) or evidence["added"] != 1:
        raise ValueError("known real source gap was not repaired exactly")
    after = [ET.tostring(node) for node in candidate]
    if after[:len(before)] != before or len(after) != len(before) + 1:
        raise ValueError("unrelated records modified")
    if after[-1] not in {ET.tostring(p) for p in records(public)}:
        raise ValueError("repair is not an unchanged original record")
    proof = {"head": head, "test_only": True, "incident": 52318073432,
             "fixture_sha256": FIXTURE_SHA256,
             "candidate_source_sha256": FILES[0][3], "public_source_sha256": FILES[1][3],
             "candidate_fixture_sha256": sha(data["candidate.gz"]),
             "public_fixture_sha256": sha(data["public.gz"]),
             "result": evidence, "repaired_sha256": sha(ET.tostring(candidate))}
    path = directory / "proof.json"
    if roundtrip:
        if json.loads(path.read_text()) != proof:
            raise ValueError("incident proof roundtrip mismatch")
    else:
        path.write_text(json.dumps(proof, indent=2))
    print("Durable CrimeTime incident reproduced and repaired using an unchanged original event.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--roundtrip", action="store_true")
    p.add_argument("--verify-source-archives", type=Path, nargs=2)
    args = p.parse_args()
    replay(args.directory, args.head, args.roundtrip, args.verify_source_archives)
