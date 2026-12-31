"""A quote saved while a colon before a number became a space ("22 00") opens, keeps its prices, asks for nothing new at
Confirm and gives the same Excel (#334 row 57), walked in the real UI with a synthetic AI reply. No paid AI."""
import json
import os
import subprocess
import unittest

from tests import test_webapp as fixtures
from tests.rendered_browser_support import owned_browser_evidence_directory


class SavedColonsBrowserTest(unittest.TestCase):
    def test_a_quote_saved_before_colons_were_kept_reads_and_costs_the_same(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-saved-colons.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=280,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertEqual(json.loads(result.stdout[result.stdout.index('{'):])['status'], 'PASS')


if __name__ == '__main__':
    unittest.main()
