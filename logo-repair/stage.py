"""Repair known Samsung Content-Type errors without changing logo pixels or channel identity."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import json
import re
import sys
import time
import urllib.request
from urllib.parse import urlsplit
sys.path.insert(0, "scripts")
from audit_public_logo_decode import decode_image
from audit_logo_reachability import MAX_IMAGE_BYTES, check_url
from audit_samsung_logo_candidates import open_samsung_url, asset_id_from_url, signature_mime

ROOT = Path("logo-cache/samsung")
CONFIG = Path("logo-repair/source-map.json")

def fetch_one(item):
    channel, url = item
    asset_id = asset_id_from_url(url)
    if not asset_id or urlsplit(url).hostname != "tvpnlogopeu.samsungcloud.tv" or channel.rsplit(".", 1)[-1] != asset_id:
        raise ValueError(f"{channel}: source identity mismatch")
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "EPG-DE-Logo-Repair/1.0", "Accept": "image/*"})
            with open_samsung_url(request, 15) as response:
                if response.status != 200 or response.geturl() != url:
                    raise ValueError(f"{channel}: source URL changed")
                declared = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
                data = response.read(MAX_IMAGE_BYTES + 1)
            if not data or len(data) > MAX_IMAGE_BYTES:
                raise ValueError(f"{channel}: size invalid")
            actual = signature_mime(data)
            if actual not in {"image/jpeg", "image/png"} or declared not in {"image/png", "image/jpeg"}:
                raise ValueError(f"{channel}: unexpected image type {declared}/{actual}")
            decode_image(data, actual)
            # If the CDN has fixed its own header in the meantime, no mirror is needed.
            if actual == declared:
                return channel, {"source": url, "url": url, "sha256": sha256(data).hexdigest(),
                                 "source_mime": declared, "mime": actual, "bytes": len(data)}, None
            if (declared, actual) != ("image/png", "image/jpeg"):
                raise ValueError(f"{channel}: unexpected mismatch")
            digest = sha256(data).hexdigest()
            path = ROOT / (digest + ".jpg")
            return channel, {"source": url, "path": str(path), "sha256": digest,
                             "source_mime": declared, "mime": actual, "bytes": len(data)}, data
        except (OSError, ValueError) as error:
            if attempt == 2:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")

def stage():
    mappings = json.loads(CONFIG.read_text())
    if not isinstance(mappings, dict) or len(mappings) != 110:
        raise ValueError("unexpected repair scope")
    # No output written until the whole batch has verified source identity and full decode.
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(fetch_one, sorted(mappings.items())))
    ROOT.mkdir(parents=True, exist_ok=True)
    records = {}
    for channel, record, data in results:
        if data is not None:
            path = Path(record["path"])
            path.write_bytes(data)
            if sha256(path.read_bytes()).hexdigest() != record["sha256"]:
                raise ValueError(f"{channel}: write integrity mismatch")
        records[channel] = record
    (ROOT / "manifest.json").write_text(json.dumps(records, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(records)} exact source identities; {sum('path' in r for r in records.values())} corrected JPEG files.")

def check_published(repository, commit):
    records = json.loads((ROOT / "manifest.json").read_text())
    def check(item):
        channel, row = item
        url = row.get("url") or f"https://raw.githubusercontent.com/{repository}/{commit}/{row['path']}"
        result = check_url(url, decode_image=decode_image)
        if not result.get("ok") or result.get("content_type") != row["mime"]:
            raise ValueError(f"{channel}: publication MIME/decode check failed: {result}")
        req = urllib.request.Request(url, headers={"User-Agent": "EPG-DE-Logo-Repair/1.0", "Accept": "image/*"})
        with urllib.request.urlopen(req, timeout=15) as response:
            data = response.read(MAX_IMAGE_BYTES + 1)
        if sha256(data).hexdigest() != row["sha256"]:
            raise ValueError(f"{channel}: public byte digest mismatch")
        return channel, {**row, "url": url}
    with ThreadPoolExecutor(max_workers=8) as pool:
        result = dict(pool.map(check, sorted(records.items())))
    Path("logo-repair/verified-public.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"All {len(result)} actual public URLs pass strict full decoding, MIME and SHA256 checks.")

if __name__ == "__main__":
    if len(sys.argv) == 1:
        stage()
    elif len(sys.argv) == 3:
        check_published(sys.argv[1], sys.argv[2])
    else:
        raise SystemExit("stage.py [repository commit]")
