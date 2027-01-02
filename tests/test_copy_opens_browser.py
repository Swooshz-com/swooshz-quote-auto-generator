"""Duplicate Quote opens the copy at once, from the page's own copy, with its files sent once (#445).
Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class CopyOpensBrowserTest(BrowserParts, unittest.TestCase):
    script = 'playwright-copy-opens.mjs'

    test_a_copy_opens_as_modify_quote_opens_it_with_its_files_sent_once = part('opened')
    test_a_copy_whose_last_save_fails_opens_with_its_unsaved_work_and_says_so = part('unsaved')
    test_a_copy_is_finished_or_says_what_it_lacks_after_a_refresh = part('refreshed')
    test_a_copy_meets_its_own_late_first_save_and_a_change_that_waits_for_confirm = part('overtaken')
    test_a_copy_is_finished_after_a_new_sign_in = part('signedOut')
    test_a_copy_stops_at_logout_after_15_minutes_and_for_another_person = part('notResumed')
    test_a_copy_kept_for_a_new_sign_in_never_covers_an_answer_that_waits = part('heldBack')
    test_a_new_quote_whose_last_save_fails_shows_its_prices_and_its_name = part('newQuote')
    test_a_copy_ends_when_the_server_never_answers_and_gets_its_prices_from_a_slow_one = part('neverAnswered')
    test_a_copy_that_names_a_stored_3d_file_gets_the_time_of_a_large_request = part('namesItsDesign')
    test_save_as_a_new_quote_and_the_delete_of_an_emptied_one_end_when_the_server_never_answers = part('neverAnsweredElsewhere')
    test_the_notes_of_a_copy_reach_staff_together_and_other_open_work_is_kept = part('beside')


if __name__ == '__main__':
    unittest.main()
