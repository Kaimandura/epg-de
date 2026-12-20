#!/usr/bin/env python3
"""Retain genuine source-defined tv.blue.ch off-air schedule entries.

The upstream parser drops records titled Sendepause even though the provider
supplies original broadcast start, stop and title. Keep all other code intact.
Do not create a programme or infer any times.
"""
import argparse
from pathlib import Path
import re

FILTER = re.compile(r"(?m)^[ \t]*if \(title === 'Sendepause'\) return(?:;)?[ \t]*\r?\n")

def retain_sendepause(text):
    if text.count("const title = parseTitle(item)") != 1:
        raise ValueError("blue.ch upstream parser changed; inspect it before patching")
    patched, count = FILTER.subn("", text)
    if count != 1:
        raise ValueError("blue.ch Sendepause exclusion changed; inspect it before patching")
    return patched

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--epg-root", required=True, type=Path)
    args = parser.parse_args()
    file = args.epg_root / "sites/tv.blue.ch/tv.blue.ch.config.js"
    original = file.read_bytes().decode("utf-8")
    patched = retain_sendepause(original)
    file.write_bytes(patched.encode("utf-8"))
    print("blue.ch: retaining original provider-defined Sendepause programme intervals")

if __name__ == "__main__":
    main()
