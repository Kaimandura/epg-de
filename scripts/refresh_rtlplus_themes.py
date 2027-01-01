#!/usr/bin/env python3
"""Import verified German RTL thematic channels from exact public Magenta EPG IDs.

Only the three reviewed channel IDs may change. New candidates are admitted
individually after real schedule and logo validation. No programme times are inferred,
clipped, padded or substituted. This is schedule metadata, not media access.
"""
from __future__ import annotations

import argparse
import gzip
import http.client
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4
import xml.etree.ElementTree as ET

from epg_schedule_quality import assess_schedule
from audit_public_logo_decode import decode_image
from audit_logo_reachability import check_url

SOURCE = 'https://feed.entertainment.tv.theplatform.eu/f/mdeprod/mdeprod-all-channel-schedules'
PUBLIC_MASTER = 'https://kaimandura.github.io/epg-de/DE-MASTER.xml.gz'
LOCATION = 'http://data.entertainment.tv.theplatform.eu/entertainment/data/Location/245991976396'
SITE_ID = 'http://data.entertainment.tv.theplatform.eu/entertainment/data/ChannelSchedule/'
STATION_ID = 'http://data.entertainment.tv.theplatform.eu/entertainment/data/Station/'
THEMES = {
    'ShoppingQueen.de@SD': ('Shopping Queen', '764523048346', '737190952186', 'KID01048_ShoppingQueen_sd'),
    'BauersuchtFrau.de@SD': ('Bauer sucht Frau', '764524584021', '737189416409', 'KID01049_BauersuchtFrau_sd'),
    'hundkatzemaus.de@SD': ('hundkatzemaus', '764523560413', '737190440008', 'KID01050_hundkatzemaus_sd'),
}


WAIPU_CATALOG = "https://web-proxy.waipu.tv/station-config"
WAIPU_GRID = "https://epg-cache.waipu.tv/api/grid/"
WAIPU_IDENTITIES = {
    "RTLComedy.de": ("rtlcomedy", "RTL Comedy"),
    "RTLShine.de": ("rtlshine", "RTL Shine"),
    "RTLHausGarten.de": ("rtlhausgarten", "RTL Haus & Garten"),
    "AlleswaszaehltClassics.de": ("alleswaszaehlt", "Alles was zählt Classics"),
    "ShoppingQueen.de@SD": ("shoppingqueen", "Shopping Queen"),
    "BauersuchtFrau.de@SD": ("bauersuchtfrau", "Bauer sucht Frau"),
    "hundkatzemaus.de@SD": ("hundkatzemaus", "Hundkatzemaus"),
}
WAIPU_ERRORS = (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, ET.ParseError, OverflowError)

def fetch_waipu_json(url):
    request = Request(url, headers={"User-Agent": "EPG-DE schedule validation/1.0", "Accept": "application/json"})
    with urlopen(request, timeout=20) as response:
        if response.geturl() != url:
            raise ValueError("unexpected waipu source redirect")
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("waipu response too large")
    return json.loads(raw)

class WaipuGuide:
    """Public unauthenticated catalogue and grid; no stream or account access."""
    def __init__(self, fetch=fetch_waipu_json):
        self.fetch = fetch
        self.catalog = None
        self.catalog_error = None

    def records(self, cid, now):
        sid, name = WAIPU_IDENTITIES[cid]
        if self.catalog is None and self.catalog_error is None:
            try:
                self.catalog = self.fetch(WAIPU_CATALOG)["stations"]
                if not isinstance(self.catalog, list) or not all(isinstance(row, dict) for row in self.catalog):
                    raise ValueError("invalid waipu station catalogue")
            except WAIPU_ERRORS as exc:
                self.catalog_error = exc
        if self.catalog_error is not None:
            raise self.catalog_error
        matching = [row for row in self.catalog if row.get("id") == sid]
        if len(matching) != 1 or matching[0].get("displayName") != name:
            raise ValueError("waipu exact station identity mismatch")
        now = now.astimezone(timezone.utc)
        first = now.replace(hour=now.hour // 4 * 4, minute=0, second=0, microsecond=0)
        slots = [first + timedelta(hours=4*i) for i in range(8)]
        def read(slot):
            url = WAIPU_GRID + sid + "/" + slot.strftime("%Y-%m-%dT%H:%M:%SZ")
            return self.fetch(url)
        with ThreadPoolExecutor(max_workers=4) as pool:
            batches = list(pool.map(read, slots))
        seen = {}
        for slot, batch in zip(slots, batches):
            if not isinstance(batch, list) or not batch:
                raise ValueError("empty or invalid waipu grid slot")
            for row in batch:
                if not isinstance(row, dict):
                    raise ValueError("invalid waipu programme object")
                programme_id = row["id"]
                title = row["title"]
                if not isinstance(programme_id, str) or not programme_id or not isinstance(title, str) or not title.strip():
                    raise ValueError("invalid waipu programme identity or title")
                def parse(key):
                    value = row[key]
                    if not isinstance(value, str) or not value.endswith("Z"):
                        raise ValueError("waipu timestamp lacks explicit UTC")
                    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
                    if dt.microsecond:
                        raise ValueError("non-exact XMLTV timestamp")
                    return dt
                start, stop = parse("startTime"), parse("stopTime")
                # The public cache repeats a programme ending exactly at
                # the lower slot boundary (verified on RTL Comedy).
                if not (stop > start and start < slot + timedelta(hours=4) and stop >= slot):
                    raise ValueError("waipu programme outside requested grid slot")
                signature = (start, stop, title)
                if programme_id in seen and seen[programme_id] != signature:
                    raise ValueError("conflicting waipu programme ID")
                seen[programme_id] = signature
        rows = sorted(seen.values())
        records = []
        for start, stop, title in rows:
            p = ET.Element("programme", channel=cid, start=start.strftime("%Y%m%d%H%M%S +0000"),
                           stop=stop.strftime("%Y%m%d%H%M%S +0000"))
            ET.SubElement(p, "title", lang="de").text = title
            records.append(p)
        records, assessment = verified_schedule(cid, [records], now)
        # verified_schedule collapses identical intervals within a batch. Reject
        # different source IDs for the same interval rather than hiding them.
        if len(records) != len(seen) or assessment.invalid_count or assessment.duplicate_count:
            raise ValueError("duplicate or invalid waipu programme interval")
        return records, assessment

def fetch_json(url):
    request = Request(url, headers={'User-Agent': 'EPG-DE schedule validation/1.0', 'Accept': 'application/json'})
    with urlopen(request, timeout=25) as response:
        if urlsplit(response.geturl()).hostname != urlsplit(SOURCE).hostname:
            raise ValueError('unexpected provider redirect')
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError('provider response too large')
    return json.loads(raw)


def verify_catalogue(epg_root, cid):
    name, sid, _, _ = THEMES[cid]
    path = epg_root / 'sites/www.magenta.tv/www.magenta.tv.channels.xml'
    rows = [c for c in ET.parse(path).getroot().findall('channel')
            if c.get('site') == 'www.magenta.tv' and c.get('site_id') == sid]
    if (len(rows) != 1 or rows[0].get('lang') != 'de'
            or (rows[0].text or '').strip() != name
            or rows[0].get('xmltv_id', '') not in ('', cid)):
        raise ValueError(f'{cid}: upstream channel identity changed')


def source_url(cid, day):
    _, sid, _, _ = THEMES[cid]
    return SOURCE + '?' + urlencode({
        'byId': sid,
        'byListingTime': f'{day}T00:00:00.000Z~{day + timedelta(days=1)}T00:00:00.000Z',
        'byLocationId': LOCATION,
        'cid': f'{uuid4()}::{uuid4()}',
    })


def xml_time(ms):
    if isinstance(ms, bool) or not isinstance(ms, int) or ms % 1000:
        raise ValueError('invalid or subsecond provider timestamp')
    return datetime.fromtimestamp(ms // 1000, timezone.utc).strftime('%Y%m%d%H%M%S +0000')


def parse_response(cid, payload, day):
    name, sid, station_id, guid = THEMES[cid]
    entries = payload['entries']
    if payload.get('entryCount') != 1 or len(entries) != 1:
        raise ValueError(f'{cid}: ambiguous or empty provider schedule')
    entry = entries[0]
    if entry['id'] != SITE_ID + sid or entry.get('dt$isRadio') is not False:
        raise ValueError(f'{cid}: schedule ID or media type changed')
    stations = entry['stations']
    if set(stations) != {STATION_ID + station_id}:
        raise ValueError(f'{cid}: provider station identity changed')
    station = stations[STATION_ID + station_id]
    if (station['id'] != STATION_ID + station_id or station['guid'] != guid
            or station['title'] != name + ' SD' or station.get('isHd') is not False):
        raise ValueError(f'{cid}: station label, GUID or resolution changed')
    lower = int(datetime.combine(day, datetime.min.time(), timezone.utc).timestamp()) * 1000
    upper = lower + 86400000
    programmes = []
    for listing in entry['listings']:
        content = listing['program']
        title = content['title']
        start, stop = listing['startTime'], listing['endTime']
        if not isinstance(title, str) or not title.strip() or not (start < upper and stop > lower and stop > start):
            raise ValueError(f'{cid}: incomplete or wrong-day source programme')
        node = ET.Element('programme', {'channel': cid, 'start': xml_time(start), 'stop': xml_time(stop)})
        ET.SubElement(node, 'title', {'lang': 'de'}).text = title.strip()
        sub = content.get('secondaryTitle')
        if isinstance(sub, str) and sub.strip() and sub.strip() != title.strip():
            ET.SubElement(node, 'sub-title', {'lang': 'de'}).text = sub.strip()
        programmes.append(node)
    if not programmes:
        raise ValueError(f'{cid}: no real source programmes')
    return programmes


def verified_schedule(cid, daily, now):
    # Only byte-equivalent repeated records from adjacent daily windows collapse.
    # A disagreement at the same interval is a real conflict and fails closed.
    by_interval = {}
    for programmes in daily:
        for p in programmes:
            key = (p.get('start'), p.get('stop'))
            if key in by_interval and ET.tostring(by_interval[key]) != ET.tostring(p):
                raise ValueError(f'{cid}: conflicting programme for {key}')
            by_interval[key] = p
    records = sorted(by_interval.values(), key=lambda p: p.get('start'))
    result = assess_schedule(records, now, 24, timedelta(0), minimum_contiguous_hours=24)
    if not result.adequate or result.gap_count or result.overlap_count:
        raise ValueError(f'{cid}: real uninterrupted 24h schedule missing: {result}')
    # No hidden historic gaps inside the returned daily range either.
    if any(left.get('stop') != right.get('start') for left, right in zip(records, records[1:])):
        raise ValueError(f'{cid}: source daily ranges are not consecutive')
    return records, result


def load_logo_urls(path):
    urls = json.loads(path.read_text(encoding='utf-8'))
    result = {cid: urls[cid] for cid in THEMES}
    if any(urlsplit(url).scheme != 'https' or urlsplit(url).hostname != 'www.waipu.tv'
           for url in result.values()):
        raise ValueError('invalid reviewed thematic logo URL')
    return result


def logo_ok(url):
    report = check_url(url, timeout=12, retries=2, decode_image=decode_image)
    if report.get('ok') is not True:
        raise ValueError(f'logo rejected: {report.get("reason")}')


def read_public_master():
    # Used only after a candidate failure to distinguish staging from a receiver
    # already published. No quality audit of unrelated channels is performed.
    with urlopen(Request(PUBLIC_MASTER, headers={'User-Agent': 'EPG-DE admission check/1.0'}), timeout=30) as r:
        if r.geturl() != PUBLIC_MASTER:
            raise ValueError('unexpected public master redirect')
        blob = r.read(30_000_001)
    if len(blob) > 30_000_000:
        raise ValueError('public master larger than expected')
    import io
    with gzip.GzipFile(fileobj=io.BytesIO(blob)) as stream:
        data = stream.read(180_000_001)
    if len(data) > 180_000_000:
        raise ValueError('public master decompression limit exceeded')
    root = ET.fromstring(data)
    if root.tag != 'tv' or not root.findall('channel'):
        raise ValueError('invalid public master')
    return root


def replace_or_add(root, cid, name, records, icon_url):
    existing = [c for c in root.findall('channel') if c.get('id') == cid]
    if len(existing) > 1:
        raise ValueError(f'{cid}: duplicate master channel')
    if existing and not any((p.text or '').strip().casefold() in {name.casefold(), (name + ' SD').casefold()}
                            for p in existing[0].findall('display-name')):
        raise ValueError(f'{cid}: existing master identity mismatch')
    channel = existing[0] if existing else ET.Element('channel', {'id': cid})
    if not existing:
        ET.SubElement(channel, 'display-name', {'lang': 'de'}).text = name
        index = next((i for i, n in enumerate(root) if n.tag == 'programme'), len(root))
        root.insert(index, channel)
    for icon in channel.findall('icon'):
        channel.remove(icon)
    ET.SubElement(channel, 'icon', {'src': icon_url})
    for p in root.findall('programme'):
        if p.get('channel') == cid:
            root.remove(p)
    root.extend(records)


def refresh(root, now, epg_root, logo_urls, download=fetch_json,
            verify_logo=logo_ok, public_snapshot=read_public_master, *, waipu=None):
    if root.tag != 'tv' or now.tzinfo is None:
        raise ValueError('expected XMLTV and timezone-aware clock')
    now = now.astimezone(timezone.utc)
    day = now.date()
    report = []
    previous = None
    if waipu is None and download is fetch_json:
        waipu = WaipuGuide()
    for cid, (name, *_rest) in THEMES.items():
        waipu_error = None
        if waipu is not None:
            try:
                records, assessment = waipu.records(cid, now)
                verify_logo(logo_urls[cid])
                replace_or_add(root, cid, name, records, logo_urls[cid])
                report.append({'channel': cid, 'source': WAIPU_GRID, 'site_id': WAIPU_IDENTITIES[cid][0],
                               'programmes': len(records), 'contiguous_until': assessment.contiguous_until.isoformat(),
                               'gaps': 0, 'overlaps': 0, 'status': 'verified'})
                continue
            except WAIPU_ERRORS as exc:
                waipu_error = str(exc)
        try:
            verify_catalogue(epg_root, cid)
            days = [day + timedelta(days=i) for i in range(3)]
            with ThreadPoolExecutor(max_workers=3) as pool:
                daily = list(pool.map(lambda d: parse_response(cid, download(source_url(cid, d)), d), days))
            records, assessment = verified_schedule(cid, daily, now)
            verify_logo(logo_urls[cid])
            replace_or_add(root, cid, name, records, logo_urls[cid])
            report.append({'channel': cid, 'source': SOURCE, 'site_id': THEMES[cid][1],
                           'programmes': len(records), 'contiguous_until': assessment.contiguous_until.isoformat(),
                           'gaps': 0, 'overlaps': 0, 'status': 'verified'})
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, ET.ParseError, OverflowError) as exc:
            # Never make an unadmitted new station a release dependency. If it
            # arrived via generic upstream mapping, discard only that staging
            # record. Already public station IDs retain the ordinary strict gate.
            if previous is None:
                previous = public_snapshot()
            known = [c for c in previous.findall('channel') if c.get('id') == cid]
            if known:
                # Preserve actual last published records if the primary query
                # fails; let the usual existing-channel validation decide.
                import copy
                old = [copy.deepcopy(p) for p in previous.findall('programme') if p.get('channel') == cid]
                for n in list(root):
                    if (n.tag == 'channel' and n.get('id') == cid) or (n.tag == 'programme' and n.get('channel') == cid):
                        root.remove(n)
                index = next((i for i, n in enumerate(root) if n.tag == 'programme'), len(root))
                root.insert(index, copy.deepcopy(known[0]))
                root.extend(old)
                status = 'already_published_preserved_for_existing_gate'
            else:
                for n in list(root):
                    if (n.tag == 'channel' and n.get('id') == cid) or (n.tag == 'programme' and n.get('channel') == cid):
                        root.remove(n)
                status = 'deferred_new_candidate'
            report.append({'channel': cid, 'status': status, 'reason': str(exc), 'waipu_failure': waipu_error})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--master', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--epg-root', type=Path, required=True)
    parser.add_argument('--logo-config', type=Path, default=Path(__file__).resolve().parents[1] / 'config/rtlplus-theme-logos.json')
    args = parser.parse_args()
    if args.master.suffix == '.gz':
        with gzip.open(args.master, 'rb') as handle:
            root = ET.parse(handle).getroot()
    else:
        root = ET.parse(args.master).getroot()
    report = refresh(root, datetime.now(timezone.utc), args.epg_root, load_logo_urls(args.logo_config))
    temp = args.output.with_name(args.output.name + '.tmp')
    ET.ElementTree(root).write(temp, encoding='utf-8', xml_declaration=True)
    temp.replace(args.output)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
