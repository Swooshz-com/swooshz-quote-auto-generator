"""What staff ask in Re is what Output, the Excel and the PDF print, at its item's price; words typed in Output that are
another listed item ask first (#430 rows 6 and 7). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class RePrintsBrowserTest(BrowserParts, unittest.TestCase):
    script = 'playwright-re-prints.mjs'

    test_a_line_changed_in_re_prints_its_words_at_its_items_price_everywhere_and_goes_on_doing_so = part('printed')
    test_words_typed_in_output_that_are_another_listed_item_ask_first = part('asked')
    test_a_typed_price_is_said_in_the_currency_it_was_typed_in = part('currency')


if __name__ == '__main__':
    unittest.main()
