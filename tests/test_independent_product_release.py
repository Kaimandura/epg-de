"""Every public address can replace only its own bytes, even with no sibling run."""
import gzip
import hashlib
import io
import json
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import TestCase
from release_policy import PRODUCT_SCOPES, RELEASE_SCOPES, validate_file_set
from release_bundle import seal
from stage_core_release import stage_core
from stage_split_release import WORKFLOWS, inventory
from select_product_deployment import SCOPES,TIMES,NAMES,choose
from select_individual_de_candidates import select
from reconcile_release import reconcile
from test_de_core_scope import guide
import test_stage_core_release as fixtures

class IndependentAddressTests(TestCase):
    def setUp(self):
        self.fixture=fixtures.StageCoreTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root
        self.api=self.fixture.api
        self.public=self.fixture.public

    def add_product(self,scope,number):
        name,stem=next(iter(PRODUCT_SCOPES[scope].items()))
        path=self.root/f"source-{number}";path.mkdir()
        root=ET.fromstring(gzip.decompress(self.public[fixtures.BASE+name]))
        for p in root.findall("programme"):
            p.find("title").text="New "+p.findtext("title")
        (path/stem).write_bytes(gzip.compress(ET.tostring(root),mtime=0))
        workflow=WORKFLOWS[scope]
        run={"id":number,"run_attempt":1,"head_sha":str(number%10)*40,"conclusion":"success","status":"completed",
             "head_branch":"main","event":"workflow_dispatch","path":f".github/workflows/{workflow}",
             "repository":{"full_name":fixtures.REPO},"head_repository":{"full_name":fixtures.REPO}}
        dest=self.root/f"bundle-{number}"
        m=seal(path,dest,scope,{"repository":fixtures.REPO,"source_sha":run["head_sha"],"run_id":number,
                                "run_attempt":1,"policy_sha256":"new","test_only":False})
        z=io.BytesIO()
        with zipfile.ZipFile(z,"w") as archive:
            for p in dest.iterdir():archive.write(p,p.name)
        data=z.getvalue()
        artifact={"id":100+number,"name":f"epg-{scope.lower().replace('_','-')}-{number}-1","expired":False,
                  "digest":"sha256:"+hashlib.sha256(data).hexdigest()}
        self.api.data[f"/actions/runs/{number}"]=run
        self.api.data[f"/actions/runs/{number}/artifacts?per_page=100"]={"artifacts":[artifact]}
        self.api.data[f"/actions/artifacts/{artifact['id']}/zip"]=data
        self.api.data[f"/actions/workflows/{workflow}/runs?branch=main&status=success&per_page=100"]={"workflow_runs":[run]}
        return name

    def test_all_nine_publish_independently_and_keep_other_eight_identical(self):
        # No successful current run from any other producer is required.
        for key in list(self.api.data):
            if key.startswith("/actions/workflows/"):
                del self.api.data[key]
        for i,scope in enumerate(SCOPES,20):
            with self.subTest(scope=scope):
                name=self.add_product(scope,i)
                prior=dict(self.public)
                checked=[]
                out=self.root/f"out-{i}"
                retained=stage_core(self.api,fixtures.REPO,out,self.root/f"work-{i}","new",
                    fetch=self.public.__getitem__,check=lambda paths,now:checked.extend(paths) or {"status":"passed"},scope=scope)
                self.assertEqual(checked,[name])
                self.assertEqual(len(retained),8)
                for sibling in retained:
                    self.assertEqual((out/sibling).read_bytes(),prior[fixtures.BASE+sibling])
                self.assertNotEqual((out/name).read_bytes(),prior[fixtures.BASE+name])
                for path in out.iterdir():
                    if path.name.endswith(".xml.gz") or path.name=="release.json":
                        self.public[fixtures.BASE+path.name]=path.read_bytes()
                del self.api.data[f"/actions/workflows/{WORKFLOWS[scope]}/runs?branch=main&status=success&per_page=100"]
        final=json.loads(self.public[fixtures.BASE+"release.json"])
        self.assertEqual(set(final["product_origins"].values()),set(SCOPES))

    def test_single_address_proof_needs_no_sibling_candidate(self):
        from shutil import copytree
        from verify_independent_address_candidates import check
        scope="DE_MASTER"
        self.add_product(scope,20)
        proof_dir=self.root/"proof"
        proof_dir.mkdir()
        (proof_dir/"public-release.json").write_bytes(self.public[fixtures.BASE+"release.json"])
        for product_scope in SCOPES:
            name=next(iter(PRODUCT_SCOPES[product_scope]))
            (proof_dir/name).write_bytes(self.public[fixtures.BASE+name])
        copytree(self.root/"bundle-20",proof_dir/scope)
        manifest=json.loads((proof_dir/scope/"manifest.json").read_text())
        data={"head":manifest["source_sha"],"scope":scope,"test_only":False,"manifests":{scope:manifest}}
        (proof_dir/"proof.json").write_text(json.dumps(data))
        check(proof_dir)
        # A corrupt retained public product is still a shared integrity failure.
        (proof_dir/"USA-FAST.xml.gz").write_bytes(b"corrupted")
        with self.assertRaisesRegex(ValueError,"untrusted baseline"):
            check(proof_dir)

    def test_bad_product_is_rejected_without_affecting_other_address(self):
        self.add_product("USA_FAST",20)
        checked=[]
        with self.assertRaisesRegex(ValueError,"bad logo"):
            stage_core(self.api,fixtures.REPO,self.root/"failed",self.root/"fail-work","new",
                fetch=self.public.__getitem__,check=lambda *a:(_ for _ in ()).throw(ValueError("bad logo")),scope="USA_FAST")
        self.add_product("DE_PLUTO",21)
        retained=stage_core(self.api,fixtures.REPO,self.root/"ok",self.root/"ok-work","new",
            fetch=self.public.__getitem__,check=lambda p,n:checked.extend(p) or {"status":"passed"},scope="DE_PLUTO")
        self.assertEqual(checked,["DE-PLUTO.xml.gz"])
        self.assertIn("USA-FAST.xml.gz",retained)

    def test_missing_optional_legacy_amazon_is_not_allowed_in_own_scope(self):
        with self.assertRaises(ValueError):
            validate_file_set([],"DE_AMAZON")

    def test_independent_schedule_and_events_cover_exactly_nine_addresses(self):
        self.assertEqual(len(set(TIMES.values())),9)
        self.assertEqual(set(NAMES.values()),set(SCOPES))
        for tick,scope in TIMES.items():
            self.assertEqual(choose("schedule",schedule=tick),scope)
        for label,scope in NAMES.items():
            self.assertEqual(choose("workflow_run",producer=label),scope)
        with self.assertRaises(KeyError):
            choose("workflow_run",producer="Update USA EPG")

    def test_samsung_and_master_can_reconcile_approved_projection_separately(self):
        from release_policy import MASTER_PROJECTIONS
        projection=MASTER_PROJECTIONS[0]
        ids=projection["ids"]
        def source(name,ids):
            path=self.root/name
            guide(path,ids)
            root=ET.fromstring(gzip.decompress(path.read_bytes()))
            for c in root.findall("channel"):
                c.find("display-name").text=projection["expected_name"]
            path.write_bytes(gzip.compress(ET.tostring(root),mtime=0))
            return path
        master=source("master.gz",ids)
        samsung=source("samsung.gz",ids[1:])
        reconcile({"DE-MASTER.xml.gz":master},self.root/"master-solo","DE_MASTER")
        reconcile({"DE-SAMSUNG.xml.gz":samsung},self.root/"samsung-solo","DE_SAMSUNG")
        self.assertEqual(set(inventory(self.root/"master-solo/de.xml.gz")),{projection["master_id"]})
        self.assertEqual(set(inventory(self.root/"samsung-solo/samsung.xml.gz")),set(ids[1:]))

    def test_usa_category_mapping_keeps_us_prefix(self):
        path=self.root/"source-fast.xml.gz";guide(path,["Fast.us"])
        reconcile({"USA-FAST.xml.gz":path},self.root/"fast-solo","USA_FAST")
        root=ET.fromstring(gzip.decompress((self.root/"fast-solo/usa-fast.xml.gz").read_bytes()))
        self.assertTrue(root.find("channel/display-name").text.startswith("US • "))

    def test_real_single_product_validation_roundtrip(self):
        from unittest.mock import patch
        from prepare_independent_product import prepare,THRESHOLDS
        from release_bundle import sha256
        old=self.root/"old-pluto.xml.gz";new=self.root/"new-pluto.xml.gz"
        guide(old,["PlutoTV.de.fixture"]);guide(new,["PlutoTV.de.fixture"])
        out=self.root/"reconciled-pluto"
        with patch.dict(THRESHOLDS,{"DE_PLUTO":(1,1)}):
            prepare("DE_PLUTO",new,out,old)
        report=json.loads((out/"reconciliation.json").read_text())
        self.assertEqual(report["lkg"]["status"],"passed")
        self.assertEqual(report["output_sha256"]["DE-PLUTO.xml.gz"], sha256(out/"pluto.xml.gz"))

    def test_amazon_selection_preserves_isolated_preferred_provider_aliases(self):
        config=json.loads((Path(__file__).resolve().parents[1]/"config/amazon-prime-de.json").read_text())
        channels={
            "PlutoTV.de.fixture": [{"name":"21 Jump Street [Pluto TV]", "display_aliases":["21 Jump Street"]}],
            "SamsungTVPlus.de.fixture": [{"name":"All Romance [Samsung TV Plus]", "display_aliases":["All Romance"]}],
            "Other.de@SD": [{"name":"Unrelated", "display_aliases":["Unrelated TV"]}],
            "DasErste.de@HD": [{"name":"Unexpected source display name"}],
        }
        self.assertEqual(set(select(channels,"amazon",{},config)),
                         {"PlutoTV.de.fixture","SamsungTVPlus.de.fixture","DasErste.de@HD"})

    def test_independent_master_cleanup_retains_published_platform_receivers_only(self):
        import subprocess
        import sys
        old=self.root/"old-master.xml.gz"
        source=self.root/"new-master.xml.gz"
        guide(old,["Native.de","SamsungTVPlus.de.existing"])
        guide(source,["Native.de","SamsungTVPlus.de.existing","SamsungTVPlus.de.new"])
        cfg=self.root/"cleanup.json"
        cfg.write_text(json.dumps({"drop_prefixes_from_master":["SamsungTVPlus."],
                                   "deduplicate_exact_schedules":False}))
        out=self.root/"master-retained.xml"
        args=[sys.executable,"scripts/finalize_master_epg.py","--input",str(source),
              "--output",str(out),"--config",str(cfg),"--report",str(self.root/"cleanup.csv"),
              "--baseline",str(old)]
        subprocess.run(args+["--preserve-existing-platform-ids"],check=True)
        self.assertEqual(set(inventory(out.with_suffix(".xml.gz"))),
                         {"Native.de","SamsungTVPlus.de.existing"})
        original=ET.fromstring(gzip.decompress(source.read_bytes()))
        candidate=ET.fromstring(gzip.decompress(out.with_suffix(".xml.gz").read_bytes()))
        def events(root):
            return [(p.attrib,p.findtext("title")) for p in root.findall("programme")
                    if p.get("channel")=="SamsungTVPlus.de.existing"]
        self.assertEqual(events(original),events(candidate))
        subprocess.run(args,check=True)
        self.assertEqual(set(inventory(out.with_suffix(".xml.gz"))),{"Native.de"})

