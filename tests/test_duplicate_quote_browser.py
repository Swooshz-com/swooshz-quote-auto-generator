"""Duplicate Quote copies a quote whole and lands the copy where its source ended, in the real UI (#445).
Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class DuplicateQuoteBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-duplicate-quote.mjs"

    test_copy_of_a_finished_quote_opens_at_output_priced = part("finished")
    test_copy_of_a_reanalysed_quote_is_whole_and_a_short_answer_is_refused = part("reanalysed")
    test_copy_keeps_a_line_to_price_later_and_a_reworded_rows_catalogue_reference = part("later")
    test_prices_typed_in_another_currency_stay_in_a_copy_and_when_the_quote_is_analysed_again = part("otherCurrency")
    test_payment_terms_with_plain_line_breaks_are_numbered_one_by_one_in_every_file = part("terms")


if __name__ == '__main__':
    unittest.main()
