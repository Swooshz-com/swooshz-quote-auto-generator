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
    test_a_booth_of_the_default_size_is_the_files_and_what_it_measures_is_never_for_the_ai = part("small")
    test_a_logo_a_save_another_opening_and_a_copy_keep_the_3d_file = part("files")
    test_a_copy_made_where_the_3d_file_was_added_does_not_send_it_again = part("copies")
    test_work_saved_as_a_new_quote_says_that_the_other_quote_lost_its_3d_file = part("lost")


if __name__ == "__main__":
    unittest.main()
