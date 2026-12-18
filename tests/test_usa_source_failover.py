import gzip
import io
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_us_epgs


NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def xmltv_bytes(hours=30, gap_at=None, duplicate=False, invalid=False, stale=False):
    root = ET.Element("tv")
    channel = ET.SubElement(root, "channel", id="verified.us")
    ET.SubElement(channel, "display-name").text = "Verified USA"
    begin = NOW - timedelta(days=5) if stale else NOW - timedelta(hours=1)
    for index in range(hours):
        if gap_at is not None and index == gap_at:
            begin += timedelta(hours=7)
        stop = begin + timedelta(hours=1)
        if invalid and index == 1:
            stop = begin
        node = ET.SubElement(
            root,
            "programme",
            channel="verified.us",
            start=begin.strftime("%Y%m%d%H%M%S %z"),
            stop=stop.strftime("%Y%m%d%H%M%S %z"),
        )
        ET.SubElement(node, "title").text = f"Programme {index}"
        if duplicate and index == 2:
            root.append(ET.fromstring(ET.tostring(node)))
        begin = stop
    data = ET.tostring(root, encoding="utf-8")
    return gzip.compress(data, mtime=0)


class FakeResponse:
    def __init__(self, data):
        self.data = io.BytesIO(data)
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size=-1):
        return self.data.read(size)


class UsaSourceFailoverTests(unittest.TestCase):
    def test_accepts_current_twenty_four_hour_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.xml.gz"
            path.write_bytes(xmltv_bytes())
            build_us_epgs.validate_usa_source_schedule(path, now=NOW)

    def test_rejects_stale_schedule_even_if_it_has_many_programmes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.xml.gz"
            path.write_bytes(xmltv_bytes(hours=80, stale=True))
            with self.assertRaisesRegex(RuntimeError, "no current programmes"):
                build_us_epgs.validate_usa_source_schedule(path, now=NOW)

    def test_rejects_schedule_that_only_begins_after_a_large_current_gap(self):
        root = ET.Element("tv")
        channel = ET.SubElement(root, "channel", id="verified.us")
        ET.SubElement(channel, "display-name").text = "Verified USA"
        begin = NOW + timedelta(hours=12)
        for index in range(36):
            stop = begin + timedelta(hours=1)
            node = ET.SubElement(
                root,
                "programme",
                channel="verified.us",
                start=begin.strftime("%Y%m%d%H%M%S %z"),
                stop=stop.strftime("%Y%m%d%H%M%S %z"),
            )
            ET.SubElement(node, "title").text = f"Programme {index}"
            begin = stop
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.xml.gz"
            path.write_bytes(gzip.compress(ET.tostring(root), mtime=0))
            with self.assertRaisesRegex(RuntimeError, "gaps="):
                build_us_epgs.validate_usa_source_schedule(path, now=NOW)

    def test_rejects_large_gaps_duplicates_and_invalid_intervals(self):
        cases = (
            (xmltv_bytes(hours=40, gap_at=8), "gaps="),
            (xmltv_bytes(duplicate=True), "duplicates="),
            (xmltv_bytes(invalid=True), "invalid programme interval"),
        )
        for data, reason in cases:
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "source.xml.gz"
                path.write_bytes(data)
                with self.assertRaisesRegex(RuntimeError, reason):
                    build_us_epgs.validate_usa_source_schedule(path, now=NOW)

    def test_ignores_channels_outside_their_product_output_window(self):
        root = ET.Element("tv")
        for channel_id, name in (
            ("national.us", "National News"),
            ("local.us", "KABC 7"),
        ):
            channel = ET.SubElement(root, "channel", id=channel_id)
            ET.SubElement(channel, "display-name").text = name
        schedules = (
            ("national.us", NOW - timedelta(hours=1)),
            ("local.us", NOW + timedelta(days=5)),
        )
        for channel_id, begin in schedules:
            for index in range(30):
                stop = begin + timedelta(hours=1)
                programme = ET.SubElement(
                    root,
                    "programme",
                    channel=channel_id,
                    start=begin.strftime("%Y%m%d%H%M%S %z"),
                    stop=stop.strftime("%Y%m%d%H%M%S %z"),
                )
                ET.SubElement(programme, "title").text = f"{channel_id} programme {index}"
                begin = stop
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.xml.gz"
            path.write_bytes(gzip.compress(ET.tostring(root), mtime=0))
            build_us_epgs.validate_usa_source_schedule(
                path,
                now=NOW,
                channel_categories={"national.us": "main", "local.us": "local"},
                future_days={"main": 7, "local": 3},
            )

    def test_download_falls_back_when_primary_schedule_is_inadequate(self):
        responses = [FakeResponse(xmltv_bytes(hours=12)), FakeResponse(xmltv_bytes())]
        with tempfile.TemporaryDirectory() as directory, patch(
            "urllib.request.urlopen", side_effect=responses
        ) as opened:
            selected, _size = build_us_epgs.download_source(
                ["https://primary.example/guide.xml.gz", "https://backup.example/guide.xml.gz"],
                Path(directory) / "selected.xml.gz",
                timeout=1,
                retries=1,
                max_bytes=1024 * 1024,
                validator=lambda path: build_us_epgs.validate_usa_source_schedule(
                    path, now=NOW
                ),
            )
        self.assertEqual(selected, "https://backup.example/guide.xml.gz")
        self.assertEqual(opened.call_count, 2)

    def test_download_falls_back_when_primary_xmltv_is_malformed(self):
        responses = [FakeResponse(b"<tv><channel"), FakeResponse(xmltv_bytes())]
        with tempfile.TemporaryDirectory() as directory, patch(
            "urllib.request.urlopen", side_effect=responses
        ) as opened:
            selected, _size = build_us_epgs.download_source(
                ["https://primary.example/guide.xml.gz", "https://backup.example/guide.xml.gz"],
                Path(directory) / "selected.xml.gz",
                timeout=1,
                retries=1,
                max_bytes=1024 * 1024,
                validator=lambda path: build_us_epgs.validate_usa_source_schedule(
                    path, now=NOW
                ),
            )
        self.assertEqual(selected, "https://backup.example/guide.xml.gz")
        self.assertEqual(opened.call_count, 2)


    def test_failed_download_preserves_existing_verified_source(self):
        previous = xmltv_bytes()
        bad = xmltv_bytes(hours=12)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "selected.xml.gz"
            path.write_bytes(previous)
            with patch("urllib.request.urlopen", return_value=FakeResponse(bad)):
                with self.assertRaisesRegex(RuntimeError, "all USA EPG sources failed"):
                    build_us_epgs.download_source(
                        ["https://primary.example/guide.xml.gz"], path,
                        timeout=1, retries=1, max_bytes=1024 * 1024,
                        validator=lambda candidate: build_us_epgs.validate_usa_source_schedule(
                            candidate, now=NOW
                        ),
                    )
            self.assertEqual(path.read_bytes(), previous)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_truncated_gzip_tries_backup_then_atomically_replaces_source(self):
        previous = xmltv_bytes(hours=35)
        fresh = xmltv_bytes(hours=40)
        truncated = xmltv_bytes()[:-12]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "selected.xml.gz"
            path.write_bytes(previous)

            def validate(candidate):
                self.assertNotEqual(candidate, path)
                self.assertEqual(path.read_bytes(), previous)
                build_us_epgs.validate_usa_source_schedule(candidate, now=NOW)

            with patch("urllib.request.urlopen", side_effect=[
                FakeResponse(truncated), FakeResponse(fresh),
            ]) as opened:
                selected, size = build_us_epgs.download_source(
                    ["https://primary.example/guide.xml.gz",
                     "https://backup.example/guide.xml.gz"], path,
                    timeout=1, retries=1, max_bytes=1024 * 1024,
                    validator=validate,
                )

            self.assertEqual(opened.call_count, 2)
            self.assertEqual(selected, "https://backup.example/guide.xml.gz")
            self.assertEqual(size, len(fresh))
            self.assertEqual(path.read_bytes(), fresh)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_interrupted_response_leaves_previous_source_untouched(self):
        class BrokenResponse(FakeResponse):
            def read(self, size=-1):
                raise OSError("network interrupted")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "selected.xml.gz"
            path.write_bytes(xmltv_bytes())
            previous = path.read_bytes()
            with patch("urllib.request.urlopen", return_value=BrokenResponse(b"")):
                with self.assertRaisesRegex(RuntimeError, "network interrupted"):
                    build_us_epgs.download_source(
                        ["https://primary.example/guide.xml.gz"], path,
                        timeout=1, retries=1, max_bytes=1024 * 1024,
                    )
            self.assertEqual(path.read_bytes(), previous)
            self.assertEqual(list(path.parent.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
