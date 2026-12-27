"""Excel, PDF and pictures without needless waits, in the browser (#429).

What a press asks the server for, in which order and how often a title is worked out; never seconds, so a slow
computer gives the same answer. The server's rule for the Excel already made: tests/test_excel_already_made.py.
Synthetic data, no paid AI. For one part alone run `node scripts/playwright-fast-steps.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class FastStepsBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-fast-steps.mjs"

    test_an_excel_of_a_saved_quote_starts_at_once_and_its_last_save_runs_behind_it = part("excel")
    test_pictures_the_server_holds_go_by_name_and_once_more_with_their_contents_when_one_is_lost = part("pictures")
    test_a_long_quote_works_each_title_out_once_and_settings_leaves_the_price_list_alone = part("confirm")
    test_an_unchanged_quote_gives_the_excel_already_made_and_a_changed_one_a_new_excel = part("made")
    test_a_step_alone_is_saved_and_a_refresh_during_an_excel_keeps_unsaved_work = part("kept")
    test_a_job_is_asked_for_often_at_first_and_less_often_later = part("asking")


if __name__ == "__main__":
    unittest.main()
