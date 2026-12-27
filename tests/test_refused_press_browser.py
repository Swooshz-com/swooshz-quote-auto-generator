"""What a refused press says, and what Sort, the Dashboard and a refresh leave as it is, in the browser (#250).

That the quote stays finished: tests/test_finished_quote_kept_browser.py. Synthetic data, no paid AI.
"""
import unittest

from tests.test_duplicate_quote_browser import run_part

SCRIPT = "playwright-refused-press.mjs"


class RefusedPressBrowserTest(unittest.TestCase):
    def test_sort_and_the_dashboard_list_leave_a_finished_quote_as_it_is(self):
        run_part(self, "list", SCRIPT)

    def test_a_refused_press_says_why_where_staff_look(self):
        run_part(self, "messages", SCRIPT)

    def test_a_refresh_keeps_the_step_unless_the_quote_no_longer_goes_that_far(self):
        run_part(self, "refresh", SCRIPT)


if __name__ == "__main__":
    unittest.main()
