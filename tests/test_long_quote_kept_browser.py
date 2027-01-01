"""A quote with many rows, kept whole, and one with too much wording, in the real UI (#445). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class LongQuoteKeptBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-long-quote.mjs"

    test_a_long_quote_keeps_every_row_and_price_whatever_staff_tick = part("kept")
    test_a_quote_with_too_much_wording_does_not_say_so_on_the_upload_step_and_can_be_logged_out_of = part("worded")


if __name__ == '__main__':
    unittest.main()
