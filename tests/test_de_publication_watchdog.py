"""Freshness recovery never weakens the existing DE_CORE release gate."""
import gzip
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "ops"))
from de_core_watchdog import CORE_FILES, candidate_needed, decide, public_health, dispatch

NOW = datetime(2026, 12, 27, 8, tzinfo=timezone.utc)
REPO = "owner/repo"
BASE = "https://owner.github.io/repo/"


def row(id, *, status="completed", conclusion="success", age=90, finished=30, attempt=1):
    return {"id": id, "run_attempt": attempt, "status": status, "conclusion": conclusion,
            "created_at": (NOW - timedelta(minutes=age)).isoformat(),
            "updated_at": (NOW - timedelta(minutes=finished)).isoformat()}


def public(status="passed", forecast="passed", integrity=True, run=5):
    return {"status": status, "forecast": forecast, "integrity_ok": integrity,
            "manifest_readable": True, "producer": {"run_id": run, "run_attempt": 1}}


class WatchdogDecisions(unittest.TestCase):
    def action(self, state, producer=(), deploy=(), candidate=None, check=None):
        return decide(state, list(producer), list(deploy), candidate, check, NOW)[0]

    def test_deploy_dispatch_pins_exact_producer(self):
        response=MagicMock()
        response.__enter__.return_value.status=204
        with patch("de_core_watchdog.urlopen",return_value=response) as opened:
            dispatch(REPO,"fake-token","deploy",42,2)
        request=opened.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/deploy-de-core-pages.yml/dispatches"))
        self.assertEqual(json.loads(request.data),{"ref":"main","inputs":{
            "scope":"DE_CORE","producer_run_id":"42","producer_attempt":"2"}})
        with self.assertRaises(ValueError):
            dispatch(REPO,"fake-token","deploy",42,None)

    def test_healthy_public_no_redundant_dispatch(self):
        self.assertEqual(self.action(public(), [row(5)], candidate=row(5)), "none")

    def test_expiring_or_expired_public_rebuilds(self):
        for state in (public(forecast="failed"), public("failed","failed")):
            self.assertEqual(self.action(state, [row(5)], candidate=row(5)), "produce")

    def test_existing_producer_or_pages_run_not_interrupted(self):
        state = public("failed","failed")
        self.assertEqual(self.action(state, [row(6,status="queued")]), "wait")
        self.assertEqual(self.action(state, deploy=[row(6,status="in_progress")]), "wait")

    def test_new_verified_candidate_replays_deploy(self):
        state = public("failed","failed")
        self.assertEqual(self.action(state, [row(6)], candidate=row(6), check={"status":"passed"}), "deploy")
        self.assertEqual(self.action(state, [row(6)], candidate=row(6), check={"status":"failed"}), "produce")

    def test_recent_completed_producer_allows_normal_deploy(self):
        self.assertEqual(self.action(public("failed","failed"), [row(6,finished=2)],
                                     candidate=row(6,finished=2), check={"status":"passed"}), "wait")

    def test_prior_failed_producer_cooldown(self):
        self.assertEqual(self.action(public("failed","failed"),
                                     [row(6,age=20,finished=10,conclusion="failure")]), "wait")

    def test_skipped_ch_trigger_does_not_block_de_recovery(self):
        self.assertEqual(self.action(public("failed","failed"), [row(6)],
                         [row(9,age=1,finished=1,conclusion="skipped")],
                         row(6), {"status":"passed"}), "deploy")

    def test_no_old_candidate_or_stale_republish(self):
        self.assertFalse(candidate_needed(public(run=7), row(6)))
        self.assertFalse(candidate_needed(public("failed","failed"), row(5)))
        self.assertTrue(candidate_needed(public("failed","failed",integrity=False), row(5)))
        self.assertTrue(candidate_needed(public(), row(5,attempt=2)))

    def test_no_missing_manifest_retry_deployment(self):
        state=public("failed","failed")
        state["manifest_readable"]=False
        self.assertEqual(self.action(state,[row(6)],candidate=row(6),check={"status":"passed"}), "produce")


class WatchdogPublicProof(unittest.TestCase):
    def fixture(self, hours=30, corrupt=None, mutate=False):
        result={}
        manifest={"schema":1,"producers":{"DE_CORE":{
            "repository":REPO,"region":"DE_CORE","test_only":False,"run_id":5,
            "run_attempt":1,"files":{}}},"product_origins":{}}
        stamp=lambda d:d.strftime("%Y%m%d%H%M%S %z")
        for name in CORE_FILES:
            root=ET.Element("tv")
            cid="Silverline.de" if name=="DE-MASTER.xml.gz" else "test.de"
            ET.SubElement(root,"channel",id=cid)
            ET.SubElement(root,"programme",channel=cid,start=stamp(NOW-timedelta(hours=1)),
                          stop=stamp(NOW+timedelta(hours=hours)))
            content=gzip.compress(ET.tostring(root))
            manifest["producers"]["DE_CORE"]["files"][name]={"bytes":len(content),"sha256":hashlib.sha256(content).hexdigest()}
            manifest["product_origins"][name]="DE_CORE"
            result[name]=content if name!=corrupt else content+b"tampered"
        manifest_data=json.dumps(manifest).encode()
        reads=0
        def fetch(url):
            nonlocal reads
            name=url.removeprefix(BASE).split("?")[0]
            if name=="release.json":
                reads+=1
                return manifest_data if not mutate or reads==1 else b'{}'
            return result[name]
        with tempfile.TemporaryDirectory() as work:
            return public_health(REPO,NOW,Path(work),fetch)

    def test_actual_fresh_public_bytes_and_forecast(self):
        result=self.fixture()
        self.assertEqual(result["status"],"passed")
        self.assertEqual(result["forecast"],"passed")
        self.assertTrue(result["integrity_ok"])

    def test_silverline_early_expiry(self):
        result=self.fixture(hours=25)
        self.assertEqual(result["status"],"passed")
        self.assertEqual(result["forecast"],"failed")

    def test_expired_data_not_green(self):
        result=self.fixture(hours=0)
        self.assertEqual(result["status"],"failed")
        self.assertTrue(result["integrity_ok"])

    def test_corrupt_bytes_and_concurrent_public_change_fail(self):
        for result in (self.fixture(corrupt="DE-MASTER.xml.gz"),self.fixture(mutate=True)):
            self.assertEqual(result["status"],"failed")
            self.assertFalse(result["integrity_ok"])
