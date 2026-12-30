"""One quick person on a saved quote stays under the server's 30 saves a minute, in the real UI (#209 row 30).
Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class SavedChangesPaceBrowserTest(unittest.TestCase):
    # One at a time: the parts are about how fast one person works, so nothing else may slow the page.
    def test_forty_ticks_a_second_apart_all_arrive(self):
        run_part(self, 'pace', 'playwright-saved-changes.mjs')

    def test_sizes_typed_line_after_line_all_arrive_with_no_save_refused(self):
        run_part(self, 'sizes', 'playwright-saved-changes.mjs')


if __name__ == '__main__':
    unittest.main()
