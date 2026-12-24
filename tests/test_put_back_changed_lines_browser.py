"""A line whose size or details staff changed, still the same catalogue item, is priced by one Confirm and stays in its group
once its row was deleted in Output, on a quote and on its copy (#445), in the real UI. Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class PutBackChangedLinesBrowserTest(unittest.TestCase):
    def test_a_changed_line_keeps_its_price_and_group_after_its_row_was_deleted(self):
        for part in ('resizedLoaded', 'resizedUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')


if __name__ == '__main__':
    unittest.main()
