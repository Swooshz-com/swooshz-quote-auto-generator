"""Where a Quote Basis line changed since the last Confirm, the next one follows it and names what it replaced in Output;
the rest of what staff typed there stays (#445). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class ConfirmAgainBasisBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-confirm-again.mjs"

    test_a_changed_line_wins_and_is_named_on_a_loaded_quote = part("basisLoaded")
    test_a_changed_line_wins_and_is_named_on_a_quote_made_without_load = part("basisUnloaded")
    test_what_is_typed_in_a_reopened_output_before_confirm_stays_on_a_loaded_quote = part("reopenedLoaded")
    test_what_is_typed_in_a_reopened_output_before_confirm_stays_on_a_quote_made_without_load = part("reopenedUnloaded")


if __name__ == '__main__':
    unittest.main()
