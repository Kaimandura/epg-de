import unittest
from select_release_scope import select

class ScopeTests(unittest.TestCase):
    def test_exact_delta(self):
        self.assertEqual(select(["scripts/refresh_free_rtlplus.py","scripts/stage_core_release.py"]), "RTL_DELTA")
    def test_unknown_or_empty_fails_closed(self):
        for paths in ([],["scripts/build_us_epgs.py"],["scripts/refresh_free_rtlplus.py","epg/usa.xml.gz"],["scripts/refresh_free_rtlplus.py","config/logo-overrides.json"]):
            self.assertEqual(select(paths), "legacy-global")
