"""Signing in, the Dashboard and opening a quote without needless waits, in the browser (#429 row 3).

Which question the page asks before which answer, and what staff see meanwhile; never seconds, so a slow computer gives
the same answer. Synthetic data, no paid AI. For one part alone run `node scripts/playwright-fast-sign-in.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class FastSignInBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-fast-sign-in.mjs"

    test_a_list_that_loads_says_so_and_only_an_empty_workspace_says_that_it_is_empty = part("loading")
    test_a_sign_in_asks_its_three_questions_at_once_and_a_refresh_on_a_quote_asks_no_list = part("asked")
    test_another_persons_sign_in_throws_the_first_persons_early_answers_away = part("another")
    test_an_ended_session_moves_to_the_sign_in_once_on_the_sessions_answer_alone = part("ended")
    test_an_early_list_that_waited_too_long_is_asked_for_again = part("waited")
    test_a_refresh_during_an_excel_leaves_the_new_file_on_the_dashboard = part("made")
    test_the_dashboard_waits_for_no_kept_quote_and_no_late_answer_changes_what_staff_do = part("kept")
    test_a_new_sign_in_leaves_a_saved_quote_at_once_and_saves_an_unsaved_one_first = part("again")
    test_a_quote_opens_before_its_pictures_and_excel_re_and_analysis_do_not_wait = part("pictured")
    test_what_staff_do_while_pictures_are_on_their_way_stays_and_so_do_the_pictures = part("changing")


if __name__ == "__main__":
    unittest.main()
