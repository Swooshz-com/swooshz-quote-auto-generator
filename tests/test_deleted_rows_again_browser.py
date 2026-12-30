"""A row staff delete in Output stays out from that deletion on, also on a reopened quote (#445), in the real UI. Synthetic data,
no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


class DeletedRowsAgainBrowserTest(unittest.TestCase):
    def test_a_deletion_counts_from_when_it_is_made(self):
        for part in ('deletedAgainLoaded', 'deletedAgainUnloaded'):
            with self.subTest(part):
                run_part(self, part, 'playwright-copied-lines.mjs')


if __name__ == '__main__':
    unittest.main()
