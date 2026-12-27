import gzip
import json
import unittest
from datetime import datetime, timezone
import xml.etree.ElementTree as ET
from refresh_verified_de_programmes import (CLUB, ASYLUM, CLUB_SERVICE, parse_clubbing, parse_xumo, deduplicate, evaluate, programme, refresh, refresh_epgshare,
    SPORTDIGITAL, SPORTDIGITAL_URL, parse_sportdigital, refresh_sportdigital, KRONE, KRONE_URL, parse_krone, refresh_krone)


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

    def sportdigital_page(self, url=SPORTDIGITAL_URL, missing_stop=False):
        meta = {'@graph': [{'@type': 'CollectionPage', 'url': url,
                            'name': 'Sportdigital FUSSBALL 2 | TV-Programm'}]}
        def card(start, stop, continuation=False):
            return ('<div class="epgKarte" data-epg-id="same-programme-id">'
                    f'<time datetime="{start}">Start</time>'
                    + (f'<time datetime="{stop}">Stop</time>' if stop else '')
                    + '<h3 class="epgTitel">'
                    + ('<span class="epgFortsetzungHinweis">Fortsetzung: </span>' if continuation else '')
                    + 'Fixture match</h3><p class="epgInfo">Fixture league: Fixture match</p></div>')
        a, b, c = ('2026-12-26T14:00:00+01:00', '2026-12-26T20:00:00+01:00',
                   '2026-12-27T04:00:00+01:00')
        return ('<script type="application/ld+json">' + json.dumps(meta) + '</script>'
                + card(a, None if missing_stop else b) + card(b, c) + card(b, c, True)).encode()

    def test_sportdigital_exact_official_times_and_repeats(self):
        records = parse_sportdigital(self.sportdigital_page())
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].get('start'), '20261226130000 +0000')
        self.assertEqual(records[1].get('start'), '20261226190000 +0000')
        self.assertEqual(records[1].get('stop'), '20261227030000 +0000')
        self.assertEqual(records[1].findtext('title'), 'Fixture league: Fixture match')
        self.assertEqual(records[1].findtext('sub-title'), 'Fixture match')
        with self.assertRaises(ValueError):
            parse_sportdigital(self.sportdigital_page(url='https://start.sportdigital.de/tvprogramm/sdf'))
        with self.assertRaises(ValueError):
            parse_sportdigital(self.sportdigital_page(missing_stop=True))

    def test_sportdigital_failover_does_not_change_other_records(self):
        now = datetime(2026, 12, 26, 13, 26, tzinfo=timezone.utc)
        root = ET.fromstring(f'<tv><channel id="{SPORTDIGITAL}"/><channel id="other"/>'
                             f'<programme channel="{SPORTDIGITAL}" start="20261226133000 +0000" '
                             'stop="20261227030000 +0000"><title>Future only</title></programme>'
                             '<programme channel="other" start="20261226130000 +0000" '
                             'stop="20261227030000 +0000"><title>Keep</title></programme></tv>')
        original = ET.tostring(root)
        result = refresh_sportdigital(root, now, lambda _: self.sportdigital_page(missing_stop=True))
        self.assertEqual(result[0]['status'], 'kept_existing_for_final_gate')
        self.assertEqual(ET.tostring(root), original)
        result = refresh_sportdigital(root, now, lambda _: self.sportdigital_page())
        self.assertEqual(result[0]['status'], 'replaced_by_verified_source')
        p = root.findall(f'programme[@channel="{SPORTDIGITAL}"]')
        self.assertTrue(evaluate(SPORTDIGITAL, p, now).adequate)
        self.assertEqual(root.find('programme[@channel="other"]').findtext('title'), 'Keep')

    def test_direct_epgshare_catalogue_independent_mapping(self):
        now = datetime(2026, 12, 26, 13, 26, tzinfo=timezone.utc)
        root = ET.fromstring(f'<tv><channel id="{SPORTDIGITAL}"/></tv>')
        row = {'xmltv_id':SPORTDIGITAL,'site':'epgshare01.online',
               'site_id':'CH1#SPORTDIGITAL.FUSSBALL.2.ch',
               'expected_source_name':'SPORTDIGITAL FUSSBALL 2','evidence':'verified direct XMLTV'}
        data = gzip.compress(b'<tv><channel id="SPORTDIGITAL.FUSSBALL.2.ch">'
                             b'<display-name>SPORTDIGITAL FUSSBALL 2</display-name></channel>'
                             b'<programme channel="SPORTDIGITAL.FUSSBALL.2.ch" start="20261226130000 +0000" '
                             b'stop="20261227030000 +0000"><title>Fixture</title></programme></tv>')
        report = refresh_epgshare(root, now, {'late_refresh_channels':[row]}, lambda _:data)
        self.assertEqual(report[0]['status'],'replaced_by_verified_source')
        self.assertEqual(root.find('programme').get('channel'), SPORTDIGITAL)

    def krone_page(self, source=KRONE_URL, duration=360):
        meta = {'@type':'BroadcastService','name':'krone.tv','url':source,
                'areaServed':'AT','inLanguage':'de-AT'}
        card = ('<div class="relative flex gap-4 px-4"><div class="font-mono text-sm">08:00</div>'
                '<div class="font-mono text-xs">14:00</div>'
                '<a class="font-semibold" href="/program/fixture-2026-12-27-0700">Fixture</a>'
                f'<span>{duration}<!-- --> <!-- -->Min.</span></div>')
        second = ('<div class="relative flex gap-4 px-4"><div class="font-mono text-sm">14:00</div>'
                  '<div class="font-mono text-xs">23:00</div>'
                  '<a class="font-semibold" href="/program/fixture2-2026-12-27-1300">Fixture 2</a>'
                  '<span>540<!-- --> <!-- -->Min.</span></div>')
        return ('<script type="application/ld+json">'+json.dumps(meta)+'</script>'+card+second).encode()

    def test_krone_exact_identity_and_explicit_time_agreement(self):
        records=parse_krone(self.krone_page())
        self.assertEqual(len(records),2)
        self.assertEqual(records[0].get('start'),'20261227070000 +0000')
        self.assertEqual(records[0].get('stop'),'20261227130000 +0000')
        with self.assertRaises(ValueError):
            parse_krone(self.krone_page(duration=359))
        with self.assertRaises(ValueError):
            parse_krone(self.krone_page(source='https://tvgid.at/channels/other'))

    def test_krone_failover_rejects_bad_data_and_keeps_real_times(self):
        now=datetime(2026,12,27,8,tzinfo=timezone.utc)
        r=ET.fromstring(f'<tv><channel id="{KRONE}"/></tv>')
        before=ET.tostring(r)
        report=refresh_krone(r,now,lambda _:self.krone_page(duration=359))
        self.assertEqual(report[0]['status'],'kept_existing_for_final_gate')
        self.assertEqual(ET.tostring(r),before)
        report=refresh_krone(r,now,lambda _:self.krone_page())
        self.assertEqual(report[0]['status'],'replaced_by_verified_source')
        self.assertTrue(evaluate(KRONE,r.findall('programme'),now).adequate)
