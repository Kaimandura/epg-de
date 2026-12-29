"""Conservative effective-date policy for exact receiver identities.

No programme dates or titles are manufactured. Unconfirmed events are not
retirement rules. Original nodes removed by the producer are archived.
"""
from datetime import datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import xml.etree.ElementTree as ET


@lru_cache(maxsize=1)
def policy():
    return json.loads((Path(__file__).resolve().parents[1] / 'config/channel-lifecycle.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def ends():
    return {cid: datetime.fromisoformat(row['at']) for row in policy()['confirmed_ends'] for cid in row['ids']}


def now_utc():
    return datetime.now(timezone.utc)


def retired_ids(now=None):
    now = now or now_utc()
    return {cid for cid, cutoff in ends().items() if now >= cutoff}


def rename_channel(node, now):
    cid = node.get('id', '')
    for row in policy()['renames']:
        if cid not in row['ids'] or now < datetime.fromisoformat(row['at']):
            continue
        label = row['name'] + (' HD' if cid.endswith('@HD') else '')
        names = node.findall('display-name')
        if names and names[0].text == label:
            return False
        preferred = next((name for name in names if name.text == label), None)
        if preferred is None:
            preferred = ET.Element('display-name', names[0].attrib if names else {})
            preferred.text = label
        else:
            node.remove(preferred)
        node.insert(0, preferred)
        return True
    return False


def retirement_reason(node, now, retired=None):
    cid = node.get('id') if node.tag == 'channel' else node.get('channel')
    if cid in (retired if retired is not None else retired_ids(now)):
        return 'confirmed_linear_end'
    # Reject programmes starting at or after the confirmed closure. Before
    # closure, retain an original straddling programme unchanged: its
    # pre-cutoff coverage is still valid. At closure retire the entire ID.
    cutoff = ends().get(cid)
    if cutoff is not None and node.tag == 'programme':
        try:
            start = datetime.strptime(node.get('start', ''), '%Y%m%d%H%M%S %z')
            stop = datetime.strptime(node.get('stop', ''), '%Y%m%d%H%M%S %z')
        except ValueError:
            return None  # ordinary integrity gate handles malformed data
        if start >= cutoff:
            return 'programme_beyond_confirmed_linear_end'
    return None


def filter_baseline(source, destination, now):
    """Apply lifecycle only, leaving all unrelated validation to reconciliation."""
    import gzip
    destination.parent.mkdir(parents=True, exist_ok=True)
    retired = retired_ids(now)
    archive = destination.with_suffix('.lifecycle.jsonl')
    with gzip.open(source, 'rb') as stream, gzip.open(destination, 'wb') as target, archive.open('w', encoding='utf-8') as evidence:
        events = ET.iterparse(stream, events=('start', 'end'))
        _, root = next(events)
        if root.tag != 'tv':
            raise ValueError('expected XMLTV tv root')
        header = ET.tostring(ET.Element('tv', root.attrib), encoding='utf-8').removesuffix(b' />')
        target.write(b'<?xml version="1.0" encoding="utf-8"?>\n' + header + b'>\n')
        for event, node in events:
            if event != 'end' or node.tag not in {'channel', 'programme'}:
                continue
            reason = retirement_reason(node, now, retired)
            if reason:
                evidence.write(json.dumps({'reason':reason,'source_xml':ET.tostring(node,encoding='unicode')},ensure_ascii=False)+'\n')
            else:
                target.write(ET.tostring(node,encoding='utf-8') + b'\n')
            root.remove(node)
        target.write(b'</tv>\n')
