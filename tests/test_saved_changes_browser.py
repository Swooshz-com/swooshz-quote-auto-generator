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


if __name__ == '__main__':
    unittest.main()
