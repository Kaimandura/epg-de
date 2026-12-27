#!/usr/bin/env python3
"""Admit four exact RTL FAST stations independently from a public XMLTV feed."""
from __future__ import annotations

import gzip
import copy
import http.client
import zlib
import io
import json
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
TIMESTAMP = re.compile(r"\d{14} [+-]\d{4}")
MAX_XML = 256 * 1024 * 1024


class BoundedReader:
    def __init__(self, stream):
        self.stream, self.remaining = stream, MAX_XML

    def read(self, size):
        result = self.stream.read(min(size, self.remaining + 1))
        self.remaining -= len(result)
        if self.remaining < 0:
            raise ValueError("FreeEPG XML exceeds size limit")
        return result


def read_candidates(stream):
    context = ET.iterparse(BoundedReader(stream), events=("start", "end"))
    _, root = next(context)
    if root.tag != "tv":
        raise ValueError("not XMLTV")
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


def verified(cid, channels, programmes, now):
    sid, source_name, name, icon = THEMES[cid]
    rows = channels[sid]
    if len(rows) != 1 or [n.text for n in rows[0].findall("display-name")] != ["DE - " + source_name]:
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


def refresh(root, now, fetch=download, check_logo=logo_ok, public_snapshot=read_public_master):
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

    try:
        channels, programmes = fetch()
    except (OSError, EOFError, ValueError, ET.ParseError, StopIteration, http.client.HTTPException, zlib.error) as exc:
        # A failed optional source cannot fail the main producer. Do not retain
        # unverified staging data of these new, separately admitted candidates.
        return [defer(cid, exc, "deferred_source") for cid in THEMES]
    for cid, (sid, _, name, icon) in THEMES.items():
        try:
            records, assessment = verified(cid, channels, programmes, now)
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
            report.append({"channel": cid, "status": "verified", "source": SOURCE, "source_id": sid,
                           "programmes": len(records), "contiguous_until": assessment.contiguous_until.isoformat(),
                           "gaps": 0, "overlaps": 0})
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError, OverflowError, http.client.HTTPException) as exc:
            # These four candidate IDs remain optional. Defer only this exact
            # identity when the source or logo fails, while preserving all others.
            report.append(defer(cid, exc, "deferred_candidate"))
    return report


if __name__ == "__main__":
    root = ET.Element("tv")
    report = refresh(root, datetime.now(timezone.utc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if all(r["status"] == "verified" for r in report) else 1)
