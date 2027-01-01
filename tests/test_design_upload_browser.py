"""A 3D file on the quote page (#447), in the browser: added, read, set against Quote Basis, and kept with the quote.

The page's words on other files: tests/test_upload_counts.py; what it makes of the sizes: tests/test_design_measurements.py;
the server's side: tests/test_staff_design_files.py. Made-up files, a stand-in 3D helper, no paid AI. For one part alone run
`node scripts/playwright-design-upload.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class DesignUploadBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-design-upload.mjs"

    test_upload_takes_one_3d_file_by_picker_and_drop_on_a_computer_and_a_phone = part("chosen")
    test_the_page_says_while_the_3d_file_is_read_also_after_a_refresh = part("converts")
    test_a_3d_file_that_could_not_be_read_is_said_and_read_the_next_time = part("fails")
    test_marks_and_findings_follow_quote_basis_and_come_back_with_the_quote = part("basis")
    test_a_logo_a_save_another_opening_and_a_copy_keep_the_3d_file = part("files")


if __name__ == "__main__":
    unittest.main()
