"""A finished quote keeps its total and its files until staff change it, in the browser (#250).

The server's rule on its own: tests/test_finished_quote_kept.py. What a refused press says:
tests/test_refused_press_browser.py. Synthetic data, no paid AI. For one part alone run
`node scripts/playwright-finished-quote-kept.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class FinishedQuoteKeptBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-finished-quote-kept.mjs"

    test_a_refused_button_leaves_the_quote_finished = part("refused")
    test_the_message_says_where_the_issued_files_are = part("issued", "issuedLess")
    test_the_message_names_no_issued_file_once_staff_changed_the_quote = part("issuedEdited", "issuedUnsaved", "issuedElsewhere")
    test_a_quote_of_the_release_before_stays_finished_under_each_sort = part("release")
    test_a_page_that_did_not_know_of_the_change_leaves_the_quote_finished = part("lost")
    test_an_analysis_too_old_to_follow_leaves_the_quote_finished = part("old")
    test_a_file_made_as_the_sign_in_ended_is_kept = part("signedOut")
    test_a_deleted_company_profile_leaves_the_quote_finished = part("profile")


if __name__ == "__main__":
    unittest.main()
