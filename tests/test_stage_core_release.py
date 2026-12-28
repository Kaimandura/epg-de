"""Partial Pages staging preserves existing products with immutable provenance."""
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from release_policy import FILES, RELEASE_SCOPES, MAGENTA_REQUIRED
from release_bundle import seal
from stage_core_release import stage_core
from test_de_core_scope import guide

REPO="owner/repo"
BASE="https://owner.github.io/repo/"

class API:
    def __init__(self): self.data={}
    def get(self,path,binary=False): return self.data[path]

class StageCoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.api=API()
        self.public={}
        self.manifests={}
        self.bundle_dirs={}
        for i,region,workflow in [(1,"DE","update-epg.yml"),(2,"USA","update-usa-epg.yml"),(3,"DE_CORE","update-de-core.yml")]:
            scope=RELEASE_SCOPES[region]
            src=self.root/f"src{i}"
            src.mkdir()
            for name,stem in scope.items():
                if name=="DE-MAGENTA.xml.gz": ids=MAGENTA_REQUIRED
                elif name=="DE-MASTER.xml.gz": ids=["Silverline.de",f"Native{i}.de"]
                elif name=="DE-SAMSUNG.xml.gz": ids=["SamsungTVPlus.de.a"]
                elif name=="DE-PLUTO.xml.gz": ids=["PlutoTV.de.a"]
                elif name=="DE-AMAZON.xml.gz": ids=["AmazonPrime.de.a"]
                else: ids=[name.replace(".xml.gz","")+".us"]
                guide(src/stem,ids)
            run={"id":i,"run_attempt":1,"head_sha":str(i)*40,"conclusion":"success","status":"completed","head_branch":"main",
                 "event":"workflow_dispatch","path":f".github/workflows/{workflow}","repository":{"full_name":REPO},"head_repository":{"full_name":REPO}}
            bundle=self.root/f"bundle{i}"
            m=seal(src,bundle,region,{"repository":REPO,"source_sha":run["head_sha"],"run_id":i,
                                     "run_attempt":1,"policy_sha256":"new" if i==3 else "old","test_only":False})
            z=io.BytesIO()
            with zipfile.ZipFile(z,"w") as archive:
                for p in bundle.iterdir(): archive.write(p,p.name)
            data=z.getvalue()
            digest="sha256:"+hashlib.sha256(data).hexdigest()
            aid=10+i
            prefix="de-core" if i==3 else region.lower()
            artifact={"id":aid,"name":f"epg-{prefix}-{i}-1","expired":False,"digest":digest}
            self.api.data[f"/actions/runs/{i}"]=run
            self.api.data[f"/actions/runs/{i}/artifacts?per_page=100"]={"artifacts":[artifact]}
            self.api.data[f"/actions/artifacts/{aid}/zip"]=data
            self.api.data[f"/actions/workflows/{workflow}/runs?branch=main&status=success&per_page=100"]={"workflow_runs":[run]}
            self.manifests[region]={**m,"artifact_id":aid,"artifact_digest":digest}
            self.bundle_dirs[region]=bundle
            if region!="DE_CORE":
                for name in scope: self.public[BASE+name]=(bundle/name).read_bytes()
        self.public[BASE+"release.json"]=json.dumps({"schema":1,"producers":{k:v for k,v in self.manifests.items() if k!="DE_CORE"}}).encode()

    def stage(self, **kwargs):
        return stage_core(self.api,REPO,self.root/"out",self.root/"workspace","new",
                          fetch=kwargs.pop("fetch",self.public.__getitem__),
                          check=kwargs.pop("check",lambda paths,now: {"scope":sorted(paths)}),**kwargs)
    def test_scoped_stage_preserves_pluto_and_usa_exactly(self):
        kept=self.stage()
        self.assertEqual(set(kept),{"DE-PLUTO.xml.gz","DE-AMAZON.xml.gz",*FILES["USA"]})
        for name in kept: self.assertEqual((self.root/"out"/name).read_bytes(),self.public[BASE+name])
        self.assertEqual((self.root/"out/DE-MASTER.xml.gz").read_bytes(),(self.bundle_dirs["DE_CORE"]/"DE-MASTER.xml.gz").read_bytes())
        m=json.loads((self.root/"out/release.json").read_text())
        self.assertNotIn("DE-PLUTO.xml.gz",m["fresh_scope"])
        self.assertIn("DE-PLUTO.xml.gz",m["retained_unchanged_not_validated_for_freshness"])
    def test_rejects_tampered_old_pluto(self):
        self.public[BASE+"DE-PLUTO.xml.gz"]=b"corrupt"
        with self.assertRaisesRegex(ValueError,"retained live bytes differ"):
            self.stage()
        self.assertFalse((self.root/"out").exists())
    def test_rejects_nonmain_core(self):
        self.api.data["/actions/runs/3"]["head_branch"]="fix/test"
        with self.assertRaisesRegex(ValueError,"no successful main producer"):
            self.stage()
    def test_failed_scope_validation_blocks_stage(self):
        def fail(paths,now): raise ValueError("freshness failed")
        with self.assertRaisesRegex(ValueError,"freshness failed"):
            self.stage(check=fail)
        self.assertFalse((self.root/"out").exists())
    def test_usa_updates_without_selecting_new_de(self):
        manifest=json.loads(self.public[BASE+"release.json"])
        manifest["producers"]["DE_CORE"]=self.manifests["DE_CORE"]
        for name in RELEASE_SCOPES["DE_CORE"]:
            self.public[BASE+name]=(self.bundle_dirs["DE_CORE"]/name).read_bytes()
        self.public[BASE+"release.json"]=json.dumps(manifest).encode()
        # The old USA fixture is intentionally not certified at the new policy:
        # use its own historical policy here to exercise successful selection.
        del self.api.data["/actions/workflows/update-de-core.yml/runs?branch=main&status=success&per_page=100"]
        checked=[]
        retained=stage_core(self.api,REPO,self.root/"out",self.root/"workspace","old",
            fetch=self.public.__getitem__,check=lambda paths,now:checked.extend(paths) or {"status":"passed"},scope="USA")
        self.assertEqual(set(checked),set(FILES["USA"]))
        self.assertEqual(set(retained),set(FILES["DE"]))
        for name in retained:
            self.assertEqual((self.root/"out"/name).read_bytes(),self.public[BASE+name])
        self.assertEqual(json.loads((self.root/"out/release.json").read_text())["fresh_scope"],sorted(FILES["USA"]))

    def test_usa_quality_fails_without_modifying_de(self):
        manifest=json.loads(self.public[BASE+"release.json"])
        manifest["producers"]["DE_CORE"]=self.manifests["DE_CORE"]
        for name in RELEASE_SCOPES["DE_CORE"]:
            self.public[BASE+name]=(self.bundle_dirs["DE_CORE"]/name).read_bytes()
        self.public[BASE+"release.json"]=json.dumps(manifest).encode()
        def fail(paths,now):
            self.assertEqual(set(paths),set(FILES["USA"]))
            raise ValueError("USA logo failed")
        with self.assertRaisesRegex(ValueError,"USA logo failed"):
            stage_core(self.api,REPO,self.root/"out",self.root/"workspace","old",fetch=self.public.__getitem__,check=fail,scope="USA")
        self.assertFalse((self.root/"out").exists())

    def test_refuses_concurrent_public_change(self):
        count=0
        def fetch(url):
            nonlocal count
            if url==BASE+"release.json":
                count+=1
                if count==2: return b"changed"
            return self.public[url]
        with self.assertRaisesRegex(ValueError,"public release changed"):
            self.stage(fetch=fetch)

if __name__=="__main__":
    unittest.main()
