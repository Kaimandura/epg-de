"""Offline contract tests for the HTTPS logo response gate."""
import io
import base64
import urllib.error
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit_logo_reachability import check_url
from audit_public_logo_decode import ImageDecodeError, decode_image


class FakeResponse:
    status = 200
    def __init__(self, data, url="https://assets.example.org/logo.png",
                 content_type="image/png"):
        self.data = data
        self.url = url
        self.headers = {"Content-Type": content_type}
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def geturl(self): return self.url
    def read(self, length): return self.data[:length]


class LogoReachabilityTests(unittest.TestCase):
    def test_http_and_userinfo_refused_without_network(self):
        with patch("urllib.request.urlopen") as opened:
            self.assertFalse(check_url("http://assets.example.org/logo.png")["ok"])
            self.assertFalse(check_url("https://user:pass@assets.example.org/logo.png")["ok"])
            opened.assert_not_called()

    def test_real_png_signature_accepted(self):
        with patch("urllib.request.urlopen", return_value=FakeResponse(
            b"\x89PNG\r\n\x1a\n" + bytes(64))):
            self.assertTrue(check_url("https://assets.example.org/logo.png")["ok"])

    def test_full_decode_rejects_jpeg_bytes_declared_as_png(self):
        jpeg = base64.b64decode(
            "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////"
            "2wBDAf//////////////////////////////////////////////////////////////////////////////////////"
            "wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAf/xAAUEAEAAAAAAAAAAAAAAAAAAAAA"
            "/9oADAMBAAIRAxEAPwD/2Q==")
        with self.assertRaisesRegex(
                ImageDecodeError, "declared image/png but decoded JPEG"):
            decode_image(jpeg, "image/png")

    def test_full_decode_rejects_damaged_raster_data(self):
        with self.assertRaisesRegex(ImageDecodeError, "invalid raster image"):
            decode_image(b"\x89PNG\r\n\x1a\ntruncated", "image/png")

    def test_full_decode_uses_the_same_complete_response_body(self):
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z"
            "4QAAAABJRU5ErkJggg==")
        decoded = []
        response = FakeResponse(png)
        with patch("urllib.request.urlopen", return_value=response):
            result = check_url(
                "https://assets.example.org/logo.png",
                decode_image=lambda data, mime: decoded.append((data, mime)))
        self.assertTrue(result["ok"])
        self.assertEqual(decoded, [(png, "image/png")])

    def test_fake_html_rejected_even_with_image_header(self):
        with patch("urllib.request.urlopen", return_value=FakeResponse(
            b"<html>not image</html>", url="https://cdn.example.org/failure",
            content_type="text/html")):
            result = check_url("https://assets.example.org/logo.png")
        self.assertFalse(result["ok"])
        self.assertEqual(result["content_type"], "text/html")
        self.assertEqual(result["final_url"], "https://cdn.example.org/failure")

    def test_gateway_error_disguised_as_http_200_is_retried_and_image_verified(self):
        url = "https://assets.example.org/logo.png"
        gateway_error = FakeResponse(
            b"error code: 502\n", content_type="text/plain")
        png = FakeResponse(b"\x89PNG\r\n\x1a\n" + bytes(64))
        with patch("urllib.request.urlopen", side_effect=[gateway_error, png]) as opened, \
                patch("time.sleep") as sleep:
            result = check_url(url)
        self.assertTrue(result["ok"])
        self.assertEqual(opened.call_count, 2)
        sleep.assert_called_once_with(2)

    def test_persistent_gateway_error_is_reported_with_response_details(self):
        url = "https://assets.example.org/logo.png"
        response = FakeResponse(
            b"error code: 502\n", url="https://cdn.example.org/error",
            content_type="text/plain")
        with patch("urllib.request.urlopen", return_value=response), \
                patch("time.sleep"):
            result = check_url(url, retries=0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "upstream_gateway_error")
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["content_type"], "text/plain")
        self.assertEqual(result["final_url"], "https://cdn.example.org/error")

    def test_rate_limited_image_is_retried_then_validated(self):
        url = "https://assets.example.org/logo.png"
        limited = urllib.error.HTTPError(url, 429, "Rate limited", {}, io.BytesIO())
        png = FakeResponse(b"\x89PNG\r\n\x1a\n" + bytes(64))
        with patch("urllib.request.urlopen", side_effect=[limited, png]) as opened, \
                patch("time.sleep") as sleep:
            result = check_url(url)
        self.assertTrue(result["ok"])
        self.assertEqual(opened.call_count, 2)
        sleep.assert_called_once()

    def test_rate_limit_honors_numeric_retry_after(self):
        url = "https://assets.example.org/logo.png"
        limited = urllib.error.HTTPError(url, 429, "Rate limited",
                                         {"Retry-After": "12"}, io.BytesIO())
        png = FakeResponse(bytes.fromhex("89504e470d0a1a0a") + bytes(64))
        with patch("urllib.request.urlopen", side_effect=[limited, png]), \
                patch("time.sleep") as sleep:
            result = check_url(url)
        self.assertTrue(result["ok"])
        sleep.assert_called_once_with(12.0)

    def test_wikimedia_403_retried_but_never_silenced(self):
        url = "https://upload.wikimedia.org/wikipedia/commons/ab.png"
        blocked = urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO())
        with patch("urllib.request.urlopen", side_effect=blocked) as opened, \
                patch("time.sleep") as sleep:
            result = check_url(url, retries=2)
        self.assertEqual(result["http_status"], 403)
        self.assertEqual(result["reason"], "http_error")
        self.assertFalse(result["ok"])
        self.assertEqual(opened.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_permanent_failure_includes_real_http_status(self):
        url = "https://assets.example.org/deleted-logo.png"
        missing = urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO())
        with patch("urllib.request.urlopen", side_effect=missing) as opened, \
                patch("time.sleep") as sleep:
            result = check_url(url)
        self.assertEqual(result["reason"], "http_error")
        self.assertEqual(result["http_status"], 404)
        self.assertFalse(result["ok"])
        opened.assert_called_once()
        sleep.assert_not_called()

    def test_downgrade_redirect_refused(self):
        with patch("urllib.request.urlopen", return_value=FakeResponse(
            b"\x89PNG\r\n\x1a\n", url="http://assets.example.org/logo.png")):
            self.assertEqual(check_url("https://assets.example.org/logo.png")["reason"],
                             "unsafe_redirect")


if __name__ == "__main__":
    unittest.main()
