"""A line X'd, confirmed out and ticked back in has its row as staff typed it, a row deleted in Output stays out, and an
Included row saved without its price record can be confirmed (#445). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class ConfirmAgainReturnedBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-confirm-again.mjs"

    test_lines_ticked_back_in_and_rows_deleted_on_a_loaded_quote = part("returnedLoaded")
    test_lines_ticked_back_in_and_rows_deleted_on_a_quote_made_without_load = part("returnedUnloaded")


if __name__ == '__main__':
    unittest.main()
