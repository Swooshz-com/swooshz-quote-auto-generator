"""Where a Quote Basis line changed since the last Confirm, the next one follows it and names what it replaced in Output;
the rest of what staff typed there stays (#445). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class ConfirmAgainBasisBrowserTest(unittest.TestCase):
    def test_a_changed_line_wins_and_is_named_on_a_loaded_quote(self):
        run_part(self, 'basisLoaded', 'playwright-confirm-again.mjs')

    def test_a_changed_line_wins_and_is_named_on_a_quote_made_without_load(self):
        run_part(self, 'basisUnloaded', 'playwright-confirm-again.mjs')

    def test_what_is_typed_in_a_reopened_output_before_confirm_stays_on_a_loaded_quote(self):
        run_part(self, 'reopenedLoaded', 'playwright-confirm-again.mjs')

    def test_what_is_typed_in_a_reopened_output_before_confirm_stays_on_a_quote_made_without_load(self):
        run_part(self, 'reopenedUnloaded', 'playwright-confirm-again.mjs')


if __name__ == '__main__':
    unittest.main()
