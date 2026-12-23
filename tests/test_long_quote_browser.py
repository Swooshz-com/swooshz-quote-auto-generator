"""Quotes with many rows, in the real UI (#445): one of more than 200 keeps every row and price, and one with too many says why
it is not saved. Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class LongQuoteBrowserTest(unittest.TestCase):
    def test_a_quote_of_more_than_200_rows_keeps_every_row_and_price(self):
        run_part(self, 'kept', 'playwright-long-quote.mjs')

    def test_a_quote_with_too_many_rows_says_why_and_keeps_them_on_the_page(self):
        run_part(self, 'refused', 'playwright-long-quote.mjs')


if __name__ == '__main__':
    unittest.main()
