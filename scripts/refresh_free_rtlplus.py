#!/usr/bin/env python3
"""Admit four exact RTL FAST stations independently from a public XMLTV feed."""
from __future__ import annotations

import gzip
import copy
from concurrent.futures import ThreadPoolExecutor
import http.client
import zlib
import io
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

from audit_epg_quality import parse_xmltv_time
from audit_logo_reachability import check_url
from audit_public_logo_decode import decode_image
from epg_schedule_quality import assess_schedule
from refresh_rtlplus_themes import read_public_master

SOURCE = "https://free-epg.de/api/epg/de.xml.gz"
LOGO = "https://www.waipu.tv/app/uploads/2025/12/"
THEMES = {
    "RTLComedy.de": ("rtlcomedy.de", "RTL Comedy", "RTL Comedy", "rtlcomedy-hd-logo.svg?ver=1764753264"),
    "RTLShine.de": ("rtlshine.de", "RTL Shine", "RTL Shine", "rtlshine-hd-logo.svg?ver=1764753264"),
    "RTLHausGarten.de": ("rtlhausgarten.de", "RTL Haus Garten", "RTL Haus & Garten", "rtlhausgarten-hd-logo.svg?ver=1764753265"),
    "AlleswaszaehltClassics.de": ("alleswaszähltclassics.de", "Alles was zählt Classics", "Alles was zählt Classics", "alleswaszaehlt-hd-logo.svg?ver=1764928680"),
}
OPEN_EPG_SOURCE = "https://www.open-epg.com/files/germany.xml.gz"
# Exact upstream identities; stable DE-Master IDs are deliberately unchanged.
OPEN_EPG_IDENTITIES = {
    "RTLComedy.de": ("RTLComedy.de", "RTL Comedy.de"),
    "RTLShine.de": ("RTLShine.de", "RTL Shine.de"),
    "RTLHausGarten.de": ("RTLHausundGarten.de", "RTL Haus und Garten.de"),
    "AlleswaszaehltClassics.de": ("AlleswaszaehltClassics.de", "Alles was zählt Classics.de"),
}
WAIPU_CATALOG = "https://web-proxy.waipu.tv/station-config"
WAIPU_GRID = "https://epg-cache.waipu.tv/api/grid"
WAIPU_IDENTITIES = {
    "RTLComedy.de": ("rtlcomedy", "RTL Comedy"),
    "RTLShine.de": ("rtlshine", "RTL Shine"),
    "RTLHausGarten.de": ("rtlhausgarten", "RTL Haus & Garten"),
    "AlleswaszaehltClassics.de": ("alleswaszaehlt", "Alles was zählt Classics"),
}

def waipu_json(url):
    request = Request(url, headers={"User-Agent": "EPG-DE validation/1.0", "Accept": "application/json"})
    with urlopen(request, timeout=25) as response:
        if response.geturl() != url:
            raise ValueError("unexpected Waipu redirect")
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("Waipu response too large")
    return json.loads(raw)


def waipu_candidates(cid, now, catalog, download=waipu_json):
    sid, name = WAIPU_IDENTITIES[cid]
    matches = [s for s in catalog["stations"] if isinstance(s, dict) and s.get("id") == sid]
    if len(matches) != 1 or matches[0].get("displayName") != name:
        raise ValueError("Waipu station identity mismatch")
    utc = now.astimezone(timezone.utc)
    first = utc.replace(hour=utc.hour//4*4, minute=0, second=0, microsecond=0)
    urls = [f"{WAIPU_GRID}/{sid}/{(first+timedelta(hours=4*i)):%Y-%m-%dT%H:%M:%SZ}" for i in range(8)]
    by_id = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for response in pool.map(download, urls):
            if not isinstance(response, list) or not response:
                raise ValueError("Waipu empty or invalid grid slot")
            for row in response:
                if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                    or not row["id"] or row.get("stationId", sid) != sid
                    or any(not isinstance(row.get(k), str) for k in ("startTime", "stopTime", "title"))):
                    raise ValueError("Waipu programme identity mismatch")
                times = [datetime.fromisoformat(row[k].replace("Z", "+00:00")) for k in ("startTime", "stopTime")]
                if any(t.tzinfo is None or t.microsecond for t in times):
                    raise ValueError("Waipu programme timestamp invalid")
                title = row["title"].strip()
                if not title:
                    raise ValueError("Waipu missing title")
                sig = (*[t.astimezone(timezone.utc).strftime("%Y%m%d%H%M%S +0000") for t in times],title)
                if row["id"] in by_id and by_id[row["id"]] != sig:
                    raise ValueError("Waipu contradictory programme ID")
                by_id[row["id"]] = sig
    channel = ET.Element("channel", id=sid)
    ET.SubElement(channel,"display-name").text = name
    records = []
    for start, stop, title in by_id.values():
        p = ET.Element("programme", channel=sid, start=start, stop=stop)
        ET.SubElement(p, "title").text = title
        records.append(p)
    return {sid:[channel]}, {sid:records}


SOURCE_ERRORS = (OSError, EOFError, ValueError, ET.ParseError, StopIteration,
                 http.client.HTTPException, zlib.error, KeyError, TypeError, OverflowError)
TIMESTAMP = re.compile(r"\d{14} [+-]\d{4}")
MAX_XML = 256 * 1024 * 1024


class BoundedReader:
    def __init__(self, stream):
        self.stream, self.remaining = stream, MAX_XML

    def read(self, size):
        result = self.stream.read(min(size, self.remaining + 1))
        self.remaining -= len(result)
        if self.remaining < 0:
            raise ValueError("source XML exceeds size limit")
        return result


def read_candidates(stream, ids=None):
    context = ET.iterparse(BoundedReader(stream), events=("start", "end"))
    _, root = next(context)
    if root.tag != "tv":
        raise ValueError("not XMLTV")
    if ids is None:
        ids = {fields[0] for fields in THEMES.values()}
    channels = {sid: [] for sid in ids}
    records = {sid: [] for sid in ids}
    depth = 1
    for event, elem in context:
        if event == "start":
            depth += 1
            continue
        if depth == 2:
            if elem.tag == "channel" and elem.get("id") in ids:
                channels[elem.get("id")].append(elem)
            elif elem.tag == "programme" and elem.get("channel") in ids:
                records[elem.get("channel")].append(elem)
            root.remove(elem)
        depth -= 1
    return channels, records


def download():
    request = Request(SOURCE, headers={"User-Agent": "EPG-DE validation/1.0"})
    with urlopen(request, timeout=40) as response:
        if response.geturl() != SOURCE:
            raise ValueError("unexpected source redirect")
        stream = io.BufferedReader(response)
        # Some responses are plain XML despite the gzip path.
        if stream.peek(2)[:2] == b"\x1f\x8b":
            with gzip.GzipFile(fileobj=stream) as decoded:
                return read_candidates(decoded)
        return read_candidates(stream)


def read_open_epg_cache(path):
    """Read a shared, once-daily downloaded Germany feed; never download here."""
    with gzip.open(path, "rb") as stream:
        return read_candidates(stream, {sid for sid, _ in OPEN_EPG_IDENTITIES.values()})


def configured_fallback():
    """Distribution requires an explicitly authorized cache; no implicit network call."""
    path = os.environ.get("OPEN_EPG_DE_CACHE")
    if path and os.environ.get("OPEN_EPG_REDISTRIBUTION_APPROVED") == "1":
        return lambda: read_open_epg_cache(Path(path))
    return None


def verified(cid, channels, programmes, now, *, identity=None):
    if identity is None:
        sid, source_name, _, _ = THEMES[cid]
        identity = sid, "DE - " + source_name
    sid, expected_name = identity
    rows = channels[sid]
    if len(rows) != 1 or [n.text for n in rows[0].findall("display-name")] != [expected_name]:
        raise ValueError("source channel identity mismatch")
    records = []
    for p in programmes[sid]:
        start, stop = p.get("start", ""), p.get("stop", "")
        title = p.findtext("title", "").strip()
        if not TIMESTAMP.fullmatch(start) or not TIMESTAMP.fullmatch(stop) or not title:
            raise ValueError("missing title or exact timezone-aware timestamps")
        node = ET.Element("programme", channel=cid, start=start, stop=stop)
        ET.SubElement(node, "title", lang="de").text = title
        records.append(node)
    records.sort(key=lambda p: parse_xmltv_time(p.get("start")))
    result = assess_schedule(records, now, 24, timedelta(0), minimum_contiguous_hours=24)
    if not result.adequate or result.gap_count or result.overlap_count or result.duplicate_count or result.invalid_count:
        raise ValueError("insufficient or conflicting source schedule")
    # Require all source records to be consecutive, not just the next 24h window.
    if any(parse_xmltv_time(a.get("stop")) != parse_xmltv_time(b.get("start")) for a,b in zip(records, records[1:])):
        raise ValueError("source schedule contains a gap")
    return records, result


def logo_ok(url):
    if not check_url(url, timeout=10, retries=1, decode_image=decode_image).get("ok"):
        raise ValueError("provider logo unavailable or invalid")


def remove_target(root, cid):
    # Only these exact new channel IDs are touched; unrelated XML remains intact.
    for node in list(root):
        if (node.tag == "channel" and node.get("id") == cid) or (
                node.tag == "programme" and node.get("channel") == cid):
            root.remove(node)


def refresh(root, now, fetch=download, check_logo=logo_ok, public_snapshot=read_public_master,
            *, fallback_fetch=None, waipu_fetch=None):
    if root.tag != "tv" or now.tzinfo is None:
        raise ValueError("expected XMLTV and timezone-aware clock")
    report = []
    previous = None

    def defer(cid, reason, status):
        nonlocal previous
        if previous is None:
            previous = public_snapshot()
        known = [c for c in previous.findall("channel") if c.get("id") == cid]
        if len(known) > 1:
            raise ValueError(f"{cid}: duplicate published identity")
        remove_target(root, cid)
        if known:
            index = next((i for i,n in enumerate(root) if n.tag == "programme"), len(root))
            root.insert(index, copy.deepcopy(known[0]))
            root.extend(copy.deepcopy(p) for p in previous.findall("programme") if p.get("channel") == cid)
            status = "already_published_preserved_for_existing_gate"
        return {"channel": cid, "status": status, "reason": str(reason)}

    # Load each source at most once per refresh. Never combine partial schedules
    # from different upstreams, or fall back on a failed logo/identity conflict.
    if fallback_fetch is None and fetch is download:
        fallback_fetch = configured_fallback()
    if waipu_fetch is None and fetch is download:
        # Fetch the public station catalogue once; exact station grids only.
        catalog = None
        def waipu_fetch(cid):
            nonlocal catalog
            if catalog is None:
                catalog = waipu_json(WAIPU_CATALOG)
            return waipu_candidates(cid, now, catalog)
    primary, primary_error = None, None
    fallback, fallback_error, fallback_attempted = None, None, False
    try:
        primary = fetch()
    except SOURCE_ERRORS as exc:
        primary_error = exc
    for cid, (sid, _, name, icon) in THEMES.items():
        source, source_id = SOURCE, sid
        try:
            if primary_error is not None:
                raise primary_error
            records, assessment = verified(cid, *primary, now)
        except SOURCE_ERRORS as exc:
            failures = [f"FreeEPG: {exc}"]
            recovered = False
            if waipu_fetch is not None:
                try:
                    identity = WAIPU_IDENTITIES[cid]
                    records, assessment = verified(cid, *waipu_fetch(cid), now, identity=identity)
                    source, source_id = WAIPU_GRID, identity[0]
                    recovered = True
                except SOURCE_ERRORS as err:
                    failures.append(f"Waipu: {err}")
            if not recovered and fallback_fetch is not None:
                try:
                    if not fallback_attempted:
                        fallback_attempted = True
                        try:
                            fallback = fallback_fetch()
                        except SOURCE_ERRORS as err:
                            fallback_error = err
                    if fallback_error is not None:
                        raise fallback_error
                    identity = OPEN_EPG_IDENTITIES[cid]
                    records, assessment = verified(cid, *fallback, now, identity=identity)
                    source, source_id = OPEN_EPG_SOURCE, identity[0]
                    recovered = True
                except SOURCE_ERRORS as err:
                    failures.append(f"Open-EPG cache: {err}")
            if not recovered:
                report.append(defer(cid, "; ".join(failures), "deferred_source" if primary_error is not None else "deferred_candidate"))
                continue
        try:
            check_logo(LOGO + icon)
            existing = [c for c in root.findall("channel") if c.get("id") == cid]
            if len(existing) > 1 or (existing and name not in [n.text for n in existing[0].findall("display-name")]):
                raise ValueError("master channel identity conflict")
            channel = ET.Element("channel", id=cid)
            ET.SubElement(channel, "display-name", lang="de").text = name
            ET.SubElement(channel, "icon", src=LOGO + icon)
            remove_target(root, cid)
            index = next((i for i,n in enumerate(root) if n.tag == "programme"), len(root))
            root.insert(index, channel)
            root.extend(records)
            report.append({"channel": cid, "status": "verified", "source": source, "source_id": source_id,
                           "programmes": len(records), "contiguous_until": assessment.contiguous_until.isoformat(),
                           "gaps": 0, "overlaps": 0})
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError, OverflowError, http.client.HTTPException) as exc:
            # These four candidate IDs remain optional. Defer only this exact
            # identity when the source or logo fails, while preserving all others.
            report.append(defer(cid, exc, "deferred_candidate"))
    return report


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-open-epg", type=Path, help="read-only audit of a locally supplied Germany XMLTV gzip")
    args = parser.parse_args()
    root = ET.Element("tv")
    if args.audit_open_epg:
        def unavailable():
            raise OSError("FreeEPG omitted in read-only Open-EPG audit")
        report = refresh(root, datetime.now(timezone.utc), fetch=unavailable,
                         fallback_fetch=lambda: read_open_epg_cache(args.audit_open_epg),
                         public_snapshot=lambda: ET.Element("tv"))
    else:
        report = refresh(root, datetime.now(timezone.utc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if all(r["status"] == "verified" for r in report) else 1)


