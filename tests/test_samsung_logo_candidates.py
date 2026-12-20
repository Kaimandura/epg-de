import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import audit_samsung_logo_candidates
from audit_samsung_logo_candidates import (
    EXPECTED_SOURCE_DETAIL,
    SamsungRedirectHandler,
    UnsafeSamsungRedirect,
    asset_id_from_url,
    audit_candidates,
    candidate_urls,
    apply_verified_replacements,
    load_failures,
    main,
    probe_url,
)


SOURCE = (
    "https://tvpnlogopeu.samsungcloud.tv/platform/image/sourcelogo/vc/00/02/34/"
    "AT123456789_20260818T045614SQUARE.png"
)
CHANNEL = "SamsungTVPlus.at.AT123456789"


def inputs(directory, failures=None):
    overrides = directory / "overrides.json"
    audit = directory / "audit.json"
    overrides.write_text(json.dumps({CHANNEL: SOURCE}))
    audit.write_text(json.dumps({
        "status": "failed",
        "scope": "overrides",
        "failed_urls": failures if failures is not None else [{
            "url": SOURCE,
            "ok": False,
            "reason": "image_decode_failed",
            "detail": EXPECTED_SOURCE_DETAIL,
            "content_type": "image/png",
            "channels": [{"channel": CHANNEL}],
        }],
    }))
    return audit, overrides


class SamsungLogoCandidateTests(unittest.TestCase):
    def test_extracts_only_traceable_samsung_asset_ids(self):
        self.assertEqual(asset_id_from_url(SOURCE), "AT123456789")
        self.assertIsNone(asset_id_from_url("https://example.org/logo.png"))
        self.assertEqual(asset_id_from_url(SOURCE.replace(".png", ".jpg")), "AT123456789")

    def test_candidates_use_existing_hosts_and_preserve_asset_path(self):
        variants = candidate_urls(SOURCE)
        self.assertEqual(len(variants), 3)
        for candidate in variants:
            self.assertEqual(asset_id_from_url(candidate["url"]), "AT123456789")
        self.assertEqual(
            variants[0]["url"],
            SOURCE.replace(".png", ".jpg"),
        )
        self.assertIn("tvpnlogopus.samsungcloud.tv", variants[1]["url"])

    def test_candidate_probe_requires_real_jpeg_mime_signature_and_decode(self):
        class FakeResponse:
            status = 200
            headers = {"Content-Type": "image/jpeg"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def geturl(self):
                return candidate_urls(SOURCE)[0]["url"]

            def read(self, length):
                stream = io.BytesIO()
                Image.new("RGB", (4, 3), (40, 90, 150)).save(stream, format="JPEG")
                return stream.getvalue()[:length]

        with patch("audit_samsung_logo_candidates.open_samsung_url",
                   return_value=FakeResponse()):
            result = probe_url(candidate_urls(SOURCE)[0]["url"])
        self.assertTrue(result["signature_matches_content_type"])
        self.assertEqual(result["signature"], "image/jpeg")
        self.assertEqual(result["decoded_format"], "JPEG")
        self.assertTrue(result["fully_decoded"])
        self.assertTrue(result["strictly_valid"])
        self.assertEqual(result["final_host"], "tvpnlogopeu.samsungcloud.tv")

    def test_candidate_probe_rejects_mime_signature_mismatch(self):
        class FakeResponse:
            status = 200
            headers = {"Content-Type": "image/png"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def geturl(self):
                return candidate_urls(SOURCE)[0]["url"]

            def read(self, length):
                stream = io.BytesIO()
                Image.new("RGB", (4, 3), (40, 90, 150)).save(stream, format="JPEG")
                return stream.getvalue()[:length]

        with patch("audit_samsung_logo_candidates.open_samsung_url",
                   return_value=FakeResponse()):
            result = probe_url(candidate_urls(SOURCE)[0]["url"])
        self.assertFalse(result["signature_matches_content_type"])
        self.assertEqual(result["signature"], "image/jpeg")
        self.assertEqual(result["decoded_format"], "JPEG")
        self.assertTrue(result["fully_decoded"])
        self.assertFalse(result["strictly_valid"])

    def test_candidate_probe_rejects_redirect_outside_samsung_without_reading_body(self):
        class FakeResponse:
            status = 200
            headers = {"Content-Type": "image/jpeg"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def geturl(self):
                return "https://proxy.example/logo.jpg"

            def read(self, length):
                raise AssertionError("must not read an untrusted redirect response")

        with patch("audit_samsung_logo_candidates.open_samsung_url",
                   side_effect=UnsafeSamsungRedirect("https://proxy.example/logo.jpg")):
            result = probe_url(candidate_urls(SOURCE)[0]["url"])
        self.assertEqual(result["reason"], "unsafe_or_non_samsung_redirect")
        self.assertEqual(result["final_host"], "proxy.example")

    def test_candidate_probe_rejects_redirect_to_another_samsung_asset(self):
        class FakeResponse:
            status = 200
            headers = {"Content-Type": "image/jpeg"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def geturl(self):
                return SOURCE.replace("AT123456789", "AT987654321").replace(
                    ".png", ".jpg")

            def read(self, length):
                raise AssertionError("must not read a different Samsung asset")

        with patch("audit_samsung_logo_candidates.open_samsung_url",
                   return_value=FakeResponse()):
            result = probe_url(candidate_urls(SOURCE)[0]["url"])
        self.assertEqual(result["reason"], "redirect_changed_samsung_asset_id")
        self.assertFalse(result["strictly_valid"])
        self.assertFalse(result["final_asset_id_matches_requested"])

    def test_candidate_requests_disable_configured_proxies(self):
        class FakeOpener:
            def open(self, request, timeout):
                return request, timeout

        with patch.object(audit_samsung_logo_candidates.urllib.request,
                          "build_opener", return_value=FakeOpener()) as build:
            result = audit_samsung_logo_candidates.open_samsung_url("request", 3)
        self.assertEqual(result, ("request", 3))
        proxy_handlers = [
            handler for handler in build.call_args.args
            if isinstance(handler, audit_samsung_logo_candidates.urllib.request.ProxyHandler)
        ]
        self.assertEqual(len(proxy_handlers), 1)
        self.assertEqual(proxy_handlers[0].proxies, {})

    def test_redirect_handler_blocks_non_samsung_destinations(self):
        with self.assertRaises(UnsafeSamsungRedirect):
            SamsungRedirectHandler().redirect_request(
                None, None, 302, "Found", {}, "https://proxy.example/logo.jpg")

    def test_requires_exact_audit_failure_and_channel_asset_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit, overrides = inputs(Path(tmp), [{
                "url": SOURCE,
                "reason": "image_decode_failed",
                "detail": "ImageDecodeError: invalid raster image",
                "content_type": "image/png",
                "channels": [{"channel": CHANNEL}],
            }])
            with self.assertRaisesRegex(ValueError, "unexpected source audit failure"):
                load_failures(audit, overrides)

            audit, overrides = inputs(Path(tmp), [{
                "url": SOURCE,
                "reason": "image_decode_failed",
                "detail": EXPECTED_SOURCE_DETAIL,
                "content_type": "image/png",
                "channels": [{"channel": "SamsungTVPlus.at.OTHER"}],
            }])
            with self.assertRaisesRegex(ValueError, "does not match"):
                load_failures(audit, overrides)

    def test_emits_verified_candidate_with_same_channel_asset_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            audit, overrides = inputs(directory)

            def valid_probe(url, timeout):
                return {
                    "url": url,
                    "status": 200,
                    "final_url": url,
                    "final_host": "tvpnlogopeu.samsungcloud.tv",
                    "content_type": "image/jpeg",
                    "signature_matches_content_type": True,
                    "decoded_format": "JPEG",
                    "fully_decoded": True,
                    "strictly_valid": True,
                    "reason": None,
                }

            output = directory / "candidates.json"
            result = audit_candidates(audit, overrides, output, probe=valid_probe)
            self.assertEqual(result["status"], "passed")
            self.assertEqual(result["unresolved_channels"], 0)
            self.assertEqual(
                result["verified_replacements"][0]["replacement_url"],
                SOURCE.replace(".png", ".jpg"),
            )
            self.assertEqual(json.loads(output.read_text()), result)

    def test_unverified_channels_are_written_and_return_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            audit, overrides = inputs(directory)
            output = directory / "candidates.json"

            def invalid_probe(url, timeout):
                return {
                    "url": url,
                    "status": 404,
                    "final_url": url,
                    "final_host": "tvpnlogopeu.samsungcloud.tv",
                    "content_type": "image/png",
                    "signature_matches_content_type": False,
                    "decoded_format": None,
                    "fully_decoded": False,
                    "strictly_valid": False,
                    "reason": "http_error",
                }

            result = audit_candidates(audit, overrides, output, probe=invalid_probe)
            self.assertEqual(result["status"], "unresolved")
            self.assertEqual(result["unresolved_channels"], 1)
            self.assertEqual(len(json.loads(output.read_text())["results"]), 1)

    def test_apply_verified_replacements_checks_full_evidence_and_preserves_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            audit, overrides = inputs(directory)
            output = directory / "candidates.json"

            def valid_probe(url, timeout):
                return {
                    "url": url,
                    "status": 200,
                    "final_url": url,
                    "final_host": "tvpnlogopeu.samsungcloud.tv",
                    "content_type": "image/jpeg",
                    "signature": "image/jpeg",
                    "signature_matches_content_type": True,
                    "decoded_format": "JPEG",
                    "fully_decoded": True,
                    "strictly_valid": True,
                    "reason": None,
                }

            report = audit_candidates(audit, overrides, output, probe=valid_probe)
            replacements = apply_verified_replacements(
                overrides, output, probe=valid_probe)
            updated = json.loads(overrides.read_text())
            self.assertEqual(set(updated), {CHANNEL})
            self.assertEqual(
                updated[CHANNEL], report["verified_replacements"][0]["replacement_url"])
            self.assertEqual(replacements[CHANNEL], updated[CHANNEL])

    def test_apply_verified_replacements_reprobes_live_url_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            audit, overrides = inputs(directory)
            output = directory / "candidates.json"

            def valid_probe(url, timeout):
                return {
                    "url": url,
                    "status": 200,
                    "final_url": url,
                    "final_host": "tvpnlogopeu.samsungcloud.tv",
                    "content_type": "image/jpeg",
                    "signature": "image/jpeg",
                    "signature_matches_content_type": True,
                    "decoded_format": "JPEG",
                    "fully_decoded": True,
                    "strictly_valid": True,
                    "reason": None,
                }

            candidate_report = audit_candidates(
                audit, overrides, output, probe=valid_probe)
            before = overrides.read_text()
            with self.assertRaisesRegex(ValueError, "immediate live revalidation"):
                apply_verified_replacements(
                    overrides, output, probe=lambda _url, _timeout: {
                        "url": candidate_report["verified_replacements"][0]["replacement_url"],
                        "status": 404,
                    })
            self.assertEqual(overrides.read_text(), before)

    def test_apply_verified_replacements_rejects_tampered_validation_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            audit, overrides = inputs(directory)
            output = directory / "candidates.json"

            def invalid_probe(url, timeout):
                return {
                    "url": url,
                    "status": 200,
                    "final_url": url,
                    "final_host": "tvpnlogopeu.samsungcloud.tv",
                    "content_type": "image/jpeg",
                    "signature": "image/jpeg",
                    "signature_matches_content_type": False,
                    "decoded_format": "JPEG",
                    "fully_decoded": True,
                    "strictly_valid": True,
                    "reason": None,
                }

            report = audit_candidates(audit, overrides, output, probe=invalid_probe)
            report["status"] = "passed"
            report["results"][0]["candidates"][0]["strictly_valid"] = True
            report["results"][0]["candidates"][0]["verified_for_channel"] = True
            report["results"][0]["replacement"] = {
                "channel_id": CHANNEL,
                "source_url": SOURCE,
                "replacement_url": candidate_urls(SOURCE)[0]["url"],
                "derivation": candidate_urls(SOURCE)[0]["derivation"],
            }
            report["verified_replacements"] = [{
                "channel_id": CHANNEL,
                "source_url": SOURCE,
                "replacement_url": candidate_urls(SOURCE)[0]["url"],
                "derivation": candidate_urls(SOURCE)[0]["derivation"],
            }]
            output.write_text(json.dumps(report))
            before = overrides.read_text()
            with self.assertRaisesRegex(ValueError, "lacks strict live evidence"):
                apply_verified_replacements(overrides, output)
            self.assertEqual(overrides.read_text(), before)

    def test_empty_source_failures_are_not_needed(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            audit, overrides = inputs(directory, failures=[])
            result = audit_candidates(audit, overrides, directory / "report.json")
            self.assertEqual(result["status"], "not_needed")
            self.assertEqual(result["affected_channels"], 0)

    def test_unresolved_candidates_exit_with_failure_code(self):
        with patch.object(sys, "argv", [
            "audit_samsung_logo_candidates.py",
            "--audit-report", "unused.json",
            "--overrides", "unused.json",
            "--report", "unused-out.json",
        ]), patch("audit_samsung_logo_candidates.audit_candidates",
                  return_value={
                      "affected_channels": 1,
                      "verified_replacements": [],
                      "unresolved_channels": 1,
                      "status": "unresolved",
                  }), self.assertRaises(SystemExit) as exc:
            main()
        self.assertEqual(exc.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
