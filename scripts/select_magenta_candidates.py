"""Restrict a collected candidate catalogue to the independently owned Magenta product."""
import argparse
import json
from pathlib import Path
from export_platform_epgs import platform_ids
from isolate_platform_candidates import write_channels_xml
from partition_pluto_candidates import partition
from release_policy import MAGENTA_REQUIRED

def select(channels, definition):
    non_pluto, _, _ = partition(channels)
    wanted = platform_ids(non_pluto, definition)
    selected = {cid: alternatives for cid, alternatives in non_pluto.items() if cid in wanted}
    missing = set(MAGENTA_REQUIRED) - set(selected)
    if missing:
        raise ValueError("Magenta catalogue lacks required candidate identities: "+repr(sorted(missing)))
    return selected

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates",type=Path,required=True)
    parser.add_argument("--channels",type=Path,required=True)
    parser.add_argument("--config",type=Path,default=Path("config/platforms.json"))
    args=parser.parse_args()
    payload=json.loads(args.candidates.read_text())
    definition=json.loads(args.config.read_text())["platforms"]["magenta"]
    selected=select(payload["channels"],definition)
    payload["channels"]=selected
    payload.setdefault("meta",{})["selected_xmltv_ids"]=len(selected)
    args.candidates.write_text(json.dumps(payload,indent=2))
    write_channels_xml(args.channels,selected)
    print(f"Selected {len(selected)} independent Magenta receiver IDs")

if __name__=="__main__":
    main()
