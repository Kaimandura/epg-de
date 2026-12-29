"""Recover a leading source-window omission without altering any programme times."""
from copy import deepcopy
from datetime import timedelta
from epg_schedule_quality import assess_schedule
from audit_epg_quality import parse_xmltv_time


def interval(node):
    return parse_xmltv_time(node.get("start", "")), parse_xmltv_time(node.get("stop", ""))


def adequate(rows, now):
    return assess_schedule(rows, now, 4, timedelta(0), minimum_contiguous_hours=4).adequate


def title_match(left, right, delimiters):
    a = (left.findtext("title") or "").strip().casefold()
    b = (right.findtext("title") or "").strip().casefold()
    if not a or not b:
        return False
    return a == b or any(a.startswith(b + d) or b.startswith(a + d) for d in delimiters)


def original_prefix(current, source, now, delimiters=()):
    """Return original omitted rows only if exact next intervals and titles agree.

    Source identity must already be independently proven by the caller.
    Never resolve conflicting or ambiguous source records, or internal gaps.
    """
    if adequate(current, now):
        return []
    if not assess_schedule(current, now, 4, timedelta(0)).valid:
        return []
    future = sorted((p for p in current if interval(p)[1] > now), key=interval)
    if len(future) < 3 or interval(future[0])[0] <= now:
        return []
    first = interval(future[0])[0]
    # Require three consecutive precise time/title matches, not a name-only mapping.
    indexed = {}
    for p in source:
        a, b = interval(p)
        if a is None or b is None or b <= a:
            continue
        indexed.setdefault((a, b), []).append(p)
    for p in future[:3]:
        choices = indexed.get(interval(p), [])
        if len(choices) != 1 or not title_match(p, choices[0], delimiters):
            return []
    bridge = [p for p in source if None not in interval(p)
              and interval(p)[0] < interval(p)[1]
              and interval(p)[1] > now and interval(p)[1] <= first]
    if not bridge or not adequate(current + bridge, now):
        return []
    # Verify that no source ambiguity overlaps the retained bridge, even if a row
    # crosses its end and so was excluded from the prefix.
    for p in bridge:
        a,b = interval(p)
        for q in source:
            if q is p:
                continue
            c,d = interval(q)
            if c is not None and d is not None and c < b and a < d:
                return []
    return [deepcopy(p) for p in bridge]
