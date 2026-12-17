"""The size staff set or confirm is the size every output holds, walked in the real UI with a synthetic AI reply: Output,
the saved quote, a reopen, a copy, both workbooks and a second Confirm. No live provider, data or paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures


class ConfirmedQuantitiesBrowserTest(unittest.TestCase):
    def test_every_output_holds_the_size_staff_confirmed(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-confirmed-quantities.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=280,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        table = json.loads((fixtures.ROOT / 'tests/fixtures/confirmed-quantity-cases.json').read_text(encoding='utf-8'))
        self.assertEqual((evidence['status'], evidence['cases']), ('PASS', len(table['cases'])))
        self.assertEqual(evidence['stages'][-1], 'second Confirm')


if __name__ == '__main__':
    unittest.main()
