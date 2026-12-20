"""Read-only proof for an independent DE-core or CH PR: authenticated candidate, retained public bytes.

The candidate remains test_only. This never uploads a Pages deployment and does not
pretend a PR artifact is a successful main producer.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
from urllib.parse import urlencode

from release_bundle import policy_digest, verify, sha256
from release_policy import FILES, RELEASE_SCOPES, audit
from stage_release import API, extract_bundle
from stage_core_release import CORE_WORKFLOW, CH_WORKFLOW, OLD_WORKFLOWS, fetch_bundle, check_core
from verify_deployed_release import download

CANDIDATE_WORKFLOW = "test-live-de-core.yml"
CANDIDATE_BRANCH = "fix/de-core-independent"
CANDIDATE_SCOPES = {
    "DE_CORE": (CANDIDATE_WORKFLOW, CANDIDATE_BRANCH, "epg-live-test-de-core"),
    "CH": (CH_WORKFLOW, "fix/ch-master-v2", "epg-ch"),
}


def select_candidate(api, repository, head, wait_minutes=250, scope="DE_CORE"):
    workflow, branch, _ = CANDIDATE_SCOPES[scope]
    query = urlencode({"branch": branch, "event": "push", "head_sha": head, "per_page": 100})
    end = time.monotonic() + wait_minutes * 60
    while True:
        rows = api.get(f"/actions/workflows/{workflow}/runs?{query}")["workflow_runs"]
        matches = [r for r in rows if r.get("head_sha") == head
                   and r.get("head_branch") == branch
                   and r.get("event") == "push"
                   and r.get("path") == f".github/workflows/{workflow}"
                   and r.get("repository", {}).get("full_name") == repository
                   and r.get("head_repository", {}).get("full_name") == repository]
        if matches:
            run = max(matches, key=lambda x: x["id"])
            if run["status"] == "completed":
                if run["conclusion"] != "success":
                    raise ValueError(f"{scope} live candidate did not pass: {run['id']} ({run['conclusion']})")
                return run
        if time.monotonic() >= end:
            raise TimeoutError(f"no completed exact-head {scope} candidate")
        time.sleep(20)


def verify_candidate(api, repository, head, policy_hash, output, workspace, fetch=download, scope="DE_CORE"):
    _, _, prefix = CANDIDATE_SCOPES[scope]
    run = select_candidate(api, repository, head, scope=scope)
    want = f"{prefix}-{run['id']}-{run['run_attempt']}"
    artifacts = api.get(f"/actions/runs/{run['id']}/artifacts?per_page=100")["artifacts"]
    matches = [a for a in artifacts if a["name"] == want and not a["expired"]]
    if len(matches) != 1:
        raise ValueError("missing/ambiguous exact-head scoped artifact")
    artifact = matches[0]
    data = api.get(f"/actions/artifacts/{artifact['id']}/zip", binary=True)
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    if digest != artifact.get("digest"):
        raise ValueError("candidate archive digest mismatch")
    extract_bundle(data, output, scope)
    manifest = verify(output, scope, {"repository": repository, "source_sha": head,
                        "run_id": run["id"], "run_attempt": run["run_attempt"],
                        "policy_sha256": policy_hash, "test_only": True})
    current = {name: output / name for name in RELEASE_SCOPES[scope]}
    paths, retained = dict(current), {}
    aliases = list(json.loads((output / "audit.json").read_text())["aliases"])
    owner, repo = repository.split("/")
    base = f"https://{owner.lower()}.github.io/{repo}/"
    before = fetch(base + "release.json")
    previous = json.loads(before)
    if previous.get("schema") != 1:
        raise ValueError("unexpected retained release schema")
    for region, workflow in {**OLD_WORKFLOWS, "DE_CORE": CORE_WORKFLOW, "CH": CH_WORKFLOW}.items():
        if region == scope:
            continue
        old = previous["producers"].get(region)
        if old is None:
            if region == "CH" or (region == "DE_CORE" and scope == "DE_CORE"):
                continue
            raise ValueError(f"missing retained provenance {region}")
        old_run = api.get(f"/actions/runs/{old['run_id']}")
        destination = workspace / region
        authenticated = fetch_bundle(api, repository, old_run, region, workflow,
                                     destination, old["policy_sha256"])
        if authenticated != old:
            raise ValueError(f"retained {region} manifest not identical to trusted artifact")
        wanted = set(RELEASE_SCOPES[region]) & set(old["files"])
        if region == "DE" and (scope == "DE_CORE" or "DE_CORE" in previous["producers"]):
            wanted -= set(RELEASE_SCOPES["DE_CORE"])
        aliases.extend(json.loads((destination / "audit.json").read_text())["aliases"])
        for name in wanted:
            candidate = destination / name
            expected = sha256(candidate)
            if hashlib.sha256(fetch(base + name)).hexdigest() != expected:
                raise ValueError(f"retained public bytes do not match producer: {name}")
            paths[name] = candidate
            retained[name] = expected
    combined = audit(paths, aliases)
    if combined["status"] != "passed":
        raise ValueError("combined retained/core identity audit failed: " + json.dumps(combined)[:5000])
    strict = check_core(current, datetime.now(timezone.utc))
    if fetch(base + "release.json") != before:
        raise ValueError("public release changed during verification; rerun")
    return {"status": "passed", "test_only": True, "candidate": manifest, "artifact_id": artifact["id"],
            "artifact_digest": digest, "retained_unchanged": retained, "combined": combined,
            "strict_live_validation": strict, "previous_release_sha256": hashlib.sha256(before).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--head", required=True)
    parser.add_argument("--scope", choices=sorted(CANDIDATE_SCOPES), default="DE_CORE")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--pull-number", type=int, required=True)
    args = parser.parse_args()
    repository = os.environ["GITHUB_REPOSITORY"]
    api = API(repository, os.environ["GH_TOKEN"])
    # Scope is not merely a branch-name exemption: the PR must not change
    # published product files or independent USA source-builder/configuration.
    files = api.get(f"/pulls/{args.pull_number}/files?per_page=100")
    if len(files) >= 100:
        raise ValueError("scope must be manually split into smaller PRs")
    foreign = [f["filename"] for f in files if f["filename"].startswith(("epg/", "data/usa", "config/us-epg", "scripts/build_us_epgs", ".github/workflows/update-usa-epg"))]
    if foreign:
        raise ValueError(f"{args.scope} PR contains unrelated product/source changes: {foreign}")
    report = verify_candidate(api, repository, args.head, policy_digest(Path.cwd()), args.output, args.workspace, scope=args.scope)
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{args.scope} exact-head artifact and all retained public products verified; no publication performed.")


if __name__ == "__main__":
    main()
