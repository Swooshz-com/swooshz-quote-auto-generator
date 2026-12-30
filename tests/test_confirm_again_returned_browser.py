"""A line X'd, confirmed out and ticked back in has its row as staff typed it, a row deleted in Output stays out, and an
Included row saved without its price record can be confirmed (#445). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class ConfirmAgainReturnedBrowserTest(unittest.TestCase):
    def test_lines_ticked_back_in_and_rows_deleted_on_a_loaded_quote(self):
        run_part(self, 'returnedLoaded', 'playwright-confirm-again.mjs')

    def test_lines_ticked_back_in_and_rows_deleted_on_a_quote_made_without_load(self):
        run_part(self, 'returnedUnloaded', 'playwright-confirm-again.mjs')


if __name__ == '__main__':
    unittest.main()
