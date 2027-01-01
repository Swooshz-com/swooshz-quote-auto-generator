"""Confirm Quotation Basis pressed again keeps what staff typed in Output: every kind of row, each changed in every way,
in a quote made with and without Load (#445). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class ConfirmAgainBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-confirm-again.mjs"

    test_every_row_of_a_loaded_quote_keeps_what_staff_typed = part("rowsLoaded")
    test_every_row_of_a_quote_made_without_load_keeps_what_staff_typed = part("rowsUnloaded")


if __name__ == '__main__':
    unittest.main()
