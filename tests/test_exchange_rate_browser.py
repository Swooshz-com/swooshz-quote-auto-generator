"""The exchange rate of a quote in another currency than its pricing reference, from Customer to the Excel (#443 rows 23, 24,
16 and 9, #209 row 63). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import run_part


class ExchangeRateBrowserTest(unittest.TestCase):
    def test_a_new_currency_waits_for_its_rate_up_to_the_excel(self):
        run_part(self, 'new', 'playwright-exchange-rate.mjs')

    def test_a_rate_nobody_typed_is_never_saved_beside_a_picked_reference(self):
        run_part(self, 'picked', 'playwright-exchange-rate.mjs')

    def test_a_picked_reference_stays_over_a_newer_version_or_staff_read_that_it_is_gone(self):
        run_part(self, 'pickedOverNewer', 'playwright-exchange-rate.mjs')

    def test_the_first_rate_typed_for_a_picked_reference_saves_nothing(self):
        run_part(self, 'pickedRate', 'playwright-exchange-rate.mjs')

    def test_a_quote_saved_before_at_a_rate_of_1_says_so_and_a_double_click_is_no_answer(self):
        run_part(self, 'old', 'playwright-exchange-rate.mjs')

    def test_a_reference_that_went_to_another_currency_leaves_no_rate_nobody_typed(self):
        run_part(self, 'changed', 'playwright-exchange-rate.mjs')


if __name__ == '__main__':
    unittest.main()
