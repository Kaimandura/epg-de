"""Regression tests for isolated CH release and combined producer provenance."""
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
import zipfile

from release_policy import MASTER_PROJECTIONS, master_projection, RELEASE_SCOPES
from release_bundle import seal
from validate_release_snapshot import snapshot_regions
from verify_core_candidate import select_candidate, verify_candidate
from test_country_scope import SwissStageTests, CH


class ProjectionAndSnapshotTests(unittest.TestCase):
    def test_identical_cross_producer_projection_definitions_are_deduplicated(self):
        alias = MASTER_PROJECTIONS[0]
        group = [SimpleNamespace(file="DE-MASTER.xml.gz", id=alias["master_id"],
                                 names={alias["expected_name"]})]
        self.assertEqual(master_projection(group, [alias, copy.deepcopy(alias)]), alias)

    def test_conflicting_projection_stays_blocked(self):
        alias = MASTER_PROJECTIONS[0]
        other = dict(alias, expected_name="Wrong name")
        group = [SimpleNamespace(file="DE-MASTER.xml.gz", id=alias["master_id"],
                                 names={alias["expected_name"]})]
        with self.assertRaisesRegex(ValueError, "unapproved member"):
            master_projection(group, [alias, other])

    def test_global_snapshot_requires_de_and_usa_but_ch_only_if_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(set(snapshot_regions(root)), {"DE", "USA"})
            (root / "ch.xml.gz").touch()
            self.assertEqual(set(snapshot_regions(root)), {"DE", "USA", "CH"})


class SwissCandidateTests(SwissStageTests):
    def make_candidate(self):
        self.add_swiss(False)
        repo = "owner/repo"
        head = "5" * 40
        row = {"id":5, "run_attempt":1, "head_sha":head, "conclusion":"success",
               "status":"completed","head_branch":"fix/ch-master-v2","event":"push",
               "path":".github/workflows/update-ch-master.yml",
               "repository":{"full_name":repo},"head_repository":{"full_name":repo}}
        bundle = self.root / "candidate-bundle"
        seal(self.root / "src4", bundle, "CH",
             {"repository":repo, "source_sha":head, "run_id":5, "run_attempt":1,
              "policy_sha256":"new", "test_only":True})
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for p in bundle.iterdir():
                archive.write(p, p.name)
        raw = data.getvalue()
        artifact = {"id":15, "name":"epg-ch-5-1", "expired":False,
                    "digest":"sha256:"+hashlib.sha256(raw).hexdigest()}
        query = urlencode({"branch":"fix/ch-master-v2","event":"push","head_sha":head,"per_page":100})
        self.api.data[f"/actions/workflows/update-ch-master.yml/runs?{query}"] = {"workflow_runs":[row]}
        self.api.data["/actions/runs/5/artifacts?per_page=100"]={"artifacts":[artifact]}
        self.api.data["/actions/artifacts/15/zip"]=raw
        return head

    def test_exact_ch_candidate_retains_every_other_public_file(self):
        head=self.make_candidate()
        before=dict(self.public)
        with patch("verify_core_candidate.check_core", side_effect=lambda paths,now: {"scope":sorted(paths)}):
            report=verify_candidate(self.api,"owner/repo",head,"new",self.root/"proof",self.root/"retained",
                                    fetch=self.public.__getitem__,scope="CH")
        self.assertTrue(report["test_only"])
        self.assertEqual(report["strict_live_validation"]["scope"],[CH])
        expected=set(RELEASE_SCOPES["DE_CORE"]) | {"DE-PLUTO.xml.gz","DE-AMAZON.xml.gz"} | set(RELEASE_SCOPES["USA"])
        self.assertEqual(set(report["retained_unchanged"]),expected)
        self.assertEqual(self.public,before)

    def test_ch_candidate_refuses_modified_published_de(self):
        head=self.make_candidate()
        self.public["https://owner.github.io/repo/DE-MASTER.xml.gz"]=b"corrupt"
        with patch("verify_core_candidate.check_core", return_value={"scope":[CH]}):
            with self.assertRaisesRegex(ValueError,"retained public bytes do not match producer"):
                verify_candidate(self.api,"owner/repo",head,"new",self.root/"proof",self.root/"retained",
                                 fetch=self.public.__getitem__,scope="CH")

    def test_ch_candidate_wrong_branch_never_accepted(self):
        head=self.make_candidate()
        query=urlencode({"branch":"fix/ch-master-v2","event":"push","head_sha":head,"per_page":100})
        self.api.data[f"/actions/workflows/update-ch-master.yml/runs?{query}"]["workflow_runs"][0]["head_branch"]="main"
        with self.assertRaises(TimeoutError):
            select_candidate(self.api,"owner/repo",head,wait_minutes=0,scope="CH")
