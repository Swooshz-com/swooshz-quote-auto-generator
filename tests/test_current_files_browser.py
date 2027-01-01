"""The files staff get are the ones a run now would make, in the browser (#429).

View PDF opens the PDF already made only while it is right, a run that brings no file says so, and a Re sends no picture's
contents. The server's rule for a file already made: tests/test_excel_already_made.py. Synthetic data, no paid AI. For one part alone run `node scripts/playwright-current-files.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class CurrentFilesBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-current-files.mjs"

    test_view_pdf_makes_a_new_pdf_after_a_changed_template_and_else_opens_the_one_made = part("pdf")
    test_a_quote_opened_to_be_read_opens_its_pdf_and_makes_nothing = part("pdfRead")
    test_view_pdf_pressed_twice_without_an_answer_or_refused_never_opens_an_old_pdf = part("pdfAsks")
    test_a_ready_window_comes_back_after_a_refresh_only_with_a_right_file = part("ready")
    test_no_ready_window_opens_after_a_refresh_over_staff_at_work = part("atWork")
    test_an_excel_or_pdf_run_without_its_file_says_so = part("withoutFile")
    test_a_re_names_its_pictures_and_asks_the_ai_the_same = part("re")


if __name__ == "__main__":
    unittest.main()
