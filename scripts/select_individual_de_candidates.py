"""Restrict a producer to its own provider catalogue before grabbing programmes."""
import argparse
import json
from pathlib import Path
from export_platform_epgs import platform_ids, candidate_display_names
from isolate_platform_candidates import write_channels_xml
from partition_pluto_candidates import partition

def select(channels, product, platforms, amazon):
    core, pluto, _ = partition(channels)
    if product == "pluto":
        return pluto
    if product == "samsung":
        ids = platform_ids(core, platforms[product])
        return {key: value for key, value in core.items() if key in ids}
    if product == "amazon":
        ids = {cid for row in amazon["channels"] for cid in row.get("source_ids", [])}
        names = {str(n).strip().casefold() for row in amazon["channels"]
                 for n in [row.get("name",""), *row.get("match_names",[]),*row.get("aliases",[])] if n}
        return {cid: rows for cid,rows in channels.items() if cid in ids or
                any(name.strip().casefold() in names for row in rows for name in candidate_display_names(row))}
    raise ValueError("unsupported provider")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product",choices=["samsung","pluto","amazon"],required=True)
    parser.add_argument("--candidates",type=Path,required=True)
    parser.add_argument("--channels",type=Path,required=True)
    args=parser.parse_args()
    payload=json.loads(args.candidates.read_text())
    payload["channels"]=select(payload["channels"],args.product,
        json.loads(Path("config/platforms.json").read_text())["platforms"],
        json.loads(Path("config/amazon-prime-de.json").read_text()))
    if not payload["channels"]:
        raise ValueError("empty provider catalogue")
    payload.setdefault("meta",{})["selected_xmltv_ids"]=len(payload["channels"])
    args.candidates.write_text(json.dumps(payload,indent=2))
    write_channels_xml(args.channels,payload["channels"])

if __name__=="__main__":
    main()

