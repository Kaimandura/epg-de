import gzip
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from channel_lifecycle import retired_ids, filter_baseline, rename_channel
from quarantine_invalid_programmes import sanitize
from audit_programme_freshness import audit_file

BEFORE=datetime.fromisoformat('2026-12-31T22:00:00+01:00')
AFTER=datetime.fromisoformat('2027-01-01T00:00:00+01:00')

class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.source=self.root/'source.xml'
        tv=ET.Element('tv')
        for cid in ('SerienPlus.de@HD','LiloTV.de@SD','One.de@HD','CrimeTime.de@SD','DMF.de@SD','ZDFneo.de@HD','SkyAtlantic.de@HD','Other.de@SD'):
            c=ET.SubElement(tv,'channel',id=cid); ET.SubElement(c,'display-name').text=cid
        for c in tv.findall('channel'):
            for a,b in [('20261231210000 +0100','20270101000000 +0100'),('20270101000000 +0100','20270101050000 +0100')]:
                p=ET.SubElement(tv,'programme',channel=c.get('id'),start=a,stop=b); ET.SubElement(p,'title').text='Original'; ET.SubElement(p,'desc').text='Metadata'
        self.source.write_bytes(ET.tostring(tv))

    def ids(self,path):
        return {c.get('id') for c in ET.parse(path).findall('channel')}

    def test_before_cutoff_preserve_actual_programme_only(self):
        output=self.root/'before.xml'; r=sanitize(self.source,output,lifecycle=True,now=BEFORE)
        self.assertIn('LiloTV.de@SD',self.ids(output)); self.assertNotIn('SerienPlus.de@HD',self.ids(output)); self.assertEqual(r['lifecycle_retired_programmes'],4)
        self.assertEqual(len([p for p in ET.parse(output).findall('programme') if p.get('channel')=='LiloTV.de@SD']),1)
        self.assertEqual(audit_file(output.with_suffix('.xml.gz'),BEFORE,4)['status'],'passed')

    def test_straddling_closure_retains_original_until_cutoff(self):
        root=ET.parse(self.source).getroot()
        original=next(p for p in root.findall('programme') if p.get('channel')=='LiloTV.de@SD')
        original.set('stop','20270101010000 +0100')
        self.source.write_bytes(ET.tostring(root))
        output=self.root/'straddle.xml'
        sanitize(self.source,output,lifecycle=True,now=BEFORE)
        rows=[p for p in ET.parse(output).findall('programme') if p.get('channel')=='LiloTV.de@SD']
        self.assertEqual(len(rows),1)
        self.assertEqual(ET.tostring(rows[0]).strip(),ET.tostring(original).strip())
        self.assertEqual(audit_file(output.with_suffix('.xml.gz'),BEFORE,4)['status'],'passed')
        baseline=self.root/'straddle-source.xml.gz'
        baseline.write_bytes(gzip.compress(self.source.read_bytes()))
        filtered=self.root/'straddle-filtered.xml.gz'
        filter_baseline(baseline,filtered,BEFORE)
        records=ET.fromstring(gzip.decompress(filtered.read_bytes())).findall('programme')
        self.assertEqual([ET.tostring(p).strip() for p in records if p.get('channel')=='LiloTV.de@SD'],[ET.tostring(original).strip()])
        after=self.root/'straddle-after.xml'
        sanitize(self.source,after,lifecycle=True,now=AFTER)
        self.assertNotIn('LiloTV.de@SD',self.ids(after))
        self.assertFalse(any(p.get('channel')=='LiloTV.de@SD' for p in ET.parse(after).findall('programme')))

    def test_after_cutoff_exact_records_preserved_and_rename(self):
        output=self.root/'after.xml'; r=sanitize(self.source,output,lifecycle=True,now=AFTER)
        self.assertEqual(self.ids(output),{'CrimeTime.de@SD','DMF.de@SD','ZDFneo.de@HD','SkyAtlantic.de@HD','Other.de@SD'})
        self.assertEqual(r['lifecycle_retired_channels'],3); self.assertEqual(r['lifecycle_retired_programmes'],6)
        root=ET.parse(output); names={c.get('id'):c.findtext('display-name') for c in root.findall('channel')}
        self.assertEqual(names['DMF.de@SD'],'DMF 2'); self.assertEqual(names['ZDFneo.de@HD'],'neo HD')
        self.assertEqual([ET.tostring(p).strip() for p in root.findall('programme') if p.get('channel')=='CrimeTime.de@SD'],[ET.tostring(p).strip() for p in ET.parse(self.source).findall('programme') if p.get('channel')=='CrimeTime.de@SD'])
        self.assertEqual(len((output.with_suffix('.lifecycle.jsonl')).read_text().splitlines()),11)
        self.assertNotIn('SkyAtlantic.de@HD',retired_ids(datetime.fromisoformat('2027-02-03T00:00:00+01:00')))

    def test_baseline_scope_same_but_identity_unchanged(self):
        baseline=self.root/'source.xml.gz'; baseline.write_bytes(gzip.compress(self.source.read_bytes())); dest=self.root/'baseline.xml.gz'
        filter_baseline(baseline,dest,AFTER)
        self.assertEqual({c.get('id') for c in ET.fromstring(gzip.decompress(dest.read_bytes())).findall('channel')},{'CrimeTime.de@SD','DMF.de@SD','ZDFneo.de@HD','SkyAtlantic.de@HD','Other.de@SD'})
        self.assertEqual(gzip.decompress(baseline.read_bytes()),self.source.read_bytes())

    def test_bvn_confirmed_linear_end_preserves_neighbouring_channel(self):
        root=ET.parse(self.source).getroot()
        for cid in ('BVN.nl@SD','OtherDutch.nl@SD'):
            c=ET.SubElement(root,'channel',id=cid)
            ET.SubElement(c,'display-name').text=cid
            for a,b in [('20261231210000 +0100','20270101000000 +0100'),('20270101000000 +0100','20270101050000 +0100')]:
                p=ET.SubElement(root,'programme',channel=cid,start=a,stop=b)
                ET.SubElement(p,'title').text='Original'
        self.source.write_bytes(ET.tostring(root))
        before=self.root/'bvn-before.xml'
        sanitize(self.source,before,lifecycle=True,now=BEFORE)
        self.assertIn('BVN.nl@SD',self.ids(before))
        self.assertEqual(len([p for p in ET.parse(before).findall('programme') if p.get('channel')=='BVN.nl@SD']),1)
        after=self.root/'bvn-after.xml'
        sanitize(self.source,after,lifecycle=True,now=AFTER)
        self.assertNotIn('BVN.nl@SD',self.ids(after))
        self.assertIn('OtherDutch.nl@SD',self.ids(after))
        self.assertEqual(
            [ET.tostring(p).strip() for p in ET.parse(after).findall('programme') if p.get('channel')=='OtherDutch.nl@SD'],
            [ET.tostring(p).strip() for p in root.findall('programme') if p.get('channel')=='OtherDutch.nl@SD'])
        self.assertNotIn('BVN.nl@SD',retired_ids(BEFORE))
        self.assertIn('BVN.nl@SD',retired_ids(AFTER))

    def test_untouched_sibling_without_opt_in(self):
        output=self.root/'raw.xml'; sanitize(self.source,output)
        self.assertEqual(self.ids(output),self.ids(self.source))

    def test_deluxe_rap_native_and_regional_receiver_ids_remain_distinct(self):
        # The satellite withdrawal did not end the IPTV service. Exact-head
        # run 52772238864 partly collapsed the three regional identities,
        # then its output audit rejected the inconsistent owner grouping.
        from test_master_projection import guide, read, MASTER, SAMSUNG, MAGENTA
        from release_policy import MAGENTA_REQUIRED, RELEASE_SCOPES
        from reconcile_release import reconcile
        paths = {name: self.root / name for name in RELEASE_SCOPES["DE_CORE"]}
        guide(paths[MAGENTA], [(cid, cid, [(0, "Sport")]) for cid in MAGENTA_REQUIRED])
        native = "DeluxeRap.de@SD"
        provider = ["SamsungTVPlus.at.ATBD3800001SY",
                    "SamsungTVPlus.de.DEBD3800001QD",
                    "SamsungTVPlus.ch.CHBD38000019N"]
        name = "Deluxe Rap"
        schedule = list(enumerate(["All 4 Rap", "Total Rap", "Rap Night", "Get Up", "All 4 Rap"]))
        guide(paths[MASTER], [(native, name + " HD", schedule),
                                   ("Silverline.de", "Silverline", [(0, "Movie")])])
        guide(paths[SAMSUNG], [(cid, name, schedule[1:4]) for cid in provider])
        out = self.root / "rap-out"
        result = reconcile(paths, out, "DE_CORE")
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

if __name__=='__main__': unittest.main()
