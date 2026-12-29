"""Confirm is refused while a line is undecided, also on a quote that already has an Excel, in the real UI (#569), and an
older quote confirmed with one opens at Quote Basis (#334). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class ConfirmUndecidedLinesBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-confirm-undecided-lines.mjs"

    test_confirm_waits_for_every_line_on_a_quote_with_files = part("reanalysed")
    test_an_older_quote_and_its_copy_open_at_quote_basis = part("older")
    test_a_quote_saved_as_text_confirms_and_the_price_request_waits_for_every_line = part("unfinished")


if __name__ == '__main__':
    unittest.main()
