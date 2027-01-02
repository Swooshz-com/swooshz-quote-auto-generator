"""The file cards on Upload say whether each file is saved with the quote or missing (#429), in a real browser.

Made-up files, no paid AI. For one part alone run `node scripts/playwright-upload-marks.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class UploadMarksBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-upload-marks.mjs"

    test_a_saved_file_has_a_large_tick_for_two_seconds_and_then_a_small_one = part("saved")
    test_the_files_of_a_refused_save_have_a_cross_until_they_are_saved = part("refused")
    test_a_file_whose_save_got_no_answer_has_no_cross_until_the_server_speaks_of_it = part("unanswered")
    test_the_keyboard_stays_on_a_files_remove_button_when_the_pictures_arrive = part("focus")
    test_a_missing_file_is_added_again_in_its_own_place_also_at_eight_files = part("missing")
    test_a_file_that_still_waits_has_its_card_at_once = part("waiting")
    test_a_file_whose_tab_was_closed_is_missing_where_the_quote_opens_next = part("closed")
    test_closed_tabs_give_their_words_first_and_their_missing_files_by_name_only = part("closedTabs")
    test_a_quote_whose_tab_was_closed_during_its_analysis_opens_as_it_is_now = part("closedAnalysis")
    test_a_new_quote_left_in_a_closed_tab_comes_back_with_its_missing_file = part("closedNew")


if __name__ == "__main__":
    unittest.main()
