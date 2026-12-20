"""Strict, identity-scoped schedule assessment used during source failover."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from audit_epg_quality import parse_xmltv_time

_TIMESTAMP = re.compile(r"^(?:\d{12}|\d{14})(?:\s+[+-]\d{4})?$")


@dataclass(frozen=True)
class ScheduleAssessment:
    valid: bool
    adequate: bool
    latest_stop: datetime | None
    covered_until: datetime
    contiguous_until: datetime
    gap_count: int
    duplicate_count: int
    invalid_count: int
    overlap_count: int
    relevant_count: int

    @property
    def rank(self) -> tuple[int, int, datetime, datetime, int, int, int, int]:
        return (
            int(self.valid),
            int(self.adequate),
            self.contiguous_until,
            self.covered_until,
            -self.gap_count,
            -self.overlap_count,
            -self.duplicate_count,
            self.relevant_count,
        )


def assess_schedule(
    programmes: list[ET.Element],
    now: datetime,
    required_hours: int,
    max_gap: timedelta,
    *,
    minimum_contiguous_hours: int = 0,
) -> ScheduleAssessment:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(timezone.utc)
    intervals: list[tuple[datetime, datetime, str]] = []
    seen_signatures: set[tuple[str, str, str]] = set()
    seen_intervals: set[tuple[datetime, datetime]] = set()
    duplicate_count = 0
    invalid_count = 0
    for programme in programmes:
        start_raw = (programme.get("start") or "").strip()
        stop_raw = (programme.get("stop") or "").strip()
        title = (programme.findtext("title") or "").strip()
        if not title or not _TIMESTAMP.fullmatch(start_raw) or not _TIMESTAMP.fullmatch(stop_raw):
            invalid_count += 1
            continue
        start = parse_xmltv_time(start_raw)
        stop = parse_xmltv_time(stop_raw)
        if start is None or stop is None or stop <= start:
            invalid_count += 1
            continue
        signature = (start_raw, stop_raw, title.casefold())
        interval = (start, stop)
        if signature in seen_signatures or interval in seen_intervals:
            duplicate_count += 1
            continue
        seen_signatures.add(signature)
        seen_intervals.add(interval)
        intervals.append((start, stop, title))

    intervals.sort(key=lambda item: (item[0], item[1], item[2]))
    overlap_count = 0
    gap_count = 0
    relevant_count = sum(
        1 for start, stop, _title in intervals
        if stop > now and start < now + timedelta(hours=required_hours)
    )
    cursor = now
    latest_stop: datetime | None = None
    covered_until = now
    required_until = now + timedelta(hours=required_hours)
    within_required_window = True
    contiguous_until = now
    contiguous_open = True
    previous_stop: datetime | None = None
    for start, stop, _title in intervals:
        latest_stop = max(latest_stop, stop) if latest_stop else stop
        if previous_stop is not None and start < previous_stop:
            overlap_count += 1
        previous_stop = max(previous_stop, stop) if previous_stop else stop
        # Independently track genuine uninterrupted coverage from now.
        # The existing tolerance must not make a future-only schedule appear current.
        if contiguous_open and stop > contiguous_until:
            if start > contiguous_until:
                contiguous_open = False
            else:
                contiguous_until = stop
        if stop <= cursor:
            continue
        if start > cursor and cursor < required_until:
            gap_count += 1
            gap = start - cursor
            if gap > max_gap:
                within_required_window = False
        if start > cursor:
            cursor = start
        cursor = max(cursor, stop)
        covered_until = max(covered_until, min(cursor, required_until))

    valid = invalid_count == 0 and duplicate_count == 0 and overlap_count == 0
    adequate = (
        valid
        and within_required_window
        and latest_stop is not None
        and latest_stop >= required_until
        and cursor >= required_until
        and contiguous_until >= now + timedelta(hours=minimum_contiguous_hours)
    )
    return ScheduleAssessment(
        valid=valid,
        adequate=adequate,
        latest_stop=latest_stop,
        covered_until=covered_until,
        contiguous_until=contiguous_until,
        gap_count=gap_count,
        duplicate_count=duplicate_count,
        invalid_count=invalid_count,
        overlap_count=overlap_count,
        relevant_count=relevant_count,
    )


def requirements_for_channel(channel_id: str) -> tuple[int, timedelta]:
    if channel_id.startswith("SamsungTVPlus."):
        return 4, timedelta(0)
    if channel_id == "Silverline.de":
        return 24, timedelta(0)
    return 12, timedelta(hours=6)


def source_identity_matches(
    channel_id: str,
    candidate: dict,
    task_site: str,
    source_channel: ET.Element | None,
) -> bool:
    attrs = candidate.get("attrs", {})
    reasons = set(candidate.get("reasons", []))
    return (
        candidate.get("xmltv_id") == channel_id
        and attrs.get("xmltv_id") == channel_id
        and attrs.get("site") == task_site
        and bool(attrs.get("site_id"))
        and bool(candidate.get("source_file"))
        and "auto_name_match" not in reasons
        and source_channel is not None
        and source_channel.get("id") == channel_id
        and any((node.text or "").strip() for node in source_channel.findall("display-name"))
    )
