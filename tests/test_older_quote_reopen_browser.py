"""Older saved quotes reopen where staff left them (#385), in the real UI with a synthetic AI reply.

A quote saved before the Known details box existed has no known_details in its saved Customer step.
Modify quote opens it at Output with its pricing rows, also once staff type in that box, which is on Upload; a real
Customer change still reopens at Customer details. A browser recovery copy saved before copies carried their draft version is held from writing
and staff are told to reopen the quote. No live provider, live data or paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures


class OlderQuoteReopenBrowserTest(unittest.TestCase):
    def test_rendered_older_quote_reopens_at_output(self):
        # unittest discovery is a required CI gate after Chromium installation; a missing
        # Node fails in CI (require_node), like the other rendered suites.
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-older-quote-reopen.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=420,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-4000:])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        self.assertEqual(evidence['status'], 'PASS')
        self.assertGreaterEqual(len(evidence['generatedRows']), 2)
        for stage in ('currentShape', 'olderShape', 'typedKnownDetails', 'clearedKnownDetails'):
            self.assertEqual(evidence[stage]['panel'], 'output', stage)
        self.assertEqual(evidence['olderShape']['rows'], evidence['generatedRows'])
        self.assertEqual(evidence['changedCustomer']['panel'], 'customer')
        self.assertEqual(evidence['changedCustomer']['rows'], [])
        # A recovery copy without a draft version is held from writing, keeps its rows on screen and
        # tells staff to reopen the quote, at reload and again on Download.
        held = evidence['olderRecoveryCopy']
        self.assertEqual(held['dialog']['title'], 'Quote not saved')
        self.assertIs(held['version'], False)
        self.assertEqual(held['rows'], evidence['generatedRows'])
        # Download says the same message again, now in the "Quote not saved" dialog (#209) rather than the popup.
        self.assertTrue(any(held['dialog']['message'] in text for text in held['download']), held['download'])
        # Left on the Dashboard, the copy is held quietly on every load; Modify quote opens cleanly.
        for view in evidence['olderCopyOnDashboard']:
            self.assertEqual(view['view'], 'dashboard')
            self.assertFalse(view['dialog'])
            self.assertIs(view['version'], False)
        self.assertFalse(evidence['olderCopyModified']['dialog'])
        # A copy of a quote the server never saw is saved as new right after the refresh (#209), without an error log.
        self.assertRegex(evidence['olderUnsavedCopy']['version'], '^[0-9a-f]{64}$')
        self.assertEqual(evidence['olderUnsavedCopy']['saved'], 200)


if __name__ == '__main__':
    unittest.main()
