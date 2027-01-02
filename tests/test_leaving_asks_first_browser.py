"""What staff made never goes away, or out of reach, without a word (#209 rows 86 to 88 and 114, #443 row 37), in a real browser.

A new quote left by Back to Dashboard, the app's name or a closed tab, and one still open in a silent window; a pricing
reference picked but not taken; a picture the browser gave up storing, a saved quote that lost one, and a new one whose first
save got no answer (#732 row 7, #390 rows 61 and 69); a Re message typed but not sent; unsaved Settings prices at Logout, in
this window or a silent one; the bell after Logout; a duplicated tab, and one brought back. Synthetic data and the mock AI
only, no paid AI. For one part alone run
`node scripts/playwright-leaving-asks-first.mjs <part>`.
"""
import unittest

from tests.browser_parts_support import BrowserParts, part


class LeavingAsksFirstBrowserTest(BrowserParts, unittest.TestCase):
    script = "playwright-leaving-asks-first.mjs"

    test_leaving_a_new_quote_asks_first = part("newQuotes")
    test_new_quote_opens_the_one_a_closed_tab_left = part("closedTabs")
    test_new_quote_leaves_an_open_windows_quote_alone = part("openTabs")
    test_each_tab_has_a_browser_copy_of_its_own = part("copiedTabs")
    test_a_picture_the_browser_did_not_keep_is_saved_again_or_said_to_be_gone = part("lostPictures")
    test_a_new_quote_says_its_picture_is_gone_only_when_the_server_never_had_it = part("firstSaves")
    test_a_re_message_typed_but_not_sent_is_asked_about = part("reMessages")
    test_logout_asks_about_settings_and_the_bell_stays_read = part("settings")


if __name__ == "__main__":
    unittest.main()
