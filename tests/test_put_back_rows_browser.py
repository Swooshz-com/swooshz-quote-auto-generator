"""Reset Draft on Output gives a row whose price had ended its price again, for good (#445), in the real UI. Synthetic data,
no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class PutBackRowsBrowserTest(unittest.TestCase):
    def test_reset_draft_on_output_gives_a_row_its_price_back_for_good(self):
        for part in ('putBackLoaded', 'putBackUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')


if __name__ == '__main__':
    unittest.main()
