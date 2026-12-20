"""Duplicate rows (#446 S3) in the real UI with a synthetic AI reply: both lines kept at 50% confidence and one note
in the Quote Basis card's Analysis Findings list, through reopen and Re-analyse. The note then follows its lines (PR 534
G2 L1): X, typed quantities, an applied Known details size, Reset Draft, a refresh while the analysis runs, Re (words and unit) and
a chosen possible match (PR 631 G2 L2). The note on reference rows left out shows beside them. No live provider, data or
paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures


class DuplicateRowsBrowserTest(unittest.TestCase):
    def test_rendered_duplicate_note_and_confidence(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-duplicate-rows.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=300,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-4000:])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        self.assertEqual(evidence['status'], 'PASS')
        self.assertTrue(evidence['note'].startswith('Possible duplicate: 2 lines read'))
        self.assertEqual(evidence['confidence'], {'dup-view-a': '50%', 'dup-view-b': '50%',
                                                  'dup-spot-left': '90%', 'dup-spot-right': '90%'})
        self.assertEqual({stage: len(notes) for stage, notes in evidence['lifecycle'].items()}, {
            'one of two excluded': 0, 'reopened with one excluded': 0, 'ticked back in': 1, 'one quantity changed': 0,
            'both quantities changed alike': 1, 'reset to the original analysis': 1,
            'refreshed while the analysis ran': 2, 'one of three excluded': 2, 'Known details size applied': 2,
            'priced line ticked back in after reopening': 2, 'reset after the size applied': 2,
            'carpets of two sizes': 2, "Re changed one line's words": 1, "Re changed both lines' words alike": 2,
            "Re changed one line's unit": 1, 'a possible match chosen on one line': 0, 'the same match chosen on both': 1,
            'a size made two lines alike': 2, 'reset after a size made two lines alike': 3,
        })


if __name__ == '__main__':
    unittest.main()
