"""The "Quote not saved" message never opens under or over another box, in the real UI (#209 row 52): it waits until that
box is closed. Synthetic data, no paid AI."""
import unittest

from tests.test_saved_changes_browser import part


class QuoteNoticeBrowserTest(unittest.TestCase):
    test_a_refused_save_is_said_once_the_open_box_is_closed = part('boxes')


if __name__ == '__main__':
    unittest.main()
