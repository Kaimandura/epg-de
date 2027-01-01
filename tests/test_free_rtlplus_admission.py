from datetime import datetime, timedelta, timezone
import io
import gzip
import tempfile
from unittest.mock import patch
import http.client
import sys
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from refresh_free_rtlplus import (THEMES, OPEN_EPG_IDENTITIES, OPEN_EPG_SOURCE,
                                 SOURCE, configured_fallback, read_candidates,
                                 read_open_epg_cache, refresh)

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

def open_feed():
    root = ET.Element("tv")
    primary_channels, primary_programmes = feed()
    for cid, (sid, name) in OPEN_EPG_IDENTITIES.items():
        channel = ET.SubElement(root, "channel", id=sid)
        ET.SubElement(channel, "display-name").text = name
        for record in primary_programmes[THEMES[cid][0]]:
            p = ET.fromstring(ET.tostring(record))
            p.set("channel", sid)
            root.append(p)
    return ET.tostring(root)


def open_candidates():
    return read_candidates(io.BytesIO(open_feed()), {sid for sid, _ in OPEN_EPG_IDENTITIES.values()})


from refresh_rtlplus_themes import WaipuGuide, WAIPU_CATALOG, WAIPU_GRID
class Tests(unittest.TestCase):
    def setUp(self):
        self.root = ET.fromstring('<tv><channel id="existing"><display-name>Existing</display-name></channel><programme channel="existing" start="20261227120000 +0000" stop="20261227130000 +0000"><title>Existing</title></programme></tv>')
        self.before = [ET.tostring(n) for n in self.root]
    def unchanged(self):
        self.assertEqual(self.before, [ET.tostring(n) for n in self.root if n.get("id")=="existing" or n.get("channel")=="existing"])
    def test_malformed_waipu_catalogue_falls_back_to_free(self):
        calls=[]
        def malformed(url):
            calls.append(url)
            return {"stations":[None]}
        report=refresh(self.root,NOW,fetch=feed,check_logo=lambda _:None,waipu=WaipuGuide(malformed))
        self.assertTrue(all(r["status"]=="verified" and r["source"]==SOURCE for r in report))
        self.assertEqual(calls,[WAIPU_CATALOG])
        self.unchanged()

    def test_waipu_uses_same_exact_master_identity_gate(self):
        from refresh_free_rtlplus import verified
        class Guide:
            def records(self,cid,now):
                return verified(cid,*feed(),now)
        cid="RTLComedy.de"
        ch=ET.SubElement(self.root,"channel",id=cid)
        ET.SubElement(ch,"display-name").text="RTL Comedy SD"
        result=refresh(self.root,NOW,fetch=feed,check_logo=lambda _:None,waipu=Guide(),
                       public_snapshot=lambda:ET.Element("tv"))
        by_id={r["channel"]:r for r in result}
        self.assertEqual(by_id[cid]["status"],"deferred_candidate")
        self.assertIn("master channel identity conflict",by_id[cid]["reason"])
        self.assertTrue(all(r["status"]=="verified" and r["source"]==WAIPU_GRID
                            for r in result if r["channel"]!=cid))
        self.unchanged()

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

    def test_open_epg_fallback_exact_mapping_and_single_read(self):
        channels, records = feed()
        records["rtlshine.de"].clear()
        records["rtlhausgarten.de"].clear()
        calls = []
        def fallback():
            calls.append(1)
            return open_candidates()
        report = refresh(self.root, NOW, fetch=lambda: (channels, records),
                         fallback_fetch=fallback, check_logo=lambda _: None)
        self.assertEqual(calls, [1])
        self.assertTrue(all(r["status"] == "verified" for r in report))
        by_id = {r["channel"]: r for r in report}
        self.assertEqual(by_id["RTLComedy.de"]["source"], SOURCE)
        self.assertEqual(by_id["RTLShine.de"]["source"], OPEN_EPG_SOURCE)
        self.assertEqual(by_id["RTLHausGarten.de"]["source_id"], "RTLHausundGarten.de")
        self.assertFalse(any(n.get("id") == "RTLHausundGarten.de" for n in self.root))
        self.unchanged()

    def test_open_epg_fallback_after_complete_primary_outage(self):
        def fail():
            raise OSError("primary unavailable")
        report = refresh(self.root, NOW, fetch=fail, fallback_fetch=open_candidates,
                         check_logo=lambda _: None)
        self.assertTrue(all(r["status"] == "verified" and r["source"] == OPEN_EPG_SOURCE for r in report))
        self.unchanged()

    def test_open_epg_rejects_short_schedule_and_wrong_identity(self):
        c, p = open_candidates()
        p["RTLShine.de"] = p["RTLShine.de"][:10]
        c["RTLComedy.de"][0].find("display-name").text = "Different station"
        def fail():
            raise OSError("primary unavailable")
        report = refresh(self.root, NOW, fetch=fail, fallback_fetch=lambda: (c, p),
                         check_logo=lambda _: None, public_snapshot=lambda: ET.Element("tv"))
        self.assertEqual({r["channel"] for r in report if r["status"] == "verified"},
                         {"RTLHausGarten.de", "AlleswaszaehltClassics.de"})
        self.unchanged()

    def test_open_epg_cache_gzip_and_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "germany.xml.gz"
            path.write_bytes(gzip.compress(open_feed()))
            with patch.dict("os.environ", {"OPEN_EPG_DE_CACHE": str(path),
                                          "OPEN_EPG_REDISTRIBUTION_APPROVED": "0"}):
                self.assertIsNone(configured_fallback())
            with patch.dict("os.environ", {"OPEN_EPG_DE_CACHE": str(path),
                                          "OPEN_EPG_REDISTRIBUTION_APPROVED": "1"}):
                c, p = configured_fallback()()
                self.assertEqual(set(c), {sid for sid, _ in OPEN_EPG_IDENTITIES.values()})
                self.assertEqual(len(p["RTLHausundGarten.de"]), 26)
            path.write_bytes(b"not gzip")
            with self.assertRaises(OSError):
                read_open_epg_cache(path)

    def test_open_epg_corrupt_cache_preserves_published(self):
        published = ET.Element("tv")
        refresh(published, NOW, fetch=feed, check_logo=lambda _: None)
        original = [ET.tostring(n) for n in published]
        calls = []
        def fail():
            raise OSError("primary unavailable")
        def broken():
            calls.append(1)
            raise EOFError("truncated cache")
        report = refresh(self.root, NOW, fetch=fail, fallback_fetch=broken,
                         public_snapshot=lambda: published)
        self.assertEqual(calls, [1])
        self.assertTrue(all(r["status"] == "already_published_preserved_for_existing_gate" for r in report))
        self.assertEqual(original, [ET.tostring(n) for n in self.root if n.get("id", n.get("channel")) in THEMES])
        self.unchanged()

    def test_open_epg_never_bypasses_logo_failure(self):
        def unused():
            self.fail("fallback must not load for a logo or master identity failure")
        def logo(url):
            if "rtlshine" in url:
                raise ValueError("invalid logo")
        report = refresh(self.root, NOW, fetch=feed, fallback_fetch=unused, check_logo=logo,
                         public_snapshot=lambda: ET.Element("tv"))
        self.assertEqual([r["channel"] for r in report if r["status"] != "verified"], ["RTLShine.de"])
        self.unchanged()


if __name__=="__main__":
    unittest.main()

