"""Logging out does not lose unsaved work without a word (#209 rows 10, 11 and 17), in a real browser:
scripts/playwright-logout-keeps-work.mjs. Synthetic data and the mock AI only, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'nothingUnsavedAsksNothing',
    'theLastChangeIsSavedFirst',
    'aSaveTheServerFailsIsAsked',
    'logOutAnywayLosesOnlyWhatWasNamed',
    'logOutAnywayWorksOnAQuoteThePageCannotRead',
    'aFaultInLookingAtTheWorkStillAsks',
    'aBrowserThatRefusesItsStorageStillLogsOut',
    'aServerThatDoesNotAnswerDoesNotTrapStaff',
    'anEndedSignInIsAsked',
    'aPriceStaffAreStillTypingIsAsked',
    'aNewQuoteOnUploadIsAsked',
    'aRunningAnalysisIsAsked',
    'aQuoteUnreadableByThenIsAskedToo',
    'aRunningReAnalysisIsAsked',
    'anAnalysisThatEndsMeanwhileIsSaved',
    'aReMessageBeingAnsweredIsAsked',
    'aTickAlreadySavedIsNotCalledUnsaved',
    'aChangeThatHadToWaitIsSaved',
    'aReplyNotYetAppliedIsAsked',
    'anUnsentReMessageIsAsked',
    'anotherTabsUnsentChangeIsAsked',
    'thisTabsUnopenedCopyIsAsked',
    'anotherTabsAnalysisIsAsked',
)


class LogoutKeepsWorkBrowserTest(unittest.TestCase):
    def test_logout_saves_or_asks_before_work_is_lost(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-logout-keeps-work.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS:
            self.assertIn(f'"{name}": true', result.stdout, name)


if __name__ == '__main__':
    unittest.main()
