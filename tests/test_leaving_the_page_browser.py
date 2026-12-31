"""Refreshing, closing and leaving the page (#209 rows 29, 34, 65, 66, 102, 103 and 108), in the real UI in a real browser: what staff changed
is there afterwards, or they are told. Synthetic data, no paid AI.

Each part has a server and a browser of its own, so three run at a time. For one part alone run
`node scripts/playwright-leaving-the-page.mjs <part>`."""
from concurrent.futures import ThreadPoolExecutor
import unittest

from tests.test_duplicate_quote_browser import run_part


def part(name):
    def test(self):
        self.runs[name].result()
    test.part = name
    return test


class LeavingThePageBrowserTest(unittest.TestCase):
    test_a_refresh_whatever_the_last_save_was_doing = part('refreshing')
    test_a_box_still_open_when_the_page_is_left = part('typing')
    test_a_closed_tab_the_tab_the_browser_brings_back_and_two_tabs = part('closing')
    test_back_with_the_page_kept_and_loaded_again = part('backAndForward')
    test_someone_else_saves_too = part('someoneElseSaves')
    test_someone_else_saves_and_nothing_here_is_new = part('nothingNew')
    test_what_staff_are_typing_stays_or_they_are_told = part('typingOn')
    test_a_re_message_when_the_quote_cannot_be_saved = part('reAfterARefusal')
    test_a_tab_closed_with_only_a_re_message = part('closedWithAReMessage')
    test_a_server_that_never_answers = part('noAnswer')
    test_modify_and_logout_after_a_tab_was_closed = part('closedAndSaved')
    test_a_deleted_quote = part('deleted')
    test_days_later_and_after_a_release = part('later')
    test_a_long_time_offline_a_hidden_tab_and_an_older_server = part('offlineAndHidden')
    test_a_confirm_that_is_not_answered_or_refused = part('confirming')
    test_a_refresh_right_after_an_excel_run_started = part('excel')
    test_a_browser_copy_older_than_the_page_or_from_another_page = part('copies')

    @classmethod
    def setUpClass(cls):
        pool = ThreadPoolExecutor(3)
        cls.addClassCleanup(pool.shutdown, cancel_futures=True)
        tests = {name: test.part for name, test in vars(cls).items() if hasattr(test, 'part')}
        cls.runs = {name: pool.submit(run_part, cls(test), name, 'playwright-leaving-the-page.mjs') for test, name in tests.items()}


if __name__ == '__main__':
    unittest.main()
