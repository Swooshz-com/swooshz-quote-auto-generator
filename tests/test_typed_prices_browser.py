"""What staff decided about a line's price stays, or is said to end, when the quote's pricing reference changes (#209
rows 55 and 57). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class TypedPricesBrowserTest(unittest.TestCase):
    def test_a_quote_waiting_for_its_new_prices_shows_no_amount_on_the_dashboard(self):
        run_part(self, 'waiting', 'playwright-typed-prices.mjs')

    def test_a_new_currency_ends_typed_prices_by_name_and_nothing_fills_them(self):
        run_part(self, 'currency', 'playwright-typed-prices.mjs')

    def test_ended_prices_stay_ended_in_a_copy_and_a_new_analysis_and_count_again_in_their_currency(self):
        run_part(self, 'copies', 'playwright-typed-prices.mjs')

    def test_new_reference_prices_keep_typed_included_and_price_later_lines(self):
        run_part(self, 'prices', 'playwright-typed-prices.mjs')

    def test_a_new_analysis_keeps_typed_and_included_prices_and_names_one_it_cannot_keep(self):
        run_part(self, 'analysis', 'playwright-typed-prices.mjs')

    def test_words_on_the_service_rows_and_a_list_price_chosen_later_stay(self):
        run_part(self, 'chosen', 'playwright-typed-prices.mjs')

    def test_an_item_picked_for_a_typed_price_brings_its_own_and_quote_basis_says_what_is_priced_later(self):
        run_part(self, 'picked', 'playwright-typed-prices.mjs')


if __name__ == '__main__':
    unittest.main()
