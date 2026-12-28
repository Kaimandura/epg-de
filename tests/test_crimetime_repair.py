import unittest
from datetime import datetime, timedelta, timezone
import xml.etree.ElementTree as ET
from refresh_crimetime import CID, adequate, records, repair

NOW = datetime(2026,12,28,15,22,tzinfo=timezone.utc)

def fixture(start, title_prefix=""):
    r=ET.Element("tv")
    c=ET.SubElement(r,"channel",id=CID)
    ET.SubElement(c,"display-name").text="Crime Time"
    for i in range(start, 15):
        a=NOW.replace(minute=0)+timedelta(hours=i)
        p=ET.SubElement(r,"programme",channel=CID,
                        start=a.strftime("%Y%m%d%H%M%S %z"),
                        stop=(a+timedelta(hours=1)).strftime("%Y%m%d%H%M%S %z"))
        ET.SubElement(p,"title").text=title_prefix+str(i)
    return r

class CrimeTimeTests(unittest.TestCase):
    def test_original_prefix_closes_gap_without_altering_existing_records(self):
        current,old=fixture(1),fixture(0)
        before=[ET.tostring(n) for n in current]
        self.assertFalse(adequate(records(current),NOW))
        self.assertEqual(repair(current,old,NOW)["added"],1)
        self.assertTrue(adequate(records(current),NOW))
        self.assertEqual([ET.tostring(n) for n in current][:-1],before)
        self.assertEqual(ET.tostring(current[-1]),ET.tostring(old.find("programme")))
    def test_already_valid_untouched(self):
        current=fixture(0)
        before=ET.tostring(current)
        self.assertEqual(repair(current,fixture(0),NOW)["added"],0)
        self.assertEqual(ET.tostring(current),before)
    def test_conflicting_or_stale_baseline_rejected(self):
        for old in (fixture(0,"Different"),fixture(1)):
            current=fixture(1)
            before=ET.tostring(current)
            with self.assertRaises(ValueError):
                repair(current,old,NOW)
            self.assertEqual(ET.tostring(current),before)

    def test_legacy_and_modern_public_manifests_are_authenticated(self):
        import gzip
        import json
        from refresh_crimetime import BASE, MASTER, fetch_public, sha
        payload = gzip.compress(ET.tostring(fixture(0)))
        for origin, modern in (("DE", False), ("DE_CORE", True)):
            manifest = {"schema": 1, "producers": {origin: {"files": {MASTER: {"sha256": sha(payload)}}}}}
            if modern:
                manifest["product_origins"] = {MASTER: origin}
            responses = {BASE + "release.json": json.dumps(manifest).encode(), BASE + MASTER: payload}
            root, digest = fetch_public(responses.__getitem__)
            self.assertEqual(digest, sha(payload))
            self.assertEqual(ET.tostring(root), ET.tostring(fixture(0)))
            responses[BASE + MASTER] = payload + b"bad"
            with self.assertRaises(ValueError):
                fetch_public(responses.__getitem__)

    def test_explicit_missing_origin_fails_closed(self):
        import gzip
        import json
        from refresh_crimetime import BASE, MASTER, fetch_public, sha
        payload = gzip.compress(ET.tostring(fixture(0)))
        manifest = {"schema": 1, "product_origins": {},
                    "producers": {"DE": {"files": {MASTER: {"sha256": sha(payload)}}}}}
        responses = {BASE + "release.json": json.dumps(manifest).encode(), BASE + MASTER: payload}
        with self.assertRaises(KeyError):
            fetch_public(responses.__getitem__)

    def test_durable_fixture_and_roundtrip_without_network(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from verify_crimetime_incident import replay
        with TemporaryDirectory() as d:
            proof = Path(d) / "proof"
            replay(proof, "test")
            replay(proof, "test", roundtrip=True)
            path = proof / "candidate.gz"
            path.write_bytes(path.read_bytes() + b"tampered")
            with self.assertRaises(ValueError):
                replay(proof, "test", roundtrip=True)
