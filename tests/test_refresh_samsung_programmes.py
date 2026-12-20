import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from refresh_samsung_programmes import refresh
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
if __name__=="__main__":unittest.main()
