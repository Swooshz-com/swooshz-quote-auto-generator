"""A window left open over a sign-out in another window of the same browser goes on, or keeps its work, for the same person (#209
rows 35 to 38, 42, 43, 68, 82, 83, 89 to 92, 114, 117 to 120, 130 and 135), in a real browser: scripts/playwright-signed-out-elsewhere.mjs.
Synthetic data and the mock AI only, no paid AI."""
import unittest

from tests.signed_out_elsewhere_support import SignedOutElsewhereParts

CHECKS = {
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
    ),
    'asksAgain': (
        'aNameStartedDuringTheQuestionHoldsTheWindowOnlyUntilItIsPutAway',
        'aRefusalAfterTheSameSignInDoesNotStopTheWindow',
        'aWindowTypedInWhileItsCopyIsStoredLeaves',
        'aWindowWithoutRoomForItsCopyLeavesOnceThereIsSome',
        'aQuestionNeverTakesWhatStaffAreTyping',
        'anOpenCellGoesWithAWindowThatLeaves',
        'aWaitingAnalysisIsSaidEachTimeAndReadOnce',
        'aWaitingReReplyIsSaidEachTimeAndReadOnce',
        'theSignInMessageComesBackAtEachTry',
        'aSignInDuringTheWaitTakesTheMessageBack',
    ),
    'leftAlone': (
        'aBoxLeftOpenHoldsTheWindowForFiveMinutes',
        'everyBoxAWindowClosedIsNamedExceptOneTypedAgain',
        'aClosedPriceIsNamedAfterAnotherUnitAndOtherWordsForItsLine',
        'aClosedPriceIsNotNamedOnceItsLineIsIncluded',
        'aClosedPriceIsNamedAfterTheDeleteQuestion',
        'theOthersAreNamedWhenResetDraftPutBackOneClosedSize',
    ),
    'samePerson': (
        'theChangeIsThereAfterSigningInAgain',
        'aPictureAddedAfterItIsKept',
        'theOtherWindowSigningInFirstLeavesTheCopy',
        'aRefreshStillFindsTheWindowsOwnQuote',
        'aSignOutStillUnderWayDoesNotTakeTheChange',
        'aSecondSignOutStillUnderWayDoesNotTakeTheChange',
        'aSignOutThatFailsOrNeverEndsElsewhereHoldsNobody',
        'aPickedPricingReferenceIsThereAfterANewSignIn',
        'anUntouchedWindowHiddenOrClosedAfterItKeepsNothing',
        'aNewQuoteNotSavedYetIsStillKept',
        'aRunningAnalysisIsStillKept',
        'aQuestionOfTheAiAndASizeStillOpenAreStillKept',
        'anAnalysisSignedOutHalfWayFinishes',
    ),
}


class SignedOutElsewhereGoesOnBrowserTest(SignedOutElsewhereParts, unittest.TestCase):
    checks = CHECKS

    def test_a_window_that_stayed_open_goes_on(self):
        self.passes('goesOnAgain')

    def test_a_window_that_could_not_leave_asks_again(self):
        self.passes('asksAgain')

    def test_a_window_left_alone_leaves_with_a_box_open(self):
        self.passes('leftAlone')

    def test_the_same_person_signs_in_again_with_its_work(self):
        self.passes('samePerson')


if __name__ == '__main__':
    unittest.main()
