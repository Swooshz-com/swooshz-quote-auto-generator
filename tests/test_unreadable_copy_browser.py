"""Saved work the browser cannot read is never deleted, and Logout or another sign-in still removes it (#209).
Synthetic data and the mock AI only, no paid AI."""
import os
import subprocess
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures

CHECKS = (
    'ownCopyStays:cutShort',
    'ownCopyStays:notACopy',
    'ownCopyStays:notAnObject',
    'ownCopyStays:otherVersion',
    'idleCleanUpKeepsAnUnreadableCopy',
    'earlierFilesStayWhileACopyCannotBeRead',
    'earlierBuildsOwnCopyStays',
    'logoutRemovesAnUnreadableCopy',
    'otherSignInRemovesAnUnreadableCopy:itsOwnText',
    'otherSignInRemovesAnUnreadableCopy:itsTabsView',
)


class UnreadableCopyBrowserTest(unittest.TestCase):
    def test_an_unreadable_copy_and_its_files_stay_until_logout_or_another_sign_in(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), 'scripts/playwright-unreadable-copy.mjs'],
                env={**os.environ, 'SQAG_OWNER_UAT_EVIDENCE_ROOT': evidence_root},
                text=True, encoding='utf-8', capture_output=True, cwd=fixtures.ROOT, timeout=600,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[:4000])
        self.assertIn('"status": "PASS"', result.stdout)
        for name in CHECKS:
            self.assertIn(f'"{name}": true', result.stdout, name)


if __name__ == '__main__':
    unittest.main()
