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

    def test_canonical_receiver_id_uses_authentic_prior_id_not_new_hd(self):
        from prepare_independent_product import verify_retention
        old=self.root/"old-stable.gz"; raw=self.root/"raw-variants.gz"
        guide(old,["AXNBlack.de@SD"]);guide(raw,["AXNBlack.de@HD","AXNBlack.de@SD"])
        for path in (old,raw):
            root=ET.fromstring(gzip.decompress(path.read_bytes()))
            for channel in root.findall("channel"):
                channel.find("display-name").text="AXN Black"
            path.write_bytes(gzip.compress(ET.tostring(root),mtime=0))
        report=reconcile({"DE-MASTER.xml.gz":raw},self.root/"stable","DE_MASTER",
                         preferred_ids=set(inventory(old)))
        result=self.root/"stable/de.xml.gz"
        self.assertEqual(set(inventory(result)),{"AXNBlack.de@SD"})
        verify_retention(old,result)
        self.assertEqual({row["canonical_id"] for row in report["mapping"]},{"AXNBlack.de@SD"})
        self.assertEqual(report["outputs"]["DE-MASTER.xml.gz"]["programmes"],3)
        # Exact identity evidence, not merely a name, is required.
        root=ET.fromstring(gzip.decompress(raw.read_bytes()))
        for p in root.findall("programme"):
            if p.get("channel")=="AXNBlack.de@SD":
                p.find("title").text="Different "+p.findtext("title")
        raw.write_bytes(gzip.compress(ET.tostring(root),mtime=0))
        reconcile({"DE-MASTER.xml.gz":raw},self.root/"different","DE_MASTER",
                  preferred_ids=set(inventory(old)))
        self.assertEqual(set(inventory(self.root/"different/de.xml.gz")),
                         {"AXNBlack.de@HD","AXNBlack.de@SD"})

    def test_reviewed_existing_receiver_variants_remain_distinct(self):
        ids=["SkySport3.de@HD","SkySport3.de@SD","ntv.at@HD","ntv.at@SD",
             "sixxAustria.at@HD","sixxAustria.at@SD"]
        raw=self.root/"existing-receivers.gz";guide(raw,ids)
        root=ET.fromstring(gzip.decompress(raw.read_bytes()))
        for channel in root.findall("channel"):
            channel.find("display-name").text=channel.get("id").split("@")[0]
        raw.write_bytes(gzip.compress(ET.tostring(root),mtime=0))
        reconcile({"DE-MASTER.xml.gz":raw},self.root/"verified-variants","DE_MASTER",
                  preferred_ids=set(ids))
        self.assertEqual(set(inventory(self.root/"verified-variants/de.xml.gz")),set(ids))

    def test_samsung_migration_requires_actual_retained_identity(self):
        from prepare_independent_product import verify_retention,master_only_baseline
        old=self.root/"master-before.gz";new=self.root/"master-after.gz";sibling=self.root/"samsung-before.gz"
        guide(old,["Native.de","SamsungTVPlus.de.a"]);guide(new,["Native.de"])
        guide(sibling,["SamsungTVPlus.de.a"])
        self.assertEqual(verify_retention(old,new,sibling),["SamsungTVPlus.de.a"])
        filtered,ids=master_only_baseline(old,sibling,self.root/"filtered.gz")
        self.assertEqual(ids,["SamsungTVPlus.de.a"])
        self.assertEqual(set(inventory(filtered)),{"Native.de"})
        with self.assertRaisesRegex(ValueError,"published receiver IDs missing"):
            verify_retention(old,new)
        guide(sibling,["SamsungTVPlus.de.b"])
        with self.assertRaisesRegex(ValueError,"unproven Samsung ownership migration"):
            verify_retention(old,new,sibling)
        guide(sibling,["SamsungTVPlus.de.a"])
        root=ET.fromstring(gzip.decompress(sibling.read_bytes()))
        root.find("channel/display-name").text="wrong station"
        sibling.write_bytes(gzip.compress(ET.tostring(root),mtime=0))
        with self.assertRaisesRegex(ValueError,"unproven Samsung ownership migration"):
            verify_retention(old,new,sibling)
        with self.assertRaisesRegex(ValueError,"must only be in DE-SAMSUNG"):
            verify_retention(old,old,sibling)

    def test_official_retirements_do_not_exempt_other_receivers(self):
        from prepare_independent_product import verify_retention,master_only_baseline
        old=self.root/"old-retired.gz";new=self.root/"new-retired.gz";sibling=self.root/"retired-samsung.gz"
        guide(old,["Native.de","One.de@HD","ARDalpha.de@SD","tagesschau24.de@HD","LiloTV.de@SD","VolksmusikTV.de@SD","BVN.nl@SD"])
        guide(new,["Native.de"]);guide(sibling,["SamsungTVPlus.de.a"])
        verify_retention(old,new,sibling)
        filtered,_=master_only_baseline(old,sibling,self.root/"retired-filtered.gz")
        self.assertEqual(set(inventory(filtered)),{"Native.de"})
        from prepare_independent_product import archive_master_retirements
        archive=self.root/"archived.xml.gz"
        proof=archive_master_retirements(old,archive)
        self.assertEqual(set(proof["programme_counts"]),set(inventory(old))-{"Native.de"})
        a=ET.fromstring(gzip.decompress(archive.read_bytes()))
        b=ET.fromstring(gzip.decompress(old.read_bytes()))
        self.assertEqual([ET.tostring(x) for x in a], [ET.tostring(x) for x in b if (x.get("id") or x.get("channel"))!="Native.de"])
        guide(new,["Other.de"])
        with self.assertRaisesRegex(ValueError,"Native.de"):
            verify_retention(old,new,sibling)
        guide(new,["Native.de","One.de@HD"])
        with self.assertRaisesRegex(ValueError,"officially retired"):
            verify_retention(old,new,sibling)

    def test_1live_next_day_start_closes_truncated_terminal_source(self):
        from datetime import date,datetime,timedelta,timezone
        from prepare_independent_product import onet_1live_day,onet_1live_grid,refresh_1live,ONET_1LIVE,WDR_1LIVE
        from audit_programme_freshness import stamp
        from epg_schedule_quality import assess_schedule
        today=date(2027,1,2)
        def page(day):
            starts=[(day,"06:00","1LIVE"),(day,"09:00","1LIVE 396"),
                    (day,"14:00","1LIVE"),(day,"18:00","1LIVE Moving"),
                    (day,"22:00","1LIVE DJ Session"),(day+timedelta(days=1),"01:00","Die junge Nacht der ARD")]
            items=[{"position":i,"item":{"@type":"BroadcastEvent","name":title,"url":"https://programtv.onet.pl/tv/test",
                    "startDate":d.isoformat()+"T"+t+":00+01:00"}} for i,(d,t,title) in enumerate(starts,1)]
            return (f'<link rel="canonical" href="{ONET_1LIVE}"><h1>Program EinsLive</h1>'
                    f'<span class="date">Date <span>{day.isoformat()}</span></span>'
                    '<script type="application/ld+json">'+json.dumps({"@type":"ItemList","itemListElement":items})+'</script>').encode()
        def fetch(url):
            return page(today+timedelta(days=int(url.split("=")[-1])))
        now=datetime(2027,1,2,21,0,29,tzinfo=timezone.utc)
        rows,evidence=onet_1live_grid(now,fetch)
        self.assertEqual(len(evidence),4)
        self.assertTrue(assess_schedule(rows,now,24,timedelta(0),minimum_contiguous_hours=24).adequate)
        night=next(p for p in rows if p.get("start")=="20270103000000 +0000")
        self.assertEqual(night.get("stop"),"20270103050000 +0000")
        self.assertEqual(night.findtext("title"),"Die junge Nacht der ARD")
        self.assertFalse(any(p.get("start")=="20270105000000 +0000" for p in rows))
        with self.assertRaisesRegex(ValueError,"page date mismatch"):
            onet_1live_day(page(today),today+timedelta(days=1))
        old=self.root/"old-1live.gz";raw=self.root/"raw-1live.gz";new=self.root/"new-1live.gz"
        guide(old,[WDR_1LIVE,"Native.de"])
        root=ET.fromstring(gzip.decompress(old.read_bytes()))
        for p in root.findall("programme"):
            if p.get("channel")==WDR_1LIVE: root.remove(p)
        relevant=[p for p in rows if stamp(p.get("start")).date()==today][:5]
        for p in relevant:
            # Authentic source titles; upstream bug removes continuity at last daily row.
            if p.get("start")=="20270102210000 +0000":
                p.set("stop","20270102220000 +0000")
            root.append(p)
        old.write_bytes(gzip.compress(ET.tostring(root),mtime=0))
        candidate=ET.fromstring(gzip.decompress(old.read_bytes()))
        for node in list(candidate):
            if (node.get("id") or node.get("channel"))==WDR_1LIVE:
                candidate.remove(node)
        raw.write_bytes(gzip.compress(ET.tostring(candidate),mtime=0))
        result,report=refresh_1live(raw,old,new,now,fetch)
        self.assertEqual(result,new)
        self.assertEqual(report["status"],"verified_exact_source")
        changed=ET.fromstring(gzip.decompress(new.read_bytes()))
        self.assertEqual([ET.tostring(x) for x in changed if (x.get("id") or x.get("channel"))=="Native.de"],
                         [ET.tostring(x) for x in candidate])
        self.assertIn(WDR_1LIVE,inventory(new))

    def test_recover_only_unmodified_current_baseline(self):
        from datetime import datetime,timezone
        from prepare_independent_product import recover_missing_current_master
        old=self.root/"old-current.gz";raw=self.root/"raw-current.gz"
        guide(old,["Current.de","Stale.de","Silverline.de"])
        guide(raw,["Native.de"])
        root=ET.fromstring(gzip.decompress(old.read_bytes()))
        for p in root.findall("programme"):
            if p.get("channel") in {"Current.de","Silverline.de"}:
                p.set("start","20261219100000 +0000")
                p.set("stop","20261219160000 +0000")
        # Exactly one unchanged event per current channel, avoiding overlap.
        for cid in ("Current.de","Silverline.de"):
            for p in [n for n in root.findall("programme") if n.get("channel")==cid][1:]:
                root.remove(p)
        old.write_bytes(gzip.compress(ET.tostring(root),mtime=0))
        result,restored=recover_missing_current_master(raw,old,self.root/"recovered.gz",
                                                       datetime(2026,12,19,11,tzinfo=timezone.utc))
        self.assertEqual([x["id"] for x in restored],["Current.de"])
        self.assertEqual(set(inventory(result)),{"Native.de","Current.de"})
        actual=ET.fromstring(gzip.decompress(result.read_bytes()))
        self.assertEqual(ET.tostring(actual.find("programme[@channel='Current.de']")),
                         ET.tostring(root.find("programme[@channel='Current.de']")))

    def test_retention_rejects_unresolved_multiple_published_ids(self):
        from prepare_independent_product import verify_retention
        old=self.root/"old-both.gz";guide(old,["AXNBlack.de@HD","AXNBlack.de@SD"])
        root=ET.fromstring(gzip.decompress(old.read_bytes()))
        for channel in root.findall("channel"):
            channel.find("display-name").text="AXN Black"
        old.write_bytes(gzip.compress(ET.tostring(root),mtime=0))
        reconcile({"DE-MASTER.xml.gz":old},self.root/"both","DE_MASTER",
                  preferred_ids=set(inventory(old)))
        with self.assertRaisesRegex(ValueError,"published receiver IDs missing"):
            verify_retention(old,self.root/"both/de.xml.gz")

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

