import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from apply_usa_logo_fallback import FALLBACK, repair
from enrich_epg_logos import LogoCandidate

class FallbackTests(unittest.TestCase):
    def test_missing_invalid_and_valid(self):
        root = ET.fromstring('<tv><channel id="a"/><channel id="b"><icon src="bad"/></channel><channel id="c"><icon src="good"/></channel><programme channel="a"><title>News</title></programme></tv>')
        before = ET.tostring(root.find("programme"))
        changes = repair(root, lambda u: u == "good", {})
        self.assertEqual(len(changes), 2)
        self.assertEqual([c.find("icon").get("src") for c in root.findall("channel")], [FALLBACK, FALLBACK, "good"])
        self.assertEqual(ET.tostring(root.find("programme")), before)

    def test_original_recovers(self):
        root = ET.fromstring('<tv><channel id="a"><icon src="' + FALLBACK + '"/></channel></tv>')
        candidates = {("a", ""): [LogoCandidate("a", "", "good", 100, 100, "PNG")]}
        repair(root, lambda u: u == "good", candidates)
        self.assertEqual(root.find("channel/icon").get("src"), "good")

if __name__ == "__main__":
    unittest.main()
