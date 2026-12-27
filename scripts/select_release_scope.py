"""Fail closed unless all changed paths belong to a reviewed admission scope."""
import sys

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

def select(paths):
    paths = set(paths)
    if paths and paths <= RTL_PATHS and paths & {"scripts/refresh_free_rtlplus.py", "scripts/refresh_rtlplus_themes.py"}:
        return "RTL_DELTA"
    return "legacy-global"

if __name__ == "__main__":
    print(select(line.rstrip("\n") for line in sys.stdin if line.strip()))
