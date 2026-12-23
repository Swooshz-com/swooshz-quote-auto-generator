"""A quote with many rows, in the real UI (#445). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class LongQuoteBrowserTest(unittest.TestCase):
    def test_a_long_quote_keeps_every_row_and_price_whatever_staff_tick(self):
        run_part(self, 'kept', 'playwright-long-quote.mjs')

    def test_an_analysis_too_long_to_save_is_shown_says_why_also_at_logout_and_can_be_shortened(self):
        run_part(self, 'analysed', 'playwright-long-quote.mjs')

    def test_ticks_that_make_a_quote_too_long_say_why_at_the_tick_and_at_confirm(self):
        run_part(self, 'ticked', 'playwright-long-quote.mjs')

    def test_a_quote_with_too_much_wording_does_not_say_so_on_the_upload_step_and_can_be_logged_out_of(self):
        run_part(self, 'worded', 'playwright-long-quote.mjs')


if __name__ == '__main__':
    unittest.main()
