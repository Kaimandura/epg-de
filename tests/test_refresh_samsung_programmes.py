import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from refresh_samsung_programmes import refresh, EXPIRED_OVERLAP_REPAIR
NOW=datetime(2026,12,19,18,tzinfo=timezone.utc)
CID="SamsungTVPlus.de.DE123"
def fixture():
    root=ET.Element("tv")
    c=ET.SubElement(root,"channel",id="DE123")
    ET.SubElement(c,"display-name").text="Known channel"
    for i in range(5):
        a=NOW+timedelta(hours=i)
        p=ET.SubElement(root,"programme",channel="DE123",start=a.strftime("%Y%m%d%H%M%S %z"),stop=(a+timedelta(hours=1)).strftime("%Y%m%d%H%M%S %z"))
        ET.SubElement(p,"title").text="Original "+str(i)
    return root
def candidate(site_id="SamsungTVPlus/de#DE123"):
    return {CID:[{"xmltv_id":CID,"attrs":{"xmltv_id":CID,"site":"i.mjh.nz","site_id":site_id},"source_file":"known.xml"}]}
class RefreshTests(unittest.TestCase):
    def test_exact_programmes_and_non_samsung_preserved(self):
        tree=ET.Element("tv")
        old=ET.SubElement(tree,"programme",channel="Other.de")
        result=refresh(tree,candidate(),{"de":fixture()},NOW)
        self.assertEqual(len(result["refreshed"]),1)
        self.assertIn(old,tree.findall("programme"))
        self.assertEqual([x.findtext("title") for x in tree.findall("programme") if x.get("channel")==CID],["Original "+str(i) for i in range(5)])
    def test_mismatched_id_never_replaces(self):
        tree=ET.Element("tv")
        old=ET.SubElement(tree,"programme",channel=CID)
        res=refresh(tree,candidate("SamsungTVPlus/de#WRONG"),{"de":fixture()},NOW)
        self.assertFalse(res["refreshed"])
        self.assertIn(old,tree.findall("programme"))
    def test_gap_never_replaces(self):
        tree=ET.Element("tv"); src=fixture()
        src.remove(src.findall("programme")[1])
        result=refresh(tree,candidate(),{"de":src},NOW)
        self.assertFalse(result["refreshed"])
        self.assertEqual(result["not_refreshed"][0]["reason"],"source_quality_failed")
    def test_expired_conflicts_only_three_reviewed_identities(self):
        for cid, name in EXPIRED_OVERLAP_REPAIR.items():
            with self.subTest(cid=cid):
                _, region, raw = cid.split(".")
                src = fixture()
                ch = src.find("channel")
                ch.set("id",raw); ch.find("display-name").text=name
                for p in src.findall("programme"):
                    p.set("channel",raw)
                for offset in (-3,-2):
                    start=NOW+timedelta(hours=offset)
                    p=ET.SubElement(src,"programme",channel=raw,start=start.strftime("%Y%m%d%H%M%S %z"),
                                    stop=(start+timedelta(hours=2)).strftime("%Y%m%d%H%M%S %z"))
                    ET.SubElement(p,"title").text="Historical conflict"
                current=[ET.tostring(p) for p in src.findall("programme")[:5]]
                rows={cid:[{"xmltv_id":cid,"attrs":{"xmltv_id":cid,"site":"i.mjh.nz",
                      "site_id":f"SamsungTVPlus/{region}#{raw}"},"source_file":"known.xml"}]}
                master=ET.Element("tv")
                result=refresh(master,rows,{region:src},NOW)
                self.assertEqual(len(result["refreshed"]),1)
                self.assertEqual(len(result["refreshed"][0]["quarantined_expired_source_xml"]),2)
                for p in master.findall("programme"): p.set("channel",raw)
                self.assertEqual(current,[ET.tostring(p) for p in master.findall("programme")])
                # Live conflict, wrong identity, or a duplicate source header fail closed.
                for mode in ("live","wrong","duplicate","gap"):
                    broken=ET.fromstring(ET.tostring(src))
                    if mode=="live":
                        broken.append(ET.fromstring(current[0]))
                    elif mode=="wrong":
                        broken.find("channel/display-name").text="Wrong"
                    elif mode=="duplicate":
                        broken.append(ET.fromstring(ET.tostring(ch)))
                    else:
                        broken.remove(broken.findall("programme")[1])
                    self.assertFalse(refresh(ET.Element("tv"),rows,{region:broken},NOW)["refreshed"])

    def test_other_sender_with_expired_conflict_still_rejected(self):
        src=fixture()
        p=ET.SubElement(src,"programme",channel="DE123",start="20261219150000 +0000",stop="20261219170000 +0000")
        ET.SubElement(p,"title").text="Old"
        p=ET.SubElement(src,"programme",channel="DE123",start="20261219160000 +0000",stop="20261219180000 +0000")
        ET.SubElement(p,"title").text="Old conflict"
        self.assertFalse(refresh(ET.Element("tv"),candidate(),{"de":src},NOW)["refreshed"])
if __name__=="__main__":unittest.main()

