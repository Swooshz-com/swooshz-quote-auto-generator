"""Rows staff deleted in Output stay out of the Excel, also when all of them were (#445), in the real UI. Synthetic data,
no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class PutBackEmptiedOutputBrowserTest(unittest.TestCase):
    def test_only_the_line_staff_touch_comes_back_after_every_row_was_deleted(self):
        for part in ('emptiedLoaded', 'emptiedUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')


if __name__ == '__main__':
    unittest.main()
