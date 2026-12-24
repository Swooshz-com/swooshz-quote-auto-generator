"""One quick person on a saved quote stays under the server's 30 saves a minute, in the real UI (#209 row 30).
Synthetic data, no paid AI."""
import unittest

from tests.test_saved_changes_browser import part


class SavedChangesPaceBrowserTest(unittest.TestCase):
    test_forty_ticks_a_second_apart_all_arrive = part('pace')
    test_sizes_typed_line_after_line_all_arrive_with_no_save_refused = part('sizes')


if __name__ == '__main__':
    unittest.main()
