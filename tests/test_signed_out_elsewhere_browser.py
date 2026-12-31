"""Signing out in one window while another window of the same browser is open (#209 rows 35 to 38, 42, 43, 68,
82, 83, 89 to 92 and 118), in a real browser: scripts/playwright-signed-out-elsewhere.mjs. Synthetic data and the mock AI only, no
paid AI. Its five parts have a server and a browser each, so they run side by side."""
from concurrent.futures import ThreadPoolExecutor
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = {
    'everyWindow': (
        'theOtherWindowsGoToTheSignedOutPageByThemselves',
        'anUnsavedChangeWaitsForTheSamePerson',
        'aWindowWithAHalfTypedReMessageStaysOpen',
        'aWindowWithAHalfTypedProfileNameStaysOpen',
        'aSignOutHeardLateLeavesTheWindowAsItIs',
        'logoutWorksAfterSigningInAgainElsewhere',
        'aLogoutRefusedAgainIsSaid',
        'aLogoutTheServerNeverAnswersIsSaid',
        'aLogoutOfAnEndedSignInAsksNothingMore',
        'aLateClearingWithoutStorageFailsQuietly',
        'aFileStoreAnotherWindowHoldsDoesNotStopLogout',
        'aVerySlowSignOutNeverTakesTheChange',
        'aWindowAsksAgainUntilItHasAnAnswer',
        'aNewQuoteLeavesOnceItsFileIsRead',
        'aForeignAnswerToLogoutDoesNotSignOut',
    ),
    'goesOnAgain': (
        'aHalfTypedReMessageGoesOutAfterARefusedRequest',
        'aReMessageSentWhileSignedOutGoesBackIntoItsBox',
        'aReMessageThatMeetsTheEndedSignInIsInTheChatAfterwards',
        'unsavedPricingEditsGoOutAfterARefusedSave',
        'anOpenCellStaysOpenWhenTheWindowGoesOn',
        'cancelAtLogoutStaysOnTheQuoteOnceSignedInAgain',
        'aDeleteAndAPreviewGoOutUnderTheNewSignIn',
        'aWindowGoesOnAfterAFailedQuestion',
        'nothingGoesOutOnceSomebodyElseSignedIn',
        'nothingGoesOutOnceSignedOutAgain',
        'aNameStartedDuringTheQuestionHoldsTheWindowOnlyUntilItIsPutAway',
        'aWaitingAnalysisIsSaidEachTimeAndReadOnce',
        'aWaitingReReplyIsSaidEachTimeAndReadOnce',
        'theSignInMessageComesBackAtEachTry',
        'aSignInDuringTheWaitTakesTheMessageBack',
    ),
    'samePerson': (
        'theChangeIsThereAfterSigningInAgain',
        'aPictureAddedAfterItIsKept',
        'theOtherWindowSigningInFirstLeavesTheCopy',
        'aRefreshStillFindsTheWindowsOwnQuote',
        'aSignOutStillUnderWayDoesNotTakeTheChange',
        'anUntouchedWindowHiddenOrClosedAfterItKeepsNothing',
        'aNewQuoteNotSavedYetIsStillKept',
        'aRunningAnalysisIsStillKept',
        'aQuestionOfTheAiAndASizeStillOpenAreStillKept',
        'anAnalysisSignedOutHalfWayFinishes',
    ),
    'anotherPerson': (
        'theNextPersonsWorkIsLeftAlone',
        'aWindowWithoutItsStorageLeavesToo',
        'aWindowWithoutItsStorageLeavesTheNextPersonsFiles',
        'anotherPersonNeverSeesTheHalfTypedMessage',
        'anOldWindowsLogoutDoesNotSignTheNextPersonOut',
        'anotherPersonNeverSeesTheOpenQuote',
        'anotherPersonInTheSameWindowGetsNothing',
        'anotherPersonInTheOtherWindowGetsNothing',
        'anotherPersonNeverSeesTheRunningAnalysis',
        'anotherPersonNeverSeesTheAnalysisOnScreen',
    ),
    'freshTab': (
        'aFreshTabOfAnotherPersonStartsEmpty',
    ),
}


class SignedOutElsewhereBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        node = fixtures.require_node(cls('test_every_window_signs_out'))
        pool = ThreadPoolExecutor(len(CHECKS))
        cls.addClassCleanup(pool.shutdown, cancel_futures=True)
        cls.runs = {part: pool.submit(cls.run_script, node, part) for part in CHECKS}

    @staticmethod
    def run_script(node, part):
        with owned_browser_evidence_directory() as evidence_root:
            return subprocess.run(
                [node, 'scripts/playwright-signed-out-elsewhere.mjs', part],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )

    def passes(self, part):
        result = self.runs[part].result()
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS[part]:
            self.assertIn(f'"{name}": true', result.stdout, name)

    def test_every_window_signs_out(self):
        self.passes('everyWindow')

    def test_a_window_that_stayed_open_goes_on(self):
        self.passes('goesOnAgain')

    def test_the_same_person_signs_in_again_with_its_work(self):
        self.passes('samePerson')

    def test_another_person_never_gets_it(self):
        self.passes('anotherPerson')

    def test_another_person_starts_empty_in_a_fresh_tab(self):
        self.passes('freshTab')


if __name__ == '__main__':
    unittest.main()
