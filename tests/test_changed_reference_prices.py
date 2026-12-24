import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ChangedReferencePricesTest(unittest.TestCase):
    def check(self, case):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'Node is required to run the page script.')
        completed = subprocess.run([node, 'tests/changed_reference_prices_harness.cjs', case], cwd=ROOT, capture_output=True,
                                   text=True, encoding='utf-8', timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)

    def test_typed_prices_and_included_stay_with_their_rows(self):
        self.check('rows')

    def test_a_typed_price_in_another_currency_is_not_called_a_price(self):
        self.check('labels')

    def test_confirm_is_held_once_for_typed_prices_that_no_longer_count(self):
        self.check('hold')

    def test_confirm_names_each_typed_price_that_no_longer_counts(self):
        self.check('message')

    def test_the_message_is_true_when_only_the_quotes_own_currency_changed(self):
        self.check('clearCompany')

    def test_a_line_that_has_its_price_is_not_named(self):
        self.check('pricedLines')

    def test_a_long_message_names_twenty_lines(self):
        self.check('longQuote')

    def test_the_servers_answer_does_not_replace_a_typed_price(self):
        self.check('serverAnswer')

    def test_typed_prices_are_kept_while_the_reference_is_deleted(self):
        self.check('deletedReference')

    def test_a_new_quote_forgets_what_the_last_one_was_told(self):
        self.check('newQuote')


if __name__ == '__main__':
    unittest.main()
