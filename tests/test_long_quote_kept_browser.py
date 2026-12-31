"""A quote with many rows, kept whole, and one with too much wording, in the real UI (#445). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class LongQuoteKeptBrowserTest(unittest.TestCase):
    def test_a_long_quote_keeps_every_row_and_price_whatever_staff_tick(self):
        run_part(self, 'kept', 'playwright-long-quote.mjs')

    def test_a_quote_with_too_much_wording_does_not_say_so_on_the_upload_step_and_can_be_logged_out_of(self):
        run_part(self, 'worded', 'playwright-long-quote.mjs')


if __name__ == '__main__':
    unittest.main()
