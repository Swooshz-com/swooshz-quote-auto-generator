"""A finished analysis is checked the same with and without a refresh while it ran, and one with no usable quote basis
leaves the quote as it was (#209). A section may have any name, also a word for a secret, and a result the page cannot
show ends as a failed analysis (#445).
Synthetic data and the mock AI only, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'resultChecked:kept:noRefresh',
    'resultChecked:kept:afterRefresh',
    'resultChecked:otherRun:noRefresh',
    'resultChecked:otherRun:afterRefresh',
    'resultChecked:changedReference:noRefresh',
    'resultChecked:changedReference:afterRefresh',
    'resultChecked:noItems:noRefresh',
    'resultChecked:noItems:afterRefresh',
    'resultChecked:noBasis:noRefresh',
    'resultChecked:noBasis:afterRefresh',
    'resultChecked:questions:noRefresh',
    'resultChecked:questions:afterRefresh',
    'resultChecked:questionsOnly:noRefresh',
    'resultChecked:questionsOnly:afterRefresh',
    'questionsOnlySaysTheSameBothWays',
    'secretWordNames:noRefresh',
    'secretWordNames:afterRefresh',
    'unusableResultFails:noRefresh',
    'unusableResultFails:afterRefresh',
    'emptyResultLeavesTheQuote:noRefresh',
    'emptyResultLeavesTheQuote:afterRefresh',
)


class AnalysisResultsBrowserTest(unittest.TestCase):
    def test_a_result_is_checked_the_same_after_a_refresh(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-analysis-results.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS:
            self.assertIn(f'"{name}": true', result.stdout, name)


if __name__ == '__main__':
    unittest.main()
