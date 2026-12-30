"""Reviewed native master identity with exact, backward-compatible Samsung IDs."""
import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from release_policy import audit, MAGENTA_REQUIRED, RELEASE_SCOPES, DETACHED_MASTER_IDS
from reconcile_release import reconcile, compare_lkg

MASTER = "DE-MASTER.xml.gz"
SAMSUNG = "DE-SAMSUNG.xml.gz"
MAGENTA = "DE-MAGENTA.xml.gz"
NATIVE = "DeluxeDance.de@SD"
AT = "SamsungTVPlus.at.AT23000017K"
CH = "SamsungTVPlus.ch.CH2300001O9"
NAME = "Deluxe Dance by Kontor"
TITLES = ["Dance Night", "Get Going", "Just Dance", "Club Power",
          "KONTOR DJ NIGHT x TEUFEL"]


def guide(path, rows):
    root = ET.Element("tv")
    for cid, name, schedule in rows:
        c = ET.SubElement(root, "channel", id=cid)
        ET.SubElement(c, "display-name").text = name
        ET.SubElement(c, "icon", src="https://example.org/logo.png")
    for cid, name, schedule in rows:
        for i, title in schedule:
            p = ET.SubElement(root, "programme", channel=cid,
                              start=f"20261219{10+i:02}0000 +0000",
                              stop=f"20261219{11+i:02}0000 +0000")
            ET.SubElement(p, "title").text = title
    path.write_bytes(gzip.compress(ET.tostring(root, encoding="utf-8"), mtime=0))


def read(path):
    return ET.fromstring(gzip.decompress(path.read_bytes()))


class MasterProjectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.paths = {name: self.root / name for name in RELEASE_SCOPES["DE_CORE"]}
        self.native = list(enumerate(TITLES))
        self.alias = [(i, TITLES[i].upper()) for i in range(1, 4)]
        guide(self.paths[MAGENTA], [(cid, cid, [(0, "Sport")]) for cid in MAGENTA_REQUIRED])
        self.make_inputs()

    def make_inputs(self, native=True, at=True, ch=True, duplicate=False):
        rows = [(NATIVE, NAME+" HD", self.native)] if native else []
        if duplicate:
            rows.append((CH, NAME, self.alias))
        rows.append(("Silverline.de", "Silverline", [(0, "Movie")]))
        guide(self.paths[MASTER], rows)
        rows = [(AT, NAME+" [Samsung TV Plus]", self.alias)] if at else []
        if ch:
            rows.append((CH, NAME+" [Samsung TV Plus]", self.alias))
        rows.append(("SamsungTVPlus.de.other", "Other station", [(0, "Other")]))
        guide(self.paths[SAMSUNG], rows)

    def test_exact_canonical_master_and_compatible_provider_projections(self):
        self.make_inputs(duplicate=True)
        self.assertEqual(audit(self.paths)["status"], "failed")
        out = self.root / "out"
        report = reconcile(self.paths, out, "DE_CORE")
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["audit"]["identity_violations"], [])
        master, samsung = read(out/"de.xml.gz"), read(out/"samsung.xml.gz")
        self.assertEqual([c.get("id") for c in master.findall("channel")
                          if c.get("id") in {NATIVE, AT, CH}], [NATIVE])
        self.assertEqual({c.get("id") for c in samsung.findall("channel")
                          if c.get("id") in {NATIVE, AT, CH}}, {AT, CH})
        for cid, root in [(NATIVE, master), (AT, samsung), (CH, samsung)]:
            p = [x for x in root.findall("programme") if x.get("channel") == cid]
            self.assertEqual([x.findtext("title") for x in p], TITLES)
        mapping = [r for r in report["mapping"] if r["source_id"] in {AT, CH}]
        self.assertTrue(all(r["canonical_id"] == NATIVE for r in mapping))
        self.assertEqual(compare_lkg(report, report, "DE_CORE"), [])

    def test_deluxe_rap_native_and_regional_receiver_ids_remain_distinct(self):
        # The satellite withdrawal did not end the IPTV service. Exact-head
        # run 52772238864 partly collapsed the three regional identities,
        # then its output audit rejected the inconsistent owner grouping.
        native = "DeluxeRap.de@SD"
        provider = ["SamsungTVPlus.at.ATBD3800001SY",
                    "SamsungTVPlus.de.DEBD3800001QD",
                    "SamsungTVPlus.ch.CHBD38000019N"]
        name = "Deluxe Rap"
        schedule = list(enumerate(["All 4 Rap", "Total Rap", "Rap Night", "Get Up", "All 4 Rap"]))
        guide(self.paths[MASTER], [(native, name + " HD", schedule),
                                   ("Silverline.de", "Silverline", [(0, "Movie")])])
        guide(self.paths[SAMSUNG], [(cid, name, schedule[1:4]) for cid in provider])
        out = self.root / "rap-out"
        result = reconcile(self.paths, out, "DE_CORE")
        self.assertEqual(result["status"], "passed")
        master, samsung = read(out/"de.xml.gz"), read(out/"samsung.xml.gz")
        master_ids = {c.get("id") for c in master.findall("channel")}
        self.assertTrue({native, *provider[:2]} <= master_ids)
        self.assertNotIn(provider[2], master_ids)  # Swiss scope remains separate.
        self.assertEqual({c.get("id") for c in samsung.findall("channel")}, set(provider))
        self.assertEqual([p.findtext("title") for p in master.findall("programme")
                          if p.get("channel") == native], [t for _, t in schedule])
        for cid in provider:
            self.assertEqual([p.findtext("title") for p in samsung.findall("programme")
                              if p.get("channel") == cid], [t for _, t in schedule[1:4]])
        self.assertEqual(result["audit"]["identity_violations"], [])

    def test_verified_samsung_fallback_retains_master_id(self):
        self.make_inputs(native=False, at=False)
        out = self.root/"out"
        self.assertEqual(reconcile(self.paths, out, "DE_CORE")["status"], "passed")
        self.assertIn(NATIVE, {c.get("id") for c in read(out/"de.xml.gz").findall("channel")})
        self.assertNotIn(AT, {c.get("id") for c in read(out/"samsung.xml.gz").findall("channel")})

    def test_retired_serienplus_variants_archived_and_silverline_survives(self):
        # User explicitly retired both IDs on 26 Dec. Their source records
        # must remain intact in the archive; Silverline remains in Master.
        guide(self.paths[MASTER], [
            (NATIVE, NAME, self.native),
            ("SerienPlus.de@HD", "SERIEN+ HD", self.native),
            ("SerienPlus.de@SD", "SERIEN+", self.native),
            ("Silverline.de", "Silverline", self.native),
        ])
        out = self.root / "out"
        report = reconcile(self.paths, out, "DE_CORE")
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["audit"]["identity_violations"], [])
        master = read(out / "de.xml.gz")
        detached = read(out / "detached-master/records.xml.gz")
        for cid in ("SerienPlus.de@HD", "SerienPlus.de@SD"):
            self.assertFalse(any(c.get("id") == cid for c in master.findall("channel")))
            self.assertFalse(any(p.get("channel") == cid for p in master.findall("programme")))
            self.assertEqual(sum(c.get("id") == cid for c in detached.findall("channel")), 1)
            self.assertEqual([p.findtext("title") for p in detached.findall("programme")
                              if p.get("channel") == cid], TITLES)
        self.assertEqual([p.findtext("title") for p in master.findall("programme")
                          if p.get("channel") == "Silverline.de"], TITLES)

    def test_unrelated_quality_duplicates_still_reconcile(self):
        guide(self.paths[MASTER], [
            (NATIVE, NAME, self.native),
            ("Example.de@HD", "Example HD", self.native),
            ("Example.de@SD", "Example SD", self.native),
            ("Silverline.de", "Silverline", [(0, "Movie")]),
        ])
        out = self.root / "out"
        self.assertEqual(reconcile(self.paths, out, "DE_CORE")["status"], "passed")
        master_ids = {c.get("id") for c in read(out / "de.xml.gz").findall("channel")}
        self.assertIn("Example.de@HD", master_ids)
        self.assertNotIn("Example.de@SD", master_ids)

    def test_exact_detachment_archives_all_original_records(self):
        import hashlib
        # Similar regional IDs, including the German versions, are not
        # detachment candidates, even when titles match.
        unaffected = ["MovieSphere.us@DE", "MovieSphere.us@UK", "MinecrafTV.us@CA", "RedBullTV.at@SD",
                      "Eurosport1.fr@Germany", "Eurosport2.fr@Germany", "ThePetCollective.us@DE",
                      "Trailers.es@ES", "XITEHits.nl@DE", "Silverline.de", "SportdigitalFUSSBALL2.de@HD"]
        self.assertTrue({"ClubbingTV.us@Germany", "Eurochannel.uk@SD", "NovyyMir.ru@SD"} <= DETACHED_MASTER_IDS)
        unaffected += ["ClubbingTV.us@US", "Eurochannel.uk@HD", "NovyyMir.ru@HD"]
        # Exact authorization only: the eight inactive IDs from the 25 Dec
        # candidate are excluded, not the related regional/provider feeds.
        expected_new = {
            "1FLTV.li@SD", "DW.de@Arabic", "Filmgold.de@HD",
            "Naruto.us@Germany", "RedBullTV.at@EUMENA", "SpiegelTV.de@HD",
            "TOPTRUECRIME.de@HD", "TerraMaterWILD.de@German",
        }
        self.assertTrue(expected_new | {"SerienPlus.de@HD", "SerienPlus.de@SD"} <= DETACHED_MASTER_IDS)
        unaffected += ["DW.de@English", "Naruto.us@US", "Filmgold.de@SD",
                       "R9.at@SD", "XITEHits.nl@Germany", "3sat.de@HD",
                       "ORFIII.at@HD", "SkySportBundesliga.de@SD", "TOPSERIEN.de@HD"]
        self.assertFalse(set(unaffected) & DETACHED_MASTER_IDS)
        affected = sorted(DETACHED_MASTER_IDS)
        guide(self.paths[MASTER], [(cid, cid, self.native) for cid in affected + unaffected])
        source_hash = hashlib.sha256(self.paths[MASTER].read_bytes()).hexdigest()
        result = reconcile(self.paths, self.root / "out", "DE_CORE")
        self.assertEqual(result["status"], "passed")
        self.assertEqual(hashlib.sha256(self.paths[MASTER].read_bytes()).hexdigest(), source_hash)
        master = read(self.root / "out/de.xml.gz")
        self.assertEqual({c.get("id") for c in master.findall("channel")} & set(affected), set())
        self.assertTrue(set(unaffected) <= {c.get("id") for c in master.findall("channel")})
        self.assertFalse(any(p.get("channel") in affected for p in master.findall("programme")))
        archive = self.root / "out/detached-master/records.xml.gz"
        detached = read(archive)
        self.assertEqual({c.get("id") for c in detached.findall("channel")}, set(affected))
        source = read(self.paths[MASTER])
        for tag, attr in [("channel", "id"), ("programme", "channel")]:
            original = [ET.tostring(x) for x in source.findall(tag) if x.get(attr) in affected]
            recovered = [ET.tostring(x).strip() for x in detached.findall(tag)]
            self.assertEqual(original, recovered)
        self.assertEqual(result["detached_master"]["channels"], 29)
        self.assertEqual(result["detached_master"]["programmes"], 145)
        self.assertEqual(result["detached_master"]["sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
        self.assertEqual(result["original_input_programmes"],
                         result["input_programmes"] + result["detached_master"]["programmes"])

    def test_new_detached_ids_still_allowed_in_independent_usa_products(self):
        # The additional two exclusions are deliberately DE-MASTER-only.
        ids = ["MinecrafTV.us@US", "MovieSphere.us@FR", "ThePetCollective.us@US", "ClubbingTV.us@Germany"]
        path = self.root / "usa.xml.gz"
        guide(path, [(cid, cid, self.native) for cid in ids])
        result = audit({"USA-MASTER.xml.gz": path})
        self.assertEqual(result["status"], "passed")
        self.assertEqual({c.get("id") for c in read(path).findall("channel")}, set(ids))

    def test_detached_master_id_is_rejected_if_reintroduced(self):
        guide(self.paths[MASTER], [("Silverline.de", "Silverline", self.native),
                                   ("INPLUS.nl@SD", "INPLUS", self.native)])
        result = audit(self.paths)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any("detached channel IDs present" in error for error in result["errors"]))

    def test_independent_provider_keeps_detached_id_without_reintroducing_in_master(self):
        cid = "INPLUS.nl@SD"
        guide(self.paths[MASTER], [("Silverline.de", "Silverline", self.native),
                                   (cid, "INPLUS", self.native)])
        # Other provider bytes/identity are not a target of the Master scope.
        guide(self.paths[SAMSUNG], [(cid, "INPLUS", self.native),
                                    ("SamsungTVPlus.de.other", "Other station", self.native)])
        out = self.root / "out"
        self.assertEqual(reconcile(self.paths, out, "DE_CORE")["status"], "passed")
        self.assertNotIn(cid, {c.get("id") for c in read(out / "de.xml.gz").findall("channel")})
        self.assertIn(cid, {c.get("id") for c in read(out / "samsung.xml.gz").findall("channel")})

    def test_zwei_music_verified_magenta_source_and_real_missing_interval(self):
        import subprocess
        from datetime import datetime, timedelta, timezone
        from epg_schedule_quality import assess_schedule, source_identity_matches

        cid = "ZweiMusicTelevision.de@SD"
        site = "www.magenta.tv"
        sid = "389265960194"
        overrides = json.loads((ROOT / "config/channel-overrides.json").read_text())["channels"]
        selected = [row for row in overrides if row["xmltv_id"] == cid]
        self.assertEqual(len(selected), 1)
        self.assertEqual((selected[0]["site"], selected[0]["site_id"],
                          selected[0]["expected_source_name"]), (site, sid, "ZWEI MUSIC TELEVISION"))
        p = self.root / "source-check"
        upstream = p / "upstream/sites"
        upstream.mkdir(parents=True)
        (p / "overrides.json").write_text(json.dumps({"channels": selected}))
        (p / "feeds.csv").write_text("channel,id,broadcast_area\n")
        registry = ET.Element("channels")
        # Actual upstream IDs and exact display names observed 2026-12-20.
        magenta = ET.SubElement(registry, "channel", site=site, site_id=sid, lang="de", xmltv_id="")
        magenta.text = "ZWEI MUSIC TELEVISION"
        blue = ET.SubElement(registry, "channel", site="tv.blue.ch", site_id="1791", lang="de", xmltv_id=cid)
        blue.text = "Zwei Music Television"
        unreviewed = ET.SubElement(registry, "channel", site="web.magentatv.de", site_id="5391", lang="de", xmltv_id="")
        unreviewed.text = "ZWEI MUSIC TELEVISION"
        ET.ElementTree(registry).write(upstream / "source.channels.xml", encoding="utf-8")
        cmd = [sys.executable, str(ROOT / "scripts/collect_channels.py"),
               "--epg-root", str(p / "upstream"), "--feeds-csv", str(p / "feeds.csv"),
               "--override-file", str(p / "overrides.json"), "--candidates", str(p / "candidates.json"),
               "--channels", str(p / "channels.xml"), "--unmapped-report", str(p / "unmapped.csv")]
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        candidates = json.loads((p / "candidates.json").read_text())["channels"][cid]
        exact = next(c for c in candidates if c["attrs"]["site"] == site)
        auto = next(c for c in candidates if c["attrs"]["site"] == "web.magentatv.de")
        channel = ET.Element("channel", id=cid)
        ET.SubElement(channel, "display-name").text = "Zwei Music Television"
        self.assertEqual(exact["reasons"], ["manual_override"])
        self.assertTrue(source_identity_matches(cid, exact, site, channel))
        self.assertFalse(source_identity_matches(cid, auto, "web.magentatv.de", channel))
        self.assertTrue(any(c["attrs"]["site"] == "tv.blue.ch" for c in candidates))
        # Actual original source intervals: do not extend or fabricate them.
        rows = [("1100", "1245", "Genius"), ("1245", "1430", "SchlagerSturm"),
                ("1430", "1615", "Genius"), ("1615", "1730", "FeierSchlager")]
        programmes = []
        for start, stop, title in rows:
            node = ET.Element("programme", channel=cid, start=f"20261220{start}00 +0000",
                              stop=f"20261220{stop}00 +0000")
            ET.SubElement(node, "title").text = title
            programmes.append(node)
        now = datetime(2026, 12, 20, 12, 40, 45, tzinfo=timezone.utc)
        self.assertFalse(assess_schedule(programmes[1:], now, 4, timedelta(0),
                                        minimum_contiguous_hours=4).adequate)
        self.assertTrue(assess_schedule(programmes, now, 4, timedelta(0),
                                       minimum_contiguous_hours=4).adequate)
        magenta.text = "OTHER STATION"
        ET.ElementTree(registry).write(upstream / "source.channels.xml", encoding="utf-8")
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Override source identity changed", result.stderr)

    def test_eurosport2_german_exact_source_retains_master_and_fills_real_gap(self):
        import subprocess
        from datetime import datetime, timedelta, timezone
        from epg_schedule_quality import assess_schedule, source_identity_matches

        cid = "Eurosport2.fr@Germany"
        self.assertNotIn(cid, DETACHED_MASTER_IDS)
        site, sid = "epgshare01.online", "DE1#Eurosport.2.de"
        overrides = json.loads((ROOT / "config/channel-overrides.json").read_text())["channels"]
        selected = [r for r in overrides if r["xmltv_id"] == cid]
        self.assertEqual(len(selected), 1)
        self.assertEqual((selected[0]["site"], selected[0]["site_id"],
                          selected[0]["expected_source_name"]), (site, sid, "Eurosport 2"))
        p = self.root / "eurosport-source"
        upstream = p / "upstream/sites"
        upstream.mkdir(parents=True)
        (p / "overrides.json").write_text(json.dumps({"channels": selected}))
        (p / "feeds.csv").write_text("channel,id,broadcast_area\n")
        registry = ET.Element("channels")
        de = ET.SubElement(registry, "channel", site=site, site_id=sid, lang="de", xmltv_id="")
        de.text = "Eurosport 2"
        blue = ET.SubElement(registry, "channel", site="tv.blue.ch", site_id="170", lang="de", xmltv_id=cid)
        blue.text = "Eurosport 2 D"
        fr = ET.SubElement(registry, "channel", site="tv.blue.ch", site_id="171", lang="fr", xmltv_id="Eurosport2.fr@France")
        fr.text = "Eurosport 2 F"
        ET.ElementTree(registry).write(upstream / "source.channels.xml", encoding="utf-8")
        cmd = [sys.executable, str(ROOT / "scripts/collect_channels.py"),
               "--epg-root", str(p / "upstream"), "--feeds-csv", str(p / "feeds.csv"),
               "--override-file", str(p / "overrides.json"), "--candidates", str(p / "candidates.json"),
               "--channels", str(p / "channels.xml")]
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rows = json.loads((p / "candidates.json").read_text())["channels"][cid]
        exact = next(c for c in rows if c["attrs"]["site"] == site)
        self.assertEqual(exact["reasons"], ["manual_override"])
        channel = ET.Element("channel", id=cid)
        ET.SubElement(channel, "display-name").text = "Eurosport 2"
        self.assertTrue(source_identity_matches(cid, exact, site, channel))
        self.assertTrue(any(c["attrs"]["site_id"] == "170" for c in rows))
        self.assertFalse(any(c["attrs"]["site_id"] == "171" for c in rows))
        # Actual EPGShare DE1 source records downloaded and audited 2026-12-20.
        slots = [("1400","1445","Skispringen: Weltcup"),
                 ("1445","1700","Skispringen: Weltcup"),
                 ("1700","1730","Rodeln: Weltcup"),
                 ("1730","1800","Rodeln: Weltcup"),
                 ("1800","1845","Snowboard: Weltcup"),
                 ("1845","2100","Ski Freestyle: Weltcup")]
        programmes = []
        for start, stop, title in slots:
            node = ET.Element("programme", channel=cid, start=f"20261220{start}00 +0000",
                              stop=f"20261220{stop}00 +0000")
            ET.SubElement(node, "title").text = title
            programmes.append(node)
        now = datetime(2026,12,20,14,43,39,tzinfo=timezone.utc)
        self.assertFalse(assess_schedule(programmes[1:],now,4,timedelta(0),
                        minimum_contiguous_hours=4).adequate)
        self.assertTrue(assess_schedule(programmes,now,4,timedelta(0),
                        minimum_contiguous_hours=4).adequate)
        de.text = "Eurosport 1"
        ET.ElementTree(registry).write(upstream / "source.channels.xml", encoding="utf-8")
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Override source identity changed", r.stderr)

    def test_wrong_name_fails_closed(self):
        guide(self.paths[SAMSUNG], [(CH, "Different station", self.alias)])
        with self.assertRaisesRegex(ValueError, "source name changed"):
            reconcile(self.paths, self.root/"out", "DE_CORE")

    def test_conflicting_schedule_fails_closed(self):
        guide(self.paths[SAMSUNG], [(CH, NAME, [(1, "Completely different programme")])])
        with self.assertRaisesRegex(ValueError, "conflicting source schedule"):
            reconcile(self.paths, self.root/"out", "DE_CORE")

    def test_extra_master_alias_rejected_even_with_equal_programmes(self):
        out = self.root/"out"
        reconcile(self.paths, out, "DE_CORE")
        master = read(out/"de.xml.gz")
        native = next(c for c in master.findall("channel") if c.get("id") == NATIVE)
        clone = ET.fromstring(ET.tostring(native))
        clone.set("id", CH)
        master.insert(0, clone)
        for p in list(master.findall("programme")):
            if p.get("channel") == NATIVE:
                copy = ET.fromstring(ET.tostring(p))
                copy.set("channel", CH)
                master.append(copy)
        (out/"de.xml.gz").write_bytes(gzip.compress(ET.tostring(master)))
        result = audit({label: out/stem for label, stem in RELEASE_SCOPES["DE_CORE"].items()})
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["identity_violations"])

    def test_projected_schedule_mismatch_rejected(self):
        out = self.root/"out"
        reconcile(self.paths, out, "DE_CORE")
        samsung = read(out/"samsung.xml.gz")
        p = next(p for p in samsung.findall("programme") if p.get("channel") == CH)
        p.find("title").text = "Changed programme"
        (out/"samsung.xml.gz").write_bytes(gzip.compress(ET.tostring(samsung)))
        result = audit({label: out/stem for label, stem in RELEASE_SCOPES["DE_CORE"].items()})
        self.assertEqual(result["status"], "failed")
        self.assertTrue(any("schedule mismatch" in e for e in result["errors"]))

    def test_unrelated_same_name_region_not_folded(self):
        # Only the two reviewed exact IDs may be projected, even if an
        # unrelated source happens to simulcast the same titles.
        guide(self.paths[SAMSUNG], [(CH, NAME, self.alias),
                                  ("SamsungTVPlus.uk.unreviewed", NAME, self.alias)])
        out = self.root/"out"
        report = reconcile(self.paths, out, "DE_CORE")
        self.assertEqual(report["status"], "passed")
        self.assertIn("SamsungTVPlus.uk.unreviewed",
                      {c.get("id") for c in read(out/"de.xml.gz").findall("channel")})


if __name__ == "__main__":
    unittest.main()

