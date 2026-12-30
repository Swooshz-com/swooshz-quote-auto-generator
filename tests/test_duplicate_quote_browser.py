"""Duplicate Quote copies a quote whole and lands the copy where its source ended, in the real UI (#445).
Synthetic data, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures


def run_part(test, part, script='playwright-duplicate-quote.mjs'):
    """One part of a browser script, on a server of its own: the app takes at most 30 quote saves a minute from one person."""
    with owned_browser_evidence_directory() as evidence_root:
        result = subprocess.run(
            [fixtures.require_node(test), f'scripts/{script}', part],
            env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
            text=True, capture_output=True, cwd=fixtures.ROOT, timeout=600,
        )
    test.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
    test.assertIn('"status": "PASS"', result.stdout)


class DuplicateQuoteBrowserTest(unittest.TestCase):
    def test_copy_of_a_finished_quote_opens_at_output_priced(self):
        run_part(self, 'finished')

    def test_copy_of_a_reanalysed_quote_is_whole_and_a_short_answer_is_refused(self):
        run_part(self, 'reanalysed')

    def test_copy_keeps_a_line_to_price_later_and_a_reworded_rows_catalogue_reference(self):
        run_part(self, 'later')

    def test_prices_typed_in_another_currency_stay_in_a_copy_and_when_the_quote_is_analysed_again(self):
        run_part(self, 'otherCurrency')

    def test_payment_terms_with_plain_line_breaks_are_numbered_one_by_one_in_every_file(self):
        run_part(self, 'terms')


if __name__ == '__main__':
    unittest.main()
