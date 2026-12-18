import io
import sys
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit_public_logo_decode import ImageDecodeError, decode_image


def raster_bytes(image_format):
    stream = io.BytesIO()
    Image.new("RGB", (4, 3), (30, 80, 120)).save(stream, format=image_format)
    return stream.getvalue()


class PublicLogoDecodeTests(unittest.TestCase):
    def test_decodes_supported_raster_formats(self):
        for image_format, mime in (
            ("PNG", "image/png"),
            ("JPEG", "image/jpeg"),
            ("WEBP", "image/webp"),
            ("GIF", "image/gif"),
        ):
            with self.subTest(image_format=image_format):
                decode_image(raster_bytes(image_format), mime)

    def test_decodes_svg_document(self):
        decode_image(
            b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>',
            "image/svg+xml",
        )

    def test_rejects_non_svg_xml(self):
        with self.assertRaisesRegex(ImageDecodeError, "not an SVG"):
            decode_image(b'<html xmlns="http://www.w3.org/1999/xhtml"/>', "image/svg+xml")

    def test_rejects_svg_dtd_and_entities(self):
        payload = (
            b'<!DOCTYPE svg [<!ENTITY x "x">]>'
            b'<svg xmlns="http://www.w3.org/2000/svg">&x;</svg>'
        )
        with self.assertRaisesRegex(ValueError, "entities are not supported"):
            decode_image(payload, "image/svg+xml")

    def test_rejects_corrupted_raster_bytes(self):
        corrupted = b"\x89PNG\r\n\x1a\nnot a PNG image"
        with self.assertRaisesRegex(ImageDecodeError, "invalid raster image"):
            decode_image(corrupted, "image/png")

    def test_rejects_empty_raster_file(self):
        with self.assertRaises(ImageDecodeError):
            decode_image(b"", "image/png")

    def test_rejects_html_with_image_content_type_at_response_gate(self):
        from unittest.mock import patch
        from audit_logo_reachability import check_url

        class FakeResponse:
            status = 200
            headers = {"Content-Type": "image/png"}
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def geturl(self): return "https://assets.example/logo.png"
            def read(self, length): return b"<html>not an image</html>"

        with patch("urllib.request.urlopen", return_value=FakeResponse()) as opened:
            result = check_url(
                "https://assets.example/logo.png", decode_image=decode_image)
        opened.assert_called_once()
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "not_image_bytes")

    def test_rejects_jpeg_bytes_served_with_png_content_type(self):
        from unittest.mock import patch
        from audit_logo_reachability import check_url

        class FakeResponse:
            status = 200
            headers = {"Content-Type": "image/png"}
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def geturl(self): return "https://assets.example/logo.png"
            def read(self, length): return raster_bytes("JPEG")[:length]

        with patch("urllib.request.urlopen", return_value=FakeResponse()):
            result = check_url("https://assets.example/logo.png", decode_image=decode_image)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "image_decode_failed")
        self.assertIn("declared image/png but decoded JPEG", result["detail"])
        self.assertEqual(result["content_type"], "image/png")

    def test_rejects_corrupted_jpeg_served_as_png(self):
        with self.assertRaises(ImageDecodeError):
            decode_image(raster_bytes("JPEG")[:20], "image/png")

    def test_rejects_other_content_type_format_mismatches(self):
        with self.assertRaisesRegex(ImageDecodeError, "declared image/jpeg"):
            decode_image(raster_bytes("PNG"), "image/jpeg")


if __name__ == "__main__":
    unittest.main()
