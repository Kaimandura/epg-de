import unittest
from unittest.mock import patch
from verify_core_candidate import select_candidate

REPO = "Kaimandura/epg-de"
HEAD = "1" * 40


def run(**kwargs):
    value = {"id": 1, "head_sha": HEAD, "head_branch": "fix/de-core-independent",
             "event": "push", "path": ".github/workflows/test-live-de-core.yml",
             "repository": {"full_name": REPO}, "head_repository": {"full_name": REPO},
             "status": "completed", "conclusion": "success"}
    value.update(kwargs)
    return value


class API:
    def __init__(self, rows): self.rows = rows
    def get(self, path): return {"workflow_runs": self.rows}


class CandidateSelectionTest(unittest.TestCase):
    def test_exact_head_same_repo_only(self):
        result = select_candidate(API([run(id=8,head_sha="2"*40), run(id=9,head_repository={"full_name": "other/repo"}), run()]), REPO, HEAD)
        self.assertEqual(result["id"], 1)

    def test_failed_latest_exact_head_blocks(self):
        with self.assertRaisesRegex(ValueError, "did not pass"):
            select_candidate(API([run(), run(id=2,conclusion="failure")]), REPO, HEAD)

    def test_no_candidate_blocks(self):
        with self.assertRaises(TimeoutError):
            select_candidate(API([run(head_sha="2"*40)]), REPO, HEAD, wait_minutes=0)

    def test_scoped_repair_matches_only_approved_exact_branch(self):
        branch = "repair/arirang-logo-de-release-20261223"
        result = select_candidate(API([run(id=8), run(id=9, head_branch=branch)]), REPO, HEAD, branch=branch)
        self.assertEqual(result["id"], 9)
        with self.assertRaisesRegex(ValueError, "unapproved"):
            select_candidate(API([run(head_branch="other-repair")]), REPO, HEAD, wait_minutes=0, branch="other-repair")
