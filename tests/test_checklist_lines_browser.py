"""Lines of the release checklist that no other browser test uses the page for (#390 row 70): what the Dashboard lists, its
Clear selection, the Terms and Privacy links, the file buttons of Pricing Reference, dropped pictures, and the red messages for
an unreadable file and a quantity too long for the Excel. Synthetic data, no paid AI. For one part alone run
`node scripts/playwright-checklist-lines.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class ChecklistLinesBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-checklist-lines.mjs"

    test_the_dashboard_lists_what_its_choices_say_and_its_links_and_files_open = part("dashboard")
    test_dropped_pictures_are_added_and_a_refusal_names_the_file_or_the_row = part("refusals")


if __name__ == "__main__":
    unittest.main()
