"""Duplicate rows (#446 S3) in the real UI with a synthetic AI reply: both lines kept at 50% confidence and one note
in the Quote Basis card's Analysis Findings list, through reopen and Re-analyse. No live provider, data or paid AI."""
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
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=240,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-4000:])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        self.assertEqual(evidence['status'], 'PASS')
        self.assertTrue(evidence['note'].startswith('Possible duplicate: 2 lines read'))
        self.assertEqual(evidence['confidence'], {'dup-view-a': '50%', 'dup-view-b': '50%',
                                                  'dup-spot-left': '90%', 'dup-spot-right': '90%'})


if __name__ == '__main__':
    unittest.main()
