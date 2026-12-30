"""A running analysis is found again instead of started again: after the status limit, a refresh or a new sign-in (#209).
Synthetic data and the mock AI only, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'reAnalyseInTheQuestionsUsesTheKeptAnalysis',
    'reAnalyseInTheQuestionsReadsTheTypedAnswer',
    'refreshKeepsAJobItCannotCompare:jobWithoutDigest',
    'refreshKeepsAJobItCannotCompare:fileNotToldApart',
    'questionsOnlyNextAsksNothing:sameTab',
    'questionsOnlyNextAsksNothing:refreshed',
    'questionsOnlyNextAsksNothing:openedElsewhere',
    'questionsOnlyNextAsksNothing:longFileNameElsewhere',
    'questionsOnlyNextAsksNothing:longFileNameRefreshed',
    'questionsOnlyNextAsksNothing:reAnalysedWithAnAddedFile',
    'questionsOnlyNextAsksNothing:fileAddedIsAsked',
    'questionsFileListStaysWithThem:nextQuote',
    'questionsFileListStaysWithThem:answered',
    'signInKeepsTheAnalysis:whileItRuns',
    'signInKeepsTheAnalysis:refreshedPage',
    'signInKeepsTheAnalysis:failedMeanwhile',
    'signInKeepsTheAnalysis:jobGone',
    'savesStayUnderTheLimit',
)


def run_group(test, group, checks):
    with owned_browser_evidence_directory() as evidence_root:
        result = subprocess.run(
            [fixtures.require_node(test), 'scripts/playwright-analysis-kept.mjs', group],
            env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
            text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
        )
    test.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
    test.assertIn('"status": "PASS"', result.stdout)
    for name in checks:
        test.assertIn(f'"{name}": true', result.stdout, name)


class AnalysisKeptBrowserTest(unittest.TestCase):
    def test_a_kept_analysis_is_found_again(self):
        run_group(self, 'analysis', CHECKS)


if __name__ == '__main__':
    unittest.main()
