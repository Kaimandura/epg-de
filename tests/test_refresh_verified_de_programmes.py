import gzip
import json
import unittest
from datetime import datetime, timezone
import xml.etree.ElementTree as ET
from refresh_verified_de_programmes import (CLUB, ASYLUM, CLUB_SERVICE, parse_clubbing, parse_xumo, deduplicate, evaluate, programme, refresh, refresh_epgshare)


class VerifiedSourcesTest(unittest.TestCase):
    def test_exact_clubbing_service_explicit_times(self):
        def event(service):
            return {'item': {'@type': 'BroadcastEvent', 'publishedOn': {'@id': service}, 'startDate': '2026-12-24T09:00:00+01:00', 'endDate': '2026-12-24T10:00:00+01:00', 'name': 'Live DJ Set'}}
        html = '<script type="application/ld+json">'+json.dumps({'@type':'ItemList','itemListElement':[event(CLUB_SERVICE),event('other')]})+'</script>'
        p = parse_clubbing(html.encode())
        self.assertEqual(len(p),1)
        self.assertEqual(p[0].get('start'),'20261224080000 +0000')
        self.assertEqual(p[0].get('stop'),'20261224090000 +0000')
        self.assertEqual(p[0].get('channel'),CLUB)

    def test_xumo_exact_id(self):
        d = {'channels':[{'channelId':99991331,'schedule':[{'assetId':'x','start':'2026-12-24T08:00:00+0000','end':'2026-12-24T09:00:00+0000'}]}], 'assets':{'x':{'title':'A real movie'}}}
        p = parse_xumo(json.dumps(d).encode())
        self.assertEqual(p[0].get('channel'),ASYLUM)
        d['channels'][0]['channelId']=99991332
        with self.assertRaises(ValueError):
            parse_xumo(json.dumps(d).encode())

    def test_conflicting_times_are_not_rewritten(self):
        n=datetime(2026,12,24,8,tzinfo=timezone.utc)
        a=programme(ASYLUM,'2026-12-24T08:00:00+00:00','2026-12-24T16:00:00+00:00','Film A')
        b=programme(ASYLUM,'2026-12-24T15:00:00+00:00','2026-12-25T01:00:00+00:00','Film B')
        p=deduplicate([a,a,b])
        self.assertEqual(len(p),2)
        self.assertFalse(evaluate(ASYLUM,p,n).adequate)
        self.assertEqual(b.get('start'),'20261224150000 +0000')

    def test_failed_alternative_preserves_all_original_programmes(self):
        r=ET.fromstring(f'<tv><channel id="{CLUB}"/><channel id="{ASYLUM}"/><channel id="other"/><programme channel="other" start="20261224080000 +0000" stop="20261224090000 +0000"><title>Original</title></programme></tv>')
        before=ET.tostring(r)
        def fails(_): raise OSError('unavailable')
        result=refresh(r,datetime(2026,12,24,8,tzinfo=timezone.utc),fails)
        self.assertEqual(ET.tostring(r),before)
        self.assertTrue(all(x['status']=='kept_existing_for_final_gate' for x in result))

    def test_epgshare_exact_fallback_keeps_identity_and_source_times(self):
        now = datetime(2026, 12, 24, 8, tzinfo=timezone.utc)
        cid = 'exact'
        root = ET.fromstring('<tv><channel id="exact"/><channel id="other"/>'
                             '<programme channel="exact" start="20261224090000 +0000" stop="20261225000000 +0000"><title>Future only</title></programme>'
                             '<programme channel="other" start="20261224080000 +0000" stop="20261225000000 +0000"><title>Keep</title></programme></tv>')
        data = gzip.compress(b'<tv><channel id="real.id"><display-name>Exact Station</display-name></channel>'
                             b'<programme channel="real.id" start="20261224070000 +0000" stop="20261224120000 +0000"><title>Source A</title></programme>'
                             b'<programme channel="real.id" start="20261224120000 +0000" stop="20261225000000 +0000"><title>Source B</title></programme></tv>')
        override = {'channels':[{'xmltv_id':cid,'site':'epgshare01.online','site_id':'DE1#real.id',
                                  'expected_source_name':'Exact Station','evidence':'verified'}]}
        report = refresh_epgshare(root, now, override, lambda _:data)
        self.assertEqual(report[0]['status'], 'replaced_by_verified_source')
        p = [p for p in root.findall('programme') if p.get('channel') == cid]
        self.assertEqual([x.findtext('title') for x in p], ['Source A', 'Source B'])
        self.assertEqual(p[0].get('start'), '20261224070000 +0000')
        self.assertEqual(root.find('programme[@channel="other"]').findtext('title'), 'Keep')

    def test_epgshare_wrong_identity_and_unverified_mapping_never_change_input(self):
        now=datetime(2026,12,24,8,tzinfo=timezone.utc)
        root=ET.fromstring('<tv><channel id="exact"/></tv>')
        before=ET.tostring(root)
        row={'xmltv_id':'exact','site':'epgshare01.online','site_id':'CH1#real.id',
             'expected_source_name':'Exact Station','evidence':'verified'}
        cfg={'channels':[row]}
        data=gzip.compress(b'<tv><channel id="real.id"><display-name>Wrong Station</display-name></channel></tv>')
        report=refresh_epgshare(root,now,cfg,lambda _:data)
        self.assertEqual(report[0]['status'],'rejected_identity_mismatch')
        self.assertEqual(ET.tostring(root),before)
        row.pop('evidence')
        self.assertEqual(refresh_epgshare(root,now,cfg,lambda _:self.fail('unverified download')),[])
        self.assertEqual(ET.tostring(root),before)
