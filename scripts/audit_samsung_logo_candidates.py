#!/usr/bin/env python3
"""Probe traceable Samsung logo URL variants without modifying published data."""
import argparse
import concurrent.futures
import io
import json
import re
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from audit_logo_reachability import MAX_IMAGE_BYTES, host_slot
from audit_public_logo_decode import ImageDecodeError, RASTER_FORMATS, decode_image

SAMSUNG_HOSTS = (
    "tvpnlogopeu.samsungcloud.tv",
    "tvpnlogopus.samsungcloud.tv",
)
CHANNEL_ID = re.compile(r"SamsungTVPlus\.[^.]+\.([A-Za-z0-9]+)\Z")
FORMAT_MIME = {value: key for key, value in RASTER_FORMATS.items()}
EXPECTED_SOURCE_DETAIL = "ImageDecodeError: declared image/png but decoded JPEG"


class UnsafeSamsungRedirect(urllib.error.URLError):
    def __init__(self, url):
        super().__init__(f"refusing non-Samsung HTTPS redirect to {url}")
        self.url = url


class SamsungRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        parsed = urlsplit(new_url)
        if (parsed.scheme != "https" or parsed.hostname not in SAMSUNG_HOSTS
                or parsed.username or parsed.password or parsed.port not in (None, 443)):
            raise UnsafeSamsungRedirect(new_url)
        return super().redirect_request(
            request, response, code, message, headers, new_url)


def open_samsung_url(request, timeout):
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        SamsungRedirectHandler(),
    )
    return opener.open(request, timeout=timeout)


def asset_id_from_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in SAMSUNG_HOSTS
            or parsed.username or parsed.password or parsed.port not in (None, 443)
            or parsed.query or parsed.fragment):
        return None
    filename = parsed.path.rsplit("/", 1)[-1]
    match = re.fullmatch(r"([A-Za-z0-9]+)_[0-9]{8}T[0-9]{6}SQUARE\.(?:png|jpg)", filename)
    return match.group(1) if match else None


def candidate_urls(source_url):
    parsed = urlsplit(source_url)
    if asset_id_from_url(source_url) is None:
        return []
    jpg_path = parsed.path[:-4] + ".jpg"
    variants = [
        ("same_samsung_host_jpg_extension", urlunsplit(parsed._replace(path=jpg_path))),
    ]
    other_host = next(host for host in SAMSUNG_HOSTS if host != parsed.hostname)
    variants.extend((
        ("other_existing_samsung_host_same_path",
         urlunsplit(parsed._replace(netloc=other_host))),
        ("other_existing_samsung_host_jpg_extension",
         urlunsplit(parsed._replace(netloc=other_host, path=jpg_path))),
    ))
    return [{"derivation": derivation, "url": url}
            for derivation, url in variants]


def is_verified_for_channel(check, asset_id):
    final = urlsplit(check.get("final_url") or "")
    mime = check.get("content_type")
    expected_format = RASTER_FORMATS.get(mime)
    return (
        check.get("status") == 200
        and final.scheme == "https"
        and final.hostname in SAMSUNG_HOSTS
        and final.port in (None, 443)
        and not final.username
        and not final.password
        and check.get("final_host") == final.hostname
        and asset_id_from_url(check.get("final_url") or "") == asset_id
        and check.get("signature_matches_content_type") is True
        and check.get("fully_decoded") is True
        and expected_format is not None
        and check.get("decoded_format") == expected_format
        and check.get("strictly_valid") is True
        and asset_id_from_url(check.get("url", "")) == asset_id
    )


def signature_matches(mime, data):
    return signature_mime(data) == mime


def signature_mime(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return None


def probe_url(url, timeout=8):
    parsed = urlsplit(url)
    result = {
        "url": url,
        "status": None,
        "final_url": None,
        "final_host": None,
        "final_asset_id": None,
        "final_asset_id_matches_requested": False,
        "content_type": None,
        "signature": None,
        "signature_matches_content_type": False,
        "decoded_format": None,
        "fully_decoded": False,
        "strictly_valid": False,
        "reason": None,
    }
    if (parsed.scheme != "https" or parsed.hostname not in SAMSUNG_HOSTS
            or parsed.username or parsed.password or parsed.port not in (None, 443)
            or parsed.query or parsed.fragment):
        result["reason"] = "candidate_not_an_official_samsung_https_url"
        return result

    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "EPG-DE-Logo-Candidate-Audit/1.0", "Accept": "image/*"})
        with host_slot(parsed.hostname):
            with open_samsung_url(request, timeout) as response:
                result["status"] = response.status
                result["final_url"] = response.geturl()
                final = urlsplit(response.geturl())
                result["final_host"] = final.hostname
                result["final_asset_id"] = asset_id_from_url(response.geturl())
                result["final_asset_id_matches_requested"] = (
                    result["final_asset_id"] == asset_id_from_url(url))
                if (final.scheme != "https" or final.hostname not in SAMSUNG_HOSTS
                        or final.username or final.password or final.port not in (None, 443)):
                    result["reason"] = "unsafe_or_non_samsung_redirect"
                    return result
                if not result["final_asset_id_matches_requested"]:
                    result["reason"] = "redirect_changed_samsung_asset_id"
                    return result
                result["content_type"] = response.headers.get(
                    "Content-Type", "").split(";", 1)[0].strip().lower()
                data = response.read(MAX_IMAGE_BYTES + 1)
    except UnsafeSamsungRedirect as exc:
        result["final_url"] = exc.url
        result["final_host"] = urlsplit(exc.url).hostname
        result["reason"] = "unsafe_or_non_samsung_redirect"
        return result
    except urllib.error.HTTPError as exc:
        result["status"] = exc.code
        result["final_url"] = exc.geturl()
        result["final_host"] = urlsplit(exc.geturl()).hostname
        result["content_type"] = exc.headers.get(
            "Content-Type", "").split(";", 1)[0].strip().lower() if exc.headers else None
        result["reason"] = "http_error"
        return result
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        result["reason"] = f"network_error: {type(exc).__name__}: {exc}"
        return result

    if len(data) > MAX_IMAGE_BYTES:
        result["reason"] = "image_too_large"
        return result
    if result["status"] != 200:
        result["reason"] = "unexpected_http_status"
        return result

    final = urlsplit(result["final_url"])
    if (final.scheme != "https" or final.hostname not in SAMSUNG_HOSTS
            or final.username or final.password or final.port not in (None, 443)):
        result["reason"] = "unsafe_or_non_samsung_redirect"
        return result

    mime = result["content_type"]
    result["signature"] = signature_mime(data)
    result["signature_matches_content_type"] = signature_matches(mime, data)
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            result["decoded_format"] = image.format
        actual_mime = FORMAT_MIME.get(result["decoded_format"])
        if actual_mime:
            decode_image(data, actual_mime)
            result["fully_decoded"] = True
        decode_image(data, mime)
        result["strictly_valid"] = (
            result["signature_matches_content_type"]
            and result["final_asset_id_matches_requested"]
            and urlsplit(result["final_url"]).scheme == "https"
            and result["final_host"] in SAMSUNG_HOSTS
        )
    except (ImageDecodeError, ValueError, OSError, EOFError, SyntaxError) as exc:
        result["reason"] = f"image_validation_failed: {type(exc).__name__}: {exc}"
    if not result["strictly_valid"] and result["reason"] is None:
        result["reason"] = "strict_validation_failed"
    return result


def load_failures(audit_report, overrides):
    report = json.loads(audit_report.read_text(encoding="utf-8"))
    rules = json.loads(overrides.read_text(encoding="utf-8"))
    if not isinstance(report, dict) or not isinstance(rules, dict):
        raise ValueError("audit report and overrides must be JSON objects")
    if report.get("scope") != "overrides":
        raise ValueError("source audit report must cover logo overrides")
    failures = report.get("failed_urls", [])
    if not failures:
        return report, rules, []

    affected = []
    seen_channels = set()
    for failure in failures:
        url = failure.get("url", "")
        if (failure.get("reason") != "image_decode_failed"
                or failure.get("detail") != EXPECTED_SOURCE_DETAIL
                or failure.get("content_type") != "image/png"
                or asset_id_from_url(url) is None
                or not urlsplit(url).path.endswith(".png")):
            raise ValueError(f"unexpected source audit failure: {failure}")
        channels = failure.get("channels", [])
        if not channels:
            raise ValueError(f"source failure has no channel mapping: {url}")
        asset_id = asset_id_from_url(url)
        for item in channels:
            channel = item.get("channel")
            match = CHANNEL_ID.fullmatch(channel or "")
            if not match or match.group(1) != asset_id or rules.get(channel) != url:
                raise ValueError(f"source asset ID does not match override channel: {channel}")
            if channel in seen_channels:
                raise ValueError(f"duplicate failed channel mapping: {channel}")
            seen_channels.add(channel)
            affected.append({"channel_id": channel, "source_url": url, "asset_id": asset_id})
    return report, rules, affected


def audit_candidates(audit_report, overrides, output, timeout=8, workers=8,
                     probe=probe_url):
    source_report, rules, affected = load_failures(audit_report, overrides)
    report = {
        "schema_version": 1,
        "scope": "read_only_samsung_logo_url_candidates",
        "source_audit_status": source_report.get("status"),
        "affected_channels": len(affected),
        "results": [],
        "verified_replacements": [],
    }
    if affected:
        tasks = {}
        for item in affected:
            for candidate in candidate_urls(item["source_url"]):
                key = (item["source_url"], candidate["url"])
                tasks.setdefault(key, candidate)
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=max(1, min(workers, 12))) as executor:
            futures = {key: executor.submit(probe, candidate["url"], timeout)
                       for key, candidate in tasks.items()}
            probed = {key: future.result() for key, future in futures.items()}

        for item in affected:
            checks = []
            for candidate in candidate_urls(item["source_url"]):
                check = dict(candidate)
                check.update(probed[(item["source_url"], candidate["url"])])
                check["asset_id_matches_channel"] = (
                    asset_id_from_url(check["url"]) == item["asset_id"])
                check["verified_for_channel"] = is_verified_for_channel(
                    check, item["asset_id"])
                checks.append(check)
            verified = next((check for check in checks if check["verified_for_channel"]), None)
            entry = {**item, "candidates": checks}
            if verified:
                replacement = {
                    "channel_id": item["channel_id"],
                    "source_url": item["source_url"],
                    "replacement_url": verified["url"],
                    "derivation": verified["derivation"],
                }
                entry["replacement"] = replacement
                report["verified_replacements"].append(replacement)
            report["results"].append(entry)

    report["unresolved_channels"] = len(affected) - len(report["verified_replacements"])
    report["status"] = (
        "not_needed" if not affected else
        "passed" if report["unresolved_channels"] == 0 else "unresolved")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    return report


def apply_verified_replacements(overrides_path, candidate_report_path, timeout=8,
                                probe=probe_url):
    rules = json.loads(overrides_path.read_text(encoding="utf-8"))
    report = json.loads(candidate_report_path.read_text(encoding="utf-8"))
    if not isinstance(rules, dict) or not isinstance(report, dict):
        raise ValueError("overrides and candidate report must be JSON objects")
    if report.get("scope") != "read_only_samsung_logo_url_candidates":
        raise ValueError("candidate report has an unexpected scope")
    if report.get("status") not in {"passed", "unresolved"}:
        raise ValueError("candidate report is not a completed live audit")

    replacements = {}
    evidence = []
    seen_channels = set()
    for result in report.get("results", []):
        channel = result.get("channel_id")
        source = result.get("source_url")
        if (not channel or not source or rules.get(channel) != source
                or not CHANNEL_ID.fullmatch(channel)
                or asset_id_from_url(source) != CHANNEL_ID.fullmatch(channel).group(1)):
            raise ValueError(f"candidate report does not match current override: {channel}")
        if channel in seen_channels:
            raise ValueError(f"candidate report repeats channel: {channel}")
        seen_channels.add(channel)
        candidate = result.get("replacement")
        if candidate is None:
            continue
        matching = next(
            (check for check in result.get("candidates", [])
             if check.get("url") == candidate.get("replacement_url")),
            None,
        )
        if (candidate.get("channel_id") != channel
                or candidate.get("source_url") != source
                or matching is None
                or candidate.get("derivation") != matching.get("derivation")
                or not matching.get("verified_for_channel")
                or not is_verified_for_channel(matching, result["asset_id"])
                or asset_id_from_url(matching["url"]) != result["asset_id"]):
            raise ValueError(f"replacement lacks strict live evidence: {channel}")
        fresh_check = probe(matching["url"], timeout)
        if not is_verified_for_channel(fresh_check, result["asset_id"]):
            raise ValueError(f"replacement failed immediate live revalidation: {channel}")
        permitted = {
            (item["derivation"], item["url"])
            for item in candidate_urls(source)
        }
        if (candidate.get("derivation"), matching["url"]) not in permitted:
            raise ValueError(f"replacement is not a traceable Samsung URL variant: {channel}")
        replacements[channel] = matching["url"]
        evidence.append({
            "channel_id": channel,
            "source_url": source,
            "replacement_url": matching["url"],
            "derivation": candidate["derivation"],
        })

    if (report.get("affected_channels") != len(report.get("results", []))
            or report.get("unresolved_channels")
            != report.get("affected_channels") - len(evidence)):
        raise ValueError("candidate report channel counts are inconsistent")
    if evidence != report.get("verified_replacements"):
        raise ValueError("verified replacement summary does not match detailed evidence")
    if not replacements:
        raise ValueError("candidate report contains no strictly verified replacements")
    updated = dict(rules)
    updated.update(replacements)
    if set(updated) != set(rules):
        raise ValueError("applying replacements changed channel IDs")
    overrides_path.write_text(
        json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return replacements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-report", type=Path)
    parser.add_argument("--overrides", type=Path, default=Path("config/logo-overrides.json"))
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=8)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument(
        "--apply-verified", action="store_true",
        help="Apply only replacements with complete strict evidence in --report",
    )
    args = parser.parse_args()
    try:
        if args.apply_verified:
            if args.audit_report:
                raise ValueError("--audit-report cannot be combined with --apply-verified")
            replacements = apply_verified_replacements(
                args.overrides, args.report, timeout=args.timeout)
            print(f"Applied {len(replacements)} strictly verified Samsung logo replacements")
            return
        if not args.audit_report:
            raise ValueError("--audit-report is required unless --apply-verified is used")
        report = audit_candidates(args.audit_report, args.overrides, args.report,
                                  timeout=args.timeout, workers=args.workers)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Samsung candidate audit failed: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    print(f"Samsung candidate audit: affected={report['affected_channels']} "
          f"verified={len(report['verified_replacements'])} "
          f"unresolved={report['unresolved_channels']} status={report['status']}")
    if report["status"] == "unresolved":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
