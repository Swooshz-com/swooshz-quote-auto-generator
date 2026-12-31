"""A finished quote keeps its total and its file when Settings changed while the file was made, in the browser (#167, #429).

The server's rule on its own: tests/test_finished_quote_kept.py. Every other way a page is left:
tests/test_finished_quote_kept_browser.py. Synthetic data, no paid AI. For one part alone run
`node scripts/playwright-finished-quote-kept.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class ChangeDuringARunBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-finished-quote-kept.mjs"

    test_a_price_list_changed_during_a_run_leaves_the_quote_finished = part("listChanged")
    test_a_price_list_deleted_during_a_run_leaves_the_quote_finished = part("listDeleted")
    test_a_company_profile_deleted_during_a_run_leaves_the_quote_finished = part("profileDeleted")


if __name__ == "__main__":
    unittest.main()
