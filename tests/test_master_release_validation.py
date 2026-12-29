"""Regression: the complete Master is compared with the complete baseline."""
import gzip
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {
    "SkyCinemaBlockbuster.de@HD": "Sky Cinema Blockbuster HD",
    "SkyCinemaBlockbuster.de@Plus24HD": "Sky Cinema Blockbuster HD +24",
    "SkyCinemaFeelgood.de@HD": "Sky Cinema Feelgood HD",
    "SkyCinemaFeelgood.de@Plus24HD": "Sky Cinema Feelgood HD +24",
    "Silverline.de": "Silverline",
    "OneTerra.de@SD": "One TERRA",
    "CrimeTime.de@SD": "Crime Time",
    "3sat.de@HD": "3sat HD",
    "ORFIII.at@HD": "ORF III HD",
    "SkySportBundesliga.de@SD": "Sky Sport Bundesliga",
    "TOPSERIEN.de@HD": "Top Serien",
    "R9.at@SD": "R9 Österreich",
    "XITEHits.nl@Germany": "XITE Hits",
    "LiloTV.de@SD": "Lilo TV",
    "SportdigitalFUSSBALL2.de@HD": "SPORTDIGITAL FUSSBALL 2",
    "FIFAPlus.uk@UnitedStates": "FIFA+",
    "GrjngoWesternMovies.de@SD": "Grjngo - Western Movies",
    "kronetv.at@SD": "krone.tv",
}

class MasterReleaseValidation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for directory in ("scripts", "config", "epg", "build/validated-input-de", "build/reconciled-de"):
            (self.root / directory).mkdir(parents=True)
        for name in ("validate_de_master.sh", "validate_epg.py", "audit_epg_quality.py",
                     "cleanup_published_epgs.py", "validate_channel_namespace.py",
                     "audit_programme_freshness.py", "finalize_master_epg.py",
                     "country_scope.py", "isolate_platform_candidates.py", "channel_lifecycle.py"):
            shutil.copyfile(ROOT/"scripts"/name, self.root/"scripts"/name)
        shutil.copyfile(ROOT/"config/master-cleanup.json", self.root/"config/master-cleanup.json")
        shutil.copyfile(ROOT/"config/channel-lifecycle.json", self.root/"config/channel-lifecycle.json")
        self.guide("epg/de.xml.gz", 50)
        self.guide("build/validated-input-de/de.xml.gz", 25)

    def guide(self, name, count, silverline_current=True, other_current=True, omit=None):
        root = ET.Element("tv")
        ids = dict(REQUIRED)
        if omit:
            ids.pop(omit)
        ids.update({f"Example{i}.de":f"Example channel {i}" for i in range(count-len(ids))})
        start = datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0)-timedelta(hours=1)
        for cid, display in ids.items():
            c=ET.SubElement(root,"channel",id=cid)
            ET.SubElement(c,"display-name").text=display
            stale=(cid=="Silverline.de" and not silverline_current) or (cid=="Example0.de" and not other_current)
            origin=start-timedelta(days=5) if stale else start
            for i in range(8):
                a=origin+timedelta(hours=4*i)
                b=a+timedelta(hours=4)
                p=ET.SubElement(root,"programme",channel=cid,start=a.strftime("%Y%m%d%H%M%S %z"),stop=b.strftime("%Y%m%d%H%M%S %z"))
                ET.SubElement(p,"title").text=f"Programme {i}"
        raw=ET.tostring(root, encoding="utf-8", xml_declaration=True)
        path=self.root/name
        path.write_bytes(gzip.compress(raw,mtime=0))
        if "validated-input" in name:
            path.with_suffix("").write_bytes(raw)
    def run_stage(self, stage):
        return subprocess.run(["bash","scripts/validate_de_master.sh",stage],cwd=self.root,capture_output=True,text=True)
    def test_intermediate_may_have_fewer_channels(self):
        result=self.run_stage("intermediate")
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
    def test_final_reconciled_master_passes(self):
        self.guide("build/reconciled-de/de.xml.gz",40)
        result=self.run_stage("final")
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
    def test_final_still_rejects_lkg_regression(self):
        self.guide("build/reconciled-de/de.xml.gz",25)
        result=self.run_stage("final")
        self.assertNotEqual(result.returncode,0)
        self.assertIn("baseline",result.stdout+result.stderr)
    def test_final_rejects_silently_removed_known_receiver(self):
        self.guide("build/reconciled-de/de.xml.gz",40,omit="R9.at@SD")
        result=self.run_stage("final")
        self.assertNotEqual(result.returncode,0)
        self.assertIn("Required channel missing: R9.at@SD",result.stdout+result.stderr)

    def test_final_rejects_removed_lilo_tv(self):
        self.guide("build/reconciled-de/de.xml.gz",40,omit="LiloTV.de@SD")
        result=self.run_stage("final")
        if datetime.now(timezone.utc) < datetime.fromisoformat("2027-01-01T00:00:00+01:00"):
            self.assertNotEqual(result.returncode,0)
            self.assertIn("Required channel missing: LiloTV.de@SD",result.stdout+result.stderr)
        else:
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_final_rejects_removed_sportdigital_fussball_2(self):
        self.guide("build/reconciled-de/de.xml.gz",40,omit="SportdigitalFUSSBALL2.de@HD")
        result=self.run_stage("final")
        self.assertNotEqual(result.returncode,0)
        self.assertIn("Required channel missing: SportdigitalFUSSBALL2.de@HD",result.stdout+result.stderr)

    def test_final_rejects_stale_silverline(self):
        self.guide("build/reconciled-de/de.xml.gz",40,silverline_current=False)
        result=self.run_stage("final")
        self.assertNotEqual(result.returncode,0)
        self.assertIn("Silverline.de",result.stdout+result.stderr)

    def test_final_rejects_stale_noncritical_channel(self):
        self.guide("build/reconciled-de/de.xml.gz",40,other_current=False)
        result=self.run_stage("final")
        self.assertNotEqual(result.returncode,0)
        self.assertIn("Final DE-MASTER current coverage failed",result.stdout+result.stderr)

if __name__=="__main__":
    unittest.main()

