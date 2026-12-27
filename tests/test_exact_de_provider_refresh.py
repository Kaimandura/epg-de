import gzip
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

from refresh_exact_de_providers import parse_teleboy, parse_plex, refresh, XITE, XITE_GRID
from refresh_verified_de_programmes import evaluate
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
