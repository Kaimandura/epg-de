"""CH must not require unrelated foreign remaps, and must still fail closed locally."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "remap_candidates.py"

class ScopeTests(unittest.TestCase):
    def exercise(self, source, target, scope, present=False, name="Correct"):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            remap = {"site":"test", "site_id":"1", "from_xmltv_id":source,
                     "to_xmltv_id":target, "expected_source_name":"Correct"}
            candidates = {source:[{"name":name,"attrs":{"site":"test","site_id":"1","xmltv_id":source}}]} if present else {}
            (root/"remaps.json").write_text(json.dumps({"remaps":[remap]}))
            (root/"candidates.json").write_text(json.dumps({"channels":candidates}))
            proc = subprocess.run([sys.executable, str(SCRIPT), "--scope", scope,
                  "--remap-file", str(root/"remaps.json"), "--candidates", str(root/"candidates.json"),
                  "--channels", str(root/"channels.xml")], capture_output=True, text=True)
            return proc, json.loads((root/"candidates.json").read_text())["channels"]

    def test_ch_skips_only_foreign_mapping(self):
        proc, _ = self.exercise("CrimeTime.us@SD","CrimeTime.de@SD","CH")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc, _ = self.exercise("CrimeTime.us@SD","CrimeTime.de@SD","ALL")
        self.assertNotEqual(proc.returncode, 0)

    def test_missing_swiss_source_fails(self):
        for source,target in [("Wrong.de","Correct.ch"), ("Wrong.ch","Correct.de")]:
            proc, _ = self.exercise(source,target,"CH")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Required remap source candidate not found", proc.stderr)

    def test_exact_swiss_remap_and_mismatch(self):
        proc, rows = self.exercise("Wrong.de","Correct.ch","CH",True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(set(rows), {"Correct.ch"})
        proc, _ = self.exercise("Wrong.de","Correct.ch","CH",True,"Wrong")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Source identity changed", proc.stderr)
