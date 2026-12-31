"""What sending every change on a saved quote must not cost, in the real UI (#209 row 30). Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class SavedChangesLimitsBrowserTest(BrowserParts, unittest.TestCase):
    script = 'playwright-saved-changes.mjs'

    test_a_refused_save_loses_nothing_and_is_said_at_most_once = part('refusals')
    test_a_quote_nobody_changed_sends_nothing = part('quiet')
    test_nothing_is_sent_while_confirm_or_re_runs = part('busy')
    test_nothing_is_sent_while_confirm_only_works_out_the_rows = part('busyRows')
    test_a_tick_and_confirm_at_once_are_one_save = part('confirmAtOnce')
    test_a_confirm_the_limit_refused_reaches_the_server_after_the_wait = part('confirmRefused')
    test_the_page_and_the_server_agree_after_a_refresh = part('refreshes')
    test_a_tick_the_server_never_got_goes_by_itself_after_a_refresh = part('unsentRefresh')


if __name__ == '__main__':
    unittest.main()
