"""Signing out in one window while another window of the same browser is open (#209 row 35), in a real browser:
scripts/playwright-signed-out-elsewhere.mjs. Synthetic data and the mock AI only, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'theChangeIsThereAfterSigningInAgain',
    'aPictureAddedAfterItIsKept',
    'theOtherWindowSigningInFirstLeavesTheCopy',
    'aRefreshStillFindsTheWindowsOwnQuote',
    'aSignOutStillUnderWayDoesNotTakeTheChange',
    'anUntouchedWindowClosedAfterItKeepsNothing',
    'anUntouchedWindowHiddenAfterItKeepsNothing',
    'aNewQuoteNotSavedYetIsStillKept',
    'aRunningAnalysisIsStillKept',
    'aQuestionOfTheAiIsStillKept',
    'aSizeStillOpenIsStillKept',
    'anAnalysisSignedOutHalfWayFinishes',
    'anotherPersonNeverSeesTheOpenQuote',
    'anotherPersonInTheSameWindowGetsNothing',
    'anotherPersonInTheOtherWindowGetsNothing',
    'anotherPersonNeverSeesTheRunningAnalysis',
    'anotherPersonNeverSeesTheAnalysisOnScreen',
)


class SignedOutElsewhereBrowserTest(unittest.TestCase):
    def test_the_other_window_signs_in_again_with_its_work_and_only_for_the_same_person(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-signed-out-elsewhere.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS:
            self.assertIn(f'"{name}": true', result.stdout, name)


if __name__ == '__main__':
    unittest.main()
