"""What staff decided in Output holds in the real page and in the Excel's own cells: a row in another section stands where the
Excel has it (#445 row 60), and prices through a deleted row, a booth size, Reset Draft and a new analysis (rows 69, 70 and
72). Synthetic data, no paid AI."""
import unittest
from concurrent.futures import ThreadPoolExecutor

from tests.test_duplicate_quote_browser import run_part


class PricesKeptBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pool = ThreadPoolExecutor(2)
        cls.addClassCleanup(pool.shutdown, cancel_futures=True)
        cls.runs = [pool.submit(run_part, cls(name), '', script) for name, script in (
            ('test_a_row_given_another_section_moves_to_where_the_excel_has_it', 'playwright-output-order.mjs'),
            ('test_prices_staff_decided_are_in_the_excel', 'playwright-prices-kept.mjs'))]

    def test_a_row_given_another_section_moves_to_where_the_excel_has_it(self):
        self.runs[0].result()

    def test_prices_staff_decided_are_in_the_excel(self):
        self.runs[1].result()


if __name__ == '__main__':
    unittest.main()
