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
    ),
    'leaving': (
        'quotesAreSavedWithTheirFiles',
        'aStallBeforeLeavingLosesNoFile',
        'aSlowAnswerBeforeLeavingLosesNoChange',
        'aFailedSecondSaveKeepsTheQuoteOpen',
        'aLateAnswerSendsTheListByItself',
        'aLateAnswerLeavesTheNextQuoteAlone',
        'aFileChangedDuringASaveIsSavedBeforeLeaving',
        'aFileStillBeingReadIsSavedBeforeLeaving',
        'confirmDoesNotCountAnOwedFileAsSaved',
        'aQuoteOpenedWithoutItsFileListKeepsTheFiles',
        'noCopyIsMadeWithoutTheFiles',
        'noNewQuoteIsSavedWithoutTheFiles',
    ),
}


class SavedFileListBrowserTest(unittest.TestCase):
    def run_group(self, group):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-saved-file-list.mjs', group],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-6000:])
        evidence = json.loads(result.stdout[result.stdout.index('{'):])
        self.assertEqual(evidence['status'], 'PASS')
        for name in CHECKS[group]:
            self.assertIs(evidence['checks'].get(name), True, name)

    def test_replaced_and_removed_files_reach_the_server(self):
        self.run_group('changes')

    def test_only_the_apps_own_answer_tells_what_the_server_holds(self):
        # PR 568 G2 H1, M1 and L1.
        self.run_group('answers')

    def test_a_change_still_on_its_way_is_not_dropped_by_leaving_or_copying_the_quote(self):
        # PR 568 G2 H2 and L7.
        self.run_group('leaving')


if __name__ == '__main__':
    unittest.main()
