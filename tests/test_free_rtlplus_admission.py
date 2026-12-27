from datetime import datetime, timedelta, timezone
import io
import http.client
import sys
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from refresh_free_rtlplus import THEMES, read_candidates, refresh

NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)

def feed():
    root = ET.Element("tv")
    for sid, source_name, name, icon in THEMES.values():
        ch = ET.SubElement(root, "channel", id=sid)
        ET.SubElement(ch, "display-name").text = "DE - " + source_name
    for sid, _, _, _ in THEMES.values():
        for i in range(26):
            start = NOW + timedelta(hours=i-1)
            p = ET.SubElement(root, "programme", channel=sid, start=start.strftime("%Y%m%d%H%M%S +0000"),
                              stop=(start+timedelta(hours=1)).strftime("%Y%m%d%H%M%S +0000"))
            ET.SubElement(p, "title").text = "Unit-test fixture"
    return read_candidates(io.BytesIO(ET.tostring(root)))

class Tests(unittest.TestCase):
    def setUp(self):
        self.root = ET.fromstring('<tv><channel id="existing"><display-name>Existing</display-name></channel><programme channel="existing" start="20261227120000 +0000" stop="20261227130000 +0000"><title>Existing</title></programme></tv>')
        self.before = [ET.tostring(n) for n in self.root]
    def unchanged(self):
        self.assertEqual(self.before, [ET.tostring(n) for n in self.root if n.get("id")=="existing" or n.get("channel")=="existing"])
    def test_all(self):
        report = refresh(self.root, NOW, fetch=feed, check_logo=lambda _:None)
        self.assertTrue(all(r["status"]=="verified" for r in report))
        self.assertEqual(len(self.root.findall("channel")), 5)
        self.unchanged()
    def test_incomplete_candidate_only(self):
        c,p = feed()
        p["rtlshine.de"].pop(4)
        report = refresh(self.root, NOW, fetch=lambda:(c,p), check_logo=lambda _:None, public_snapshot=lambda:ET.Element("tv"))
        self.assertEqual([r["channel"] for r in report if r["status"]!="verified"], ["RTLShine.de"])
        self.assertEqual(len(self.root.findall("channel")), 4)
        self.unchanged()
    def test_wrong_identity_only(self):
        c,p=feed()
        c["rtlcomedy.de"][0].find("display-name").text = "DE - Comedy Central"
        report=refresh(self.root,NOW,fetch=lambda:(c,p),check_logo=lambda _:None, public_snapshot=lambda:ET.Element("tv"))
        self.assertEqual([r["channel"] for r in report if r["status"]!="verified"],["RTLComedy.de"])
        self.unchanged()
    def test_invalid_logo_only(self):
        def check(url):
            if "rtlshine" in url: raise ValueError("unavailable")
        report = refresh(self.root,NOW,fetch=feed,check_logo=check, public_snapshot=lambda:ET.Element("tv"))
        self.assertEqual([r["channel"] for r in report if r["status"]!="verified"],["RTLShine.de"])
        self.unchanged()
    def test_truncated_logo_response_preserves_existing_and_defers_only_new(self):
        published=ET.Element("tv")
        refresh(published,NOW,fetch=feed,check_logo=lambda _:None)
        for node in list(published):
            if node.get("id",node.get("channel")) != "RTLShine.de": published.remove(node)
        def check(url):
            if "rtlshine" in url or "rtlcomedy" in url:
                raise http.client.IncompleteRead(b"partial logo")
        report=refresh(self.root,NOW,fetch=feed,check_logo=check,public_snapshot=lambda:published)
        states={r["channel"]:r["status"] for r in report}
        self.assertEqual(states["RTLShine.de"],"already_published_preserved_for_existing_gate")
        self.assertEqual(states["RTLComedy.de"],"deferred_candidate")
        self.assertEqual(states["RTLHausGarten.de"],"verified")
        self.assertEqual(states["AlleswaszaehltClassics.de"],"verified")
        self.assertEqual([ET.tostring(n) for n in published],[ET.tostring(n) for n in self.root if n.get("id",n.get("channel"))=="RTLShine.de"])
        self.unchanged()

    def test_feed_unavailable(self):
        def fail(): raise OSError("unavailable")
        report=refresh(self.root,NOW,fetch=fail, public_snapshot=lambda:ET.Element("tv"))
        self.assertTrue(all(r["status"]=="deferred_source" for r in report))
        self.assertEqual(self.before,[ET.tostring(n) for n in self.root])

    def test_published_channels_survive_source_outage(self):
        published=ET.Element("tv")
        refresh(published,NOW,fetch=feed,check_logo=lambda _:None)
        original=[ET.tostring(n) for n in published]
        def fail(): raise OSError("source unavailable")
        report=refresh(self.root,NOW,fetch=fail,public_snapshot=lambda:published)
        self.assertTrue(all(r["status"]=="already_published_preserved_for_existing_gate" for r in report))
        self.assertEqual(original,[ET.tostring(n) for n in self.root if n.get("id",n.get("channel")) in THEMES])
        self.unchanged()

    def test_failed_candidate_preserves_published_but_defers_new(self):
        published=ET.Element("tv")
        refresh(published,NOW,fetch=feed,check_logo=lambda _:None)
        for node in list(published):
            if node.get("id",node.get("channel")) != "RTLShine.de": published.remove(node)
        c,p=feed()
        p["rtlshine.de"].clear()
        p["rtlcomedy.de"].clear()
        report=refresh(self.root,NOW,fetch=lambda:(c,p),check_logo=lambda _:None,public_snapshot=lambda:published)
        states={r["channel"]:r["status"] for r in report}
        self.assertEqual(states["RTLShine.de"],"already_published_preserved_for_existing_gate")
        self.assertEqual(states["RTLComedy.de"],"deferred_candidate")
        self.assertEqual([ET.tostring(n) for n in published],[ET.tostring(n) for n in self.root if n.get("id",n.get("channel"))=="RTLShine.de"])
        self.unchanged()

if __name__=="__main__":
    unittest.main()
