"""A quote of 200 lines whose pricing reference changed currency: every row ends right, and the message about its typed
prices can be read and closed (#209 row 55). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class TypedPricesLongBrowserTest(unittest.TestCase):
    def test_a_long_quote_is_told_of_its_ended_prices_and_goes_on(self):
        run_part(self, 'long', 'playwright-typed-prices.mjs')


if __name__ == '__main__':
    unittest.main()
