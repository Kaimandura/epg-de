"""Both scope directions preserve the other receiver's public bytes."""
import gzip
import hashlib
import io
import json
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import TestCase
from release_policy import RELEASE_SCOPES, MAGENTA_REQUIRED
from release_bundle import seal
from stage_core_release import stage_core
from stage_split_release import verify_magenta_overlap, inventory
from select_magenta_candidates import select
from test_de_core_scope import guide
import test_stage_core_release as fixtures
REPO, BASE = fixtures.REPO, fixtures.BASE

class SplitTests(TestCase):
    def setUp(self):
        self.fixture=fixtures.StageCoreTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root
        self.api=self.fixture.api
        self.public=self.fixture.public
        self.base_manifest=json.loads(self.public[BASE+"release.json"])
        self.shared=[cid for cid in MAGENTA_REQUIRED if cid != "LiloTV.de@SD"]
        self.add_bundle("DE_CORE",3,"update-de-core.yml",self.shared,old=True)
        self.add_bundle("DE_MASTER_CORE",4,"update-de-core.yml",self.shared+["RTLComedy.de"])
        self.add_bundle("MAGENTA",5,"update-magenta.yml",self.shared,shift=True)
        self.public[BASE+"release.json"]=json.dumps(self.base_manifest).encode()

    def add_bundle(self,region,run_id,workflow,ids,old=False,shift=False,activate=True):
        src=self.root/f"new-source-{run_id}"
        src.mkdir()
        for name,stem in RELEASE_SCOPES[region].items():
            if name=="DE-MASTER.xml.gz":
                channels=["Silverline.de",*ids]
            elif name=="DE-SAMSUNG.xml.gz":
                channels=["SamsungTVPlus.de.a"]
            else:
                channels=[*ids, "LiloTV.de@SD"] if name=="DE-MAGENTA.xml.gz" else ids
            path=src/stem
            guide(path,channels)
            if shift and name=="DE-MAGENTA.xml.gz":
                tree=ET.parse(gzip.open(path,"rb"))
                for p in tree.getroot().findall("programme"):
                    p.find("title").text="Independent "+p.findtext("title")
                path.write_bytes(gzip.compress(ET.tostring(tree.getroot()),mtime=0))
        run={"id":run_id,"run_attempt":1,"head_sha":str(run_id)*40,"conclusion":"success","status":"completed",
             "head_branch":"main","event":"workflow_dispatch","path":f".github/workflows/{workflow}",
             "repository":{"full_name":REPO},"head_repository":{"full_name":REPO}}
        dest=self.root/f"new-bundle-{run_id}"
        m=seal(src,dest,region,{"repository":REPO,"source_sha":run["head_sha"],"run_id":run_id,
            "run_attempt":1,"policy_sha256":"old" if old else "new","test_only":False})
        z=io.BytesIO()
        with zipfile.ZipFile(z,"w") as archive:
            for p in dest.iterdir():archive.write(p,p.name)
        data=z.getvalue()
        digest="sha256:"+hashlib.sha256(data).hexdigest()
        prefix={"DE_CORE":"de-core","DE_MASTER_CORE":"de-master-core"}.get(region,region.lower())
        artifact={"id":100+run_id,"name":f"epg-{prefix}-{run_id}-1","expired":False,"digest":digest}
        self.api.data[f"/actions/runs/{run_id}"]=run
        self.api.data[f"/actions/runs/{run_id}/artifacts?per_page=100"]={"artifacts":[artifact]}
        self.api.data[f"/actions/artifacts/{artifact['id']}/zip"]=data
        if activate:
            self.api.data[f"/actions/workflows/{workflow}/runs?branch=main&status=success&per_page=100"]={"workflow_runs":[run]}
        if old:
            self.base_manifest["producers"][region]={**m,"artifact_id":artifact["id"],"artifact_digest":digest}
            for name in RELEASE_SCOPES[region]:
                self.public[BASE+name]=(dest/name).read_bytes()

    def stage(self,scope,suffix="1",policy="new"):
        checked=[]
        out=self.root/("out-"+suffix)
        retained=stage_core(self.api,REPO,out,self.root/("work-"+suffix),policy,
           fetch=self.public.__getitem__,check=lambda paths,now:checked.extend(paths) or {"status":"passed"},scope=scope)
        return out,retained,checked

    def publish(self,out):
        for p in out.iterdir():
            if p.name.endswith(".xml.gz") or p.name=="release.json":
                self.public[BASE+p.name]=p.read_bytes()

    def test_master_updates_without_magenta_run_and_preserves_every_shared_id(self):
        self.api.data.pop("/actions/workflows/update-magenta.yml/runs?branch=main&status=success&per_page=100")
        original=self.public[BASE+"DE-MAGENTA.xml.gz"]
        out,retained,checked=self.stage("DE_MASTER_CORE")
        self.assertIn("DE-MAGENTA.xml.gz",retained)
        self.assertEqual((out/"DE-MAGENTA.xml.gz").read_bytes(),original)
        self.assertEqual(set(checked),set(RELEASE_SCOPES["DE_MASTER_CORE"]))
        self.assertTrue(set(self.shared)<=set(inventory(out/"DE-MASTER.xml.gz")))

    def test_magenta_updates_without_master_run_even_if_schedule_differs(self):
        self.api.data.pop("/actions/workflows/update-de-core.yml/runs?branch=main&status=success&per_page=100")
        original=self.public[BASE+"DE-MASTER.xml.gz"]
        out,retained,checked=self.stage("MAGENTA")
        self.assertIn("DE-MASTER.xml.gz",retained)
        self.assertEqual((out/"DE-MASTER.xml.gz").read_bytes(),original)
        self.assertEqual(checked,["DE-MAGENTA.xml.gz"])

    def test_both_deployments_preserve_provenance(self):
        out,_,_=self.stage("DE_MASTER_CORE")
        self.publish(out)
        master=self.public[BASE+"DE-MASTER.xml.gz"]
        out2,_,_=self.stage("MAGENTA","2")
        self.assertEqual((out2/"DE-MASTER.xml.gz").read_bytes(),master)
        result=json.loads((out2/"release.json").read_text())
        self.assertEqual(result["product_origins"]["DE-MASTER.xml.gz"],"DE_MASTER_CORE")
        self.assertEqual(result["product_origins"]["DE-MAGENTA.xml.gz"],"MAGENTA")
        self.assertNotIn("DE_CORE",result["producers"])

    def test_usa_deployment_after_split_preserves_both_german_products(self):
        out,_,_=self.stage("DE_MASTER_CORE")
        self.publish(out)
        out2,_,_=self.stage("MAGENTA","2")
        self.publish(out2)
        master=self.public[BASE+"DE-MASTER.xml.gz"]
        magenta=self.public[BASE+"DE-MAGENTA.xml.gz"]
        out3,retained,checked=self.stage("USA","3",policy="old")
        self.assertIn("DE-MASTER.xml.gz",retained)
        self.assertIn("DE-MAGENTA.xml.gz",retained)
        self.assertEqual((out3/"DE-MASTER.xml.gz").read_bytes(),master)
        self.assertEqual((out3/"DE-MAGENTA.xml.gz").read_bytes(),magenta)

    def test_loss_of_existing_shared_receiver_rejected(self):
        with self.assertRaisesRegex(ValueError,"lose previously shared"):
            verify_magenta_overlap({"A":{"a"}},{"A":{"a"}},{},{"A":{"a"}},"DE_MASTER_CORE")

    def test_other_provider_is_not_selected_for_magenta(self):
        c={cid:[{"attrs":{"site":"www.magenta.tv"}}] for cid in MAGENTA_REQUIRED}
        c["Native.de"]=[{"attrs":{"site":"teleboy.ch"}}]
        self.assertEqual(set(select(c,{"rules":[{"site":"www.magenta.tv"}]})),set(MAGENTA_REQUIRED))

class IndividualCandidateTests(TestCase):
    def make_tree(self, ids, now, hours):
        from datetime import timedelta
        root=ET.Element("tv")
        for cid in ids:
            c=ET.SubElement(root,"channel",id=cid)
            ET.SubElement(c,"display-name").text=cid
            for i in range(hours):
                p=ET.SubElement(root,"programme",channel=cid,
                    start=(now+timedelta(hours=i)).strftime("%Y%m%d%H%M%S %z"),
                    stop=(now+timedelta(hours=i+1)).strftime("%Y%m%d%H%M%S %z"))
                ET.SubElement(p,"title").text=f"Real fixture {i}"
        return root

    def test_missing_top_serien_preserved_from_adequate_baseline_only(self):
        from datetime import datetime, timezone
        from refresh_magenta_candidates import TARGETS, repair
        now=datetime(2026,12,27,12,tzinfo=timezone.utc)
        other="Other.de"
        source=self.make_tree([TARGETS[1],other],now,18)
        baseline=self.make_tree(TARGETS,now,18)
        other_before=[ET.tostring(p) for p in source.findall("programme") if p.get("channel")==other]
        calls=[]
        def empty_refresh(candidate, _now, _epg):
            calls.extend(c.get("id") for c in candidate.findall("channel"))
            return []
        rows=repair(source,baseline,now,Path("."),refresh_source=empty_refresh)
        self.assertEqual(calls,[TARGETS[0]])
        self.assertEqual(rows[0]["status"],"retained_verified_public_records")
        self.assertEqual(rows[1]["status"],"current_or_verified_source")
        self.assertEqual([ET.tostring(p) for p in source.findall("programme") if p.get("channel")==other],other_before)
        self.assertEqual([ET.tostring(p) for p in source.findall("programme") if p.get("channel")==TARGETS[0]],
                         [ET.tostring(p) for p in baseline.findall("programme") if p.get("channel")==TARGETS[0]])

    def test_expired_baseline_does_not_pass_or_get_retimed(self):
        from datetime import datetime, timezone, timedelta
        from refresh_magenta_candidates import TARGETS, repair
        now=datetime(2026,12,27,12,tzinfo=timezone.utc)
        source=self.make_tree([TARGETS[1]],now,18)
        baseline=self.make_tree(TARGETS,now-timedelta(days=2),18)
        rows=repair(source,baseline,now,Path("."),refresh_source=lambda *_:[])
        self.assertEqual(rows[0]["status"],"deferred_no_adequate_schedule")
        self.assertNotIn(TARGETS[0],[c.get("id") for c in source.findall("channel")])
        self.assertEqual(rows[1]["status"],"current_or_verified_source")

    def test_verified_fresh_source_preferred_over_old_records(self):
        from datetime import datetime, timezone
        from refresh_magenta_candidates import TARGETS, repair
        now=datetime(2026,12,27,12,tzinfo=timezone.utc)
        source=self.make_tree([TARGETS[1]],now,18)
        baseline=self.make_tree(TARGETS,now,18)
        def new_refresh(candidate, *_):
            candidate.extend(self.make_tree([TARGETS[0]],now,24).findall("programme"))
            return [{"status":"verified"}]
        rows=repair(source,baseline,now,Path("."),refresh_source=new_refresh)
        self.assertEqual(rows[0]["status"],"current_or_verified_source")
        self.assertEqual(rows[0]["programmes"],24)

    def test_logo_failure_does_not_hide_other_candidate_result(self):
        from datetime import datetime, timezone
        from refresh_magenta_candidates import TARGETS, audit_candidates
        now=datetime(2026,12,27,12,tzinfo=timezone.utc)
        root=self.make_tree(TARGETS,now,18)
        for node in root.findall("channel"):
            ET.SubElement(node,"icon",src="https://example.test/"+node.get("id"))
        results=audit_candidates(root,now,logo_check=lambda url:{"ok":TARGETS[1] not in url})
        self.assertEqual([x["status"] for x in results],["passed","failed"])
