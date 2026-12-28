import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from verify_rennsteig_delta import (TARGET, LOGO, PRODUCTS, digest, authenticate,
                                    replace_logo, verify_delta, check_snapshot)


def fixture(name):
    root = ET.Element("tv")
    ids = [TARGET, "other"] 
    if name == PRODUCTS[0]:
        ids += ["SkyCinemaBlockbuster.de@HD", "SkyCinemaBlockbuster.de@Plus24HD",
                "SkyCinemaFeelgood.de@HD", "SkyCinemaFeelgood.de@Plus24HD"]
    for cid in ids:
        channel = ET.SubElement(root, "channel", id=cid)
        ET.SubElement(channel, "display-name").text = cid
        ET.SubElement(channel, "icon", src="https://example.test/old.png")
    for cid in ids:
        event = ET.SubElement(root, "programme", channel=cid, start="20261228120000 +0000",
                              stop="20261228130000 +0000")
        ET.SubElement(event, "title").text = "Test"
    return gzip.compress(ET.tostring(root))


class DeltaTests(unittest.TestCase):
    def test_only_exact_receiver_changed(self):
        before = fixture(PRODUCTS[0])
        after = replace_logo(before)
        self.assertIn(LOGO, verify_delta(before, after))
        root = ET.fromstring(gzip.decompress(after))
        root.find("programme/title").text = "changed"
        with self.assertRaises(ValueError):
            verify_delta(before, gzip.compress(ET.tostring(root)))
        root = ET.fromstring(gzip.decompress(after))
        root.findall("channel")[1].find("icon").set("src", LOGO)
        with self.assertRaises(ValueError):
            verify_delta(before, gzip.compress(ET.tostring(root)))

    def test_authenticated_snapshot_roundtrip_rejects_tampering(self):
        data = {n: fixture(n) for n in PRODUCTS}
        manifest = {"schema": 1, "product_origins": {n: "DE_CORE" for n in PRODUCTS},
                    "producers": {"DE_CORE": {"files": {n: {"sha256": digest(b)} for n, b in data.items()}}}}
        data["release.json"] = json.dumps(manifest).encode()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "proof"
            with patch("verify_rennsteig_delta.check_url", side_effect=lambda url, **kw: {"url": url, "ok": True}):
                check_snapshot(directory, "head", fetch=lambda url: data[url.rsplit("/", 1)[1]])
            check_snapshot(directory, "head", roundtrip=True)
            with self.assertRaises(ValueError):
                check_snapshot(directory, "wrong", roundtrip=True)
            proof = directory / "proof.json"
            evidence = json.loads(proof.read_text())
            evidence["logos"].pop()
            proof.write_text(json.dumps(evidence))
            with self.assertRaises(ValueError):
                check_snapshot(directory, "head", roundtrip=True)

    def test_failed_live_logo_blocks_snapshot_proof(self):
        data = {n: fixture(n) for n in PRODUCTS}
        data["release.json"] = json.dumps({
            "schema": 1, "product_origins": {n: "DE" for n in PRODUCTS},
            "producers": {"DE": {"files": {n: {"sha256": digest(data[n])} for n in PRODUCTS}}}
        }).encode()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "proof"
            with patch("verify_rennsteig_delta.check_url",
                       side_effect=lambda url, **kw: {"url": url, "ok": url != LOGO}):
                with self.assertRaisesRegex(ValueError, "affected-product logo audit failed"):
                    check_snapshot(directory, "head", fetch=lambda url: data[url.rsplit("/", 1)[1]])
            self.assertFalse((directory / "proof.json").exists())

    def test_wrong_public_manifest_fails_closed(self):
        with self.assertRaises(ValueError):
            authenticate(b"bad", {"schema": 1, "product_origins": {"x": "DE"},
                                  "producers": {"DE": {"files": {"x": {"sha256": "wrong"}}}}}, "x")
