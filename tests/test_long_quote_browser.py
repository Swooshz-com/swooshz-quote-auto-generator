"""A quote too long to save, in the real UI (#445). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class LongQuoteBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-long-quote.mjs"

    test_an_analysis_too_long_to_save_is_shown_says_why_also_at_logout_and_can_be_shortened = part("analysed")
    test_ticks_that_make_a_quote_too_long_say_why_at_the_tick_and_at_confirm = part("ticked")


if __name__ == '__main__':
    unittest.main()
