"""An analysis that is refused, fails or cannot start leaves the quote on its card, and a kept analysis or Re message is
found again instead of started again: after the status limit, a refresh, a server error or a new sign-in (#209). Two
quotes whose first analysis failed in one tab never show each other's reference (#250).
Synthetic data and the mock AI only, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'refusedReAnalyseKeepsTheCard:nothingToQuote:noRefresh',
    'refusedReAnalyseKeepsTheCard:aiError:noRefresh',
    'refusedReAnalyseKeepsTheCard:aiError:afterRefresh',
    'refusedReAnalyseKeepsTheCard:starterDraft:noRefresh',
    'refusedReAnalyseKeepsTheCard:changedReference:noRefresh',
    'reAnalyseCannotStartKeepsTheCard:startRefused',
    'reAnalyseCannotStartKeepsTheCard:startWithoutARun',
    'reAnalyseCannotStartKeepsTheCard:saveRefused',
    'reAnalyseCannotStartKeepsTheCard:refusedAfterRefresh',
    'refusedAnswersKeepTheQuestions',
    'reAnalyseInTheQuestionsUsesTheKeptAnalysis',
    'refreshKeepsAJobItCannotCompare:jobWithoutDigest',
    'refreshKeepsAJobItCannotCompare:fileNotToldApart',
    'signInKeepsTheAnalysis:whileItRuns',
    'signInKeepsTheAnalysis:refreshedPage',
    'signInKeepsTheAnalysis:failedMeanwhile',
    'signInKeepsTheAnalysis:jobGone',
    'twoFailedQuotesNeverShowEachOthersReference',
    'savesStayUnderTheLimit',
    'reKeepsItsJob:serverError500',
    'reKeepsItsJob:gateway502',
    'reKeepsItsJob:proxyPage200',
    'reKeepsItsJob:lostStartAnswer',
    'reKeepsItsJob:atTheLimitThenRefresh',
    'reKeepsItsJob:lookupAfterRefresh',
)


class AnalysisRefusedBrowserTest(unittest.TestCase):
    def test_a_refused_analysis_keeps_the_quote_and_a_kept_job_is_found_again(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-analysis-refused.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS:
            self.assertIn(f'"{name}": true', result.stdout, name)


if __name__ == '__main__':
    unittest.main()
