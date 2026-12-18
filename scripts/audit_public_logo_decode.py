#!/usr/bin/env python3
"""Full image decoding adapter for the independent public logo audit."""
import io
import re
import xml.etree.ElementTree as ET

import audit_logo_reachability as audit

MAX_FRAMES = 100
MAX_TOTAL_PIXELS = 32_000_000
RASTER_FORMATS = {
    "image/png": "PNG",
    "image/jpeg": "JPEG",
    "image/webp": "WEBP",
    "image/gif": "GIF",
}


class ImageDecodeError(ValueError):
    """Image bytes could not be completely decoded as a supported format."""


def decode_image(data, mime):
    if mime == "image/svg+xml":
        if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.IGNORECASE):
            raise ValueError("SVG document types and entities are not supported")
        root = ET.fromstring(data)
        if root.tag != "{http://www.w3.org/2000/svg}svg":
            raise ImageDecodeError("not an SVG document")
        return

    expected_format = RASTER_FORMATS.get(mime)
    if expected_format is None:
        raise ImageDecodeError(f"unsupported image content type: {mime}")

    from PIL import Image, ImageFile

    Image.MAX_IMAGE_PIXELS = 16_000_000
    ImageFile.LOAD_TRUNCATED_IMAGES = False
    try:
        with Image.open(io.BytesIO(data)) as image:
            # Samsung's logo CDN serves valid JPEGs with an image/png header.
            if image.format != expected_format and not (
                mime == "image/png" and image.format == "JPEG"
            ):
                raise ImageDecodeError(
                    f"declared {mime} but decoded {image.format}")
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            frames = getattr(image, "n_frames", 1)
            if frames > MAX_FRAMES or frames * image.width * image.height > MAX_TOTAL_PIXELS:
                raise ImageDecodeError("image frame or pixel budget exceeded")
            for frame in range(frames):
                image.seek(frame)
                image.load()
    except ImageDecodeError:
        raise
    except (OSError, EOFError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageDecodeError(f"invalid raster image: {exc}") from exc


if __name__ == "__main__":
    audit.main(decode_image=decode_image)
