"""An answer that is not the app's own complete reply is a failure and keeps what staff had: Confirm pricing, Back to
Dashboard deleting an unfinished quote, quote templates, company profiles, and pricing references with their template tag
(#209). Where the server did the save or delete and only its answer was lost, the page reads the list and goes by it.
Synthetic data and the mock AI only, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'confirmKeepsTheQuote:proxyPage200',
    'confirmKeepsTheQuote:emptyObject',
    'confirmKeepsTheQuote:cutShort',
    'confirmKeepsTheQuote:proxyNotFound',
    'confirmKeepsTheQuote:proxyJsonNotFound',
    'confirmKeepsTheQuote:gateway502',
    'confirmKeepsTheQuote:noRows',
    'confirmKeepsTheQuote:emptyRows',
    'confirmKeepsTheQuote:fewerRows',
    'confirmKeepsTheQuote:sameCountWrongRow',
    'confirmKeepsTheQuote:selectionFewerRows',
    'confirmWithAnExcludedLine',
    'confirmWithARowTheServerLeavesOut',
    'backKeepsTheUnfinishedQuote:proxyPage200',
    'backKeepsTheUnfinishedQuote:emptyObject',
    'backKeepsTheUnfinishedQuote:cutShort',
    'backKeepsTheUnfinishedQuote:proxyNotFound',
    'backKeepsTheUnfinishedQuote:proxyJsonNotFound',
    'backKeepsTheUnfinishedQuote:gateway502',
    'backKeepsTheUnfinishedQuote:deletedReplyCut',
    'backGoesOnWhenTheQuoteIsAlreadyGone',
    'templateSaveKeepsTheEdits:proxyPage200',
    'templateSaveKeepsTheEdits:emptyObject',
    'templateSaveKeepsTheEdits:cutShort',
    'templateSaveKeepsTheEdits:proxyNotFound',
    'templateSaveKeepsTheEdits:proxyJsonNotFound',
    'templateSaveKeepsTheEdits:gateway502',
    'templateSaveKeepsTheEdits:noTemplate',
    'templateSaveWorks',
    'templateDefaultNotTaken:proxyPage200',
    'templateDefaultNotTaken:emptyObject',
    'templateDefaultNotTaken:cutShort',
    'templateDefaultNotTaken:proxyNotFound',
    'templateDefaultNotTaken:proxyJsonNotFound',
    'templateDefaultNotTaken:gateway502',
    'templateDeleteNotTaken:proxyPage200',
    'templateDeleteNotTaken:emptyObject',
    'templateDeleteNotTaken:cutShort',
    'templateDeleteNotTaken:proxyNotFound',
    'templateDeleteNotTaken:proxyJsonNotFound',
    'templateDeleteNotTaken:gateway502',
    'templateDeleteWorks',
    'profileSaveNotTaken:proxyPage200',
    'profileSaveNotTaken:emptyObject',
    'profileSaveNotTaken:cutShort',
    'profileSaveNotTaken:proxyNotFound',
    'profileSaveNotTaken:proxyJsonNotFound',
    'profileSaveNotTaken:gateway502',
    'profileSaveNotTaken:noProfile',
    'profileSaveNotTaken:profileWithoutId',
    'profileSaveWorks',
    'profileDeleteNotTaken:proxyPage200',
    'profileDeleteNotTaken:emptyObject',
    'profileDeleteNotTaken:cutShort',
    'profileDeleteNotTaken:proxyNotFound',
    'profileDeleteNotTaken:proxyJsonNotFound',
    'profileDeleteNotTaken:gateway502',
    'profileDeleteWorks',
    'profileSavedAnswerLost:cut200',
    'profileSavedAnswerLost:gateway502',
    'profileSavedAnswerLost:dropped',
    'profileDeletedAnswerLost:cut200',
    'profileDeletedAnswerLost:gateway502',
    'profileDeletedAnswerLost:dropped',
    'profileSavedAnswerAndListLost',
    'profileOverwrittenAnswerLost',
    'profileDeletedAnswerAndListLost',
    'profileOfTheSameNameIsNotThisSave',
    'profileAlreadyGone',
    'referenceTagNotTaken:proxyPage200',
    'referenceTagNotTaken:emptyObject',
    'referenceTagNotTaken:cutShort',
    'referenceTagNotTaken:proxyNotFound',
    'referenceTagNotTaken:proxyJsonNotFound',
    'referenceTagNotTaken:gateway502',
    'referenceTagNotTaken:noTag',
    'referenceTagNotTaken:otherTag',
    'referenceTagWorks',
    'referenceSaveNotTaken:proxyPage200',
    'referenceSaveNotTaken:emptyObject',
    'referenceSaveNotTaken:cutShort',
    'referenceSaveNotTaken:proxyNotFound',
    'referenceSaveNotTaken:proxyJsonNotFound',
    'referenceSaveNotTaken:gateway502',
    'referenceSaveNotTaken:noReference',
    'referenceSaveWorks',
    'referenceDeleteNotTaken:proxyPage200',
    'referenceDeleteNotTaken:emptyObject',
    'referenceDeleteNotTaken:cutShort',
    'referenceDeleteNotTaken:proxyNotFound',
    'referenceDeleteNotTaken:proxyJsonNotFound',
    'referenceDeleteNotTaken:gateway502',
    'referenceDeleteNotTaken:noList',
    'referenceDeleteNotTaken:listOnly',
    'referenceDeleteWorks',
    'referenceDeletedAnswerLost:cut200',
    'referenceDeletedAnswerLost:gateway502',
    'referenceDeletedAnswerLost:dropped',
    'referenceDeletedAnswerAndListLost',
    'referenceAlreadyGone',
)


class BadAnswersBrowserTest(unittest.TestCase):
    def test_a_bad_answer_never_counts_as_done(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-bad-answers.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS:
            self.assertIn(f'"{name}": true', result.stdout, name)


if __name__ == '__main__':
    unittest.main()
