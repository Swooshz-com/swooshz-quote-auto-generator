"""A tab still open on the earlier build while other tabs load this one (#209), in the real UI with the mock AI. That tab
keeps the earlier build's file store open. New tabs and refreshes still open after the boot clean-up, an adopted copy,
another sign-in's files and Logout; the earlier tab's later work is kept; a store that answers late never holds the page, and another sign-in's file
found late still purges. Synthetic data, no paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'opensAfterBootCleanUp',
    'earlierTabsLaterWorkIsKept',
    'opensAfterAdoptingTheCopy',
    'opensAfterAnotherSignInsPurge',
    'opensAfterLogout',
    'opensBehindAWaitingDelete',
    'opensWhileTheStoreIsBusy',
    'lateFilesComeBack',
    'savesAfterLateFilesKeepThemAll',
    'saveWithoutContentKeepsServerFiles',
    'lateFilesLoadIntoTheOpenPage',
    'savesSendEveryFileOnceLoaded',
    'serverFilesFillIn',
    'ownFilesComeFirstInALargeStore',
    'savedAsNewQuoteWithItsFiles',
    'newFileIsSavedBesideALostOne',
    'lateOtherSignInFilePurges',
    'latePurgeKeepsThisTabsQuote',
)


class EarlierBuildTabBrowserTest(unittest.TestCase):
    def test_pages_open_and_keep_work_while_an_earlier_build_tab_is_open(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-earlier-build-tab.mjs'],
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
