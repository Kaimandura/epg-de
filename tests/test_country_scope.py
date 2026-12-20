"""Country split and independent CH production regression coverage."""
import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from country_scope import is_swiss_id, partition_candidates, filter_guide
from release_policy import audit, MAGENTA_REQUIRED
from reconcile_release import reconcile, compare_lkg
from release_bundle import seal, verify
from test_de_core_scope import guide
from test_stage_core_release import StageCoreTests

CH = "CH-MASTER.xml.gz"
DE = "DE-MASTER.xml.gz"
SAMSUNG = "DE-SAMSUNG.xml.gz"
SWISS = "MySportsOne.ch@SD"
REGIONAL = "SamsungTVPlus.ch.CH123"

class CountryScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_exact_country_boundary_and_provider_candidates(self):
        for cid in [SWISS, REGIONAL, "RTS1.ch", "Channel.CH@HD", "PlutoTV.ch.example"]:
            self.assertTrue(is_swiss_id(cid), cid)
        for cid in ["ZweiMusicTelevision.de@SD", "SwissName.de", "Example.ch.de@SD",
                    "SamsungTVPlus.de.CH123", "Example.de@CH"]:
            self.assertFalse(is_swiss_id(cid), cid)
        native = [{"attrs": {"site": "tv.blue.ch"}}]
        magenta = [{"attrs": {"site": "www.magenta.tv"}}]
        channels = {SWISS:native, REGIONAL:native, "MagentaExample.ch@SD":magenta,
                    "Silverline.de":native, "ZweiMusicTelevision.de@SD":native}
        de, moved = partition_candidates(channels, "DE")
        self.assertNotIn(SWISS, de)
        self.assertIn(REGIONAL, de)
        self.assertIn("MagentaExample.ch@SD", de)
        self.assertIn("ZweiMusicTelevision.de@SD", de)
        self.assertEqual(set(moved), {SWISS, REGIONAL, "MagentaExample.ch@SD"})
        self.assertEqual(partition_candidates(channels,"CH")[0], moved)

    def test_record_partition_conserved_without_fabrication(self):
        source = self.root/"source.xml.gz"
        guide(source,[SWISS,REGIONAL,"Silverline.de"])
        a,b = self.root/"ch.xml.gz", self.root/"de.xml.gz"
        self.assertEqual(filter_guide(source,a),{SWISS,REGIONAL})
        self.assertEqual(filter_guide(source,b,False),{"Silverline.de"})
        def records(path):
            with gzip.open(path,"rb") as f: return sorted(ET.tostring(x) for x in ET.parse(f).getroot())
        self.assertEqual(sorted(records(a)+records(b)),records(source))

    def test_reconcile_cannot_restore_swiss_provider_ids_to_de_master(self):
        paths = {DE:self.root/DE,SAMSUNG:self.root/SAMSUNG,
                 "DE-MAGENTA.xml.gz":self.root/"magenta.xml.gz"}
        guide(paths[DE],["Silverline.de","ZweiMusicTelevision.de@SD",SWISS])
        guide(paths[SAMSUNG],[REGIONAL,"SamsungTVPlus.de.DE123"])
        guide(paths["DE-MAGENTA.xml.gz"],[*MAGENTA_REQUIRED,"MagentaExample.ch@SD"])
        report = reconcile(paths,self.root/"out","DE_CORE")
        self.assertEqual(report["status"],"passed")
        with gzip.open(self.root/"out/de.xml.gz","rb") as f:
            master = ET.parse(f).getroot()
        self.assertEqual({x.get("id") for x in master.findall("channel")},
                         {"Silverline.de","ZweiMusicTelevision.de@SD","SamsungTVPlus.de.DE123"})
        self.assertEqual(report["detached_master"]["swiss_country_ids"],[SWISS])
        self.assertEqual(report["outputs"][SAMSUNG]["channels"],2)
        self.assertEqual(report["outputs"]["DE-MAGENTA.xml.gz"]["channels"],len(MAGENTA_REQUIRED)+1)

    def test_ch_separate_sealing_and_namespace(self):
        p = self.root/"ch.xml.gz"
        guide(p,[SWISS,REGIONAL])
        report = reconcile({CH:p},self.root/"out","CH")
        self.assertEqual(report["status"],"passed")
        self.assertEqual(compare_lkg(report,report,"CH"),[])
        seal(self.root/"out",self.root/"bundle","CH",{"test_only":True})
        verify(self.root/"bundle","CH",{"test_only":True})
        self.assertEqual(audit({DE:p})["status"],"failed")
        guide(p,["German.de@SD",SWISS])
        self.assertEqual(audit({CH:p})["status"],"failed")

# Inherit the existing provenance/byte-preservation test fixture; add CH cases.
class SwissStageTests(StageCoreTests):
    def add_swiss(self, published):
        import hashlib,io,zipfile
        region,run,workflow="CH",4,"update-ch-master.yml"
        src=self.root/"src4"
        src.mkdir()
        guide(src/"ch.xml.gz",[SWISS,REGIONAL])
        row={"id":run,"run_attempt":1,"head_sha":str(run)*40,"conclusion":"success",
             "status":"completed","head_branch":"main","event":"schedule",
             "path":f".github/workflows/{workflow}","repository":{"full_name":"owner/repo"},
             "head_repository":{"full_name":"owner/repo"}}
        bundle=self.root/"bundle4"
        sealed=seal(src,bundle,region,{"repository":"owner/repo","source_sha":row["head_sha"],
             "run_id":run,"run_attempt":1,"policy_sha256":"new","test_only":False})
        z=io.BytesIO()
        with zipfile.ZipFile(z,"w") as archive:
            for p in bundle.iterdir(): archive.write(p,p.name)
        data=z.getvalue()
        artifact={"id":14,"name":"epg-ch-4-1","expired":False,
                  "digest":"sha256:"+hashlib.sha256(data).hexdigest()}
        self.api.data[f"/actions/runs/{run}"]=row
        self.api.data[f"/actions/runs/{run}/artifacts?per_page=100"]={"artifacts":[artifact]}
        self.api.data["/actions/artifacts/14/zip"]=data
        self.api.data[f"/actions/workflows/{workflow}/runs?branch=main&status=success&per_page=100"]={"workflow_runs":[row]}
        self.manifests[region]={**sealed,"artifact_id":14,"artifact_digest":artifact["digest"]}
        self.bundle_dirs[region]=bundle
        base="https://owner.github.io/repo/"
        previous=json.loads(self.public[base+"release.json"])
        previous["producers"]["DE_CORE"]=self.manifests["DE_CORE"]
        for name in ("DE-MASTER.xml.gz","DE-MAGENTA.xml.gz","DE-SAMSUNG.xml.gz"):
            self.public[base+name]=(self.bundle_dirs["DE_CORE"]/name).read_bytes()
        if published:
            previous["producers"][region]=self.manifests[region]
            self.public[base+CH]=(bundle/CH).read_bytes()
        self.public[base+"release.json"]=json.dumps(previous).encode()

    def test_de_updates_without_requiring_new_ch_run(self):
        self.add_swiss(True)
        self.api.data.pop("/actions/workflows/update-ch-master.yml/runs?branch=main&status=success&per_page=100")
        retained=self.stage()
        self.assertIn(CH,retained)
        result=json.loads((self.root/"out/release.json").read_text())
        self.assertNotIn(CH,result["fresh_scope"])
        self.assertEqual((self.root/"out"/CH).read_bytes(),self.public["https://owner.github.io/repo/"+CH])

    def test_ch_updates_without_requiring_new_de_run(self):
        self.add_swiss(False)
        self.api.data.pop("/actions/workflows/update-de-core.yml/runs?branch=main&status=success&per_page=100")
        retained=self.stage(scope="CH")
        self.assertIn(DE,retained)
        result=json.loads((self.root/"out/release.json").read_text())
        self.assertEqual(result["fresh_scope"],[CH])
        self.assertEqual((self.root/"out"/DE).read_bytes(),self.public["https://owner.github.io/repo/"+DE])
        self.assertEqual((self.root/"out"/CH).read_bytes(),(self.bundle_dirs["CH"]/CH).read_bytes())

if __name__=="__main__":
    unittest.main()
