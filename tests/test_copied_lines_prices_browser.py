"""A copy of a long quote is priced whole, one with a row deleted in Output keeps that line's group, and an Excel stopped by an
old Included row names it (#445), in the real UI. Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class CopiedLinesPricesBrowserTest(unittest.TestCase):
    def test_a_copy_with_more_lines_than_one_pricing_request_takes_is_priced_whole(self):
        for part in ('manyLoaded', 'manyUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')

    def test_an_included_row_that_stops_the_excel_is_named_with_what_to_choose(self):
        run_part(self, 'includedUnloaded', 'playwright-copied-lines.mjs')

    def test_the_line_of_a_deleted_row_stays_in_its_sources_group(self):
        for part in ('deletedLoaded', 'deletedUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')


if __name__ == '__main__':
    unittest.main()
