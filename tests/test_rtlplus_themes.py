import http.client
"""Targeted RTL thematic importer tests; no unrelated Master quality audit."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit
import unittest
import xml.etree.ElementTree as ET

from refresh_rtlplus_themes import (THEMES, SITE_ID, STATION_ID, parse_response,
                                   verified_schedule, refresh, load_logo_urls, WaipuGuide, WAIPU_CATALOG, WAIPU_GRID, WAIPU_IDENTITIES)

NOW = datetime(2026, 12, 27, 8, tzinfo=timezone.utc)
DAY = NOW.date()
CID = 'ShoppingQueen.de@SD'


def response(cid, day):
    name, sid, station, guid = THEMES[cid]
    key = STATION_ID + station
    ms = int(datetime.combine(day, datetime.min.time(), timezone.utc).timestamp()) * 1000
    return {'entryCount': 1, 'entries': [{'id': SITE_ID + sid, 'dt$isRadio': False,
            'stations': {key: {'id': key, 'title': name + ' SD', 'guid': guid, 'isHd': False}},
            'listings': [{'startTime': ms+i*3600000, 'endTime': ms+(i+1)*3600000,
                          'program': {'title': f'Fixture only {i}', 'secondaryTitle': 'Episode'}} for i in range(24)]}]}


def sample_master():
    return ET.fromstring('<tv><channel id="existing.de"><display-name>Existing</display-name></channel><programme channel="existing.de" start="20261227000000 +0000" stop="20261228000000 +0000"><title>Untouched</title></programme></tv>')


class RTLPlusThemesTest(unittest.TestCase):
    def test_exact_identity_and_real_source_times(self):
        data = response(CID, DAY)
        rows = parse_response(CID, data, DAY)
        self.assertEqual(len(rows), 24)
        self.assertEqual(rows[1].get('start'), '20261227010000 +0000')
        self.assertEqual(rows[1].get('stop'), '20261227020000 +0000')
        data['entries'][0]['id'] = SITE_ID + 'wrong'
        with self.assertRaises(ValueError):
            parse_response(CID, data, DAY)

    def test_reject_gap_conflict_wrong_day_or_short_horizon(self):
        a = parse_response(CID, response(CID, DAY), DAY)
        b = parse_response(CID, response(CID, DAY+timedelta(days=1)), DAY+timedelta(days=1))
        with self.assertRaises(ValueError):
            verified_schedule(CID, [a], NOW)
        with self.assertRaises(ValueError):
            verified_schedule(CID, [a[:10]+a[11:], b], NOW)
        conflicting = ET.fromstring(ET.tostring(a[0]))
        conflicting.find('title').text = 'Contradiction'
        with self.assertRaises(ValueError):
            verified_schedule(CID, [a, b, [conflicting]], NOW)
        with self.assertRaises(ValueError):
            parse_response(CID, response(CID, DAY), DAY+timedelta(days=1))
        records, assessment = verified_schedule(CID, [a, b, [a[-1]]], NOW)
        self.assertEqual(len(records), 48)
        self.assertTrue(assessment.adequate)

    def test_config_uses_exact_reviewed_ids_and_logos(self):
        repo = Path(__file__).resolve().parents[1]
        overrides = json.loads((repo/'config/channel-overrides.json').read_text())['channels']
        logos = load_logo_urls(repo/'config/rtlplus-theme-logos.json')
        self.assertEqual(set(logos), set(THEMES))
        # Unadmitted themes must not be required by generic source mapping.
        self.assertFalse(set(THEMES) & {r['xmltv_id'] for r in overrides})

    def test_only_new_channels_change_and_failure_is_isolated(self):
        root = sample_master()
        original = [ET.tostring(n) for n in root]
        logos = {cid: f'https://www.waipu.tv/{cid}.svg' for cid in THEMES}
        with TemporaryDirectory() as d:
            path = Path(d)/'sites/www.magenta.tv/www.magenta.tv.channels.xml'
            path.parent.mkdir(parents=True)
            catalogue = ET.Element('channels')
            for cid, (name, sid, *_rest) in THEMES.items():
                ET.SubElement(catalogue, 'channel', {'lang':'de', 'site':'www.magenta.tv', 'site_id':sid, 'xmltv_id':''}).text = name
            ET.ElementTree(catalogue).write(path)
            def fetch(url):
                q = parse_qs(urlsplit(url).query)
                cid = next(k for k,v in THEMES.items() if v[1] == q['byId'][0])
                day = datetime.fromisoformat(q['byListingTime'][0].split('~')[0]).date()
                return response(cid, day)
            def bad(url):
                q = parse_qs(urlsplit(url).query)
                if q['byId'][0] == THEMES['hundkatzemaus.de@SD'][1]:
                    raise OSError('fixture provider failure')
                return fetch(url)
            def logo_pass(_): pass
            def public(): return sample_master()
            report = refresh(root, NOW, Path(d), logos, bad, logo_pass, public)
            self.assertEqual([r['status'] for r in report], ['verified', 'verified', 'deferred_new_candidate'])
            self.assertEqual([ET.tostring(n) for n in root if n.get('id', n.get('channel')) not in THEMES], original)
            self.assertEqual(len(root.findall('channel')), 3)
            self.assertEqual(len(root.findall('programme')), 145)
            # Successful retry admits only the deferred ID, no replicas.
            report = refresh(root, NOW, Path(d), logos, fetch, logo_pass, public)
            self.assertEqual(len(report), 3)
            self.assertEqual(len(root.findall('channel')), 4)
            self.assertEqual(len(root.findall('programme')), 217)
            # A logo failure also defers a prospective channel only.
            fresh = sample_master()
            def logo_bad(u):
                if 'hundkatzemaus' in u: raise ValueError('invalid logo')
            report = refresh(fresh, NOW, Path(d), logos, fetch, logo_bad, public)
            self.assertEqual(report[-1]['status'], 'deferred_new_candidate')
            # An already public channel is not silently removed on failure.
            public_before = ET.fromstring(ET.tostring(root))
            existing = [ET.tostring(n) for n in public_before if n.get('id', n.get('channel')) == 'hundkatzemaus.de@SD']
            report = refresh(fresh, NOW, Path(d), logos, bad, logo_pass, lambda: public_before)
            self.assertEqual(report[-1]['status'], 'already_published_preserved_for_existing_gate')
            self.assertEqual([ET.tostring(n) for n in fresh if n.get('id', n.get('channel')) == 'hundkatzemaus.de@SD'], existing)
            self.assertEqual(len(fresh.findall('channel')), 4)
            self.assertEqual(len(fresh.findall('programme')), 217)
            # HTTPException is not OSError: a chunked response can end mid-body.
            def truncated(url):
                q = parse_qs(urlsplit(url).query)
                if q['byId'][0] == THEMES['hundkatzemaus.de@SD'][1]:
                    raise http.client.IncompleteRead(b'partial JSON', 42)
                return fetch(url)
            for snapshot, expected in ((sample_master(), 'deferred_new_candidate'),
                                       (public_before, 'already_published_preserved_for_existing_gate')):
                staged = sample_master()
                report = refresh(staged, NOW, Path(d), logos, truncated, logo_pass, lambda:snapshot)
                self.assertEqual([r['status'] for r in report], ['verified', 'verified', expected])
                self.assertEqual([ET.tostring(n) for n in staged if n.get('id', n.get('channel')) not in THEMES], original)
                retained = [ET.tostring(n) for n in staged if n.get('id', n.get('channel')) == 'hundkatzemaus.de@SD']
                self.assertEqual(retained, existing if snapshot is public_before else [])

            # A malformed public Waipu catalogue must not prevent the exact
            # independent Magenta fallback from refreshing healthy channels.
            malformed=WaipuGuide(lambda _: {"stations":[None]})
            staged=sample_master()
            report=refresh(staged,NOW,Path(d),logos,fetch,logo_pass,public,waipu=malformed)
            self.assertTrue(all(r["status"]=="verified" for r in report))
            self.assertEqual(len(staged.findall("channel")),4)


class WaipuGuideTest(unittest.TestCase):
    def fixture(self, cid, *, failure=None):
        sid,name=WAIPU_IDENTITIES[cid]
        def fetch(url):
            if url==WAIPU_CATALOG:
                return {"stations":[{"id":sid,"displayName":name if failure!="wrong_identity" else "Wrong"}]}
            stamp=datetime.fromisoformat(url.rsplit("/",1)[1].replace("Z","+00:00"))
            out=[]
            for h in range(4):
                start=stamp+timedelta(hours=h)
                if failure=="gap" and h==1: continue
                stop=start+timedelta(hours=1)
                row={"id":start.isoformat(),"title":"Fixture only","startTime":start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "stopTime":stop.strftime("%Y-%m-%dT%H:%M:%SZ")}
                out.append(row)
                if failure=="duplicate" and h==1: out.append(dict(row,id="other-"+row["id"]))
            return out
        return WaipuGuide(fetch)

    def test_all_seven_exact_current_programmes(self):
        for cid in WAIPU_IDENTITIES:
            rows, assessment=self.fixture(cid).records(cid,NOW)
            self.assertEqual(len(rows),32)
            self.assertTrue(assessment.adequate)
            self.assertTrue(all(p.get("channel")==cid for p in rows))
    def test_inclusive_lower_slot_boundary(self):
        base=self.fixture(CID)
        original=base.fetch
        def fetch(url):
            rows=original(url)
            if url!=WAIPU_CATALOG:
                start=datetime.fromisoformat(url.rsplit("/",1)[1].replace("Z","+00:00"))-timedelta(hours=1)
                rows.append({"id":start.isoformat(),"title":"Fixture only","startTime":start.strftime("%Y-%m-%dT%H:%M:%SZ"),"stopTime":(start+timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")})
            return rows
        rows,assessment=WaipuGuide(fetch).records(CID,NOW)
        self.assertEqual(len(rows),33)
        self.assertTrue(assessment.adequate)
    def test_malformed_catalogue_cached_as_handled_error(self):
        for payload in ({"stations":[None]}, {"stations":[42]}, {"stations":"not a list"}):
            calls=[]
            def fetch(url):
                calls.append(url)
                return payload
            guide=WaipuGuide(fetch)
            for cid in WAIPU_IDENTITIES:
                with self.assertRaises(ValueError):
                    guide.records(cid,NOW)
            self.assertEqual(calls,[WAIPU_CATALOG])

    def test_reject_wrong_identity_gap_duplicate(self):
        for failure in ("wrong_identity","gap","duplicate"):
            with self.subTest(failure=failure), self.assertRaises(ValueError):
                self.fixture(CID,failure=failure).records(CID,NOW)

if __name__ == '__main__':
    unittest.main()
