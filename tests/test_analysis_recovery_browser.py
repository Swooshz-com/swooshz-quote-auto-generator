"""A running analysis survives a bad status answer or a lost answer to its start, with one job start and one AI call, and a
resumed analysis is checked like a normal one (#209).
Synthetic data and the mock AI only, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'badStatusAnswerAskedAgain:serverError500',
    'badStatusAnswerAskedAgain:gateway502',
    'badStatusAnswerAskedAgain:unavailable503',
    'badStatusAnswerAskedAgain:proxyPage200',
    'badStatusAnswerAskedAgain:cutShortJson',
    'badStatusAnswerAskedAgain:emptyObject',
    'badStatusAnswerAskedAgain:proxyNotFound',
    'limitReachedKeepsTheJob:reAnalyse',
    'limitReachedKeepsTheJob:refresh',
    'lostStartAnswerFindsTheJob:connectionLost',
    'lostStartAnswerFindsTheJob:gateway502',
    'lostStartAnswerFindsTheJob:proxyPage200',
    'lostStartAnswerAndNoStatusKeepsTheJob',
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
    'emptyResultLeavesTheQuote:noRefresh',
    'emptyResultLeavesTheQuote:afterRefresh',
)


class AnalysisRecoveryBrowserTest(unittest.TestCase):
    def test_an_analysis_is_kept_through_bad_answers_and_checked_the_same_after_a_refresh(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-analysis-recovery.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS:
            self.assertIn(f'"{name}": true', result.stdout, name)


if __name__ == '__main__':
    unittest.main()
