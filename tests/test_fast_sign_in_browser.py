"""Signing in, the Dashboard and opening a quote without needless waits, in the browser (#429 row 3).

Which question the page asks before which answer, and what staff see meanwhile; never seconds, so a slow computer gives
the same answer. Synthetic data, no paid AI. For one part alone run `node scripts/playwright-fast-sign-in.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class FastSignInBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-fast-sign-in.mjs"

    test_a_list_that_loads_says_so_and_only_an_empty_workspace_says_that_it_is_empty = part("loading")


if __name__ == "__main__":
    unittest.main()
