#!/usr/bin/env python3
"""Late re-query of exact provider channel IDs; never fabricate programmes."""
from __future__ import annotations

import argparse
import io
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from refresh_verified_de_programmes import deduplicate, evaluate, programme
from refresh_rtlplus_themes import refresh as refresh_rtlplus, load_logo_urls
from refresh_free_rtlplus import refresh as refresh_free_rtlplus

# Source IDs and labels verified against 2026-12-25 Teleboy broadcast responses
# and upstream exact xmltv_id declarations. The station label is the API label,
# not a substring or fuzzy match. No geographically different feed may substitute.
TELEBOY = {
    'R9.at@SD': (475, 'R9Österreich'),
    '1FLTV.li@SD': (524, '1FLTV'),
    'DW.de@Arabic': (427, 'DWarabic'),
    'Filmgold.de@HD': (598, 'Filmgold'),
    'TOPSERIEN.de@HD': (610, 'Top Serien'),
    'Naruto.us@Germany': (611, 'Naruto'),
    'TOPTRUECRIME.de@HD': (612, 'TopTrueCrime'),
    'SpiegelTV.de@HD': (618, 'SPIEGEL TV Konflikt'),
    'TerraMaterWILD.de@German': (620, 'Terra Mater Wild'),
    'RedBullTV.at@EUMENA': (621, 'Red Bull TV (engl.)'),
}
XITE = 'XITEHits.nl@Germany'
XITE_GRID = '68965c76e4a79cd0c3f845da'
# 27 Dec 2026: exact Plex upstream US-grid identities verified with the
# 52077339856 priority artifact. Grjngo's 9 exact timed titles match; FIFA+
# Roku timestamps round Plex's seconds to minutes and match match content.
# Use intact daily grid responses, not fabricated stitches or clipped records.
PLEX_EXACT = {
    'FIFAPlus.uk@UnitedStates': '66628d4a8dfc36b8c8a399c4',
    'GrjngoWesternMovies.de@SD': '63489a771159f6a5ce819b7b',
    # French grid, independently verified against upstream and live 30 Dec
    # grid: 7 exact timed occurrences in incident artifact 18236668731.
    'FIFAPlus.uk@French': '666340ce76ca410aa18e705b',
}
PLEX_REGIONS = {'FIFAPlus.uk@French': ('fr', 'fr')}
INSPECTOR = 'InspectorGadget.us@UK'
ROKU_SITE_ID = 'Roku/all#5c39abf0f5066308b08d741a5e98671b'
ROKU_URL = 'https://raw.githubusercontent.com/matthuisman/i.mjh.nz/master/Roku/all.xml'

# The upstream i.mjh.nz grabber accepts full platform files up to 100 MB.
# Scope the larger bound to the exact Roku resource; never relax other sources.
ROKU_MAX_BYTES = 100_000_000


def fetch_roku(url):
    if url != ROKU_URL:
        raise ValueError('unapproved Roku source URL')
    request = Request(url, headers={'User-Agent': 'EPG-DE schedule validation/1.0', 'Accept': 'application/xml'})
    with urlopen(request, timeout=60) as response:
        if urlsplit(response.geturl()).hostname != urlsplit(url).hostname:
            raise ValueError('unexpected source redirect')
        data = response.read(ROKU_MAX_BYTES + 1)
    if len(data) > ROKU_MAX_BYTES:
        raise ValueError('Roku source response exceeds size limit')
    return data


def parse_roku_inspector(data):
    # Process one top-level XMLTV node at a time; large unrelated Roku channels
    # are not retained in memory. A truncated document must fail closed.
    if len(data) > ROKU_MAX_BYTES:
        raise ValueError('Roku source response exceeds size limit')
    events = ET.iterparse(io.BytesIO(data), events=('start', 'end'))
    _, root = next(events)
    if root.tag != 'tv':
        raise ValueError('not XMLTV')
    sid = ROKU_SITE_ID.split('#', 1)[1]
    matches = []
    records = []
    depth = 1
    for event, node in events:
        if event == 'start':
            depth += 1
            continue
        if depth == 2:
            if node.tag == 'channel' and node.get('id') == sid:
                matches.append([(n.text or '').strip() for n in node.findall('display-name')])
            elif node.tag == 'programme' and node.get('channel') == sid:
                node.set('channel', INSPECTOR)
                records.append(node)
            root.remove(node)
        depth -= 1
    if len(matches) != 1 or 'Inspector Gadget' not in matches[0]:
        raise ValueError('Roku exact Inspector Gadget identity mismatch')
    if not records:
        raise ValueError('empty exact Roku schedule')
    return deduplicate(records)


def get(url, headers):
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers=headers), timeout=20) as res:
                if urlsplit(res.geturl()).hostname != urlsplit(url).hostname:
                    raise ValueError('unexpected redirect')
                body = res.read(12_000_001)
                if len(body) > 12_000_000:
                    raise ValueError('source response exceeds size limit')
                return json.loads(body)
        except (HTTPError, URLError, TimeoutError) as exc:
            if isinstance(exc, HTTPError) and exc.code not in {408, 429, 500, 502, 503, 504}:
                raise
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))


def exact_mapping(path, cid, sid, expected_lang=None):
    rows = [c for c in ET.parse(path).getroot().findall('channel')
            if c.get('xmltv_id') == cid and c.get('site_id') == str(sid)
            and (expected_lang is None or c.get('lang') == expected_lang)]
    if len(rows) != 1:
        raise ValueError(f'upstream exact identity no longer matches: {cid} / {sid}')


def parse_teleboy(payload, cid, sid, label):
    data = payload['data']
    items = data['items']
    if not items or int(data['total']) != len(items):
        raise ValueError('empty or truncated Teleboy source response')
    records = []
    for item in items:
        if str(item['station_id']) != str(sid) or item['station_label'] != label:
            raise ValueError('Teleboy source identity mismatch')
        node = programme(cid, item['begin'], item['end'], item['title'], item.get('short_description'))
        if item.get('subtitle'):
            ET.SubElement(node, 'sub-title').text = item['subtitle']
        if item.get('year'):
            ET.SubElement(node, 'date').text = str(item['year'])
        records.append(node)
    return deduplicate(records)


def parse_plex(payload, cid):
    records = []
    for item in payload['MediaContainer']['Metadata']:
        for media in item['Media']:
            # Use explicit provider begin/end instants, without padding/merging.
            start = datetime.fromtimestamp(int(media['beginsAt']), timezone.utc)
            stop = datetime.fromtimestamp(int(media['endsAt']), timezone.utc)
            node = programme(cid, start.isoformat(), stop.isoformat(),
                             item.get('grandparentTitle') or item['title'], item.get('summary'))
            if item.get('grandparentTitle') and item.get('title') != item['grandparentTitle']:
                ET.SubElement(node, 'sub-title').text = item['title']
            records.append(node)
    return deduplicate(records)


def best_plex_daily(cid, grids, now):
    """Select the strongest adequate conflict-free contiguous day response."""
    days = sorted(grids)
    choices = []
    for i, first in enumerate(days):
        records = []
        for j in range(i, len(days)):
            if days[j] != first + timedelta(days=j-i):
                break
            records.extend(grids[days[j]])
            candidate = deduplicate(records)
            assessment = evaluate(cid, candidate, now)
            if assessment.adequate:
                choices.append((assessment.rank, candidate))
    if not choices:
        raise ValueError('no adequate conflict-free exact Plex daily grid')
    return max(choices, key=lambda x:x[0])[1]


def refresh(root, now, epg_root, download=get, xml_download=fetch_roku):
    current = defaultdict(list)
    for p in root.findall('programme'):
        current[p.get('channel')].append(p)
    channels = [ch.get('id') for ch in root.findall('channel')]
    report = []
    def needs(cid):
        if channels.count(cid) != 1:
            return False
        assessment = evaluate(cid, current[cid], now)
        return not assessment.adequate or assessment.contiguous_until < now + timedelta(hours=6)
    def replace(cid, records, entry):
        a = evaluate(cid, records, now)
        if not a.adequate or a.rank <= evaluate(cid, current[cid], now).rank:
            raise ValueError(f'not a better currently adequate source: {a}')
        for p in current[cid]:
            root.remove(p)
        root.extend(records)
        current[cid] = records
        entry.update(status='replaced_by_verified_source', programmes=len(records),
                     contiguous_until=a.contiguous_until.isoformat())
    def failure(entry, exc):
        entry.update(status='kept_existing_for_final_gate', reason=str(exc))
    location = epg_root / 'sites/teleboy.ch'
    day = now.astimezone(ZoneInfo('Europe/Zurich')).date()
    for cid, (sid, label) in TELEBOY.items():
        if not needs(cid):
            continue
        entry = {'channel': cid, 'site': 'teleboy.ch', 'site_id': str(sid), 'source_label': label}
        report.append(entry)
        try:
            exact_mapping(location / 'teleboy.ch.channels.xml', cid, sid)
            source = (location / 'teleboy.ch.config.js').read_text(encoding='utf-8')
            key = re.search(r"const API_KEY\s*=\s*['\"]([a-f0-9]+)['\"]", source)
            if not key:
                raise ValueError('public upstream API configuration changed')
            # Two-day request avoids the original empty per-day batch response.
            url = 'https://api.teleboy.ch/epg/broadcasts?' + urlencode({
                'begin': f'{day} 00:00:00', 'end': f'{day + timedelta(days=2)} 00:00:00',
                'expand': 'flags,primary_image', 'station': sid})
            entry['source'] = url
            data = download(url, {'x-teleboy-apikey': key.group(1), 'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'})
            replace(cid, parse_teleboy(data, cid, sid, label), entry)
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
            failure(entry, exc)
    for cid, grid in PLEX_EXACT.items():
        if not needs(cid):
            continue
        entry = {'channel': cid, 'site': 'plex.tv', 'site_id': grid}
        report.append(entry)
        try:
            region, lang = PLEX_REGIONS.get(cid, ('us', 'en'))
            exact_mapping(epg_root / f'sites/plex.tv/plex.tv_{region}.channels.xml', cid, grid, lang)
            day = now.astimezone(timezone.utc).date()
            grids, sources, errors = {}, [], []
            for delta in (-1, 0, 1, 2):
                wanted = day + timedelta(days=delta)
                url = 'https://epg.provider.plex.tv/grid?' + urlencode({'channelGridKey': grid, 'date': str(wanted)})
                sources.append(url)
                try:
                    grids[wanted] = parse_plex(download(url, {'x-plex-provider-version': '7.2',
                                            'Accept': 'application/json'}), cid)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    errors.append({'date': str(wanted), 'error': str(exc)})
            entry.update(sources=sources, source_errors=errors)
            replace(cid, best_plex_daily(cid, grids, now), entry)
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
            failure(entry, exc)
    if needs(INSPECTOR):
        entry = {'channel': INSPECTOR, 'site': 'i.mjh.nz', 'site_id': ROKU_SITE_ID,
                 'source': ROKU_URL}
        report.append(entry)
        try:
            exact_mapping(epg_root / 'sites/i.mjh.nz/i.mjh.nz_roku.channels.xml',
                          INSPECTOR, ROKU_SITE_ID, 'en')
            replace(INSPECTOR, parse_roku_inspector(xml_download(ROKU_URL)), entry)
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
            failure(entry, exc)
    if needs(XITE):
        entry = {'channel': XITE, 'site': 'plex.tv', 'site_id': XITE_GRID}
        report.append(entry)
        try:
            exact_mapping(epg_root / 'sites/plex.tv/plex.tv_de.channels.xml', XITE, XITE_GRID, 'de')
            records = []
            utc_day = now.astimezone(timezone.utc).date()
            urls = ['https://epg.provider.plex.tv/grid?' + urlencode({'channelGridKey': XITE_GRID,
                    'date': str(utc_day + timedelta(days=delta))}) for delta in (-1, 0, 1, 2)]
            entry['sources'] = urls
            for url in urls:
                records.extend(parse_plex(download(url, {'x-plex-provider-version': '7.2',
                    'Accept': 'application/json'}), XITE))
            replace(XITE, deduplicate(records), entry)
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
            failure(entry, exc)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--master', type=Path, required=True)
    parser.add_argument('--epg-root', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    root = ET.parse(args.master).getroot()
    if root.tag != 'tv':
        raise ValueError('not XMLTV')
    now = datetime.now(timezone.utc)
    report = refresh(root, now, args.epg_root)
    report.extend(refresh_rtlplus(root, now, args.epg_root, load_logo_urls(
        Path(__file__).resolve().parents[1] / "config/rtlplus-theme-logos.json")))
    report.extend(refresh_free_rtlplus(root, now))
    temp = args.master.with_suffix('.provider-refresh.xml')
    ET.ElementTree(root).write(temp, encoding='utf-8', xml_declaration=True)
    temp.replace(args.master)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()


