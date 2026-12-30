"""The older Output of a re-analysed quote, shown again when the quote is reopened, never becomes the quote's lines before
its new Confirm, in the real UI, up to the Excel file (#209 rows 27 and 32). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class ReanalysedOutputBrowserTest(unittest.TestCase):
    def test_what_staff_type_in_the_older_output_goes_on_its_own_line(self):
        run_part(self, 'typed', 'playwright-reanalysed-output.mjs')

    def test_copies_hold_the_new_lines_and_lines_priced_later_are_decided_again(self):
        run_part(self, 'decided', 'playwright-reanalysed-output.mjs')


if __name__ == '__main__':
    unittest.main()
