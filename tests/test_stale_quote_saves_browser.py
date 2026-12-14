"""Two browsers on one quote (#209), in the real UI with the mock AI: the second browser's refused save is shown at
once on every path (Output price, step tab, Dashboard, an analysis finishing after the other browser saved), its work
stays on the page and can be saved as a new quote, and the first quote never changes. A reopened quote that nothing
changed is not saved again by its step tabs or Back to Dashboard (#517). Synthetic data, no paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures


class StaleQuoteSavesBrowserTest(unittest.TestCase):
    def test_second_browser_is_told_at_once_and_keeps_its_work(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-stale-quote-saves.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=900,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-4000:])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        self.assertEqual(evidence['status'], 'PASS')
        for path in ('outputPrice', 'dashboard', 'analysis'):
            self.assertNotEqual(evidence[path]['copy'], evidence[path]['quote'], path)
        self.assertEqual(evidence['outputPrice']['dialog'], 'Quote not saved')
        self.assertGreaterEqual(evidence['outputPrice']['refused'], 1)
        # After Close, Back to Dashboard, the brand, Logout and a new sign-in all keep the held work and ask again.
        self.assertEqual(evidence['outputPrice']['exits'], ['Back to Dashboard', 'the brand', 'Logout', 'a new sign-in'])
        self.assertEqual(evidence['stepTab']['reopened'], evidence['stepTab']['quote'])
        # Step tabs and Back to Dashboard send nothing for an unchanged reopened quote; a price and a file then save once each.
        self.assertEqual((evidence['unchanged']['sentWhileUnchanged'], evidence['unchanged']['savesAfterChanges']), (0, 2))
        self.assertEqual(evidence['analysis']['lines'], ['carpet', 'spotlight'])


if __name__ == '__main__':
    unittest.main()
