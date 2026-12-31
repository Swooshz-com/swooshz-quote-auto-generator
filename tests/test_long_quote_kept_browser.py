"""A quote with many rows, kept whole in the real UI (#445). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class LongQuoteKeptBrowserTest(unittest.TestCase):
    def test_a_long_quote_keeps_every_row_and_price_whatever_staff_tick(self):
        run_part(self, 'kept', 'playwright-long-quote.mjs')


if __name__ == '__main__':
    unittest.main()
