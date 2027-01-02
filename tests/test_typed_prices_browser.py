"""What staff decided about a line's price stays, or is said to end, when the quote's pricing reference changes (#209
rows 55 and 57). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class TypedPricesBrowserTest(BrowserParts, unittest.TestCase):
    script = 'playwright-typed-prices.mjs'

    test_a_quote_waiting_for_its_new_prices_shows_no_amount_on_the_dashboard = part('waiting')
    test_a_new_currency_ends_typed_prices_by_name_and_nothing_fills_them = part('currency')
    test_ended_prices_stay_ended_in_a_copy_and_a_new_analysis_and_count_again_in_their_currency = part('copies')
    test_new_reference_prices_keep_typed_included_and_price_later_lines = part('prices')
    test_the_first_price_typed_for_a_line_whose_item_was_deleted_stays = part('lost')
    test_a_new_analysis_keeps_typed_and_included_prices_and_names_one_it_cannot_keep = part('analysis')
    test_words_on_the_service_rows_and_a_list_price_chosen_later_stay = part('chosen')
    test_an_item_picked_for_a_typed_price_brings_its_own_and_quote_basis_says_what_is_priced_later = part('picked')


if __name__ == '__main__':
    unittest.main()
