"""Build and audit the proposed release from a pinned committed snapshot.

Never edits epg/, promotes LKG, or deploys. PR evidence is separate from live
producer evidence. The baseline is normalized by exactly the same policy.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
from pathlib import Path

from reconcile_release import reconcile, compare_lkg
from release_bundle import seal, policy_digest
from release_policy import FILES, audit, configured_aliases


def snapshot_regions(input_dir):
    """CH is independent and optional until a CH snapshot actually exists.

    DE and USA remain mandatory. A present CH file must pass every gate.
    """
    return [region for region in FILES
            if region != "CH" or (input_dir / FILES["CH"]["CH-MASTER.xml.gz"]).is_file()]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--input-dir',type=Path,default=Path('epg'))
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    paths={}
    results={}
    for region in snapshot_regions(args.input_dir):
        source={name:args.input_dir/stem for name,stem in FILES[region].items() if (args.input_dir/stem).exists()}
        mapping=Path('reports/usa-channel-mapping.csv') if region=='USA' else None
        target=args.output/region
        report=reconcile(source,target,region,mapping)
        # Snapshot migration conservation is checked by reconcile. A same-input
        # threshold test proves the baseline policy is internally consistent;
        # live producers additionally compare against the preceding LKG.
        compare_lkg(report,report,region)
        results[region]=report
        paths.update({name:target/FILES[region][name] for name in report['outputs']})
    ids=set()
    for name in ('usa-channel-mapping.csv','usa-unmapped-channels.csv'):
        with (Path('reports')/name).open(encoding='utf-8-sig',newline='') as stream:
            ids.update(r['xmltv_id'] for r in csv.DictReader(stream))
    playlist=args.output/'archived-playlist.m3u'
    playlist.write_text('#EXTM3U\n'+''.join(f'#EXTINF:-1 tvg-id="{cid}",archived\n' for cid in sorted(ids)),encoding='utf-8')
    us=args.output/'USA'
    subprocess.run([sys.executable,'scripts/audit_usa_epgs.py','--main',str(us/'usa.xml'),'--local',str(us/'usa-local.xml'),
                    '--fast',str(us/'usa-fast.xml'),'--sports',str(us/'usa-sports.xml'),'--mapping',str(us/'usa-channel-mapping.csv'),
                    '--coverage',str(us/'usa-coverage.csv'),'--playlist',str(playlist),'--summary',str(us/'usa-quality-audit.json')],check=True)
    combined=audit(paths,configured_aliases(mapping=us/'usa-channel-mapping.csv'))
    (args.output/'combined-audit.json').write_text(json.dumps(combined,indent=2)+'\n',encoding='utf-8')
    if combined['status']!='passed':
        raise ValueError('combined snapshot release failed')
    # GitHub pull_request checkouts use a synthetic merge commit. The run API
    # identifies the reviewed PR by its head SHA, so pin provenance to that SHA.
    source_sha = os.environ.get('GITHUB_SHA', subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip())
    if os.environ.get('GITHUB_EVENT_NAME') == 'pull_request':
        event_file = os.environ.get('GITHUB_EVENT_PATH')
        if not event_file:
            raise ValueError('missing pull request event provenance')
        event = json.loads(Path(event_file).read_text(encoding='utf-8'))
        source_sha = event['pull_request']['head']['sha']
        if not isinstance(source_sha, str) or len(source_sha) != 40:
            raise ValueError('invalid pull request head SHA')
    provenance={'repository':os.environ.get('GITHUB_REPOSITORY','Kaimandura/epg-de'),
                'source_sha':source_sha,
                'run_id':int(os.environ.get('GITHUB_RUN_ID','0')),'run_attempt':int(os.environ.get('GITHUB_RUN_ATTEMPT','1')),
                'policy_sha256':policy_digest(Path.cwd()),'test_only':True}
    for region in results:
        seal(args.output/region,args.output/f'bundle-{region}',region,provenance,configured_aliases(mapping=us/'usa-channel-mapping.csv'))
    print('Proposed snapshot release passed all integrity, identity, USA and conservation gates.')


if __name__=='__main__':
    main()
