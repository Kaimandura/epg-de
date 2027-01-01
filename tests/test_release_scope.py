import unittest
from select_release_scope import select

class ScopeTests(unittest.TestCase):
    def test_master_lifecycle_exact_paths(self):
        from select_release_scope import MASTER_LIFECYCLE_PATHS
        self.assertEqual(select(MASTER_LIFECYCLE_PATHS), "ADDRESS_SPLIT")
        self.assertEqual(select(MASTER_LIFECYCLE_PATHS | {"scripts/build_us_epgs.py"}), "legacy-global")

    def test_exact_delta(self):
        self.assertEqual(select(["scripts/refresh_free_rtlplus.py","scripts/stage_core_release.py"]), "RTL_DELTA")
    def test_unknown_or_empty_fails_closed(self):
        for paths in ([],["scripts/build_us_epgs.py"],["scripts/refresh_free_rtlplus.py","epg/usa.xml.gz"],["scripts/refresh_free_rtlplus.py","config/logo-overrides.json"]):
            self.assertEqual(select(paths), "legacy-global")

    def test_exact_rennsteig_config_only(self):
        from verify_rennsteig_delta import TARGET, LOGO
        base = {"other": "https://example.test/other.png"}
        head = {**base, TARGET: LOGO}
        paths = ["config/logo-overrides.json", "scripts/verify_rennsteig_delta.py"]
        self.assertEqual(select(paths, base, head), "RENNSTEIG_LOGO_DELTA")
        for changed in ({**head, "other": "https://example.test/different.png"},
                        {TARGET: LOGO}, {**base, TARGET: "https://wrong.test/logo.png"}):
            self.assertEqual(select(paths, base, changed), "legacy-global")
        self.assertEqual(select(paths + ["epg/usa.xml.gz"], base, head), "legacy-global")
        self.assertEqual(select(paths), "legacy-global")

    def test_exact_crimetime_repair_scope_fails_closed(self):
        from select_release_scope import CRIMETIME_PATHS
        self.assertEqual(select(CRIMETIME_PATHS), "CRIMETIME_REPAIR")
        self.assertEqual(select(CRIMETIME_PATHS | {"config/logo-overrides.json"}), "legacy-global")
        self.assertEqual(select(CRIMETIME_PATHS - {"scripts/verify_crimetime_incident.py"}), "legacy-global")

    def test_exact_astra_delta_scope_fails_closed(self):
        from select_release_scope import ASTRA_PATHS
        self.assertEqual(select(ASTRA_PATHS, astra_hook_exact=True), "ASTRA_DELTA")
        self.assertEqual(select(ASTRA_PATHS), "legacy-global")
        self.assertEqual(select(ASTRA_PATHS | {"config/logo-overrides.json"}, astra_hook_exact=True), "legacy-global")
        self.assertEqual(select(ASTRA_PATHS - {"scripts/verify_astra_delta.py"}, astra_hook_exact=True), "legacy-global")
