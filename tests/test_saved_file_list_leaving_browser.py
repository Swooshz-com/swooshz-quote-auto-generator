"""A quote left or copied while a file change, its save or the server's answer is still on its way (#209, PR 568 G2 H2, H3,
L7 and L9 to L12): the change reaches the server, or the page keeps it. The third group of scripts/playwright-saved-file-list.mjs,
in a file of its own for the time budget. Synthetic data, no paid AI."""
import unittest

from tests.test_saved_file_list_browser import run_group

CHECKS = (
    'quotesAreSavedWithTheirFiles',
    'aStallBeforeLeavingLosesNoFile',
    'aSlowAnswerBeforeLeavingLosesNoChange',
    'aFailedSecondSaveKeepsTheQuoteOpen',
    'aLateAnswerSendsTheListByItself',
    'aLateAnswerLeavesTheNextQuoteAlone',
    'aFileChangedDuringASaveIsSavedBeforeLeaving',
    'aFileStillBeingReadIsSavedBeforeLeaving',
    'aLogoStillBeingReadIsSavedBeforeLeaving',
    'aFileThatCannotBeReadSaysSoAfterBack',
    'aFileWhoseReadNeverEndsDoesNotHoldThePage',
    'aLogoWhoseReadNeverEndsDoesNotHoldThePage',
    'aSignInEndedWhileAFileIsReadLosesNothing',
    'aSignInEndedWhileAFileIsReadKeepsANewQuote',
    'leavingDoesNotWaitForTheBrowsersFileStore',
    'aNewQuoteHoldsAFileStillBeingRead',
    'aSignInEndedWhileACopyWaitsKeepsTheWork',
    'aCopyRefusedByAnEndedSignInGivesThePageBack',
    'confirmDoesNotCountAnOwedFileAsSaved',
    'aQuoteOpenedWithoutItsFileListKeepsTheFiles',
    'noCopyIsMadeWithoutTheFiles',
    'noNewQuoteIsSavedWithoutTheFiles',
    'aStalledReadDoesNotHoldANewQuote',
)


class SavedFileListLeavingBrowserTest(unittest.TestCase):
    def test_a_change_still_on_its_way_is_not_dropped_by_leaving_or_copying_the_quote(self):
        run_group(self, 'leaving', CHECKS)


if __name__ == '__main__':
    unittest.main()
