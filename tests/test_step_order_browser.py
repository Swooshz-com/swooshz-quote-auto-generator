"""The order of the steps (#732): Upload with the prices beside the files, Quote Basis, Customer, Quote Company, Output.
Synthetic data, no paid AI."""
import unittest

from tests.browser_parts_support import BrowserParts, part


class StepOrderBrowserTest(BrowserParts, unittest.TestCase):
    script = 'playwright-step-order.mjs'

    test_a_new_quote_goes_through_the_steps_on_a_computer_and_a_phone = part('walk')
    test_a_quote_and_its_copy_open_at_their_first_unfinished_step = part('opensAt')
    test_the_card_names_the_step_a_quote_opens_at_for_its_maker_and_for_a_reader = part('sameForReaders')


if __name__ == '__main__':
    unittest.main()
