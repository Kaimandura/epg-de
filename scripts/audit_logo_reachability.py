#!/usr/bin/env python3
"""Read-only HTTPS logo reachability and image-content audit for all XMLTV products."""
import argparse
import csv
import gzip
import json
import random
import ssl
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import parsedate_to_datetime
from threading import BoundedSemaphore, Lock
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from audit_all_epg_products import PRODUCTS, OPTIONAL, load_usa_logo_debt

AUDIT_AGENT = "EPG-DE-Logo-Audit/1.2 (https://github.com/Kaimandura/epg-de; public-logo-check)"

IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif", "image/svg+xml")
SIGNATURES = (bytes.fromhex("89504e470d0a1a0a"), bytes.fromhex("ffd8ff"), b"RIFF", b"GIF87a", b"GIF89a")
MAX_IMAGE_BYTES = 8 * 1024 * 1024
_HOST_SLOTS = {}
_HOST_SLOTS_LOCK = Lock()
_HOST_NEXT_REQUEST = {}
# Raw GitHub returned 429 during a 147-image verification burst. Serialize
# this host and pace requests; all workers respect a shared Retry-After.
_HOST_MIN_INTERVAL = {"raw.githubusercontent.com": 0.6}



def host_slot(host):
    with _HOST_SLOTS_LOCK:
        if host not in _HOST_SLOTS:
            _HOST_SLOTS[host] = BoundedSemaphore(1 if host in {
                "upload.wikimedia.org", "thumb.wikimedia.org", "raw.githubusercontent.com"} else 2)
        return _HOST_SLOTS[host]


def wait_for_host(host):
    if host not in _HOST_MIN_INTERVAL:
        return
    while True:
        with _HOST_SLOTS_LOCK:
            now = time.monotonic()
            delay = _HOST_NEXT_REQUEST.get(host, 0) - now
            if delay <= 0:
                _HOST_NEXT_REQUEST[host] = now + _HOST_MIN_INTERVAL.get(host, 0)
                return
        time.sleep(delay)


def defer_host(host, seconds):
    with _HOST_SLOTS_LOCK:
        _HOST_NEXT_REQUEST[host] = max(_HOST_NEXT_REQUEST.get(host, 0),
                                       time.monotonic() + seconds)


def retry_delay(headers, attempt):
    retry_after = headers.get("Retry-After") if headers else None
    if retry_after:
        try:
            return max(0.0, float(retry_after)) + random.uniform(0.0, 0.5)
        except (TypeError, ValueError):
            try:
                date = parsedate_to_datetime(retry_after)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                return max(0.0, (date - datetime.now(timezone.utc)).total_seconds()) + random.uniform(0.0, 0.5)
            except (TypeError, ValueError, OverflowError):
                pass
    return random.uniform(0.5, 1.0) * min(2 ** (attempt + 1), 8)


def check_url(url, timeout=10, retries=4, decode_image=None):
    """Verify the exact published URL; never silently accept a fallback URL.

    Retry only transient 429/5xx errors. Permanent HTTP failures and invalid
    image bytes remain hard failures with actionable HTTP status evidence.
    """
    def fail(reason, status=None):
        result = {"url": url, "ok": False, "reason": reason}
        if status is not None:
            result["http_status"] = status
        return result

    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return fail("non_https_or_credentials")

    transient = {408, 425, 429, 500, 502, 503, 504}
    host = parsed.hostname.lower()
    slot = host_slot(host)
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            url,
            headers={"User-Agent": AUDIT_AGENT, "Accept": "image/*"},
        )
        try:
            with slot:
                wait_for_host(host)
                with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as response:
                    final = urlsplit(response.geturl())
                    if final.scheme != "https" or final.username or final.password:
                        return fail("unsafe_redirect")
                    mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
                    if decode_image:
                        data = response.read(MAX_IMAGE_BYTES + 1)
                        if len(data) > MAX_IMAGE_BYTES:
                            return {**fail("image_too_large", response.status),
                                    "content_type": mime, "final_url": response.geturl()}
                        sample = data[:512]
                    else:
                        data = None
                        sample = response.read(512)
                    gateway_error = sample.strip().lower()
                    if gateway_error in {b"error code: 502", b"error code: 503", b"error code: 504"}:
                        if attempt < retries:
                            time.sleep(retry_delay(response.headers, attempt))
                            continue
                        return {
                            **fail("upstream_gateway_error", response.status),
                            "content_type": mime,
                            "final_url": response.geturl(),
                            "retryable": True,
                        }
                    if mime not in IMAGE_TYPES:
                        return {
                            **fail("not_image_content_type", response.status),
                            "content_type": mime,
                            "final_url": response.geturl(),
                        }
                    signature = sample.lstrip().lower()
                    valid = (sample.startswith(SIGNATURES[:2]) or
                             (sample.startswith(b"RIFF") and sample[8:12] == b"WEBP") or
                             sample.startswith(SIGNATURES[3:]) or
                             (mime == "image/svg+xml" and (b"<svg" in signature or b"<?xml" in signature)))
                    if not valid:
                        return {
                            **fail("not_image_bytes", response.status),
                            "content_type": mime,
                            "final_url": response.geturl(),
                        }
                    if decode_image:
                        try:
                            decode_image(data, mime)
                        except (ValueError, ET.ParseError) as exc:
                            return {**fail("image_decode_failed", response.status),
                                    "detail": f"{type(exc).__name__}: {exc}",
                                    "content_type": mime, "final_url": response.geturl()}
                    return {"url": url, "ok": True, "http_status": response.status, "content_type": mime}
        except urllib.error.HTTPError as exc:
            is_wikimedia = parsed.hostname.lower() in {
                "upload.wikimedia.org", "thumb.wikimedia.org"}
            if (exc.code in transient or (is_wikimedia and exc.code == 403)) and attempt < retries:
                delay = retry_delay(exc.headers, attempt)
                if exc.code == 429 and host in _HOST_MIN_INTERVAL:
                    # Do not keep hammering a rate-limited provider from other
                    # workers. Honour Retry-After and back off even without it.
                    delay = max(delay, min(8 * (2 ** attempt), 90))
                    # An excessive server-requested wait cannot fit the CI
                    # budget. Fail closed as unverified, not as a valid logo.
                    if delay > 120:
                        return {**fail("rate_limited", exc.code), "retryable": True}
                    defer_host(host, delay)
                else:
                    time.sleep(delay)
                continue
            if exc.code == 429:
                return {**fail("rate_limited", exc.code), "retryable": True}
            if exc.code in transient:
                return {**fail("upstream_transient_error", exc.code), "retryable": True}
            return fail("http_error", exc.code)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            if attempt < retries:
                time.sleep(retry_delay(None, attempt))
                continue
            return {**fail("network_error"), "detail": f"{type(exc).__name__}: {exc}",
                    "retryable": True}
    raise AssertionError("unreachable retry state")


def audit_urls(urls, workers=12, decode_image=None, retry_passes=2, retry_pause=20):
    """Retry only inconclusive endpoints after the entire first pass.

    Upstream 5xx responses may persist for all immediate per-URL retries,
    then recover. A bounded second sweep requests the exact same URL and
    fully verifies it again. Permanent failures never become successes,
    and exhausted transient failures remain release blockers.
    """
    pending = sorted(set(urls))
    results = {}
    recovered = set()
    for attempt in range(retry_passes + 1):
        if not pending:
            break
        if attempt:
            time.sleep(retry_pause * attempt)
        with ThreadPoolExecutor(max_workers=max(1, min(workers, 24))) as pool:
            jobs = {pool.submit(check_url, url, decode_image=decode_image): url for url in pending}
            for job in as_completed(jobs):
                url = jobs[job]
                result = job.result()
                if result["ok"] and attempt:
                    recovered.add(url)
                results[url] = result
        # A terminal Retry-After/429 decision is intentionally not retried
        # by this sweep: it may represent a cooldown beyond the CI budget.
        pending = [url for url in pending if not results[url]["ok"]
                   and results[url].get("retryable")
                   and results[url].get("reason") in {
                       "upstream_transient_error", "upstream_gateway_error", "network_error"
                   }]
    if recovered:
        print(f"Recovered {len(recovered)} transient logo failures by exact-URL revalidation", flush=True)
    return [results[url] for url in sorted(results)]


def collect(directory, layout="source"):
    if layout not in {"source", "pages"}:
        raise ValueError(f"unknown XMLTV layout: {layout}")
    usage = {}
    missing = []
    for stem, product in PRODUCTS.items():
        path = directory / ((stem if layout == "source" else product) + ".xml.gz")
        if not path.is_file():
            if stem not in OPTIONAL:
                missing.append({"product": product, "reason": "missing_feed"})
            continue
        with gzip.open(path, "rb") as handle:
            root = ET.parse(handle).getroot()
        for ch in root.findall("channel"):
            urls = [(icon.get("src") or "").strip() for icon in ch.findall("icon")]
            urls = [url for url in urls if url]
            if not urls:
                missing.append({"product": product, "channel": ch.get("id"), "reason": "missing_logo"})
            for url in urls:
                usage.setdefault(url, []).append({"product": product, "channel": ch.get("id")})
    return usage, missing


def main(decode_image=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, default=Path("epg"))
    parser.add_argument("--layout", choices=("source", "pages"), default="source")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--overrides", type=Path, help="Audit every configured replacement asset separately")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--gap-csv", type=Path, help="Write exact channel/product logo gaps for repair")
    parser.add_argument(
        "--usa-logo-debt",
        type=Path,
        help="Document historical USA logo counts without exempting missing or broken logos",
    )
    parser.add_argument("--allow-logo-gaps", action="store_true", help="Report unavailable images as warnings; retain missing-feed and unsafe-URL failures")
    args = parser.parse_args()
    if args.overrides:
        overrides = json.loads(args.overrides.read_text(encoding="utf-8"))
        if not isinstance(overrides, dict) or not overrides:
            raise ValueError("logo overrides must be a nonempty object")
        usage, missing = {}, []
        for cid, url in overrides.items():
            if not isinstance(url, str) or not url.strip():
                raise ValueError(f"{cid}: empty/non-string logo override")
            usage.setdefault(url, []).append({"channel": cid})
    else:
        usage, missing = collect(args.directory, args.layout)
    checks = [{**check, "channels": usage[check["url"]]}
              for check in audit_urls(usage, args.workers, decode_image)
              if not check["ok"]]
    # Stable output is diffable across runs and groups repeated upstream faults.
    checks.sort(key=lambda item: (item["reason"], item["url"]))
    reasons = {}
    for check in checks:
        key = str(check.get("http_status") or check["reason"])
        reasons[key] = reasons.get(key, 0) + 1
    limits = load_usa_logo_debt(args.usa_logo_debt)
    if args.overrides and limits:
        raise ValueError("USA logo debt is not allowed for the mandatory replacement asset gate")
    # Keep historical counts as diagnostics only; every missing or broken logo
    # remains a release blocker regardless of the recorded baseline.
    debt_channels = {product: set() for product in limits}
    hard_missing = list(missing)
    for item in missing:
        if item.get("product") in limits and item.get("reason") == "missing_logo":
            debt_channels[item["product"]].add(item.get("channel"))
    hard_failures = []
    documented_failures = []
    unverified_failures = []
    for check in checks:
        if check.get("retryable"):
            unverified_failures.append(check)
            continue
        products = {item.get("product") for item in check["channels"]}
        if limits and products <= set(limits):
            documented_failures.append(check)
            for channel in check["channels"]:
                debt_channels[channel["product"]].add(channel.get("channel"))
        hard_failures.append(check)
    if args.allow_logo_gaps:
        hard_missing = [item for item in hard_missing
                        if item.get("reason") not in {"missing_logo", "usa_logo_debt_increased"}]
        hard_failures = [item for item in checks
                         if item["reason"] in {"non_https_or_credentials", "unsafe_redirect"}]
    report = {"logo_policy": "advisory" if args.allow_logo_gaps else "strict", "scope": "overrides" if args.overrides else "published_products",
              "products": 0 if args.overrides else len(PRODUCTS),
              "unique_urls_checked": len(usage),
              "missing": missing, "failed_urls": checks,
              "failure_counts": dict(sorted(reasons.items())),
              "documented_usa_logo_debt": {
                  "missing": [item for item in missing if item.get("product") in limits],
                  "failed_urls": documented_failures,
                  "affected_channels": {product: len(channels) for product, channels in debt_channels.items()},
                  "historical_ceilings": limits,
                  "above_historical_ceiling": {
                      product: len(channels) > limits[product]
                      for product, channels in debt_channels.items()
                  },
              },
              "release_blockers": {"missing": hard_missing, "failed_urls": hard_failures,
                                   "unverified_urls": unverified_failures},
              "status": "failed" if hard_missing or hard_failures else
              "inconclusive" if unverified_failures else
              "passed_with_logo_warnings" if args.allow_logo_gaps and (missing or checks) else "passed"}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.gap_csv:
        rows = [{"product": item.get("product", ""), "channel": item.get("channel", ""),
                 "reason": item["reason"], "url": ""} for item in missing]
        for failure in checks:
            for item in failure["channels"]:
                rows.append({"product": item.get("product", ""), "channel": item.get("channel", ""),
                             "reason": str(failure.get("http_status") or failure["reason"]),
                             "url": failure["url"]})
        rows.sort(key=lambda item: (item["product"], item["channel"], item["reason"], item["url"]))
        args.gap_csv.parent.mkdir(parents=True, exist_ok=True)
        with args.gap_csv.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=("product", "channel", "reason", "url"))
            writer.writeheader()
            writer.writerows(rows)
    print(f"Logo audit: checked={len(usage)} missing={len(missing)} invalid={len(checks)} "
          f"unverified={len(unverified_failures)} status={report['status']}")
    for check in checks:
        print("Failed logo: " + json.dumps(check, ensure_ascii=True))
    if hard_missing or hard_failures:
        raise SystemExit(1)
    if unverified_failures:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
