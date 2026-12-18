"""Duplicate Quote copies a quote whole and lands the copy where its source ended, in the real UI (#445).
Synthetic data, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures


class DuplicateQuoteBrowserTest(unittest.TestCase):
    # Parts, each on a server of its own: the app takes at most 30 quote saves a minute from one person.
    def run_part(self, part):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-duplicate-quote.mjs', part],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)

    def test_copy_of_a_finished_quote_opens_at_output_priced(self):
        self.run_part('finished')

    def test_copy_of_a_reanalysed_quote_is_whole_and_a_short_answer_is_refused(self):
        self.run_part('reanalysed')

    def test_copy_keeps_a_line_to_price_later_and_a_reworded_rows_catalogue_reference(self):
        self.run_part('later')

    def test_copy_keeps_every_row_of_a_loaded_quote_as_output_has_it(self):
        self.run_part('rowsLoaded')

    def test_copy_keeps_every_row_of_a_quote_made_without_load_as_output_has_it(self):
        self.run_part('rowsUnloaded')


if __name__ == '__main__':
    unittest.main()
