"""Fail closed unless all changed paths belong to a reviewed admission scope."""
import argparse
import json
import subprocess
import sys

from verify_rennsteig_delta import TARGET, LOGO

RTL_PATHS = frozenset({
    ".github/workflows/test-rtlplus-admission.yml",
    ".github/workflows/test-rtlplus-four-admission.yml",
    ".github/workflows/test-release.yml",
    ".github/workflows/deploy-epg-pages.yml",
    "config/rtlplus-theme-logos.json",
    "docs/rtlplus-four-admission.md",
    "docs/rtlplus-theme-admission.md",
    "docs/independent-country-release.md",
    "scripts/refresh_exact_de_providers.py",
    "scripts/refresh_free_rtlplus.py",
    "scripts/refresh_rtlplus_themes.py",
    "scripts/verify_rtlplus_delta.py",
    "scripts/select_release_scope.py",
    "scripts/stage_core_release.py",
    "scripts/verify_core_candidate.py",
    "tests/test_free_rtlplus_admission.py",
    "tests/test_rtlplus_themes.py",
    "tests/test_stage_core_release.py",
    "tests/test_release_scope.py",
})

RENNSTEIG_PATHS = frozenset({
    ".github/workflows/test-release.yml",
    ".github/workflows/test-rennsteig-logo.yml",
    "config/logo-overrides.json",
    "docs/rennsteig-logo-repair.md",
    "scripts/select_release_scope.py",
    "scripts/verify_rennsteig_delta.py",
    "tests/test_release_scope.py",
    "tests/test_rennsteig_logo.py",
    "tests/test_rennsteig_delta.py",
})

CRIMETIME_PATHS = frozenset({
    ".github/workflows/update-de-core.yml",
    ".github/workflows/test-release.yml",
    "scripts/select_release_scope.py",
    "scripts/refresh_crimetime.py",
    "scripts/verify_crimetime_incident.py",
    "tests/test_crimetime_repair.py",
    "tests/fixtures/crimetime-incident.json",
    "tests/test_release_scope.py",
})

def select(paths, base_overrides=None, head_overrides=None):
    paths = set(paths)
    if paths == CRIMETIME_PATHS:
        return "CRIMETIME_REPAIR"
    if (paths <= RENNSTEIG_PATHS and "config/logo-overrides.json" in paths
            and isinstance(base_overrides, dict) and isinstance(head_overrides, dict)
            and base_overrides.get(TARGET) != LOGO
            and head_overrides == {**base_overrides, TARGET: LOGO}):
        return "RENNSTEIG_LOGO_DELTA"
    if paths and paths <= RTL_PATHS and paths & {"scripts/refresh_free_rtlplus.py", "scripts/refresh_rtlplus_themes.py"}:
        return "RTL_DELTA"
    return "legacy-global"

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base")
    parser.add_argument("--head")
    args = parser.parse_args()
    paths = [line.rstrip("\n") for line in sys.stdin if line.strip()]
    base = head = None
    if args.base and args.head and set(paths) <= RENNSTEIG_PATHS and "config/logo-overrides.json" in paths:
        def overrides(ref):
            return json.loads(subprocess.check_output(
                ["git", "show", f"{ref}:config/logo-overrides.json"]))
        base, head = overrides(args.base), overrides(args.head)
    print(select(paths, base, head))
