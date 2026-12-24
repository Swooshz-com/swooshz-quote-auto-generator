"""A line ticked back in after its row was deleted in Output is priced by one Confirm, on the quote and on its copy (#445), in
the real UI. Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class PutBackTickedLinesBrowserTest(unittest.TestCase):
    def test_a_line_ticked_back_in_after_its_row_was_deleted_is_priced(self):
        for part in ('droppedLoaded', 'droppedUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')


if __name__ == '__main__':
    unittest.main()
