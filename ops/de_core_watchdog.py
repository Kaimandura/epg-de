#!/usr/bin/env python3
"""Independent, main-only recovery of the DE core producer / Pages chain.

Checks the actual public bytes, acts before the release freshness floor is
reached, and requests existing workflows only. It never writes EPG data,
changes channel membership, or deploys a test artifact.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from audit_programme_freshness import audit_file
from release_bundle import policy_digest
from release_policy import RELEASE_SCOPES
from stage_core_release import CORE_WORKFLOW, fetch_bundle
from stage_release import API, select_run
from verify_deployed_release import download

DEPLOY = "deploy-de-core-pages.yml"
LEGACY_DEPLOY = "deploy-epg-pages.yml"
LEAD = timedelta(hours=2)
GRACE = timedelta(minutes=10)
COOLDOWN = timedelta(minutes=30)
CORE_FILES = tuple(RELEASE_SCOPES["DE_CORE"])


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def key(run):
    if not run:
        return (0, 0)
    return int(run.get("run_id", run.get("id", 0))), int(run.get("run_attempt", 1))


def list_runs(api, workflow):
    return api.get(f"/actions/workflows/{workflow}/runs?branch=main&per_page=30")["workflow_runs"]


def active(runs):
    # Unknown non-completed status is conservatively considered active.
    return any(r.get("status") != "completed" for r in runs)


def recent(runs, now, cooldown, *, completed=False):
    field = "updated_at" if completed else "created_at"
    return any(now - timestamp(r.get(field) or r["created_at"]) < cooldown for r in runs)


def public_health(repository, now, workspace, fetch=download):
    owner, repo = repository.split("/")
    base = f"https://{owner.lower()}.github.io/{repo}/"
    result = {"status": "failed", "forecast": "failed", "producer": None,
              "integrity_ok": False, "manifest_readable": False,
              "products": {}, "errors": []}
    try:
        raw = fetch(base + "release.json")
        manifest = json.loads(raw)
        if manifest.get("schema") != 1:
            raise ValueError("unrecognized public manifest")
        result["manifest_readable"] = True
        producer = manifest["producers"]["DE_CORE"]
        if (producer.get("repository") != repository or producer.get("region") != "DE_CORE"
                or producer.get("test_only") is not False):
            raise ValueError("public DE_CORE manifest provenance mismatch")
        if not key(producer)[0]:
            raise ValueError("public producer ID missing")
        result["producer"] = {"run_id": key(producer)[0], "run_attempt": key(producer)[1]}
        for name in CORE_FILES:
            try:
                if manifest["product_origins"][name] != "DE_CORE":
                    raise ValueError("unexpected public product origin")
                expected = producer["files"][name]
                # Check the receiver URL itself, not only a cache-busted test URL.
                content = fetch(base + name)
                if len(content) != expected["bytes"] or hashlib.sha256(content).hexdigest() != expected["sha256"]:
                    raise ValueError("public bytes differ from release manifest")
                path = workspace / name
                path.write_bytes(content)
                silver = name == "DE-MASTER.xml.gz"
                current = audit_file(path, now, 4, require_silverline=silver)
                # Same gate shifted two hours forward, plus six continuous
                # hours from now, so no intermediate gap is hidden by the lead.
                ahead = audit_file(path, now, 6, require_silverline=silver)
                future = audit_file(path, now + LEAD, 4, require_silverline=silver)
                result["products"][name] = {
                    "current": current,
                    "forecast_status": "passed" if ahead["status"] == future["status"] == "passed" else "failed",
                    "forecast_gaps": ahead["gaps"] + future["gaps"],
                }
            except (OSError, EOFError, ValueError, KeyError, TypeError, SyntaxError, StopIteration) as exc:
                result["errors"].append(f"{name}: {exc}")
        if fetch(base + "release.json") != raw:
            raise ValueError("public release changed during verification; retry")
        result["integrity_ok"] = not result["errors"] and set(result["products"]) == set(CORE_FILES)
        if result["integrity_ok"]:
            if all(p["current"]["status"] == "passed" for p in result["products"].values()):
                result["status"] = "passed"
            if all(p["forecast_status"] == "passed" for p in result["products"].values()):
                result["forecast"] = "passed"
    except (OSError, EOFError, ValueError, KeyError, TypeError, SyntaxError, StopIteration) as exc:
        result["errors"].append(str(exc))
    return result


def candidate_needed(public, run):
    """New immutable candidate, or retry same producer only for bad public bytes."""
    if not run or not public["manifest_readable"]:
        return False
    actual, published = key(run), key(public["producer"])
    return actual > published or (actual == published and not public["integrity_ok"])


def candidate_health(api, repository, run, workspace, now, policy):
    """Only gauge whether retrying the existing strict deploy is worthwhile.
    The deploy workflow itself still verifies every logo, scope and artifact.
    """
    folder = workspace / "candidate"
    try:
        fetch_bundle(api, repository, run, "DE_CORE", CORE_WORKFLOW, folder, policy)
        details = {name: audit_file(folder / name, now, 4, require_silverline=name == "DE-MASTER.xml.gz")
                   for name in CORE_FILES}
        return {"status": "passed" if all(p["status"] == "passed" for p in details.values()) else "failed",
                "products": details}
    except (OSError, ValueError, KeyError, TypeError, EOFError, SyntaxError) as exc:
        return {"status": "failed", "error": str(exc)}


def decide(public, producer_runs, deploy_runs, candidate, candidate_check, now):
    """At most one dispatch per invocation; never interrupt or bypass a build."""
    if active(producer_runs) or active(deploy_runs):
        return "wait", "existing producer or Pages deployment active"
    if candidate_needed(public, candidate):
        if recent([candidate], now, GRACE, completed=True):
            return "wait", "allow normal completion-triggered deployment"
        if candidate_check and candidate_check["status"] == "passed":
            # Other scope deployments share concurrency, but all retries here
            # have the explicitly selected DE_CORE scope.
            if recent([r for r in deploy_runs if r.get("conclusion") != "skipped"], now, GRACE, completed=True):
                return "wait", "recent Pages attempt; avoid duplicate dispatch"
            return "deploy", "verified candidate is not yet publicly available"
    if public["status"] != "passed" or public["forecast"] != "passed":
        if recent(producer_runs, now, COOLDOWN):
            return "wait", "recent producer attempt; bounded retry"
        return "produce", "public coverage is insufficient or approaching expiry"
    return "none", "public hashes and minimum coverage plus lead passed"


def dispatch(repository, token, action, producer_run_id=None, producer_attempt=None):
    workflows = {"produce": (CORE_WORKFLOW, {}), "deploy": (DEPLOY, {"scope": "DE_CORE"})}
    workflow, inputs = workflows[action]
    if producer_run_id is not None or producer_attempt is not None:
        if (action != "deploy" or type(producer_run_id) is not int or type(producer_attempt) is not int
                or min(producer_run_id,producer_attempt) < 1):
            raise ValueError("invalid explicit producer dispatch")
        inputs.update(producer_run_id=str(producer_run_id), producer_attempt=str(producer_attempt))
    url = f"https://api.github.com/repos/{repository}/actions/workflows/{workflow}/dispatches"
    body = json.dumps({"ref": "main", "inputs": inputs}).encode()
    request = Request(url, method="POST", data=body, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "Content-Type": "application/json", "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "epg-de-publication-watchdog",
    })
    with urlopen(request, timeout=30) as response:
        if response.status not in (200, 201, 202, 204):
            raise ValueError(f"GitHub dispatch HTTP {response.status}")


def run_watchdog(api, repository, now, workspace, policy, fetch=download):
    public = public_health(repository, now, workspace, fetch)
    producers = list_runs(api, CORE_WORKFLOW)
    deployments = list_runs(api, DEPLOY) + list_runs(api, LEGACY_DEPLOY)
    candidate = None
    candidate_check = None
    try:
        candidate = select_run(producers, repository, CORE_WORKFLOW)
    except ValueError:
        pass
    if not active(producers) and not active(deployments) and candidate_needed(public, candidate):
        if not recent([candidate], now, GRACE, completed=True):
            candidate_check = candidate_health(api, repository, candidate, workspace, now, policy)
    action, reason = decide(public, producers, deployments, candidate, candidate_check, now)
    return {"checked_at": now.isoformat(), "public": public, "latest_candidate": key(candidate),
            "candidate_check": candidate_check, "action": action, "reason": reason}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    report = {"status": "failed", "action": "none"}
    try:
        repository = os.environ["GITHUB_REPOSITORY"]
        token = os.environ["GH_TOKEN"]
        if os.environ.get("GITHUB_REF") != "refs/heads/main" and not args.dry_run:
            raise ValueError("watchdog dispatch requires main")
        with tempfile.TemporaryDirectory() as work:
            report = run_watchdog(API(repository, token), repository, datetime.now(timezone.utc),
                                  Path(work), policy_digest(Path.cwd()))
        if report["action"] in {"produce", "deploy"} and not args.dry_run:
            explicit = report["latest_candidate"] if report["action"] == "deploy" else (None, None)
            dispatch(repository, token, report["action"], *explicit)
            report["dispatch"] = "accepted"
        elif args.dry_run:
            report["dispatch"] = "dry_run"
        report["status"] = report["public"]["status"]
    except Exception as exc:
        report["error"] = str(exc)
        report["status"] = "failed"
    finally:
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps({k: report.get(k) for k in ("status", "action", "reason", "dispatch", "error")}, ensure_ascii=False))
    # Never mark an expired or unavailable public file green just because a
    # recovery request was accepted. Actions retains the detailed report.
    return int(report["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
