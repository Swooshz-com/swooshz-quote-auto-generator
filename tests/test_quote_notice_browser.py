"""The "Quote not saved" message never opens under or over another box, in the real UI (#209 row 52): it waits until that
box is closed. Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class QuoteNoticeBrowserTest(unittest.TestCase):
    def test_a_refused_save_is_said_once_the_open_box_is_closed(self):
        run_part(self, 'boxes', 'playwright-saved-changes.mjs')


if __name__ == '__main__':
    unittest.main()
