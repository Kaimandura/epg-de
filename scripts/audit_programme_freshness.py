#!/usr/bin/env python3
"""Read-only, per-channel current schedule audit for freshly built XMLTV candidates."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

PRODUCTS = {
    "CH": {"ch": 4},
    "DE": {"de": 4, "magenta": 4, "samsung": 4, "pluto": 4, "amazon": 4},
    "DE_CORE": {"de": 4, "magenta": 4, "samsung": 4},
    "DE_MASTER_CORE": {"de": 4, "samsung": 4},
    "MAGENTA": {"magenta": 4},
    "USA": {"usa": 24, "usa-local": 24, "usa-fast": 24, "usa-sports": 24},
}

# Individual addresses use the same per-country thresholds as before.
PRODUCTS.update({"DE_MASTER":{"de":4},"DE_SAMSUNG":{"samsung":4},"DE_PLUTO":{"pluto":4},
                 "DE_AMAZON":{"amazon":4},"USA_MASTER":{"usa":24},"USA_FAST":{"usa-fast":24},
                 "USA_LOCAL":{"usa-local":24},"USA_SPORTS":{"usa-sports":24}})

def stamp(value):
    return datetime.strptime(value, "%Y%m%d%H%M%S %z").astimezone(timezone.utc)


def contiguous_end(intervals, now, required_end):
    """Return the end of continuous coverage starting at now; never bridge gaps."""
    until = now
    for start, stop in sorted(intervals):
        if stop <= until:
            continue
        if start > until:
            break
        until = stop
        if until >= required_end:
            break
    return until


def audit_file(path, now, default_hours, require_silverline=False):
    channels = set()
    schedules = defaultdict(list)
    issues = []
    programmes = 0
    with gzip.open(path, "rb") as stream:
        events = ET.iterparse(stream, events=("start", "end"))
        event, root = next(events)
        if event != "start" or root.tag != "tv":
            raise ValueError("expected XMLTV tv root")
        depth = 1
        for event, node in events:
            if event == "start":
                depth += 1
                continue
            if depth == 2:
                if node.tag == "channel":
                    cid = node.get("id", "")
                    if not cid or cid in channels:
                        issues.append({"type": "duplicate_or_empty_channel_id", "channel": cid})
                    channels.add(cid)
                elif node.tag == "programme":
                    cid = node.get("channel", "")
                    programmes += 1
                    try:
                        start, stop = stamp(node.get("start", "")), stamp(node.get("stop", ""))
                        if stop <= start:
                            raise ValueError("nonpositive programme duration")
                    except ValueError:
                        issues.append({"type": "invalid_programme_time", "channel": cid})
                    else:
                        # Old programmes cannot contribute to current coverage.
                        if stop > now:
                            schedules[cid].append((start, stop))
                root.remove(node)
                node.clear()
            depth -= 1
    if not channels or not programmes:
        issues.append({"type": "empty_guide"})
    if require_silverline and "Silverline.de" not in channels:
        issues.append({"type": "missing_required_channel", "channel": "Silverline.de"})
    for cid in sorted(set(schedules) - channels):
        issues.append({"type": "orphan_future_programme", "channel": cid})
    gaps = []
    covered = 0
    for cid in sorted(channels):
        hours = 24 if require_silverline and cid == "Silverline.de" else default_hours
        target = now + timedelta(hours=hours)
        until = contiguous_end(schedules.get(cid, []), now, target)
        if until < target:
            gaps.append({"channel": cid, "required_hours": hours,
                         "contiguous_hours": round((until - now).total_seconds() / 3600, 3),
                         "covered_until": until.isoformat(),
                         "next_programme_start": min((start for start, _ in schedules.get(cid, [])
                                                      if start > until), default=None)})
        else:
            covered += 1
    for row in gaps:
        if row["next_programme_start"]:
            row["next_programme_start"] = row["next_programme_start"].isoformat()
    with path.open("rb") as stream:
        sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"status": "failed" if gaps or issues else "passed", "channels": len(channels),
            "programmes": programmes, "fully_covered_channels": covered,
            "sha256": sha256, "gaps": gaps, "issues": issues}


def audit(directory, region, now):
    if now.tzinfo is None:
        raise ValueError("audit time must include timezone")
    products = {}
    for stem, hours in PRODUCTS[region].items():
        path = directory / (stem + ".xml.gz")
        try:
            products[stem] = audit_file(path, now, hours, require_silverline=stem == "de")
        except (OSError, EOFError, ET.ParseError, ValueError, StopIteration) as exc:
            products[stem] = {"status": "failed", "error": str(exc)}
    return {"region": region, "checked_at_utc": now.astimezone(timezone.utc).isoformat(),
            "status": "passed" if all(row["status"] == "passed" for row in products.values()) else "failed",
            "products": products}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", choices=PRODUCTS, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.directory, args.region, datetime.now(timezone.utc))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({stem: {k: v for k, v in row.items() if k not in {"issues", "gaps"}}
                      | {"gap_count": len(row.get("gaps", [])), "issue_count": len(row.get("issues", []))}
                      for stem, row in result["products"].items()}, indent=2))
    return int(result["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())

