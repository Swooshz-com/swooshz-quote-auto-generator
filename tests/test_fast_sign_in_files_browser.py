"""The files of a quote whose pictures are still on their way, or could not be read, in the browser (#429 rows 3 and 19).

Synthetic data, no paid AI. For one part alone run `node scripts/playwright-fast-sign-in.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class FilesOnTheirWayBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-fast-sign-in.mjs"

    test_files_chosen_one_after_the_other_keep_the_limits_of_places_and_pages = part("limits")
    test_the_copy_of_a_deleted_quote_says_which_files_it_could_not_take = part("copied")
    test_pictures_lost_once_are_asked_for_again_and_a_file_added_meanwhile_is_saved = part("lost")


if __name__ == "__main__":
    unittest.main()
