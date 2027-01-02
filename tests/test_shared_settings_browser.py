"""Two admins with the same pricing reference or company profile open never undo each other's save, and a delete made on
an older version is refused (#209). Two real pages against one server. Synthetic data only, no AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'taxAgainstCost',
    'rowsOnlyOneOfThemChanged',
    'rowBothChanged',
    'rowRemovedAgainstChanged',
    'rowsRemovedByEither',
    'newRowOnEachSide',
    'secondRefusalStraightAfter',
    'newestVersionNotRead',
    'lostAnswerThenSecondSave',
    'deleteOnAnOlderVersion',
    'deleteOfOneTheEditorCouldNotOpen',
    'namedRowsStayUntilTheSave',
    'namedRowsGoWithAnotherReference',
    'profileChangedByBoth',
    'profileBlankFieldTouched',
    'profileNewestNotRead',
    'profileSavedTwiceByOneAdmin',
    'profileOverwrittenByName',
    'namedRowsFollowTheOpenTable',
    'namedRowsFollowAfterARefusedDelete',
    'secondRefusalKeepsTheCosts',
    'savedWithTheListUnread',
    'profileByNameListStale',
    'profileByNameListRead',
    'profileChangedWhileAsked',
    'profileAfterAnImport',
    'profileAfterARefresh',
    'profileOwnSaveUnheard',
    'profileOwnSaveByNameUnheard',
    'profileOwnImportUnheard',
    'importChangedWhileAsked',
    'profileDeletedWhileAsked',
    'profileOwnSaveUnheardInAQuoteOpenedAgain',
    'profileInAQuoteOpenedAgain',
)


class SharedSettingsBrowserTest(unittest.TestCase):
    def test_a_save_on_an_older_version_never_undoes_a_newer_one(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-shared-settings.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=300,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS:
            self.assertIn(f'"{name}": true', result.stdout, name)


if __name__ == '__main__':
    unittest.main()
