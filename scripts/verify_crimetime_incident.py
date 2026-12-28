"""Replay the actual failed production snapshot using authenticated incident artifacts."""
import argparse
from datetime import datetime, timezone
import gzip
import io
import json
import os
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


def replay(directory, head, roundtrip=False):
    if not roundtrip:
        from stage_release import API
        api = API(os.environ["GITHUB_REPOSITORY"], os.environ["GH_TOKEN"])
        directory.mkdir(parents=True, exist_ok=False)
        for aid, digest, member, _, name in FILES:
            data = api.get(f"/actions/artifacts/{aid}/zip", binary=True)
            if sha(data) != digest:
                raise ValueError("incident artifact ZIP differs from recorded digest")
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                (directory / name).write_bytes(archive.read(member))
    roots = []
    for _, _, _, digest, name in FILES:
        data = (directory / name).read_bytes()
        if sha(data) != digest:
            raise ValueError("incident XMLTV bytes changed")
        roots.append(ET.fromstring(gzip.decompress(data)))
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
             "candidate_sha256": FILES[0][3], "public_sha256": FILES[1][3],
             "result": evidence, "repaired_sha256": sha(ET.tostring(candidate))}
    path = directory / "proof.json"
    if roundtrip:
        if json.loads(path.read_text()) != proof:
            raise ValueError("incident proof roundtrip mismatch")
    else:
        path.write_text(json.dumps(proof, indent=2))
    print("Actual CrimeTime incident reproduced and repaired using an unchanged original event.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--roundtrip", action="store_true")
    args = p.parse_args()
    replay(args.directory, args.head, args.roundtrip)
