"""A change on a saved quote reaches the server by itself, in the real UI (#209 row 30). Synthetic data, no paid AI."""
import unittest

from tests.test_duplicate_quote_browser import run_part


def part(name):
    return lambda self: run_part(self, name, 'playwright-saved-changes.mjs')


class SavedChangesBrowserTest(unittest.TestCase):
    """One change, nothing else pressed, the tab closed, a new tab, Modify: the change is there."""
    test_ticks_and_crosses_on_quote_basis = part('ticks')
    test_sizes_a_possible_match_re_and_reset_draft_on_quote_basis = part('edits')
    test_output_and_lines_ticked_back_in = part('outputs')
    test_files_company_profiles_and_a_customer_box = part('details')
    test_reset_draft_on_customer_and_upload = part('resets')
    test_an_opened_quote_that_staff_empty_and_leave_by_the_dashboard = part('emptied')
    test_an_answer_typed_in_the_question_form = part('answers')
    test_a_quote_of_450_lines = part('long')


class SavedChangesLimitsBrowserTest(unittest.TestCase):
    """What sending every change must not cost."""
    test_a_refused_save_loses_nothing_and_is_said_at_most_once = part('refusals')
    test_forty_ticks_a_second_apart_all_arrive = part('pace')
    test_a_quote_nobody_changed_sends_nothing = part('quiet')
    test_nothing_is_sent_while_confirm_or_re_runs = part('busy')
    test_nothing_is_sent_while_confirm_only_works_out_the_rows = part('busyRows')
    test_the_page_and_the_server_agree_after_a_refresh = part('refreshes')


if __name__ == '__main__':
    unittest.main()
