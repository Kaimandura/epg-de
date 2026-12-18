import gzip
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from copy import deepcopy
from pathlib import Path
from test_release import guide
from release_policy import FILES, MAGENTA_REQUIRED, audit, identity_groups, inspect
from reconcile_release import reconcile, compare_lkg, regional_display_name


class ReconciliationTests(unittest.TestCase):
    def test_samsung_owned_channels_are_also_published_in_master(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            paths = {}
            samsung_ids = ['SamsungTVPlus.de.one', 'SamsungTVPlus.at.two']
            for label, stem in FILES['DE'].items():
                path = base / stem
                if label == 'DE-MAGENTA.xml.gz':
                    ids = MAGENTA_REQUIRED
                elif label == 'DE-SAMSUNG.xml.gz':
                    ids = samsung_ids
                else:
                    ids = [label]
                guide(path, ids)
                paths[label] = path
            report = reconcile(paths, base / 'out', 'DE')
            self.assertEqual(report['status'], 'passed')
            with gzip.open(base / 'out' / 'de.xml.gz', 'rb') as stream:
                master = ET.parse(stream).getroot()
            with gzip.open(base / 'out' / 'samsung.xml.gz', 'rb') as stream:
                samsung = ET.parse(stream).getroot()
            for channel_id in samsung_ids:
                with self.subTest(channel_id=channel_id):
                    self.assertIsNotNone(master.find(f'channel[@id="{channel_id}"]'))
                    self.assertIsNotNone(samsung.find(f'channel[@id="{channel_id}"]'))
                    master_programmes = [ET.tostring(p) for p in master.findall('programme')
                                         if p.get('channel') == channel_id]
                    samsung_programmes = [ET.tostring(p) for p in samsung.findall('programme')
                                          if p.get('channel') == channel_id]
                    self.assertEqual(len(master_programmes), 3)
                    self.assertEqual(master_programmes, samsung_programmes)
            self.assertIsNotNone(master.find('channel[@id="DE-MASTER.xml.gz"]'))

    def test_conflicting_existing_master_and_samsung_schedules_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            paths = {}
            for label, stem in FILES['DE'].items():
                path = base / stem
                ids = MAGENTA_REQUIRED if label == 'DE-MAGENTA.xml.gz' else [label]
                if label in ('DE-MASTER.xml.gz', 'DE-SAMSUNG.xml.gz'):
                    ids = ['SamsungTVPlus.de.one']
                guide(path, ids, titles=['D', 'E', 'F'] if label == 'DE-SAMSUNG.xml.gz' else None)
                paths[label] = path
            with self.assertRaisesRegex(ValueError, 'conflicting MASTER and SAMSUNG schedules'):
                reconcile(paths, base / 'out', 'DE')

    def test_regional_display_alias_preserves_metadata_and_is_idempotent(self):
        for region, original, expected in [
            ('USA', 'USA: 00s Replay', 'US • 00s Replay'),
            ('USA', 'US • ABC', 'US • ABC'),
            ('DE', 'Das Erste HD', 'DE • Das Erste HD'),
            ('DE', 'DE: ZDF', 'DE • ZDF'),
            ('DE', 'DE • DE: ZDF', 'DE • ZDF'),
            ('USA', 'USA: US • USA: ABC', 'US • ABC'),
        ]:
            with self.subTest(region=region, original=original):
                channel = ET.Element('channel', {'id': 'stable-id'})
                ET.SubElement(channel, 'display-name', {'lang': 'en'}).text = original
                ET.SubElement(channel, 'icon', {'src': 'https://example.org/logo.png'})
                regional_display_name(channel, region)
                self.assertEqual(channel.findtext('display-name'), expected)
                self.assertIn(original, [n.text for n in channel.findall('display-name')])
                self.assertEqual(channel.get('id'), 'stable-id')
                self.assertEqual(channel.find('icon').get('src'), 'https://example.org/logo.png')
                first = ET.tostring(channel)
                regional_display_name(channel, region)
                self.assertEqual(ET.tostring(channel), first)

    def test_owner_priority_metadata_and_accounting(self):
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)
            paths={}
            for label,stem in FILES['DE'].items():
                path=base/stem
                ids=MAGENTA_REQUIRED+['News'] if 'MAGENTA' in label else ['News'] if 'MASTER' in label or 'AMAZON' in label else [label]
                guide(path,ids)
                paths[label]=path
            # Source descriptions both survive a metadata merge in the same slot.
            for label,description in [('DE-MASTER.xml.gz','Long master detail'),('DE-MAGENTA.xml.gz','Provider detail')]:
                path=paths[label]
                root=ET.fromstring(gzip.decompress(path.read_bytes()))
                for node in root.findall('programme'):
                    if node.get('channel')=='News':
                        ET.SubElement(node,'desc').text=description
                path.write_bytes(gzip.compress(ET.tostring(root),mtime=0))
            report=reconcile(paths,base/'out','DE')
            self.assertEqual(report['status'],'passed')
            self.assertEqual(report['retired_empty_feeds'],['DE-AMAZON.xml.gz'])
            self.assertEqual(report['input_programmes'],report['unique_retained_programmes']+report['metadata_merged_records']+report['quarantined']+report['preserved_alternative_records'])
            data=gzip.decompress((base/'out/magenta.xml.gz').read_bytes())
            self.assertIn(b'Long master detail',data)
            self.assertIn(b'Provider detail',data)
            self.assertTrue(all(m['owner']=='DE-MAGENTA.xml.gz' for m in report['mapping'] if m['source_id']=='News'))
            canonical={label:base/'out'/stem for label,stem in FILES['DE'].items() if (base/'out'/stem).exists()}
            second=reconcile(canonical,base/'second','DE')
            self.assertEqual(report['output_sha256'],second['output_sha256'])

    def test_conflicting_secondary_interval_is_preserved_in_full(self):
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)
            paths={}
            for label,stem in FILES['USA'].items():
                path=base/stem
                guide(path,['shared',label] if label in ('USA-MASTER.xml.gz','USA-FAST.xml.gz') else [label])
                paths[label]=path
            path=paths['USA-FAST.xml.gz']
            root=ET.fromstring(gzip.decompress(path.read_bytes()))
            node=ET.SubElement(root,'programme',channel='shared',start='20260930003000 +0000',stop='20260930013000 +0000')
            ET.SubElement(node,'title').text='Alternative detail'
            ET.SubElement(node,'desc').text='Complete original description'
            path.write_bytes(gzip.compress(ET.tostring(root),mtime=0))
            # Equal counts prefer FAST lexically; give MASTER the longer owner schedule.
            owner=paths['USA-MASTER.xml.gz']
            ownroot=ET.fromstring(gzip.decompress(owner.read_bytes()))
            for hour in ('03','04'):
                p=ET.SubElement(ownroot,'programme',channel='shared',start=f'20260930{hour}0000 +0000',stop=f'20260930{int(hour)+1:02}0000 +0000')
                ET.SubElement(p,'title').text='Owner extra'
            owner.write_bytes(gzip.compress(ET.tostring(ownroot),mtime=0))
            report=reconcile(paths,base/'out','USA')
            self.assertEqual(report['preserved_alternative_records'],1)
            original=json.loads((base/'out/schedule-alternatives.jsonl').read_text())['source_xml']
            self.assertIn('Complete original description',original)
            self.assertIn('20260930003000 +0000',original)

    def test_lkg_rejects_normalized_output_loss(self):
        baseline={'outputs':{'USA-MASTER.xml.gz':{'channels':100,'programmes':1000}}}
        with self.assertRaisesRegex(ValueError,'LKG regression'):
            compare_lkg({'outputs':{'USA-MASTER.xml.gz':{'channels':100,'programmes':500}}},baseline,'USA')

    def test_optional_retirement_requires_identity_and_programme_proof(self):
        baseline = {
            'outputs': {'DE-AMAZON.xml.gz': {'channels': 1, 'programmes': 100}},
            'mapping': [{'source_id': 'AmazonPrime.de.news', 'canonical_id': 'AmazonPrime.de.news'}],
            'identity_coverage': [{'canonical_id': 'AmazonPrime.de.news',
                                   'owner': 'DE-AMAZON.xml.gz', 'programmes': 100}]}
        current = {
            'outputs': {'DE-MAGENTA.xml.gz': {'channels': 1, 'programmes': 100}},
            'mapping': [{'source_id': 'AmazonPrime.de.news', 'canonical_id': 'News.de@HD'}],
            'identity_coverage': [{'canonical_id': 'News.de@HD',
                                   'owner': 'DE-MAGENTA.xml.gz', 'programmes': 100}]}
        proof = compare_lkg(current, baseline, 'DE')
        self.assertEqual(proof[0]['to']['canonical_id'], 'News.de@HD')
        for field in ('mapping', 'identity_coverage'):
            broken = deepcopy(current)
            broken[field] = []
            with self.assertRaisesRegex(ValueError, 'unproven ownership migration'):
                compare_lkg(broken, baseline, 'DE')
        broken = deepcopy(current)
        broken['identity_coverage'][0]['programmes'] = 59
        with self.assertRaisesRegex(ValueError, 'unproven ownership migration'):
            compare_lkg(broken, baseline, 'DE')
        broken = deepcopy(current)
        broken['mapping'].append({'source_id': 'AmazonPrime.de.news', 'canonical_id': 'Other'})
        broken['identity_coverage'].append({'canonical_id': 'Other', 'owner': 'DE-MAGENTA.xml.gz', 'programmes': 100})
        with self.assertRaisesRegex(ValueError, 'unproven ownership migration'):
            compare_lkg(broken, baseline, 'DE')
        broken = deepcopy(baseline)
        broken.pop('identity_coverage')
        with self.assertRaisesRegex(ValueError, 'missing identity coverage proof'):
            compare_lkg(current, broken, 'DE')

    def test_required_retirement_and_existing_optional_loss_still_fail(self):
        for label in ('DE-MASTER.xml.gz', 'DE-AMAZON.xml.gz'):
            baseline = {'outputs': {label: {'channels': 100, 'programmes': 1000}}}
            with self.assertRaisesRegex(ValueError, 'LKG regression'):
                compare_lkg({'outputs': {label: {'channels': 69, 'programmes': 1000}}}, baseline, 'DE')
        with self.assertRaisesRegex(ValueError, 'LKG regression'):
            compare_lkg({'outputs': {}}, {'outputs': {'DE-MASTER.xml.gz': {'channels': 1, 'programmes': 3}}}, 'DE')

    def test_partial_optional_migration_and_unrelated_replacement(self):
        old = [{'canonical_id': cid, 'owner': 'DE-AMAZON.xml.gz', 'programmes': 100}
               for cid in ('retained', 'moved')]
        baseline = {'outputs': {'DE-AMAZON.xml.gz': {'channels': 2, 'programmes': 200}},
                    'identity_coverage': old,
                    'mapping': [{'source_id': c['canonical_id'], 'canonical_id': c['canonical_id']} for c in old]}
        current = deepcopy(baseline)
        current['outputs']['DE-AMAZON.xml.gz'] = {'channels': 1, 'programmes': 100}
        current['outputs']['DE-PLUTO.xml.gz'] = {'channels': 1, 'programmes': 100}
        current['identity_coverage'][1]['owner'] = 'DE-PLUTO.xml.gz'
        self.assertEqual(len(compare_lkg(current, baseline, 'DE')), 1)
        # Unchanged optional feeds still pass; membership, not total size,
        # decides whether a previous identity survived.
        self.assertEqual(compare_lkg(baseline, baseline, 'DE'), [])
        replaced = deepcopy(baseline)
        replaced['mapping'][1] = {'source_id': 'unrelated', 'canonical_id': 'unrelated'}
        replaced['identity_coverage'][1]['canonical_id'] = 'unrelated'
        with self.assertRaisesRegex(ValueError, 'unproven ownership migration'):
            compare_lkg(replaced, baseline, 'DE')

    def test_reconciled_retirement_preserves_schedule_at_new_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            paths = {}
            for label, stem in FILES['DE'].items():
                path = base/stem
                guide(path, MAGENTA_REQUIRED if 'MAGENTA' in label else [label])
                paths[label] = path
            guide(paths['DE-AMAZON.xml.gz'], ['AmazonPrime.de.all-romance'], 'All Romance')
            baseline = reconcile(paths, base/'baseline', 'DE')
            # A new Samsung source proves the same identity by timed titles.
            guide(paths['DE-SAMSUNG.xml.gz'], ['SamsungTVPlus.de.romance'], 'All Romance')
            current = reconcile(paths, base/'current', 'DE')
            proof = compare_lkg(current, baseline, 'DE')
            self.assertEqual(proof[0]['from']['canonical_id'], 'AmazonPrime.de.all-romance')
            self.assertEqual(proof[0]['to']['owner'], 'DE-SAMSUNG.xml.gz')
            self.assertEqual(proof[0]['to']['programmes'], 3)
            self.assertFalse((base/'current/amazon.xml.gz').exists())
            self.assertTrue(paths['DE-AMAZON.xml.gz'].exists())

    def test_affiliates_and_event_placeholders_do_not_prove_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'USA-LOCAL.xml.gz'
            guide(path,['WABC.us','KABC.us'],'ABC')
            self.assertEqual(len(identity_groups(inspect(path)[0])[0]),2)
            guide(path,['event1','event2'],'Live Event',['No event','No event','No event'])
            self.assertEqual(len(identity_groups(inspect(path)[0])[0]),2)

    def test_main_cannot_replace_required_region_feed(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'usa.xml.gz'
            guide(path,['ABC'])
            with self.assertRaisesRegex(ValueError,'missing'):
                reconcile({'USA-MASTER.xml.gz':path},Path(directory)/'out','USA')


if __name__=='__main__':
    unittest.main()
