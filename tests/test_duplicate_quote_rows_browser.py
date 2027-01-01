"""A duplicated quote holds every row as its source's Output has it: every kind of row, each changed in every way, in a
quote made with and without Load (#445). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class DuplicateQuoteRowsBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-duplicate-quote.mjs"

    test_copy_keeps_every_row_of_a_loaded_quote_as_output_has_it = part("rowsLoaded")
    test_copy_keeps_every_row_of_a_quote_made_without_load_as_output_has_it = part("rowsUnloaded")


if __name__ == '__main__':
    unittest.main()
