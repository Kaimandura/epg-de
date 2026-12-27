"""Offline contract tests for the HTTPS logo response gate."""
import gzip
import io
import json
import sys
import tempfile
import urllib.error
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import audit_logo_reachability as audit
from audit_logo_reachability import check_url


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
                patch("time.sleep") as sleep, patch("random.uniform", return_value=1):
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
                patch("time.sleep") as sleep, patch("random.uniform", return_value=0):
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
                patch("time.sleep") as sleep, patch("random.uniform", return_value=0):
            result = check_url(url)
        self.assertTrue(result["ok"])
        sleep.assert_called_once_with(12.0)

    def test_persistent_rate_limit_is_retryable_not_a_permanent_logo_failure(self):
        url = "https://assets.example.org/logo.png"
        limited = urllib.error.HTTPError(url, 429, "Rate limited", {}, io.BytesIO())
        with patch("urllib.request.urlopen", side_effect=limited), \
                patch("time.sleep"), patch("random.uniform", return_value=0):
            result = check_url(url, retries=0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "rate_limited")
        self.assertTrue(result["retryable"])

    def test_full_decode_uses_the_same_single_response_body(self):
        url = "https://assets.example.org/logo.png"
        body = b"\x89PNG\r\n\x1a\n" + bytes(1024)
        response = FakeResponse(body)
        decoded = []
        with patch("urllib.request.urlopen", return_value=response) as opened:
            result = check_url(url, decode_image=lambda data, mime: decoded.append((data, mime)))
        self.assertTrue(result["ok"])
        opened.assert_called_once()
        self.assertEqual(decoded, [(body, "image/png")])

    def test_late_exact_url_retry_recovers_only_transient_endpoint(self):
        failed = "https://assets.example.org/unavailable.png"
        good = "https://assets.example.org/good.png"
        permanent = "https://assets.example.org/missing.png"
        rate_limited = "https://assets.example.org/limited.png"
        calls = {}
        decoder = lambda data, mime: None
        def probe(url, decode_image=None):
            self.assertIs(decode_image, decoder)
            calls[url] = calls.get(url, 0) + 1
            if url == failed and calls[url] == 1:
                return {"url": url, "ok": False, "reason": "upstream_transient_error",
                        "http_status": 503, "retryable": True}
            if url == permanent:
                return {"url": url, "ok": False, "reason": "http_error", "http_status": 404}
            if url == rate_limited:
                return {"url": url, "ok": False, "reason": "rate_limited",
                        "http_status": 429, "retryable": True}
            return {"url": url, "ok": True, "http_status": 200}
        with patch.object(audit, "check_url", side_effect=probe), patch.object(audit.time, "sleep") as pause:
            results = {r["url"]: r for r in audit.audit_urls(
                [failed, good, good, permanent, rate_limited], workers=1, decode_image=decoder)}
        self.assertEqual(calls, {failed: 2, good: 1, permanent: 1, rate_limited: 1})
        self.assertTrue(results[failed]["ok"])
        self.assertFalse(results[permanent]["ok"])
        self.assertFalse(results[rate_limited]["ok"])
        pause.assert_called_once_with(20)

    def test_late_retry_exhausted_stays_unverified(self):
        url = "https://assets.example.org/unavailable.png"
        error = {"url": url, "ok": False, "reason": "upstream_transient_error",
                 "http_status": 503, "retryable": True}
        with patch.object(audit, "check_url", return_value=error) as probe, patch.object(audit.time, "sleep"):
            self.assertEqual(audit.audit_urls([url]), [error])
        self.assertEqual(probe.call_count, 3)

    def test_duplicate_logo_urls_are_downloaded_and_decoded_once_per_audit(self):
        url = "https://assets.example.org/logo.png"
        xml = (f'<tv><channel id="one"><icon src="{url}"/></channel>'
               f'<channel id="two"><icon src="{url}"/></channel></tv>').encode()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with gzip.open(directory / "de.xml.gz", "wb") as stream:
                stream.write(xml)
            report = directory / "report.json"
            argv = ["audit_logo_reachability.py", "--directory", str(directory),
                    "--report", str(report)]
            response = FakeResponse(b"\x89PNG\r\n\x1a\n" + bytes(64))
            decoded = []
            with patch.object(audit, "PRODUCTS", {"de": "DE-MASTER"}), \
                    patch.object(audit, "OPTIONAL", set()), \
                    patch.object(sys, "argv", argv), \
                    patch("urllib.request.urlopen", return_value=response) as opened:
                audit.main(decode_image=lambda data, mime: decoded.append((data, mime)))
            opened.assert_called_once()
            self.assertEqual(len(decoded), 1)
            self.assertEqual(json.loads(report.read_text())["unique_urls_checked"], 1)

    def test_retryable_failure_remains_unverified_with_advisory_gaps(self):
        url = "https://assets.example.org/logo.png"
        xml = f'<tv><channel id="one"><icon src="{url}"/></channel></tv>'.encode()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with gzip.open(directory / "de.xml.gz", "wb") as stream:
                stream.write(xml)
            report = directory / "report.json"
            argv = ["audit_logo_reachability.py", "--directory", str(directory),
                    "--report", str(report), "--allow-logo-gaps"]
            limited = {"url": url, "ok": False, "reason": "rate_limited",
                       "http_status": 429, "retryable": True}
            with patch.object(audit, "PRODUCTS", {"de": "DE-MASTER"}), \
                    patch.object(audit, "OPTIONAL", set()), \
                    patch.object(audit, "check_url", return_value=limited), \
                    patch.object(sys, "argv", argv), self.assertRaises(SystemExit) as exc:
                audit.main()
            self.assertEqual(exc.exception.code, 2)
            result = json.loads(report.read_text())
            self.assertEqual(result["status"], "inconclusive")
            self.assertEqual(result["release_blockers"]["unverified_urls"][0]["reason"],
                             "rate_limited")
            self.assertEqual(
                result["documented_usa_logo_debt"]["affected_channels"], {})

    def test_wikimedia_403_retried_but_never_silenced(self):
        url = "https://upload.wikimedia.org/wikipedia/commons/ab.png"
        blocked = urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO())
        with patch("urllib.request.urlopen", side_effect=blocked) as opened, \
                patch("time.sleep") as sleep, patch("random.uniform", return_value=0):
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
