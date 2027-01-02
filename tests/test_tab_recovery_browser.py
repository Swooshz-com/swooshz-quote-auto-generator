"""Tabs in one browser (#209 row 4), in the real UI with the mock AI: each tab keeps its own quote. A new or duplicated
tab opens the Dashboard, a refresh brings back only that tab's quote and files, a newer server copy replaces an
unchanged tab's copy (also after the tab's own save, Next on Quote Basis and Output saves), unsaved changes are held with "Quote not saved", an earlier build's copy is adopted once, and
Logout leaves nothing behind. Synthetic data, no paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'newTabOpensDashboard',
    'refreshKeepsEachTabsOwnQuote',
    'refreshRestoresOwnFiles',
    'otherTabsNewQuoteKeepsFiles',
    'duplicateTabOpensDashboard',
    'duplicateLeavesOriginalTab',
    'browsersOwnDuplicateOpensDashboard',
    'browsersOwnDuplicateLeavesOriginalTab',
    'aDuplicateOfTheSignInPageTakesItsOwnId',
    'aDuplicateOfASignedOutQuoteTakesItsOwnId',
    'aSlowSignInPageKeepsItsQuote_busy',
    'aSlowSignInPageKeepsItsQuote_late',
    'newerServerCopyWinsOnRefresh',
    'unsavedChangeHeldOnRefresh',
    'earlierBuildCopyAdoptedOnce',
    'heldEarlierCopyOpensWithDialog',
    'serverCopyWinsAfterOwnSave',
    'serverCopyWinsAfterNextOnQuoteBasis',
    'serverCopyWinsAfterOutputEdit',
    'serverCopyWinsAfterReferencePrice',
    'logoutAsksForAnotherTabsRefusedQuote',
    'logoutLeavesNothing',
    'earlierBuildFilesWithoutCopyRemoved',
    'earlierBuildOtherSignInFilesPurge',
    'bootReadsNoStoredFile',
    'formattedBoxTextIsSaved',
)


class TabRecoveryBrowserTest(unittest.TestCase):
    def test_each_tab_keeps_its_own_quote_and_the_server_copy_wins(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-tab-recovery.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=900,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-6000:])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        self.assertEqual(evidence['status'], 'PASS')
        for name in CHECKS:
            self.assertIs(evidence['checks'].get(name), True, name)
        self.assertNotEqual(evidence['refresh']['quoteX'], evidence['refresh']['quoteY'])
        self.assertEqual(evidence['heldOnRefresh']['dialog'], 'Quote not saved')


if __name__ == '__main__':
    unittest.main()
