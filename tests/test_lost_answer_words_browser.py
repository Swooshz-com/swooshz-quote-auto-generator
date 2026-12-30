"""Every step after a lost answer gives the reason the first dialog gave (#445), in the real UI. Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class LostAnswerWordsBrowserTest(unittest.TestCase):
    def test_only_a_real_change_elsewhere_is_called_one(self):
        for part in ('lostLoaded', 'lostUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')


if __name__ == '__main__':
    unittest.main()
