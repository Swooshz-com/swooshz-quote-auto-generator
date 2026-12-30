"""Confirm Quotation Basis pressed again keeps what staff typed in Output: every kind of row, each changed in every way,
in a quote made with and without Load (#445). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class ConfirmAgainBrowserTest(unittest.TestCase):
    def test_every_row_of_a_loaded_quote_keeps_what_staff_typed(self):
        run_part(self, 'rowsLoaded', 'playwright-confirm-again.mjs')

    def test_every_row_of_a_quote_made_without_load_keeps_what_staff_typed(self):
        run_part(self, 'rowsUnloaded', 'playwright-confirm-again.mjs')


if __name__ == '__main__':
    unittest.main()
