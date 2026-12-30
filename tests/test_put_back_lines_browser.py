"""A line that Reset Draft on Quote Basis puts back is priced by one Confirm and stays in its group (#445), in the real UI.
Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class PutBackLinesBrowserTest(unittest.TestCase):
    def test_reset_draft_on_quote_basis_gives_a_line_its_price_and_group_back(self):
        for part in ('againLoaded', 'againUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')


if __name__ == '__main__':
    unittest.main()
