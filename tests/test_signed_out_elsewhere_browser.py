"""Signing out in one window while another window of the same browser is open (#209 rows 35 to 38, 42, 43, 68, 82, 83, 89 to
92 and 118), in a real browser: scripts/playwright-signed-out-elsewhere.mjs. Synthetic data and the mock AI only, no paid AI.
The same person's windows that go on or keep their work are in test_signed_out_elsewhere_goes_on_browser."""
import unittest

from tests.signed_out_elsewhere_support import SignedOutElsewhereParts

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


class SignedOutElsewhereBrowserTest(SignedOutElsewhereParts, unittest.TestCase):
    checks = CHECKS

    def test_every_window_signs_out(self):
        self.passes('everyWindow')

    def test_another_person_never_gets_it(self):
        self.passes('anotherPerson')

    def test_another_person_starts_empty_in_a_fresh_tab(self):
        self.passes('freshTab')


if __name__ == '__main__':
    unittest.main()
