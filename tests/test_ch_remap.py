"""Swiss-only remap selection and independent CH deployment after published DE_CORE."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT/"scripts/remap_candidates.py"
REAL_REMAPS = ROOT/"config/channel-remaps.json"

class SwissRemapTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.candidates=self.root/"candidates.json"
        self.channels=self.root/"channels.xml"
        self.remaps=self.root/"remaps.json"
        self.row={"xmltv_id":"Swiss.ch@SD","name":"Swiss channel",
                  "attrs":{"xmltv_id":"Swiss.ch@SD","site":"tv.blue.ch","site_id":"123"},
                  "reasons":["country=CH"]}
        self.candidates.write_text(json.dumps({"channels":{"Swiss.ch@SD":[self.row]}}))

    def run_remaps(self, scope, config):
        return subprocess.run([sys.executable,str(SCRIPT),"--country",scope,
            "--candidates",str(self.candidates),"--channels",str(self.channels),
            "--remap-file",str(config)],capture_output=True,text=True)

    def test_real_de_rules_do_not_abort_ch_collection(self):
        r=self.run_remaps("CH",REAL_REMAPS)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(self.candidates.read_text())["channels"],{"Swiss.ch@SD":[self.row]})

    def test_same_rules_remain_mandatory_in_de(self):
        r=self.run_remaps("DE",REAL_REMAPS)
        self.assertNotEqual(r.returncode,0)
        self.assertIn("Required remap source candidate not found",r.stderr)

    def test_swiss_remap_still_mandatory_and_exact(self):
        remap={"site":"tv.blue.ch","site_id":"123","from_xmltv_id":"Swiss.ch@SD",
               "to_xmltv_id":"SwissCorrect.ch@SD","expected_source_name":"Swiss channel"}
        self.remaps.write_text(json.dumps({"remaps":[remap]}))
        r=self.run_remaps("CH",self.remaps)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(set(json.loads(self.candidates.read_text())["channels"]),{"SwissCorrect.ch@SD"})
        r=self.run_remaps("CH",self.remaps)
        self.assertNotEqual(r.returncode,0)
        self.assertIn("Required remap source candidate not found",r.stderr)

    def test_swiss_rule_refuses_changed_identity(self):
        remap={"site":"tv.blue.ch","site_id":"123","from_xmltv_id":"Swiss.ch@SD",
               "to_xmltv_id":"SwissCorrect.ch@SD","expected_source_name":"Different name"}
        self.remaps.write_text(json.dumps({"remaps":[remap]}))
        r=self.run_remaps("CH",self.remaps)
        self.assertNotEqual(r.returncode,0)
        self.assertIn("Source identity changed",r.stderr)

# Existing fixture establishes trusted immutable producers and public hashes.
import test_country_scope as fixture

class FirstSwissStageTests(fixture.SwissStageTests):
    def test_ch_requires_published_independent_de_core(self):
        self.add_swiss(False)
        base="https://owner.github.io/repo/"
        previous=json.loads(self.public[base+"release.json"])
        previous["producers"].pop("DE_CORE")
        self.public[base+"release.json"]=json.dumps(previous).encode()
        # A previous legacy DE bundle is not sufficient. Require DE_CORE
        # provenance from the already published release, not a new DE build.
        for name in ("DE-MASTER.xml.gz","DE-MAGENTA.xml.gz","DE-SAMSUNG.xml.gz"):
            self.public[base+name]=(self.bundle_dirs["DE"]/name).read_bytes()
        with self.assertRaisesRegex(ValueError,"first CH deployment requires published, independently scoped DE_CORE"):
            self.stage(scope="CH")
        self.assertFalse((self.root/"out").exists())

    def test_ch_refuses_changed_retained_de_core_bytes(self):
        self.add_swiss(False)
        base="https://owner.github.io/repo/"
        self.public[base+"DE-MASTER.xml.gz"]=b"corrupt"
        with self.assertRaisesRegex(ValueError,"retained live bytes differ"):
            self.stage(scope="CH")
        self.assertFalse((self.root/"out").exists())

if __name__=="__main__":
    unittest.main()
