"""Reproduce the observed DE incident with authentic original programme records."""
import base64
import copy
from datetime import datetime, timedelta
import gzip
import hashlib
import json
from pathlib import Path
import unittest
import sys
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from repair_exact_leading_gap import adequate, interval, original_prefix
from refresh_pet_collective import repair, records, CID
from refresh_samsung_programmes import refresh


def fixture():
    wrapped = json.loads((Path(__file__).parent / "fixtures/four-de-leading-gaps.json").read_text())
    raw = gzip.decompress(base64.b64decode(wrapped["gzip_base64"], validate=True))
    assert hashlib.sha256(raw).hexdigest() == wrapped["sha256"] == "0166e724292c263309ed674c7546df92af14fa38446ffeaf578d6be8e4c778f1"
    return json.loads(raw)


class IncidentTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture()
        self.now = datetime.fromisoformat(self.data["checked_at"])

    def test_exact_pet_incident(self):
        root = ET.fromstring(self.data["pet"]["candidate"])
        public = ET.fromstring(self.data["pet"]["public"])
        before = [ET.tostring(n) for n in root]
        self.assertFalse(adequate(records(root), self.now))
        result = repair(root, public, self.now)
        self.assertEqual(result["added"], 1)
        self.assertEqual(result["records"][0]["title"], "TPC Best of the Year 2026")
        self.assertEqual(before, [ET.tostring(n) for n in root][:-1])
        self.assertIn(ET.tostring(root[-1]), [ET.tostring(x) for x in records(public)])
        self.assertTrue(adequate(records(root), self.now))

    def test_pet_conflicting_future_and_wrong_receiver_fail_closed(self):
        root = ET.fromstring(self.data["pet"]["candidate"])
        public = ET.fromstring(self.data["pet"]["public"])
        records(root)[0].find("title").text = "Different programme"
        before = ET.tostring(root)
        with self.assertRaises(ValueError):
            repair(root, public, self.now)
        self.assertEqual(before, ET.tostring(root))
        root = ET.fromstring(self.data["pet"]["candidate"])
        next(c for c in public.findall("channel") if c.get("id")==CID).set("id", "unrelated")
        with self.assertRaises(ValueError):
            repair(root, public, self.now)

    def test_samsung_real_source_omissions(self):
        for key, entry in self.data["samsung"].items():
            with self.subTest(key=key):
                region, raw_id = key.split(".", 1)
                cid = "SamsungTVPlus." + key
                source = ET.fromstring(entry["original_source"])
                rows = source.findall("programme")
                # Simulate the documented producer omission using unmodified
                # source records from the actual incident window.
                future = [copy.deepcopy(p) for p in rows
                          if self.now < interval(p)[0] < self.now + timedelta(hours=5)]
                for p in future:
                    p.set("channel",cid)
                root=ET.Element("tv")
                c=copy.deepcopy(source.find("channel"));c.set("id",cid);root.append(c)
                other=ET.SubElement(root,"channel",id="Unchanged.de")
                root.extend(future)
                self.assertFalse(adequate(future,self.now))
                before=[ET.tostring(n) for n in root]
                source_id=f"SamsungTVPlus/{region}#{raw_id}"
                candidate={cid:[{"xmltv_id":cid,"attrs":{"xmltv_id":cid,"site":"i.mjh.nz","site_id":source_id},"source_file":"incident.xml"}]}
                report=refresh(root,candidate,{region:source},self.now)
                self.assertTrue(report["refreshed"], report)
                self.assertEqual(report["refreshed"][0]["method"],"original_source_prefix")
                added=root[-1]
                self.assertEqual([ET.tostring(n) for n in root][:-1],before)
                self.assertIn(other, root)
                self.assertTrue(adequate([p for p in root.findall("programme") if p.get("channel")==cid],self.now))
                clone=copy.deepcopy(added);clone.set("channel",raw_id)
                self.assertIn(ET.tostring(clone),[ET.tostring(p) for p in rows])
                # Ambiguous source interval must never be accepted.
                source.append(copy.deepcopy(next(p for p in rows if interval(p)==interval(added))))
                self.assertFalse(original_prefix(future,source.findall("programme"),self.now,(":", " - ", " | ")))

if __name__ == "__main__":
    unittest.main()
