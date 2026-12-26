"""The message that a changed file or logo may not be saved says that everything else is saved (#209 row 34): it is shown
once that is true, and staff who only tick lines are told too. The fifth group of scripts/playwright-saved-file-list.mjs,
in a file of its own for the time budget. Synthetic data, no paid AI."""
import unittest

from tests.test_saved_file_list_browser import run_group

CHECKS = (
    'quotesAreSavedWithTheirFiles',
    'aRefusedSaveIsNotCalledSaved',
    'aSaveOnItsWayIsNotCalledSaved',
    'aStatedReasonIsKeptBesideHeldBackFiles',
    'whatBackSaysWaitsForARefusedSave',
    'aHeldBackLogoIsSaidWhenStaffOnlyTick',
    'anAmountStillTypedIsNotCalledSaved',
    'anAmountJustEnteredIsNotCalledSaved',
    'aBoxClosedWithoutAChangeStillSaysTheFiles',
    'filesReadMeanwhileAreNotCalledUnread',
    'aRefusedConfirmIsNotCalledSaved',
    'aRefusedOldPriceIsNotCalledSaved',
    'aConfirmWithoutAnAnswerIsNotCalledSaved',
)


class SavedFileListWordsBrowserTest(unittest.TestCase):
    def test_the_message_about_files_never_calls_other_work_saved_before_it_is(self):
        run_group(self, 'words', CHECKS)


if __name__ == '__main__':
    unittest.main()
