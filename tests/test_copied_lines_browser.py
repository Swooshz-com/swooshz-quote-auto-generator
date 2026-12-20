"""No line leaves a copy of a quote without a word, and no row asks for a price the catalogue has (#445), in the real UI.
Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class CopiedLinesBrowserTest(unittest.TestCase):
    def test_lines_ticked_back_in_stay_in_a_copy_and_its_excel(self):
        for part in ('waitingLoaded', 'waitingUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')

    def test_a_copy_shows_each_line_in_its_sources_group(self):
        for part in ('basisLoaded', 'basisUnloaded', 'deletedLoaded', 'deletedUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')

    def test_confirm_after_reset_draft_on_output_prices_every_catalogue_row(self):
        for part in ('resetLoaded', 'resetUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')


if __name__ == '__main__':
    unittest.main()
