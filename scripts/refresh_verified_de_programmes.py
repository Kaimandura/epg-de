#!/usr/bin/env python3
"""Refresh exact regional schedules from source-defined, time-stamped records.

No programme is synthesized, clipped, shifted or extended. Failed alternatives
leave existing input unchanged; the independent final gate remains mandatory.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import copy
import gzip
import io
import json
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from epg_schedule_quality import assess_schedule, requirements_for_channel

CLUB = 'ClubbingTV.us@France'
ASYLUM = 'TheAsylum.us@US'
CLUB_SERVICE = 'https://lezapptv.fr/index.php/chaine/clubbingtv#broadcastservice'
XUMO_CHANNEL = 99991331


def fetch(url: str) -> bytes:
    request = Request(url, headers={'User-Agent': 'EPG-DE schedule validation/1.0', 'Accept': '*/*'})
    with urlopen(request, timeout=25) as response:
        if urlparse(response.geturl()).hostname != urlparse(url).hostname:
            raise ValueError('unexpected source redirect')
        data = response.read(25_000_001)
    if len(data) > 25_000_000:
        raise ValueError('source response exceeds size limit')
    return data


class JsonLd(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.active = False
        self.parts = []
        self.documents = []

    def handle_starttag(self, tag, attrs):
        if tag == 'script' and dict(attrs).get('type', '').lower() == 'application/ld+json':
            self.active = True
            self.parts = []

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self.active:
            self.active = False
            try:
                self.documents.append(json.loads(''.join(self.parts)))
            except json.JSONDecodeError:
                pass


def xml_time(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError('source timestamp has no timezone')
    return dt.astimezone(timezone.utc).strftime('%Y%m%d%H%M%S +0000')


def programme(cid, start, end, title, description=None):
    if not isinstance(title, str) or not title.strip():
        raise ValueError('missing source programme title')
    node = ET.Element('programme', {'channel': cid, 'start': xml_time(start), 'stop': xml_time(end)})
    ET.SubElement(node, 'title').text = title.strip()
    if isinstance(description, str) and description.strip():
        ET.SubElement(node, 'desc').text = description.strip()
    return node


def parse_clubbing(data):
    parser = JsonLd()
    parser.feed(data.decode('utf-8'))
    records = []
    for doc in parser.documents:
        if not isinstance(doc, dict) or doc.get('@type') != 'ItemList':
            continue
        for row in doc.get('itemListElement', []):
            item = row.get('item', {})
            if item.get('@type') != 'BroadcastEvent':
                continue
            if item.get('publishedOn', {}).get('@id') != CLUB_SERVICE:
                continue
            records.append(programme(CLUB, item['startDate'], item['endDate'], item['name']))
    if not records:
        raise ValueError('no exact French ClubbingTV broadcast events')
    return records


def parse_xumo(data):
    payload = json.loads(data)
    matches = [row for row in payload['channels'] if row.get('channelId') == XUMO_CHANNEL]
    if len(matches) != 1:
        raise ValueError('missing or ambiguous Xumo channel 99991331')
    records = []
    for entry in matches[0]['schedule']:
        asset = payload['assets'][entry['assetId']]
        records.append(programme(ASYLUM, entry['start'], entry['end'], asset['title']))
    if not records:
        raise ValueError('empty exact Xumo schedule')
    return records


def deduplicate(records):
    # Only genuinely identical source records may be collapsed. Distinct,
    # contradictory overlapping records are rejected by assess_schedule.
    unique = {}
    for p in records:
        key = (p.get('channel'), p.get('start'), p.get('stop'), p.findtext('title'))
        unique.setdefault(key, p)
    return sorted(unique.values(), key=lambda p: p.get('start'))


def source_urls(cid, now):
    if cid == CLUB:
        d = now.astimezone(ZoneInfo('Europe/Paris')).date()
        return [f'https://lezapptv.fr/index.php/chaine/clubbingtv/{d + timedelta(days=n)}' for n in (0, 1)]
    if cid == ASYLUM:
        d = now.astimezone(timezone.utc).date()
        return [f'https://valencia-app-mds.xumo.com/v2/epg/10006/{d+timedelta(days=n):%Y%m%d}/{part}.json?f=asset.title&f=asset.descriptions&limit=50&offset=50' for n in (0, 1) for part in range(4)]
    raise ValueError('unapproved channel')


def evaluate(cid, records, now):
    hours, max_gap = requirements_for_channel(cid)
    return assess_schedule(records, now, hours, max_gap, minimum_contiguous_hours=4)


def refresh(root, now, download=fetch):
    report = []
    for cid, parser in ((CLUB, parse_clubbing), (ASYLUM, parse_xumo)):
        if len([c for c in root.findall('channel') if c.get('id') == cid]) != 1:
            raise ValueError(f'{cid}: exact master channel missing/ambiguous')
        urls = source_urls(cid, now)
        old = [p for p in root.findall('programme') if p.get('channel') == cid]
        entry = {'channel': cid, 'sources': urls, 'old_programmes': len(old)}
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                responses = list(pool.map(download, urls))
            candidate = deduplicate([p for response in responses for p in parser(response)])
            assessment = evaluate(cid, candidate, now)
            if not assessment.adequate:
                raise ValueError(f'source not adequate: {assessment}')
            for p in old:
                root.remove(p)
            root.extend(candidate)
            entry.update(status='replaced_by_verified_source', programmes=len(candidate),
                         contiguous_until=assessment.contiguous_until.isoformat())
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
            entry.update(status='kept_existing_for_final_gate', reason=str(exc))
        report.append(entry)
    return report


def refresh_epgshare(root, now, overrides, download=fetch):
    """Late failover only for explicitly verified, exact source identities.

    Keep healthy schedules and never splice, extend or relabel programme times.
    The master channel ID is the only XML attribute changed.
    """
    channels = [c.get('id') for c in root.findall('channel')]
    current = defaultdict(list)
    for p in root.findall('programme'):
        current[p.get('channel')].append(p)
    candidates = defaultdict(list)
    baseline = {}
    seen = set()
    for row in overrides.get('channels', []):
        cid = row.get('xmltv_id')
        if (row.get('site') != 'epgshare01.online' or not row.get('expected_source_name')
                or not row.get('evidence') or not cid or channels.count(cid) != 1):
            continue
        tag, sep, sid = row.get('site_id', '').partition('#')
        if not sep or not sid or not re.fullmatch(r'[A-Z0-9_]+', tag):
            continue
        identity = (cid, tag, sid)
        if identity in seen:
            continue
        seen.add(identity)
        if cid not in baseline:
            baseline[cid] = evaluate(cid, current[cid], now)
        old = baseline[cid]
        if old.adequate and old.contiguous_until >= now + timedelta(hours=6):
            continue
        candidates[tag].append((cid, sid, row['expected_source_name']))

    report = []
    best = {}
    for tag, rows in candidates.items():
        url = f'https://epgshare01.online/epgshare01/epg_ripper_{tag}.xml.gz'
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(download(url))) as stream:
                raw = stream.read(160_000_001)
            if len(raw) > 160_000_000:
                raise ValueError('decompressed source exceeds size limit')
            source = ET.fromstring(raw)
            if source.tag != 'tv':
                raise ValueError('not XMLTV')
            wanted = {sid for _, sid, _ in rows}
            source_channels = defaultdict(list)
            source_records = defaultdict(list)
            for c in source.findall('channel'):
                if c.get('id') in wanted:
                    source_channels[c.get('id')].append(c)
            for p in source.findall('programme'):
                if p.get('channel') in wanted:
                    source_records[p.get('channel')].append(p)
        except (OSError, EOFError, ValueError, ET.ParseError) as exc:
            report.extend({'channel': cid, 'source': url, 'source_id': sid,
                           'status': 'source_unavailable', 'reason': str(exc)}
                          for cid, sid, _ in rows)
            continue
        for cid, sid, expected in rows:
            entry = {'channel': cid, 'source': url, 'source_id': sid,
                     'expected_source_name': expected}
            report.append(entry)
            matching = source_channels[sid]
            if len(matching) != 1 or expected.strip().casefold() not in {
                (name.text or '').strip().casefold() for name in matching[0].findall('display-name')
            }:
                entry.update(status='rejected_identity_mismatch')
                continue
            records = [copy.deepcopy(p) for p in source_records[sid]]
            for p in records:
                p.set('channel', cid)
            records = deduplicate(records)
            assessment = evaluate(cid, records, now)
            if not assessment.adequate or assessment.rank <= baseline[cid].rank:
                entry.update(status='rejected_inadequate_or_not_better',
                             contiguous_until=assessment.contiguous_until.isoformat())
                continue
            entry.update(status='verified_candidate', programmes=len(records),
                         contiguous_until=assessment.contiguous_until.isoformat())
            if cid not in best or assessment.rank > best[cid][0].rank:
                best[cid] = (assessment, records, entry)
    for cid, (_, records, entry) in best.items():
        for p in current[cid]:
            root.remove(p)
        root.extend(records)
        entry['status'] = 'replaced_by_verified_source'
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--master', required=True, type=Path)
    ap.add_argument('--report', required=True, type=Path)
    ap.add_argument('--overrides', type=Path, default=Path(__file__).resolve().parents[1] / 'config/channel-overrides.json')
    args = ap.parse_args()
    root = ET.parse(args.master).getroot()
    if root.tag != 'tv':
        raise ValueError('not XMLTV')
    now = datetime.now(timezone.utc)
    result = refresh(root, now)
    result.extend(refresh_epgshare(root, datetime.now(timezone.utc), json.loads(args.overrides.read_text())))
    temp = args.master.with_suffix('.verified-tmp.xml')
    ET.ElementTree(root).write(temp, encoding='utf-8', xml_declaration=True)
    temp.replace(args.master)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2, ensure_ascii=False)+'\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
