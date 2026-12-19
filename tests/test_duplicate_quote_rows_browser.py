"""A duplicated quote holds every row as its source's Output has it: every kind of row, each changed in every way, in a
quote made with and without Load (#445). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class DuplicateQuoteRowsBrowserTest(unittest.TestCase):
    def test_copy_keeps_every_row_of_a_loaded_quote_as_output_has_it(self):
        run_part(self, 'rowsLoaded')

    def test_copy_keeps_every_row_of_a_quote_made_without_load_as_output_has_it(self):
        run_part(self, 'rowsUnloaded')


if __name__ == '__main__':
    unittest.main()
