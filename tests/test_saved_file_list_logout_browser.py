"""Logout with a file change the server does not have yet (#209 row 11): it is saved first, or staff are asked. The fourth
group of scripts/playwright-saved-file-list.mjs, in a file of its own for the time budget. Synthetic data, no paid AI."""
import unittest

from tests.test_saved_file_list_browser import run_group

CHECKS = (
    'quotesAreSavedWithTheirFiles',
    'aFileAddedThenLogoutIsSaved',
    'aFileStillBeingReadIsSavedAtLogout',
    'anOwedLogoIsSavedAtLogoutOnceTheServerAnswers',
    'anUnsavedFileAsksAtLogout',
)


class SavedFileListLogoutBrowserTest(unittest.TestCase):
    def test_a_file_change_is_saved_or_asked_about_at_logout(self):
        run_group(self, 'logout', CHECKS)


if __name__ == '__main__':
    unittest.main()
