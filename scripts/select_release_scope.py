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

ASTRA_PATHS = frozenset({
    ".github/workflows/update-de-core.yml",
    ".github/workflows/test-release.yml",
    "scripts/select_release_scope.py",
    "scripts/refresh_new_astra.py",
    "scripts/verify_astra_delta.py",
    "tests/fixtures/astra_2027_starts.json",
    "tests/test_refresh_new_astra.py",
    "tests/test_release_scope.py",
})

ADDRESS_SPLIT_PATHS = frozenset({
    ".github/workflows/deploy-product-pages.yml",
    ".github/workflows/deploy-de-core-pages.yml",
    ".github/workflows/deploy-epg-pages.yml",
    ".github/workflows/update-de-core.yml",
    ".github/workflows/update-epg.yml",
    ".github/workflows/update-usa-epg.yml",
    ".github/workflows/update-magenta.yml",
    ".github/workflows/watch-de-core-publication.yml",
    ".github/workflows/test-release.yml",
    "scripts/stage_core_release.py",
    "scripts/stage_split_release.py",
    "scripts/release_policy.py",
    "scripts/reconcile_release.py",
    "scripts/audit_programme_freshness.py",
    "scripts/build_us_epgs.py",
    "scripts/export_platform_epgs.py",
    "scripts/export_amazon_epg.py",
    "scripts/prepare_independent_product.py",
    "scripts/finalize_master_epg.py",
    "scripts/select_individual_de_candidates.py",
    "scripts/select_product_deployment.py",
    "scripts/verify_magenta_split_candidate.py",
    "scripts/select_magenta_candidates.py",
    "scripts/refresh_magenta_candidates.py",
    "tests/test_magenta_split.py",
    "tests/test_programme_freshness.py",
    "tests/test_master_projection.py",
    "scripts/verify_independent_address_candidates.py",
    "scripts/select_release_scope.py",
    "tests/test_independent_product_release.py",
    "docs/independent-addresses.md",
} | {".github/workflows/update-product-"+scope+".yml" for scope in
     ("de-master","de-samsung","de-pluto","de-amazon","usa-master","usa-fast","usa-local","usa-sports")})

MASTER_LIFECYCLE_PATHS = frozenset({
    ".github/workflows/update-product-de-master.yml",
    "scripts/release_policy.py", "scripts/reconcile_release.py",
    "scripts/prepare_independent_product.py", "scripts/validate_de_master.sh",
    "scripts/verify_independent_address_candidates.py",
    "scripts/verify_magenta_split_candidate.py", "scripts/select_release_scope.py",
    "tests/test_independent_product_release.py", "tests/test_release_scope.py",
    "docs/channel-lifecycle-2027.md", "tests/test_master_projection.py",
    "tests/test_master_release_validation.py", "tests/test_magenta_split.py",
})
def select(paths, base_overrides=None, head_overrides=None, astra_hook_exact=False):
    paths = set(paths)
    if paths == MASTER_LIFECYCLE_PATHS:
        return "ADDRESS_SPLIT"  # same exact independent DE Master artifact proof
    if paths == ASTRA_PATHS and astra_hook_exact:
        return "ASTRA_DELTA"
    if paths == CRIMETIME_PATHS:
        return "CRIMETIME_REPAIR"
    if (paths <= RENNSTEIG_PATHS and "config/logo-overrides.json" in paths
            and isinstance(base_overrides, dict) and isinstance(head_overrides, dict)
            and base_overrides.get(TARGET) != LOGO
            and head_overrides == {**base_overrides, TARGET: LOGO}):
        return "RENNSTEIG_LOGO_DELTA"
    if paths <= ADDRESS_SPLIT_PATHS and {".github/workflows/deploy-product-pages.yml","scripts/prepare_independent_product.py"} <= paths:
        return "ADDRESS_SPLIT"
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
    astra_hook_exact = False
    if args.base and args.head and set(paths) == ASTRA_PATHS:
        def workflow(ref):
            return subprocess.check_output(["git", "show", f"{ref}:.github/workflows/update-de-core.yml"]).decode()
        original = workflow(args.base)
        anchor = "      - name: Quarantine DE-MASTER independently before platform gates\n"
        report = "            build/priority/crimetime-refresh.json\n"
        if original.count(anchor) == original.count(report) == 1:
            expected = original.replace(anchor, "      - name: Admit verified new Astra programmes individually\n        run: python scripts/refresh_new_astra.py --master build/publish/de.xml --report build/priority/new-astra-refresh.json\n\n"+anchor).replace(report, report+"            build/priority/new-astra-refresh.json\n")
            astra_hook_exact = workflow(args.head) == expected
    print(select(paths, base, head, astra_hook_exact))

