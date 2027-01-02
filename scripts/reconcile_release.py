"""Resolve proven identities into one owner, preserving programme metadata.

Inputs are never overwritten. The approved owner controls occupied time slots;
complete alternative records are retained as evidence. Invalid explicit durations
are quarantined. Equivalent records merge metadata; gaps retain complementary data.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from country_scope import is_swiss_id
from release_policy import (PRODUCT_SCOPES, RELEASE_SCOPES, OPTIONAL_FILES, MAGENTA_REQUIRED, DETACHED_MASTER_IDS, MASTER_2027_NAMES, audit,
                            configured_aliases, identity_groups, inspect,
                            master_projection, timestamp, validate_file_set,
                            verify_projection_source_schedules)


def elements(path):
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rb') as stream:
        iterator = ET.iterparse(stream, events=('start', 'end'))
        _, root = next(iterator)
        if root.tag != 'tv':
            raise ValueError(f'{path}: expected tv root')
        for event, node in iterator:
            if event == 'end' and node.tag in {'channel', 'programme'}:
                yield node
                root.remove(node)


def normalize(node):
    node.tail = None
    if node.text:
        node.text = node.text.strip()
    for child in node:
        normalize(child)


def merge_metadata(target, source):
    """Retain every distinct XML subtree. Never replace richer descriptions."""
    normalize(target)
    normalize(source)
    keys = {ET.tostring(child) for child in target}
    for child in source:
        key = ET.tostring(child)
        if key not in keys:
            target.append(child)
            keys.add(key)
    for key, value in source.attrib.items():
        if key not in target.attrib:
            target.set(key, value)
        elif key not in {'id', 'channel', 'start', 'stop'} and target.get(key) != value:
            raise ValueError(f'conflicting programme attribute {key}')
    return target


def regional_display_name(channel, region):
    """Promote a regional display alias without changing identity or metadata."""
    names = channel.findall('display-name')
    first = next((node for node in names if (node.text or '').strip()), None)
    if first is None:
        return
    prefix = 'US' if region == 'USA' or region.startswith('USA_') else ('CH' if region == 'CH' else 'DE')
    pattern = r'^(?:USA|US)\s*[:•|\-]\s*' if region == 'USA' or region.startswith('USA_') else r'^(?:DE|CH)\s*[:•|\-]\s*'
    base = first.text.strip()
    while True:
        stripped = re.sub(pattern, '', base, flags=re.IGNORECASE).strip()
        if stripped == base:
            break
        base = stripped
    if not base:
        return
    preferred = f'{prefix} • {base}'
    existing = next((node for node in names if node.text == preferred and node.attrib == first.attrib), None)
    if existing is None:
        existing = ET.Element('display-name', first.attrib)
        existing.text = preferred
    else:
        channel.remove(existing)
    channel.insert(0, existing)


def choose(group, region, official):
    def score(c):
        if region == 'USA' or region.startswith('USA_') or region == 'CH':
            return (c.id not in official, '@' not in c.id, -c.count, c.file, c.id)
        # User-approved ownership: Magenta linear, original Pluto, then original
        # native linear/master, Samsung, and only genuinely independent Amazon.
        rank = {'DE-MAGENTA.xml.gz': 0, 'DE-PLUTO.xml.gz': 1,
                'DE-MASTER.xml.gz': 2, 'DE-SAMSUNG.xml.gz': 3, 'DE-AMAZON.xml.gz': 4}
        return (rank[c.file], c.id not in MAGENTA_REQUIRED, '@HD' not in c.id, -c.count, c.id)
    winner = min(group, key=score)
    if region in {'DE', 'DE_CORE'} and winner.file == 'DE-MASTER.xml.gz':
        samsung_copy = next((c for c in group
                             if c.file == 'DE-SAMSUNG.xml.gz' and c.id == winner.id), None)
        if samsung_copy is not None:
            if samsung_copy.records != winner.records:
                raise ValueError(f'conflicting MASTER and SAMSUNG schedules for {winner.id}')
            winner = samsung_copy
    targets = [winner.file]
    if (region in {'DE', 'DE_CORE'} and winner.file != 'DE-MASTER.xml.gz'
            and (winner.file == 'DE-SAMSUNG.xml.gz'
                 or any(c.file == 'DE-MASTER.xml.gz' for c in group))):
        targets.append('DE-MASTER.xml.gz')
    return winner, targets


def reconcile(paths, output, region, mapping=None, preferred_ids=()):
    if output.exists():
        raise ValueError(f'output must be a new directory: {output}')
    validate_file_set(paths, region)
    aliases = configured_aliases(mapping=mapping)
    official = set()
    if mapping:
        with mapping.open(encoding='utf-8-sig', newline='') as stream:
            official = {r['xmltv_id'] for r in csv.DictReader(stream)}
    channels = []
    detached_rows = {}
    detached_scope = region in {"DE", "DE_CORE", "DE_MASTER_CORE", "DE_MASTER"}
    source_programmes = 0
    for label, path in paths.items():
        rows, errors, summary = inspect(path, label)
        source_programmes += summary["programmes"]
        # Quarantine invalid explicit intervals, but no other integrity error
        # is a licence to modify data or to ignore a missing required channel.
        fatal = [e for e in errors if 'non-positive programme duration' not in e]
        if fatal:
            raise ValueError('\n'.join(fatal[:20]))
        if detached_scope and label == "DE-MASTER.xml.gz":
            detached_rows = {c.id: c.count for c in rows if c.id in DETACHED_MASTER_IDS or is_swiss_id(c.id)}
            rows = [c for c in rows if c.id not in detached_rows]
        channels.extend(rows)
    groups, evidence = identity_groups(channels, aliases)
    plan, destinations, canonical, owners, projected_ids = {}, {}, {}, {}, {}
    for number, group in enumerate(groups):
        winner, targets = choose(group, region, official)
        projection = master_projection(group, aliases, single_master_input=region == "DE_MASTER") if region in {"DE", "DE_CORE", "DE_MASTER_CORE", "DE_MASTER", "DE_SAMSUNG"} else None
        if projection:
            verify_projection_source_schedules(group)
            # Keep the canonical native schedule authoritative when available;
            # other verified sources retain metadata and supplement real gaps.
            master_id = projection["master_id"]
            winner = next((c for c in group
                           if c.file == "DE-MASTER.xml.gz" and c.id == master_id), winner)
            provider = projection["provider_file"]
            provider_ids = sorted({c.id for c in group if c.file == provider})
            if region == "DE_SAMSUNG":
                if not provider_ids:
                    raise ValueError("missing approved Samsung projection IDs")
                targets = [provider]
                canonical[number] = winner.id
                projected_ids[number] = {provider: provider_ids}
            else:
                targets = ([provider] if provider_ids and region != "DE_MASTER" else []) + ["DE-MASTER.xml.gz"]
                canonical[number] = master_id
                projected_ids[number] = {"DE-MASTER.xml.gz": [master_id]}
                if provider_ids and region != "DE_MASTER":
                    projected_ids[number][provider] = provider_ids
        else:
            # For a single independently released guide, retain a previously
            # published exact receiver ID when real source identity evidence
            # puts it in this group. Keep the chosen source schedule (owner)
            # unchanged; only the canonical receiver ID is stable. Multiple
            # prior IDs are NOT silently collapsed or cloned: the independent
            # retention check still rejects that unresolved migration.
            retained = {c.id for c in group if c.id in preferred_ids}
            stable_id = (next(iter(retained)) if len(retained) == 1
                         and len(paths) == 1 and not mapping else winner.id)
            canonical[number] = stable_id
            projected_ids[number] = {label: [stable_id] for label in targets}
        # A detached exact ID cannot be reintroduced by the provider
        # projection. Preserve its independent owner. Never discard an
        # additional, non-approved native Master identity to do this.
        if (detached_scope and "DE-MASTER.xml.gz" in projected_ids[number]
                and any(cid in DETACHED_MASTER_IDS or is_swiss_id(cid)
                        for cid in projected_ids[number]["DE-MASTER.xml.gz"])):
            if (any(c.file == "DE-MASTER.xml.gz" for c in group)
                    or "DE-MASTER.xml.gz" == winner.file):
                raise ValueError(f"detached ID would erase a retained Master identity: {winner.id}")
            targets = [target for target in targets if target != "DE-MASTER.xml.gz"]
            del projected_ids[number]["DE-MASTER.xml.gz"]
        destinations[number] = targets
        owners[number] = (winner.file, winner.id)
        for c in group:
            plan[(c.file, c.id)] = number
    output.mkdir(parents=True)
    connection = sqlite3.connect(output / 'reconciliation.sqlite')
    connection.execute('CREATE TABLE programmes (identity INTEGER, start TEXT, stop TEXT, title TEXT, xml BLOB, origin TEXT, PRIMARY KEY(identity,start,stop))')
    connection.execute('CREATE INDEX programme_identity ON programmes(identity,start)')
    channel_nodes = {}
    quarantined = 0
    merged = 0
    alternatives_count = 0
    input_programmes = 0
    conflicts = []
    detached_counts = Counter()
    detached_channel_counts = Counter()
    detached_manifest = None
    if detached_scope:
        # Keep exact original XMLTV records separately, outside the released
        # product filenames. The ordinary source is neither edited nor deleted.
        archive_dir = output / "detached-master"
        archive_dir.mkdir()
        archive = archive_dir / "records.xml.gz"
        with archive.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as stream:
            stream.write(b'<?xml version="1.0" encoding="utf-8"?>\n<tv>\n')
            for node in elements(paths["DE-MASTER.xml.gz"]):
                cid = node.get("id") if node.tag == "channel" else node.get("channel")
                if cid not in detached_rows:
                    continue
                stream.write(ET.tostring(node, encoding="utf-8") + b"\n")
                if node.tag == "channel":
                    detached_channel_counts[cid] += 1
                else:
                    detached_counts[cid] += 1
            stream.write(b"</tv>\n")
        if (set(detached_channel_counts) != set(detached_rows)
                or any(n != 1 for n in detached_channel_counts.values())
                or sum(detached_counts.values()) < sum(detached_rows.values())):
            raise ValueError("detached Master archive does not conserve source records")
        detached_manifest = {
            "approved_ids": sorted(DETACHED_MASTER_IDS),
            "present_ids": sorted(detached_rows),
            "swiss_country_ids": sorted(cid for cid in detached_rows if is_swiss_id(cid)),
            "channels": len(detached_rows),
            "programmes": sum(detached_counts.values()),
            "programme_counts": dict(sorted(detached_counts.items())),
            "reason": "user-approved independent scope; source programmes not certified fresh",
            "evidence": "detached-master/records.xml.gz",
        }
    with (output / 'quarantine.jsonl').open('w', encoding='utf-8') as quarantine, (output / 'schedule-alternatives.jsonl').open('w', encoding='utf-8') as alternatives:
        ranked_paths = sorted(paths.items(), key=lambda item: {'DE-MAGENTA.xml.gz':0,'DE-PLUTO.xml.gz':1,'DE-MASTER.xml.gz':2,'DE-SAMSUNG.xml.gz':3,'DE-AMAZON.xml.gz':4}.get(item[0],10))
        def ordered_records():
            # Establish each chosen owner's entire schedule before considering
            # secondary aliases, including aliases in the same provider file.
            for owner_pass in (True, False):
                for label, path in ranked_paths:
                    for node in elements(path):
                        cid = node.get('id') if node.tag == 'channel' else node.get('channel')
                        if detached_scope and label == "DE-MASTER.xml.gz" and cid in detached_rows:
                            continue
                        if ((label,cid) == owners[plan[(label,cid)]]) == owner_pass:
                            yield label,node
        for label, node in ordered_records():
            normalize(node)
            cid = node.get('id') if node.tag == 'channel' else node.get('channel')
            identity = plan[(label, cid)]
            if node.tag == 'channel':
                node.set('id', canonical[identity])
                if identity in channel_nodes:
                    merge_metadata(channel_nodes[identity], node)
                else:
                    channel_nodes[identity] = ET.fromstring(ET.tostring(node))
                continue
            input_programmes += 1
            original_xml = ET.tostring(node,encoding='unicode')
            start = timestamp(node.get('start'))
            stop = timestamp(node.get('stop')) if node.get('stop') else None
            if stop is not None and stop <= start:
                quarantine.write(json.dumps({'file': label, 'reason': 'non-positive duration',
                                              'source_xml': original_xml}) + '\n')
                quarantined += 1
                continue
            start_key = start.strftime('%Y%m%d%H%M%S +0000')
            stop_key = stop.strftime('%Y%m%d%H%M%S +0000') if stop else ''
            title = (node.findtext('title') or '').strip().casefold()
            node.set('channel', canonical[identity])
            node.set('start', start_key)
            if stop:
                node.set('stop', stop_key)
            key = (identity, start_key, stop_key)
            origin = label + ':' + cid
            prior = connection.execute('SELECT xml,origin,title FROM programmes WHERE identity=? AND start=? AND stop=?', key).fetchone()
            if prior:
                merged += 1
                node = merge_metadata(ET.fromstring(prior[0]), node)
                origin, title = prior[1], prior[2]
            else:
                # An authoritative owner keeps its own timed schedule. A
                # secondary copy can supplement gaps, not change an occupied
                # time slot. Preserve the complete alternative record and
                # its chosen source in the migration evidence.
                other = connection.execute('SELECT start,stop,title,origin FROM programmes WHERE identity=? AND start<? AND stop>? AND origin!=?', (identity, stop_key or start_key, start_key, origin)).fetchall()
                for existing in other:
                    conflicts.append({'id': canonical[identity], 'new': [label,cid,start_key,stop_key,title], 'existing': list(existing)})
                if other:
                    alternatives_count += 1
                    alternatives.write(json.dumps({'canonical_id':canonical[identity], 'source_file':label,'source_id':cid,
                                                   'reason':'owner schedule has priority for overlapping interval',
                                                   'retained_intervals':other, 'source_xml':original_xml},ensure_ascii=False)+'\n')
                    continue
            payload = ET.tostring(node, encoding='utf-8')
            connection.execute('INSERT OR REPLACE INTO programmes VALUES(?,?,?,?,?,?)', (*key,title,payload,origin))
        connection.commit()
    kept = connection.execute('SELECT COUNT(*) FROM programmes').fetchone()[0]
    if (input_programmes != kept + merged + quarantined + alternatives_count
            or source_programmes != input_programmes + sum(detached_counts.values())):
        raise ValueError('programme conservation accounting failed')
    report = {'region': region, 'input_programmes': input_programmes, 'quarantined': quarantined,
              'unique_retained_programmes': kept, 'metadata_merged_records': merged,
              'preserved_alternative_records': alternatives_count,
              'identity_evidence': evidence, 'conflicts': conflicts,
              'mapping': [{'source_file': f, 'source_id': cid, 'canonical_id': canonical[n],
                           'owner': destinations[n][0], 'published_ids': projected_ids[n]}
                          for (f,cid),n in sorted(plan.items())]}
    if detached_manifest is not None:
        report["detached_master"] = detached_manifest
        report["original_input_programmes"] = source_programmes
    (output / 'reconciliation.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    counts = {}
    for label, stem in RELEASE_SCOPES[region].items():
        selected = sorted((n for n,t in destinations.items() if label in t), key=lambda n: canonical[n])
        if not selected:
            continue
        published = sorted((cid, n) for n in selected for cid in projected_ids[n][label])
        if len({cid for cid, _ in published}) != len(published):
            raise ValueError(f"{label}: conflicting projected IDs")
        xml_path = output / stem.removesuffix('.gz')
        programmes = 0
        with xml_path.open('wb') as stream:
            stream.write(b'<?xml version="1.0" encoding="utf-8"?>\n<tv generator-info-name="Kaimandura/epg-de canonical release">\n')
            for cid, n in published:
                channel = ET.fromstring(ET.tostring(channel_nodes[n]))
                channel.set("id", cid)
                # Official rebrand: preserve the old names as receiver aliases.
                if label == "DE-MASTER.xml.gz" and cid in MASTER_2027_NAMES:
                    name = MASTER_2027_NAMES[cid]
                    node = next((x for x in channel.findall("display-name") if x.text == name), None)
                    if node is None:
                        node = ET.Element("display-name")
                        node.text = name
                    else:
                        channel.remove(node)
                    channel.insert(0,node)
                regional_display_name(channel, region)
                stream.write(ET.tostring(channel, encoding='utf-8') + b'\n')
            for cid, n in published:
                for (payload,) in connection.execute('SELECT xml FROM programmes WHERE identity=? ORDER BY start,stop,title', (n,)):
                    if cid != canonical[n]:
                        programme = ET.fromstring(payload)
                        programme.set("channel", cid)
                        payload = ET.tostring(programme, encoding='utf-8')
                    stream.write(payload + b'\n')
                    programmes += 1
            stream.write(b'</tv>\n')
        import shutil
        with xml_path.open('rb') as source, (output/stem).open('wb') as raw:
            with gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0) as target:
                shutil.copyfileobj(source,target)
        counts[label] = {'channels':len(published), 'programmes':programmes}
    programme_counts = dict(connection.execute('SELECT identity,COUNT(*) FROM programmes GROUP BY identity'))
    report['identity_coverage'] = [
        {'canonical_id': canonical[n], 'owner': destinations[n][0],
         'programmes': programme_counts.get(n, 0)} for n in sorted(canonical)]
    connection.close()
    result = audit({label:output/RELEASE_SCOPES[region][label] for label in counts}, aliases)
    report['outputs'] = counts
    validate_file_set(counts,region)
    def digest(path):
        with path.open('rb') as stream:
            return hashlib.file_digest(stream,'sha256').hexdigest()
    report['input_sha256'] = {name:digest(path) for name,path in paths.items()}
    report['output_sha256'] = {name:digest(output/RELEASE_SCOPES[region][name]) for name in counts}
    report['evidence_sha256'] = {name:digest(output/name) for name in ('quarantine.jsonl','schedule-alternatives.jsonl')}
    if detached_manifest is not None:
        archive_name = detached_manifest["evidence"]
        report["evidence_sha256"][archive_name] = digest(output / archive_name)
        detached_manifest["sha256"] = report["evidence_sha256"][archive_name]
    report['retired_empty_feeds'] = sorted(set(RELEASE_SCOPES[region])-set(counts))
    report['audit'] = result
    report['status'] = result['status']
    (output / 'reconciliation.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    if result['status'] != 'passed':
        raise ValueError(f'reconciled release failed audit: {result["errors"][:5]}, {result["identity_violations"][:3]}')
    if mapping:
        category_names = {'USA-MASTER.xml.gz':'main', 'USA-FAST.xml.gz':'fast', 'USA-LOCAL.xml.gz':'local', 'USA-SPORTS.xml.gz':'sports'}
        by_id = {cid:n for (_label,cid),n in plan.items()}
        with mapping.open(encoding='utf-8-sig',newline='') as stream:
            reader = csv.DictReader(stream)
            fields = list(reader.fieldnames)
            if 'canonical_xmltv_id' not in fields:
                fields.append('canonical_xmltv_id')
            rows = list(reader)
        with (output/'usa-channel-mapping.csv').open('w',encoding='utf-8',newline='') as stream:
            writer = csv.DictWriter(stream,fieldnames=fields,lineterminator='\n')
            writer.writeheader()
            for row in rows:
                n = by_id[row.get('canonical_xmltv_id') or row['xmltv_id']]
                row['canonical_xmltv_id'] = canonical[n]
                row['category'] = category_names[destinations[n][0]]
                row['programme_count'] = str(programme_counts[n])
                writer.writerow(row)
        with (output/'usa-coverage.csv').open('w',encoding='utf-8',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=['category','channel_count','programme_count','gzip_bytes'],lineterminator='\n')
            writer.writeheader()
            for label,stats in counts.items():
                writer.writerow({'category':category_names[label],'channel_count':stats['channels'],'programme_count':stats['programmes'],'gzip_bytes':(output/RELEASE_SCOPES[region][label]).stat().st_size})
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--region', choices=RELEASE_SCOPES, required=True)
    parser.add_argument('--mapping', type=Path)
    parser.add_argument('--baseline',type=Path)
    parser.add_argument('--baseline-mapping',type=Path)
    args = parser.parse_args()
    paths = {label:args.source/stem for label,stem in RELEASE_SCOPES[args.region].items() if (args.source/stem).exists()}
    report = reconcile(paths,args.output,args.region,args.mapping)
    if args.baseline:
        baseline_paths={label:args.baseline/stem for label,stem in RELEASE_SCOPES[args.region].items() if (args.baseline/stem).exists()}
        baseline_report=reconcile(baseline_paths,args.output/'baseline',args.region,args.baseline_mapping)
        try:
            migrations = compare_lkg(report,baseline_report,args.region)
        except ValueError as exc:
            report['lkg'] = {'status': 'failed', 'error': str(exc),
                             'baseline_outputs': baseline_report['outputs']}
            (args.output/'reconciliation.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
            raise
        report['lkg']={'status':'passed','baseline_outputs':baseline_report['outputs'],
                       'ownership_migrations': migrations}
        (args.output/'reconciliation.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    if args.region == 'DE_CORE' and args.baseline:
        # Keep a visible inventory of old Pluto-specific Master identities which
        # are not in the scoped candidate. The original LKG file remains untouched.
        def pluto_master_ids(path):
            return {node.get('id') for node in elements(path)
                    if node.tag == 'channel' and node.get('id','').startswith('PlutoTV.')}
        old = pluto_master_ids(args.baseline / 'de.xml.gz')
        new = pluto_master_ids(args.output / 'de.xml.gz')
        report['scope_exclusions'] = {
            'independent_products': ['DE-PLUTO.xml.gz', 'DE-AMAZON.xml.gz'],
            'previous_master_pluto_ids': sorted(old),
            'retained_master_pluto_ids': sorted(old & new),
            'not_in_core_candidate': sorted(old - new),
        }
        (args.output/'reconciliation.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'status':report['status'],'outputs':report['outputs'],'quarantined':report['quarantined']}))


def compare_lkg(current,baseline,region):
    ratios={'channels':.70 if region in {'DE','DE_CORE','DE_MASTER_CORE','MAGENTA'} or region.startswith('DE_') else .65,'programmes':.60 if region in {'DE','DE_CORE','DE_MASTER_CORE','MAGENTA'} or region.startswith('DE_') else .55}
    migrations = []
    for label,previous in baseline['outputs'].items():
        if label in OPTIONAL_FILES:
            # Optional products may shrink or retire as identities acquire a
            # higher-priority owner. Check every old identity even if unrelated
            # additions keep aggregate feed counts above the old thresholds.
            old = [c for c in baseline.get('identity_coverage', []) if c['owner'] == label]
            if len(old) != previous['channels'] or not old:
                raise ValueError(f'LKG regression {label}: missing identity coverage proof')
            for channel in old:
                ids = {channel['canonical_id']} | {
                    m['source_id'] for m in baseline['mapping']
                    if m['canonical_id'] == channel['canonical_id']}
                targets = {m['canonical_id'] for m in current.get('mapping', [])
                           if m['source_id'] in ids}
                matches = [c for c in current.get('identity_coverage', [])
                           if c['canonical_id'] in targets]
                if (len(targets) != 1 or len(matches) != 1
                        or matches[0]['owner'] not in current['outputs']
                        or matches[0]['programmes'] <= 0
                        or matches[0]['programmes'] < channel['programmes'] * ratios['programmes']):
                    raise ValueError(f'LKG regression {label}: unproven ownership migration of {channel["canonical_id"]}')
                if (channel['canonical_id'], channel['owner']) != (matches[0]['canonical_id'], matches[0]['owner']):
                    migrations.append({'from': channel, 'to': matches[0]})
            continue
        actual=current['outputs'].get(label,{})
        for metric,ratio in ratios.items():
            if actual.get(metric,0)<previous[metric]*ratio:
                raise ValueError(f'LKG regression {label} {metric}: {actual.get(metric,0)} < {ratio} * {previous[metric]}')
    return migrations


if __name__ == '__main__':
    main()


