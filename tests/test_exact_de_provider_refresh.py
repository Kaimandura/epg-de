import gzip
import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

from refresh_exact_de_providers import (parse_teleboy, parse_plex, refresh, XITE, XITE_GRID,
    best_plex_daily, PLEX_EXACT, INSPECTOR, ROKU_SITE_ID, ROKU_URL, fetch_roku, parse_roku_inspector)
from refresh_verified_de_programmes import evaluate, programme
from release_policy import Channel, identity_groups
from audit_logo_reachability import host_slot, wait_for_host, defer_host, _HOST_NEXT_REQUEST, _HOST_SLOTS_LOCK

class ExactProviderTest(unittest.TestCase):
    def test_teleboy_requires_exact_source_label_and_station(self):
        item = {'station_id':475, 'station_label':'R9Österreich',
                'begin':'2026-12-25T01:00:00+0100','end':'2026-12-25T02:00:00+0100','title':'Beitrag'}
        data = {'data':{'items':[item], 'total':1}}
        p = parse_teleboy(data,'R9.at@SD',475,'R9Österreich')[0]
        self.assertEqual(p.get('start'),'20261225000000 +0000')
        self.assertEqual(p.get('stop'),'20261225010000 +0000')
        item['station_id']=476
        with self.assertRaises(ValueError):
            parse_teleboy(data,'R9.at@SD',475,'R9Österreich')

    def test_plex_preserves_actual_intervals(self):
        start = int(datetime(2026,12,25,0,tzinfo=timezone.utc).timestamp())
        data = {'MediaContainer':{'Metadata':[{'title':'Special','Media':[
            {'beginsAt':start,'endsAt':start+3600},
            {'beginsAt':start+3600,'endsAt':start+7200}]}]}}
        rows = parse_plex(data,XITE)
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[1].get('stop'),'20261225020000 +0000')

    def test_plex_uses_intact_adequate_daily_grid_not_overlapping_day(self):
        cid = 'FIFAPlus.uk@UnitedStates'
        now = datetime(2026,12,27,8,tzinfo=timezone.utc)
        day = now.date()
        good = programme(cid, '2026-12-27T07:00:00+00:00', '2026-12-27T23:00:00+00:00', 'Fixture A')
        overlap = programme(cid, '2026-12-27T06:00:00+00:00', '2026-12-27T09:00:00+00:00', 'Fixture B')
        result = best_plex_daily(cid, {day-timedelta(days=1):[overlap],day:[good]},now)
        self.assertEqual(result,[good])
        self.assertEqual(good.get('start'),'20261227070000 +0000')
        with self.assertRaises(ValueError):
            best_plex_daily(cid,{day:[overlap,good]},now)

    def test_new_plex_exact_id_required_before_refresh(self):
        cid = 'GrjngoWesternMovies.de@SD'
        root=ET.fromstring(f'<tv><channel id="{cid}"/></tv>')
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'sites/plex.tv'
            p.mkdir(parents=True)
            (p/'plex.tv_us.channels.xml').write_text('<channels/>')
            report=refresh(root,datetime(2026,12,27,8,tzinfo=timezone.utc),Path(d),
                           lambda *_:self.fail('unsafe source request'))
        self.assertEqual(report[0]['status'],'kept_existing_for_final_gate')

    def test_provider_refresh_rejects_missing_exact_mapping(self):
        root=ET.fromstring(f'<tv><channel id="{XITE}"/></tv>')
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'sites/plex.tv'
            p.mkdir(parents=True)
            (p/'plex.tv_de.channels.xml').write_text('<channels/>')
            report=refresh(root,datetime(2026,12,25,6,tzinfo=timezone.utc),Path(d),
                           lambda *_:self.fail('unsafe source request'))
        self.assertEqual(report[0]['status'],'kept_existing_for_final_gate')
        self.assertEqual(len(root.findall('programme')),0)

    def test_french_grid_requires_french_upstream_mapping(self):
        cid = 'FIFAPlus.uk@French'
        grid = PLEX_EXACT[cid]
        now = datetime(2026, 12, 30, 11, 44, tzinfo=timezone.utc)
        root = ET.fromstring(f'<tv><channel id="{cid}"/></tv>')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'sites/plex.tv'
            p.mkdir(parents=True)
            (p/'plex.tv_fr.channels.xml').write_text(
                f'<channels><channel xmltv_id="{cid}" site_id="{grid}" lang="en"/></channels>')
            report = refresh(root, now, Path(d), lambda *_: self.fail('wrong regional grid'))
            self.assertEqual(report[0]['status'], 'kept_existing_for_final_gate')
            (p/'plex.tv_fr.channels.xml').write_text(
                f'<channels><channel xmltv_id="{cid}" site_id="{grid}" lang="fr"/></channels>')
            start = int((now-timedelta(hours=1)).timestamp())
            payload = {'MediaContainer': {'Metadata': [{'title': 'Match français', 'Media': [
                {'beginsAt': start, 'endsAt': start+16*3600}]}]}}
            report = refresh(root, now, Path(d), lambda url, _: (
                self.assertIn(grid, url) or payload))
        self.assertEqual(report[0]['status'], 'replaced_by_verified_source')
        self.assertEqual(root.find('programme').findtext('title'), 'Match français')

    def test_roku_refresh_keeps_current_record_and_original_times(self):
        now = datetime(2026,12,30,11,44,tzinfo=timezone.utc)
        sid = ROKU_SITE_ID.split('#')[1]
        xml = f"""<tv><channel id="{sid}"><display-name>Inspector Gadget</display-name></channel>
        <programme channel="{sid}" start="20261230110000 +0000" stop="20261230120000 +0000"><title>Current</title></programme>
        <programme channel="{sid}" start="20261230120000 +0000" stop="20261231080000 +0000"><title>Next</title></programme>
        <programme channel="other" start="20261230110000 +0000" stop="20261231080000 +0000"><title>Wrong</title></programme></tv>"""
        root = ET.fromstring(f'<tv><channel id="{INSPECTOR}"/><channel id="other"/></tv>')
        old = programme(INSPECTOR, '2026-12-30T12:00:00+00:00', '2026-12-31T08:00:00+00:00','Next')
        root.append(old)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'sites/i.mjh.nz'
            p.mkdir(parents=True)
            (p/'i.mjh.nz_roku.channels.xml').write_text(
                f'<channels><channel xmltv_id="{INSPECTOR}" site_id="{ROKU_SITE_ID}" lang="en"/></channels>')
            report = refresh(root, now, Path(d), xml_download=lambda _: xml.encode())
        self.assertEqual(report[0]['status'], 'replaced_by_verified_source')
        self.assertEqual([(p.get('channel'), p.get('start'), p.findtext('title'))
                          for p in root.findall('programme')],
                         [(INSPECTOR,'20261230110000 +0000','Current'),
                          (INSPECTOR,'20261230120000 +0000','Next')])
        with self.assertRaises(ValueError):
            parse_roku_inspector(xml.replace('>Inspector Gadget<','>Other<').encode())

    def test_roku_large_source_download_is_bounded_and_host_scoped(self):
        class Response(io.BytesIO):
            def geturl(self):
                return ROKU_URL
        # The previous generic 25 MB cap caused the live incident. Confirm a
        # full larger file is accepted without changing the general fetch cap.
        data = b'x' * 25_000_001
        with patch('refresh_exact_de_providers.urlopen', return_value=Response(data)):
            self.assertEqual(fetch_roku(ROKU_URL), data)
        with patch('refresh_exact_de_providers.ROKU_MAX_BYTES', 5):
            with patch('refresh_exact_de_providers.urlopen', return_value=Response(b'123456')):
                with self.assertRaisesRegex(ValueError, 'size limit'):
                    fetch_roku(ROKU_URL)
        with patch('refresh_exact_de_providers.urlopen') as network:
            with self.assertRaises(ValueError):
                fetch_roku('https://example.com/other.xml')
            network.assert_not_called()

    def test_roku_streaming_parser_rejects_truncation_and_duplicate_identity(self):
        sid = ROKU_SITE_ID.split('#')[1]
        station = f'<channel id="{sid}"><display-name>Inspector Gadget</display-name></channel>'
        p = f'<programme channel="{sid}" start="20261230110000 +0000" stop="20261230120000 +0000"><title>Current</title></programme>'
        with self.assertRaises(ET.ParseError):
            parse_roku_inspector(f'<tv>{station}{p}'.encode())
        with self.assertRaisesRegex(ValueError, 'identity mismatch'):
            parse_roku_inspector(f'<tv>{station}{station}{p}</tv>'.encode())

    def test_bundesliga_numbered_and_hd_sd_are_distinct(self):
        base='DE-MASTER.xml.gz'
        slots={(f's{i}',f'e{i}',f'title{i}') for i in range(5)}
        ids=['SkySportBundesliga.de@SD','SkySportBundesliga.de@HD','SkySportBundesliga1.de@SD']
        channels=[Channel(base,cid,{'sky sport bundesliga'},slots,set(),len(slots)) for cid in ids]
        groups, _ = identity_groups(channels)
        self.assertEqual(len(groups),3)

    def test_raw_logo_host_serialized_and_paced(self):
        host='raw.githubusercontent.com'
        slot=host_slot(host)
        self.assertTrue(slot.acquire(blocking=False))
        try:
            self.assertFalse(slot.acquire(blocking=False))
        finally:
            slot.release()
        with _HOST_SLOTS_LOCK:
            _HOST_NEXT_REQUEST.pop(host,None)
        clock=[100.]
        def sleep(seconds):clock[0]+=seconds
        with patch('audit_logo_reachability.time.monotonic',side_effect=lambda:clock[0]), patch('audit_logo_reachability.time.sleep',side_effect=sleep):
            wait_for_host(host)
            defer_host(host,8)
            wait_for_host(host)
        self.assertGreaterEqual(clock[0],108)
        with _HOST_SLOTS_LOCK:
            _HOST_NEXT_REQUEST.pop(host,None)

if __name__ == '__main__':
    unittest.main()


