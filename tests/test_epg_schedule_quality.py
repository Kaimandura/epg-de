import sys
import csv
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "scripts"))
import build_epg
from epg_schedule_quality import (
    assess_schedule,
    requirements_for_channel,
    source_identity_matches,
)


NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def schedule(starts, duration_hours=1, title_prefix="Show"):
    result = []
    for index, start_hour in enumerate(starts):
        start = NOW + timedelta(hours=start_hour)
        stop = start + timedelta(hours=duration_hours)
        node = ET.Element(
            "programme",
            start=start.strftime("%Y%m%d%H%M%S %z"),
            stop=stop.strftime("%Y%m%d%H%M%S %z"),
        )
        ET.SubElement(node, "title").text = f"{title_prefix} {index}"
        result.append(node)
    return result


class EpgScheduleQualityTests(unittest.TestCase):
    def test_samsung_requires_four_hours_with_no_gaps(self):
        hours, tolerance = requirements_for_channel("SamsungTVPlus.de.channel")
        self.assertEqual((hours, tolerance), (4, timedelta(0)))
        self.assertTrue(assess_schedule(schedule(range(0, 4)), NOW, hours, tolerance).adequate)
        self.assertFalse(assess_schedule(schedule([0, 1, 3, 4]), NOW, hours, tolerance).adequate)

    def test_silverline_keeps_twenty_four_hour_contiguous_requirement(self):
        hours, tolerance = requirements_for_channel("Silverline.de")
        self.assertEqual((hours, tolerance), (24, timedelta(0)))
        self.assertTrue(
            assess_schedule(schedule(range(0, 24)), NOW, hours, tolerance).adequate
        )
        self.assertFalse(
            assess_schedule(schedule([*range(0, 10), *range(11, 25)]), NOW, hours, tolerance).adequate
        )

    def test_de_current_coverage_cannot_accept_future_only_or_early_gaps(self):
        hours, tolerance = requirements_for_channel("KiKA.de@HD")
        late = schedule(range(1, 15))
        self.assertTrue(assess_schedule(late, NOW, hours, tolerance).adequate)
        self.assertFalse(assess_schedule(late, NOW, hours, tolerance,
                                         minimum_contiguous_hours=4).adequate)
        gap = schedule([0, 1, *range(3, 15)])
        self.assertFalse(assess_schedule(gap, NOW, hours, tolerance,
                                         minimum_contiguous_hours=4).adequate)
        good = schedule([*range(0, 4), *range(5, 15)])
        self.assertTrue(assess_schedule(good, NOW, hours, tolerance,
                                        minimum_contiguous_hours=4).adequate)

    def test_exact_duplicates_are_losslessly_removed_but_conflicts_remain(self):
        rows = schedule(range(0, 15))
        ET.SubElement(rows[0], "desc").text = "Description from the source"
        exact = ET.fromstring(ET.tostring(rows[0]))
        exact.tail = "\n  "
        cleaned, removed = build_epg.deduplicate_identical_programmes([*rows, exact])
        self.assertEqual(removed, 1)
        self.assertEqual(len(cleaned), len(rows))
        self.assertEqual(cleaned[0].findtext("desc"), "Description from the source")
        self.assertTrue(assess_schedule(cleaned, NOW, 12, timedelta(hours=6),
                                        minimum_contiguous_hours=4).adequate)
        conflicting = ET.fromstring(ET.tostring(rows[0]))
        conflicting.find("desc").text = "Different metadata"
        cleaned, removed = build_epg.deduplicate_identical_programmes([*rows, conflicting])
        self.assertEqual(removed, 0)
        self.assertFalse(assess_schedule(cleaned, NOW, 12, timedelta(hours=6),
                                         minimum_contiguous_hours=4).valid)

    def test_outdated_programmes_do_not_prove_future_coverage(self):
        stale = []
        for index in range(5):
            start = NOW - timedelta(days=2, hours=index)
            node = ET.Element(
                "programme",
                start=start.strftime("%Y%m%d%H%M%S %z"),
                stop=(start + timedelta(hours=1)).strftime("%Y%m%d%H%M%S %z"),
            )
            ET.SubElement(node, "title").text = f"Old {index}"
            stale.append(node)
        result = assess_schedule(stale, NOW, 4, timedelta(0))
        self.assertFalse(result.adequate)
        self.assertEqual(result.relevant_count, 0)

    def test_duplicates_invalid_durations_and_overlaps_are_rejected(self):
        valid = schedule([0, 1, 2, 3])
        duplicate = [*valid, ET.fromstring(ET.tostring(valid[0]))]
        self.assertEqual(
            assess_schedule(duplicate, NOW, 4, timedelta(0)).duplicate_count, 1
        )
        invalid = schedule([0, 1, 2, 3])
        invalid[1].set("stop", invalid[1].get("start"))
        self.assertFalse(assess_schedule(invalid, NOW, 4, timedelta(0)).valid)
        overlap = schedule([0, 1, 2, 3], duration_hours=2)
        self.assertGreater(
            assess_schedule(overlap, NOW, 4, timedelta(0)).overlap_count, 0
        )

    def test_source_identity_requires_the_collector_provenance(self):
        cid = "SamsungTVPlus.de.channel"
        channel = ET.Element("channel", id=cid)
        ET.SubElement(channel, "display-name").text = "Verified channel"
        candidate = {
            "xmltv_id": cid,
            "attrs": {"xmltv_id": cid, "site": "guide.example", "site_id": "channel-1"},
            "source_file": "sites/guide.example.channels.xml",
            "reasons": ["broadcast_area=DE"],
        }
        self.assertTrue(source_identity_matches(cid, candidate, "guide.example", channel))
        self.assertFalse(source_identity_matches(cid, candidate, "other.example", channel))
        candidate["reasons"] = ["auto_name_match", "lang=de"]
        self.assertFalse(source_identity_matches(cid, candidate, "guide.example", channel))

    def test_build_tries_next_verified_source_after_stale_primary(self):
        cid = "Example.de@HD"
        now = datetime.now(timezone.utc)

        def programmes(start, count):
            rows = []
            for index in range(count):
                begin = start + timedelta(hours=index)
                node = ET.Element(
                    "programme",
                    channel=cid,
                    start=begin.strftime("%Y%m%d%H%M%S %z"),
                    stop=(begin + timedelta(hours=1)).strftime("%Y%m%d%H%M%S %z"),
                )
                ET.SubElement(node, "title").text = f"Programme {index}"
                rows.append(node)
            return rows

        def candidate(site, site_id):
            return {
                "xmltv_id": cid,
                "name": "Example",
                "attrs": {"xmltv_id": cid, "site": site, "site_id": site_id},
                "source_file": f"sites/{site}.channels.xml",
                "reasons": ["broadcast_area=DE"],
            }

        source_candidates = [
            candidate("primary.example", "example-1"),
            candidate("backup.example", "example-2"),
        ]
        payload = {"channels": {cid: source_candidates}}
        requested = []

        def fake_batch(task, *_args):
            requested.append(task.site)
            channel = ET.Element("channel", id=cid)
            ET.SubElement(channel, "display-name").text = "Example"
            rows = programmes(
                now - timedelta(days=2) if task.site == "primary.example" else now,
                6 if task.site == "primary.example" else 15,
            )
            return build_epg.BatchResult(0, False, {cid: channel}, {cid: rows}, "")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate_file = root / "candidates.json"
            candidate_file.write_text(json.dumps(payload), encoding="utf-8")
            output, coverage = root / "guide.xml", root / "coverage.csv"
            argv = [
                "build_epg.py", "--epg-root", str(root), "--candidates", str(candidate_file),
                "--output", str(output), "--coverage", str(coverage), "--rounds", "1",
            ]
            with patch.object(sys, "argv", argv), patch.object(
                build_epg, "run_batch", side_effect=fake_batch
            ):
                self.assertEqual(build_epg.main(), 0)
            self.assertEqual(requested, ["primary.example", "backup.example"])
            with coverage.open(encoding="utf-8", newline="") as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual(row["selected_site"], "backup.example")
            self.assertIn("SCHEDULE_INSUFFICIENT", row["attempts"])
            self.assertIn("SCHEDULE_OK", row["attempts"])

    def test_build_rejects_future_only_primary_and_salvages_identical_backup_duplicates(self):
        cid = "Example.de@HD"
        now = datetime.now(timezone.utc)

        def programmes(start, count):
            rows = []
            for index in range(count):
                begin = start + timedelta(hours=index)
                node = ET.Element(
                    "programme",
                    channel=cid,
                    start=begin.strftime("%Y%m%d%H%M%S %z"),
                    stop=(begin + timedelta(hours=1)).strftime("%Y%m%d%H%M%S %z"),
                )
                ET.SubElement(node, "title").text = f"Programme {index}"
                rows.append(node)
            return rows

        def candidate(site, site_id):
            return {
                "xmltv_id": cid,
                "name": "Example",
                "attrs": {"xmltv_id": cid, "site": site, "site_id": site_id},
                "source_file": f"sites/{site}.channels.xml",
                "reasons": ["broadcast_area=DE"],
            }

        source_candidates = [
            candidate("primary.example", "example-1"),
            candidate("backup.example", "example-2"),
        ]
        payload = {"channels": {cid: source_candidates}}
        requested = []

        def fake_batch(task, *_args):
            requested.append(task.site)
            channel = ET.Element("channel", id=cid)
            ET.SubElement(channel, "display-name").text = "Example"
            rows = programmes(
                now + timedelta(hours=1) if task.site == "primary.example" else now,
                15,
            )
            if task.site == "backup.example":
                rows.append(ET.fromstring(ET.tostring(rows[0])))
            return build_epg.BatchResult(0, False, {cid: channel}, {cid: rows}, "")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate_file = root / "candidates.json"
            candidate_file.write_text(json.dumps(payload), encoding="utf-8")
            output, coverage = root / "guide.xml", root / "coverage.csv"
            argv = [
                "build_epg.py", "--epg-root", str(root), "--candidates", str(candidate_file),
                "--output", str(output), "--coverage", str(coverage), "--rounds", "1",
            ]
            with patch.object(sys, "argv", argv), patch.object(
                build_epg, "run_batch", side_effect=fake_batch
            ):
                self.assertEqual(build_epg.main(), 0)
            self.assertEqual(requested, ["primary.example", "backup.example"])
            with coverage.open(encoding="utf-8", newline="") as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual(row["selected_site"], "backup.example")
            self.assertIn("SCHEDULE_INSUFFICIENT", row["attempts"])
            self.assertIn("SCHEDULE_OK", row["attempts"])
            self.assertIn("identical_duplicates_removed=1", row["attempts"])
            self.assertEqual(len(ET.parse(output).getroot().findall("programme")), 15)

    def test_samsung_stale_primary_fails_over_without_synthetic_programmes(self):
        cid = "SamsungTVPlus.de.DE123456789"
        now = datetime.now(timezone.utc)

        def programmes(start, title_prefix):
            rows = []
            for index in range(6):
                begin = start + timedelta(hours=index)
                node = ET.Element(
                    "programme",
                    channel=cid,
                    start=begin.strftime("%Y%m%d%H%M%S %z"),
                    stop=(begin + timedelta(hours=1)).strftime("%Y%m%d%H%M%S %z"),
                )
                ET.SubElement(node, "title").text = f"{title_prefix} {index}"
                rows.append(node)
            return rows

        def candidate(site):
            return {
                "xmltv_id": cid,
                "name": "Verified Samsung channel",
                "attrs": {"xmltv_id": cid, "site": site, "site_id": "DE123456789"},
                "source_file": f"sites/{site}.channels.xml",
                "reasons": ["broadcast_area=DE"],
            }

        payload = {"channels": {cid: [candidate("primary.example"),
                                      candidate("backup.example")]}}
        requested = []

        def fake_batch(task, *_args):
            requested.append(task.site)
            channel = ET.Element("channel", id=cid)
            ET.SubElement(channel, "display-name").text = "Verified Samsung channel"
            start = now - timedelta(days=2) if task.site == "primary.example" else now
            title_prefix = "Stale source" if task.site == "primary.example" else "Backup source"
            return build_epg.BatchResult(
                0, False, {cid: channel},
                {cid: programmes(start, title_prefix)}, "")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate_file = root / "candidates.json"
            candidate_file.write_text(json.dumps(payload), encoding="utf-8")
            output, coverage = root / "guide.xml", root / "coverage.csv"
            argv = [
                "build_epg.py", "--epg-root", str(root), "--candidates", str(candidate_file),
                "--output", str(output), "--coverage", str(coverage), "--rounds", "1",
            ]
            with patch.object(sys, "argv", argv), patch.object(
                build_epg, "run_batch", side_effect=fake_batch
            ):
                self.assertEqual(build_epg.main(), 0)
            self.assertEqual(requested, ["primary.example", "backup.example"])
            root = ET.parse(output).getroot()
            selected = root.findall(f"programme[@channel='{cid}']")
            self.assertEqual(len(selected), 6)
            self.assertEqual(
                [node.findtext("title") for node in selected],
                [f"Backup source {index}" for index in range(6)],
            )
            with coverage.open(encoding="utf-8", newline="") as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual(row["selected_site"], "backup.example")
            self.assertIn("SCHEDULE_INSUFFICIENT", row["attempts"])
            self.assertIn("SCHEDULE_OK", row["attempts"])


if __name__ == "__main__":
    unittest.main()
