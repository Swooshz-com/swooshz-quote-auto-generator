"""A size the AI left open, an emptied Output, an admin's copy, sizes typed on lines left to price later and two offers of one name, in the
real page through to the Excel (#445, #446, #209)."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures


class QuoteTruthBrowserTest(unittest.TestCase):
    def test_a_size_left_open_is_answered_before_confirm_and_reaches_the_excel(self):
        # unittest discovery is a required CI gate after Chromium installation; a missing Node fails in CI.
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-quote-truth.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=300,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-4000:])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        self.assertEqual(evidence['status'], 'PASS')
        # The AI gave "1 lot" and "3 days", and 1200 without a unit; staff typed what the Excel holds.
        self.assertEqual(evidence['asked'], {'crew': '3 days', 'posts': '1200 A1 sheets'})
        # A page opened before the update cannot confirm past the question either: the server refuses it.
        self.assertEqual(evidence['earlierPage'], {'refused': 'quote_draft_stale'})
        self.assertIn('choose one on the Quote Company step', evidence['copyNotice'])
        self.assertEqual(len(evidence['emptied']), 3)
        self.assertEqual(evidence['oneName'], {
            'shown': ['Possible match: Woven floor runner, 24.00 SGD per sqm', 'Possible match: Woven floor runner, 10.00 SGD per sqm'],
            'excel': ['Woven floor runner', '30 sqm', 300]})
        self.assertEqual(evidence['later'], {'crew': ['4 days', 'Price to be discussed'], 'posts': ['1300 sets', 'Price to be discussed']})


if __name__ == '__main__':
    unittest.main()
