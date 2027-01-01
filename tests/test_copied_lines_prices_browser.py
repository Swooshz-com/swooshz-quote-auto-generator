"""A copy of a long quote is priced whole, one with a row deleted in Output keeps that line's group, and an Excel stopped by an
old Included row names it (#445), in the real UI. Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class CopiedLinesPricesBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-copied-lines.mjs"

    test_a_copy_with_more_lines_than_one_pricing_request_takes_is_priced_whole = part("manyLoaded", "manyUnloaded")
    test_an_included_row_that_stops_the_excel_is_named_with_what_to_choose = part("includedUnloaded")
    test_the_line_of_a_deleted_row_stays_in_its_sources_group = part("deletedLoaded", "deletedUnloaded")


if __name__ == '__main__':
    unittest.main()
