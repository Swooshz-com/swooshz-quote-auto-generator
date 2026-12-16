"""A quote's files and header logo count as saved only when the server confirmed that exact list (#209, PR 554 G2 M2), in
the real UI with the mock AI. The browser has lost its copy of the files and the page's read of the quote at load fails;
a file or logo replaced, added or removed after that still reaches the server. Synthetic data, no paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'quotesAreSavedWithTheirFiles',
    'unchangedReopenSendsNothing',
    'savesWithoutContentKeepTheServersFiles',
    'replacedFilesAreSaved',
    'replacedFilesAreSavedWhileReadsFail',
    'removedFileStaysRemoved',
    'removedBesideAFileStillMissing',
    'replacedLogoIsSaved',
    'addedFileIsSavedOnceTheServerAnswers',
    'addedFileIsNotDroppedByARefresh',
    'eachQuoteKeepsItsOwnFiles',
    'refusedListIsNotCountedAsSaved',
    'changesAreSavedAfterSigningInAgain',
)


class SavedFileListBrowserTest(unittest.TestCase):
    def test_replaced_and_removed_files_reach_the_server(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-saved-file-list.mjs'],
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
