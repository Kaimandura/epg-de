from datetime import datetime, timedelta, timezone
import gzip
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit_programme_freshness import audit, audit_file, contiguous_end

NOW = datetime(2026, 12, 18, 19, tzinfo=timezone.utc)

def t(hours):
    return NOW + timedelta(hours=hours)

def xmltime(hours):
    return t(hours).strftime("%Y%m%d%H%M%S %z")

class FreshnessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / "de.xml.gz"

    def write(self, programs, ids=("x",)):
        xml = "<tv>" + "".join(f'<channel id="{cid}"><display-name>{cid}</display-name></channel>' for cid in ids)
        xml += "".join(f'<programme channel="{cid}" start="{xmltime(a)}" stop="{xmltime(b)}"><title>Show</title></programme>'
                       for cid, a, b in programs)
        with gzip.open(self.path, "wt", encoding="utf-8") as f:
            f.write(xml + "</tv>")

    def test_adjacent_overlapping_intervals_cover_now(self):
        self.assertGreaterEqual(contiguous_end([(t(2), t(4)), (t(-1), t(1)), (t(0), t(2))], NOW, t(4)), t(4))

    def test_disconnected_far_future_not_fresh(self):
        self.write([("x", -1, 1), ("x", 2, 48)])
        row = audit_file(self.path, NOW, 4)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["gaps"][0]["contiguous_hours"], 1)

    def test_future_only_not_current(self):
        self.write([("x", 1, 48)])
        self.assertEqual(audit_file(self.path, NOW, 4)["gaps"][0]["contiguous_hours"], 0)

    def test_stale_and_unscheduled_channel(self):
        self.write([("x", -5, -1)], ("x", "y"))
        self.assertEqual(len(audit_file(self.path, NOW, 4)["gaps"]), 2)

    def test_genuine_current_coverage(self):
        self.write([("x", -1, 5)])
        result = audit_file(self.path, NOW, 4)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["fully_covered_channels"], 1)
        self.assertEqual(len(result["sha256"]), 64)

    def test_silverline_requires_24_hours(self):
        self.write([("Silverline.de", -1, 23)], ("Silverline.de",))
        result = audit_file(self.path, NOW, 4, True)
        self.assertEqual(result["gaps"][0]["required_hours"], 24)
        self.write([("Silverline.de", -1, 24)], ("Silverline.de",))
        self.assertEqual(audit_file(self.path, NOW, 4, True)["status"], "passed")

    def test_independent_magenta_keeps_four_hour_gate(self):
        self.path = self.directory / "magenta.xml.gz"
        self.write([("x", -1, 4)])
        result = audit(self.directory, "MAGENTA", NOW)
        self.assertEqual(set(result["products"]), {"magenta"})
        self.assertEqual(result["status"], "passed")
        # No other sibling file is needed, but a real gap must still fail.
        self.write([("x", -1, 3.99)])
        result = audit(self.directory, "MAGENTA", NOW)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["products"]["magenta"]["gaps"][0]["required_hours"], 4)

    def test_missing_files_fail_whole_region(self):
        self.assertEqual(audit(self.directory, "USA", NOW)["status"], "failed")

    def test_invalid_times_and_orphan_fail(self):
        self.write([("x", -1, 5), ("x", 3, 2), ("z", -1, 5)])
        result = audit_file(self.path, NOW, 4)
        self.assertEqual(result["status"], "failed")
        self.assertEqual({i["type"] for i in result["issues"]}, {"orphan_future_programme", "invalid_programme_time"})

if __name__ == "__main__":
    unittest.main()
