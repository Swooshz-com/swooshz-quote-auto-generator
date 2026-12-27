"""A finished quote keeps its total and its files until staff change it, in the browser (#250).

The server's rule on its own: tests/test_finished_quote_kept.py. What a refused press says:
tests/test_refused_press_browser.py. Synthetic data, no paid AI.
"""
import unittest

from tests.test_duplicate_quote_browser import run_part

SCRIPT = "playwright-finished-quote-kept.mjs"


class FinishedQuoteKeptBrowserTest(unittest.TestCase):
    def test_a_refused_button_leaves_the_quote_finished(self):
        run_part(self, "refused", SCRIPT)

    def test_a_quote_of_the_earlier_release_stays_finished(self):
        run_part(self, "earlier", SCRIPT)

    def test_a_page_that_did_not_know_of_the_change_leaves_the_quote_finished(self):
        run_part(self, "lost", SCRIPT)

    def test_an_analysis_too_old_to_follow_leaves_the_quote_finished(self):
        run_part(self, "old", SCRIPT)

    def test_a_file_made_as_the_sign_in_ended_is_kept(self):
        run_part(self, "signedOut", SCRIPT)

    def test_a_deleted_company_profile_leaves_the_quote_finished(self):
        run_part(self, "profile", SCRIPT)


if __name__ == "__main__":
    unittest.main()
