"""A running analysis or Re message is found again instead of started again: after the status limit, a refresh, a server
error or a new sign-in (#209).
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
    'reKeepsItsJob:serverError500',
    'reKeepsItsJob:gateway502',
    'reKeepsItsJob:proxyPage200',
    'reKeepsItsJob:lostStartAnswer',
    'reAtTheLimitWithTheChatClosed:carryOnThenRe',
    'reAtTheLimitWithTheChatClosed:refreshedAndStillNoAnswer',
    'reAtTheLimitWithTheChatClosed:lineChanged',
    'reAtTheLimitWithTheChatClosed:reAnalysed',
    'reAtTheLimitWithTheChatClosed:anotherLine',
    'signInKeepsTheReply:whileItIsAnswered',
    'signInKeepsTheReply:refreshedPage',
    'signInKeepsTheReply:startRefused',
    'signInKeepsTheReply:anotherPerson',
    'signInKeepsTheReply:arrivedNotApplied',
    'signInKeepsTheReply:arrivedWithAQuestion',
    'signInKeepsTheReply:arrivedAnotherPerson',
    'reKeepsItsJob:atTheLimitThenRefresh',
    'reKeepsItsJob:lookupAfterRefresh',
    'savesStayUnderTheLimit',
)


class AnalysisKeptBrowserTest(unittest.TestCase):
    def test_a_kept_job_is_found_again(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-analysis-kept.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS:
            self.assertIn(f'"{name}": true', result.stdout, name)


if __name__ == '__main__':
    unittest.main()
