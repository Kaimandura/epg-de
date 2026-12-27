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
import html as html_module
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
SPORTDIGITAL = 'SportdigitalFUSSBALL2.de@HD'
SPORTDIGITAL_URL = 'https://start.sportdigital.de/tvprogramm/sdf2'
KRONE = 'kronetv.at@SD'
KRONE_URL = 'https://tvgid.at/channels/krone-tv'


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


class SportdigitalCards(HTMLParser):
    """Read explicit broadcast timestamps from the broadcaster's exact EPG cards."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards = []
        self.card = None
        self.depth = 0
        self.field = None
        self.field_tag = None
        self.continuation = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        cls = attrs.get('class', '').split()
        if tag == 'div':
            if self.card is not None:
                self.depth += 1
            elif 'epgKarte' in cls:
                if not attrs.get('data-epg-id'):
                    raise ValueError('Sportdigital broadcast ID missing')
                self.card = {'id': attrs['data-epg-id'], 'times': [], 'title': [], 'info': []}
                self.depth = 1
        if self.card is None:
            return
        if tag == 'time':
            value = attrs.get('datetime')
            if not value:
                raise ValueError('Sportdigital timestamp missing')
            self.card['times'].append(value)
        elif tag == 'h3' and 'epgTitel' in cls:
            self.field, self.field_tag = 'title', tag
        elif tag == 'p' and 'epgInfo' in cls:
            self.field, self.field_tag = 'info', tag
        elif tag == 'span' and 'epgFortsetzungHinweis' in cls:
            self.continuation = True

    def handle_data(self, data):
        if self.card is not None and self.field and not self.continuation:
            self.card[self.field].append(data)

    def handle_endtag(self, tag):
        if self.card is None:
            return
        if tag == 'span' and self.continuation:
            self.continuation = False
        if tag == self.field_tag:
            self.field, self.field_tag = None, None
        if tag == 'div':
            self.depth -= 1
            if self.depth == 0:
                self.cards.append(self.card)
                self.card = None
                self.field, self.field_tag = None, None
                self.continuation = False


def parse_sportdigital(data):
    html = data.decode('utf-8')
    metadata = JsonLd()
    metadata.feed(html)
    pages = [item for doc in metadata.documents if isinstance(doc, dict)
             for item in doc.get('@graph', []) if item.get('@type') == 'CollectionPage']
    if len(pages) != 1 or pages[0].get('url') != SPORTDIGITAL_URL or (
            pages[0].get('name') != 'Sportdigital FUSSBALL 2 | TV-Programm'):
        raise ValueError('Sportdigital exact broadcaster page identity mismatch')
    parser = SportdigitalCards()
    parser.feed(html)
    parser.close()
    if parser.card is not None or not parser.cards:
        raise ValueError('truncated or empty Sportdigital programme cards')
    records = {}
    for card in parser.cards:
        if len(card['times']) != 2:
            raise ValueError('Sportdigital programme must have both source timestamps')
        title = ''.join(card['title']).strip()
        info = ''.join(card['info']).strip()
        if not title:
            raise ValueError('Sportdigital programme title missing')
        # The long programme label is the same text distributed in XMLTV.
        # Neither the time nor the actual source text is extrapolated.
        p = programme(SPORTDIGITAL, *card['times'], info or title)
        if info and title != info:
            ET.SubElement(p, 'sub-title').text = title
        signature = (p.get('start'), p.get('stop'), p.findtext('title'))
        # The same programme ID can be reused for a genuine repeat. Only
        # collapse the identical timed occurrence (including midnight cards).
        key = (card['id'], p.get('start'), p.get('stop'))
        previous = records.get(key)
        if previous is not None and previous[0] != signature:
            raise ValueError('conflicting Sportdigital timed programme ID')
        records[key] = (signature, p)
    return deduplicate([p for _, p in records.values()])


def refresh_sportdigital(root, now, download=fetch):
    """Prefer the broadcaster for an inadequate exact channel; keep healthy input."""
    if len([c for c in root.findall('channel') if c.get('id') == SPORTDIGITAL]) != 1:
        return []  # Required-active final gate independently catches missing channel.
    old = [p for p in root.findall('programme') if p.get('channel') == SPORTDIGITAL]
    baseline = evaluate(SPORTDIGITAL, old, now)
    if baseline.adequate and baseline.contiguous_until >= now + timedelta(hours=6):
        return []
    entry = {'channel': SPORTDIGITAL, 'source': SPORTDIGITAL_URL, 'old_programmes': len(old)}
    try:
        candidate = parse_sportdigital(download(SPORTDIGITAL_URL))
        assessment = evaluate(SPORTDIGITAL, candidate, now)
        if not assessment.adequate or assessment.rank <= baseline.rank:
            raise ValueError(f'broadcaster schedule not adequate or better: {assessment}')
        for p in old:
            root.remove(p)
        root.extend(candidate)
        entry.update(status='replaced_by_verified_source', programmes=len(candidate),
                     contiguous_until=assessment.contiguous_until.isoformat())
    except (OSError, ValueError, TypeError, KeyError) as exc:
        entry.update(status='kept_existing_for_final_gate', reason=str(exc))
    return [entry]


def parse_krone(data):
    """Read TVGid's explicit Austrian service timestamps and durations.

    Verified 27 Dec 2026: 34 identical UTC start/stop/title records against
    the Sky candidate 17963273685. The source gives the UTC programme slug,
    local display start/stop and duration; all must independently agree.
    """
    raw = data.decode('utf-8')
    metadata = JsonLd()
    metadata.feed(raw)
    services = [d for d in metadata.documents if isinstance(d, dict)
                and d.get('@type') == 'BroadcastService']
    if (len(services) != 1 or services[0].get('url') != KRONE_URL
            or services[0].get('name') != 'krone.tv'
            or services[0].get('areaServed') != 'AT'
            or services[0].get('inLanguage') != 'de-AT'):
        raise ValueError('Krone exact Austrian service identity mismatch')
    records = []
    zone = ZoneInfo('Europe/Vienna')
    for card in re.split(r'<div class="relative flex gap-4[^"]*">', raw)[1:]:
        a = re.search(r'<a [^>]*href="/program/[^"]*-(\d{4}-\d{2}-\d{2})-(\d{4})"[^>]*>(.*?)</a>',
                      card, re.S)
        times = re.findall(r'<div class="font-mono[^"]*"[^>]*>(\d{2}:\d{2})</div>', card)
        duration = re.search(r'<span>(\d+)<!-- -->\s*<!-- -->Min\.</span>', card)
        if not a or len(times) != 2 or not duration:
            raise ValueError('missing Krone source programme timestamp or duration')
        start = datetime.strptime(a[1]+a[2], '%Y-%m-%d%H%M').replace(tzinfo=timezone.utc)
        minutes = int(duration[1])
        if minutes <= 0 or minutes > 24*60:
            raise ValueError('invalid Krone source duration')
        stop = start + timedelta(minutes=minutes)
        if (start.astimezone(zone).strftime('%H:%M') != times[0]
                or stop.astimezone(zone).strftime('%H:%M') != times[1]):
            raise ValueError('Krone UTC and displayed wall-clock timestamps disagree')
        title = html_module.unescape(re.sub(r'<[^>]+>', '', a[3])).strip()
        records.append(programme(KRONE, start.isoformat(), stop.isoformat(), title))
    if not records:
        raise ValueError('empty exact Krone schedule')
    return deduplicate(records)


def refresh_krone(root, now, download=fetch):
    if len([c for c in root.findall('channel') if c.get('id') == KRONE]) != 1:
        return []
    old = [p for p in root.findall('programme') if p.get('channel') == KRONE]
    baseline = evaluate(KRONE, old, now)
    if baseline.adequate and baseline.contiguous_until >= now + timedelta(hours=6):
        return []
    day = now.astimezone(ZoneInfo('Europe/Vienna')).date()
    urls = [f'{KRONE_URL}?date={day+timedelta(days=n)}' for n in (0, 1)]
    entry = {'channel': KRONE, 'sources': urls, 'old_programmes': len(old)}
    try:
        # Two complete dated grids; no stretching or synthetic off-air record.
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(download, urls))
        candidate = deduplicate([p for response in responses for p in parse_krone(response)])
        assessment = evaluate(KRONE, candidate, now)
        if not assessment.adequate or assessment.rank <= baseline.rank:
            raise ValueError(f'Krone source not adequate or better: {assessment}')
        for p in old:
            root.remove(p)
        root.extend(candidate)
        entry.update(status='replaced_by_verified_source', programmes=len(candidate),
                     contiguous_until=assessment.contiguous_until.isoformat())
    except (OSError, ValueError, TypeError, KeyError) as exc:
        entry.update(status='kept_existing_for_final_gate', reason=str(exc))
    return [entry]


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
    for row in [*overrides.get('channels', []), *overrides.get('late_refresh_channels', [])]:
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
    result.extend(refresh_sportdigital(root, datetime.now(timezone.utc)))
    result.extend(refresh_krone(root, datetime.now(timezone.utc)))
    result.extend(refresh_epgshare(root, datetime.now(timezone.utc), json.loads(args.overrides.read_text())))
    temp = args.master.with_suffix('.verified-tmp.xml')
    ET.ElementTree(root).write(temp, encoding='utf-8', xml_declaration=True)
    temp.replace(args.master)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2, ensure_ascii=False)+'\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
