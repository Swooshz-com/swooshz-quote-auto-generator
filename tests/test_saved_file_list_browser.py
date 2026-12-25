"""A quote's files and header logo count as saved only when the server confirmed that exact list (#209, PR 554 G2 M2), in
the real UI with the mock AI. The browser has lost its copy of the files and the page's read of the quote at load fails;
a file or logo replaced, added or removed after that still reaches the server. Synthetic data, no paid AI."""
import json
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = {
    'changes': (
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
    ),
    'answers': (
        'quotesAreSavedWithTheirFiles',
        'aProxysNotFoundKeepsTheFiles',
        'aRestartBehindAProxyKeepsTheFiles',
        'anUnreadableAnswerIsNoAnswer',
        'aDeletedQuoteIsStillCopied',
        'aFileAddedBesideALostOneIsSaved',
        'aFileAddedBeforeTheRefreshIsSaved',
        'aFileAddedElsewhereMeanwhileIsSaved',
        'theOldLogoStaysUntilANewOneArrives',
        'aFileAddedAgainGetsItsContentBack',
        'aReadThatNeverEndsDoesNotHoldTheSave',
        'aLateAnswerIsStillUsed',
        'aReadSlowerThanItsLimitStillSaves',
        'aFileListHeldBackIsSaidOnce',
        'aHeldBackListIsStillSaidAfterAnotherBox',
        'wordsChangedBeforeARefreshAreNotCalledAFile',
        'aHeldBackListIsSaidOnlyOnceTheRestIsSaved',
        'aSlowQuoteDoesNotSlowTheNext',
        'largeFilesOpenWithoutStoppingThePage',
        'aSameSizeReplacementIsNotShownElsewhere',
    ),
}


def run_group(test, group, checks):
    with owned_browser_evidence_directory() as evidence_root:
        result = subprocess.run(
            [fixtures.require_node(test), 'scripts/playwright-saved-file-list.mjs', group],
            env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
            text=True, capture_output=True, cwd=fixtures.ROOT, timeout=600,
        )
    test.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-6000:])
    evidence = json.loads(result.stdout[result.stdout.index('{'):])
    test.assertEqual(evidence['status'], 'PASS')
    for name in checks:
        test.assertIs(evidence['checks'].get(name), True, name)


class SavedFileListBrowserTest(unittest.TestCase):
    def test_replaced_and_removed_files_reach_the_server(self):
        run_group(self, 'changes', CHECKS['changes'])

    def test_only_the_apps_own_answer_tells_what_the_server_holds(self):
        # PR 568 G2 H1, M1 and L1.
        run_group(self, 'answers', CHECKS['answers'])


if __name__ == '__main__':
    unittest.main()
