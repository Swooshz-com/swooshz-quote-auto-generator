"""A Quote Basis chat (Re) proposal and the tab's browser copy (#209), in the real UI with the mock AI: an open proposal is
held with "Quote not saved" when another computer saved the quote; once discarded, a refresh loads that newer copy with
no dialog. Synthetic data, no paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'openProposalIsHeld',
    'discardAfterRefreshLoadsNewerCopy',
    'discardWithChatOpenLoadsNewerCopy',
)


class ChatProposalCopyBrowserTest(unittest.TestCase):
    def test_a_discarded_proposal_leaves_nothing_unsaved(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-chat-proposal-copy.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-6000:])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        self.assertEqual(evidence['status'], 'PASS')
        for name in CHECKS:
            self.assertIs(evidence['checks'].get(name), True, name)


if __name__ == '__main__':
    unittest.main()
