#!/usr/bin/env python3
"""Replace verified misdeclared Samsung PNG responses with normalized PNG URLs."""
import argparse
import json
from pathlib import Path
from urllib.parse import quote, urlsplit

SAMSUNG_LOGO_HOST = "tvpnlogopeu.samsungcloud.tv"
NORMALIZATION_HOST = "wsrv.nl"
EXPECTED_DETAIL = "ImageDecodeError: declared image/png but decoded JPEG"


def normalized_png_url(source):
    parsed = urlsplit(source)
    if parsed.scheme != "https" or parsed.hostname != SAMSUNG_LOGO_HOST:
        raise ValueError(f"unsupported normalization source: {source}")
    source_without_scheme = parsed.netloc + parsed.path
    if parsed.query:
        source_without_scheme += "?" + parsed.query
    return (
        f"https://{NORMALIZATION_HOST}/?url="
        f"{quote(source_without_scheme, safe='/')}&output=png"
    )


def normalize(overrides_path, audit_path):
    overrides = json.loads(overrides_path.read_text(encoding="utf-8"))
    report = json.loads(audit_path.read_text(encoding="utf-8"))
    if not isinstance(overrides, dict) or not isinstance(report, dict):
        raise ValueError("overrides and audit report must be JSON objects")

    failures = report.get("failures", report.get("failed_urls", []))
    replacements = {}
    for failure in failures:
        if (
            failure.get("reason") != "image_decode_failed"
            or failure.get("detail") != EXPECTED_DETAIL
            or failure.get("content_type") != "image/png"
        ):
            raise ValueError(f"unexpected audit failure: {failure}")
        source = failure.get("url", "")
        channels = [item.get("channel") for item in failure.get("channels", [])]
        if not channels or any(not channel for channel in channels):
            raise ValueError(f"failure has no complete channel mapping: {source}")
        for channel in channels:
            if overrides.get(channel) != source:
                raise ValueError(f"{channel}: override does not match audited source")
            replacements[channel] = normalized_png_url(source)

    if not replacements:
        raise ValueError("audit report contains no repairable format mismatches")

    updated = dict(overrides)
    updated.update(replacements)
    if set(updated) != set(overrides):
        raise ValueError("normalization changed the channel identity set")
    overrides_path.write_text(
        json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return replacements


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--overrides", type=Path, default=Path("config/logo-overrides.json"))
    parser.add_argument("--audit-report", type=Path, required=True)
    args = parser.parse_args()
    replacements = normalize(args.overrides, args.audit_report)
    print(f"Normalized {len(replacements)} misdeclared Samsung JPEG logos as PNG URLs")


if __name__ == "__main__":
    main()
