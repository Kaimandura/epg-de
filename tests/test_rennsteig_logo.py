"""Isolate the verified Rennsteig.TV logo repair from all other records."""
import gzip
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from enrich_epg_logos import enrich_file

ROOT = Path(__file__).resolve().parents[1]
CHANNEL = "RennsteigTV.de@SD"
BROKEN = "https://www.rennsteig.tv/wp-content/uploads/rennsteig-tv-claim-300.png"
VERIFIED = "https://www.tlm.de/assets/uploads/general/Sonstiges/LogoExt/_500xAUTO_crop_center-center_none/21Rennsteig_Logo.jpg"


class RennsteigLogoTests(unittest.TestCase):
    def test_exact_channel_override_preserves_master_and_magenta_records(self):
        overrides = json.loads((ROOT / "config/logo-overrides.json").read_text())
        self.assertEqual(overrides[CHANNEL], VERIFIED)
        self.assertNotIn("RennsteigTV.de", overrides)

        for product in ("de", "magenta"):
            with self.subTest(product=product), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / (product + ".xml")
                root = ET.Element("tv")
                for cid, logo in ((CHANNEL, BROKEN), ("Other.de@SD", "https://example.test/other.png")):
                    channel = ET.SubElement(root, "channel", id=cid)
                    ET.SubElement(channel, "display-name").text = cid
                    ET.SubElement(channel, "icon", src=logo)
                    programme = ET.SubElement(root, "programme", channel=cid,
                                               start="20261228120000 +0000",
                                               stop="20261228130000 +0000")
                    ET.SubElement(programme, "title").text = "Test programme"
                    ET.SubElement(programme, "desc").text = "Unchanged metadata"
                # Preserve everything, including the target's programme, apart from its icon.
                expected = ET.fromstring(ET.tostring(root))
                expected.find(f"channel[@id='{CHANNEL}']/icon").set("src", VERIFIED)
                ET.indent(expected, space="  ")
                path.write_bytes(ET.tostring(root))

                report = enrich_file(path, set(), {}, {}, overrides)
                actual = ET.parse(path).getroot()
                self.assertEqual(ET.tostring(actual), ET.tostring(expected))
                self.assertEqual(report["logo_overrides_applied"], 1)
                self.assertEqual(report["missing_logo_after"], 0)
                archive = path.with_suffix(".xml.gz")
                self.assertEqual(gzip.decompress(archive.read_bytes()), path.read_bytes())
                previous = archive.read_bytes()
                self.assertEqual(enrich_file(path, set(), {}, {}, overrides)["logo_overrides_applied"], 0)
                self.assertEqual(archive.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
