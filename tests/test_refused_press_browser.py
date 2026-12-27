"""What a refused press says, and what Sort, the Dashboard and a refresh leave as it is, in the browser (#250).

That the quote stays finished: tests/test_finished_quote_kept_browser.py. Synthetic data, no paid AI. For one part alone run
`node scripts/playwright-refused-press.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class RefusedPressBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-refused-press.mjs"

    test_sort_and_the_dashboard_list_leave_a_finished_quote_as_it_is = part("list")
    test_a_refused_press_says_why_where_staff_look = part("messages")
    test_a_refresh_keeps_the_step_unless_the_quote_no_longer_goes_that_far = part("refresh")
    test_a_workspace_without_a_pricing_reference_is_told_so = part("noReference")


if __name__ == "__main__":
    unittest.main()
