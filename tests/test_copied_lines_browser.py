"""No line leaves a copy of a quote without a word, and no row asks for a price the catalogue has (#445), in the real UI.
Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class CopiedLinesBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-copied-lines.mjs"

    test_lines_ticked_back_in_stay_in_a_copy_and_its_excel = part("waitingLoaded", "waitingUnloaded")
    test_a_copy_at_quote_basis_shows_each_line_in_its_sources_group = part("basisLoaded", "basisUnloaded")
    test_confirm_after_reset_draft_on_output_prices_every_catalogue_row = part("resetLoaded", "resetUnloaded")


if __name__ == '__main__':
    unittest.main()
