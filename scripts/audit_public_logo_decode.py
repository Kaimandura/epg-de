"""Strict public logo audit with bounded complete image downloads."""
import io
import ssl
import urllib.request
from urllib.parse import urlsplit
from PIL import Image, ImageFile
from defusedxml.ElementTree import fromstring
import audit_logo_reachability as audit

MAX_BYTES = 8 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 16_000_000
ImageFile.LOAD_TRUNCATED_IMAGES = False

def decode(data, mime):
    if mime == "image/svg+xml":
        root = fromstring(data)
        if root.tag != "{http://www.w3.org/2000/svg}svg":
            raise ValueError("not an SVG document")
        return
    with Image.open(io.BytesIO(data)) as img:
        if img.format not in {"PNG", "JPEG", "GIF", "WEBP"}:
            raise ValueError("unsupported raster format")
        img.verify()
    with Image.open(io.BytesIO(data)) as img:
        frames = getattr(img, "n_frames", 1)
        if frames > 100 or frames * img.width * img.height > 32_000_000:
            raise ValueError("image frame budget exceeded")
        for frame in range(frames):
            img.seek(frame)
            img.load()

def check_url(url, timeout=10, retries=2):
    result = audit_original(url, timeout, retries)
    if not result["ok"] and result.get("reason") != "not_image_content_type":
        return result
    try:
        req = urllib.request.Request(url, headers={"User-Agent": audit.AUDIT_AGENT, "Accept": "image/*"})
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as response:
            final = urlsplit(response.geturl())
            if final.scheme != "https" or final.username or final.password:
                raise ValueError("unsafe redirect")
            mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            data = response.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("image byte budget exceeded")
            if mime not in audit.IMAGE_TYPES and mime != "application/octet-stream":
                raise ValueError("unsupported content type")
            decode(data, mime)
            return {"url": url, "ok": True, "content_type": mime}
    except Exception as exc:
        return {"url": url, "ok": False, "reason": "full_decode_failed", "detail": str(exc)}

audit_original = audit.check_url
if __name__ == "__main__":
    audit.check_url = check_url
    audit.main()
