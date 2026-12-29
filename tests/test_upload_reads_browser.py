"""The analysis waits for a file still being read, and its banner and clock are right from the press (#384 rows 46 and 47), in a real browser.

Synthetic data and the mock AI only, no paid AI. For one part alone run `node scripts/playwright-upload-reads.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class UploadReadsBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-upload-reads.mjs"

    test_the_analysis_waits_for_a_file_still_being_read = part("waits")
    test_the_banner_says_sending_and_the_clock_never_goes_back = part("clock")


if __name__ == "__main__":
    unittest.main()
