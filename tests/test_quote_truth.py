"""What a quote, its page and its files say (#445 rows 55 and 56, #446 row 57, #167 rows 15 and 16).

The page's rules run in Node on the production functions; words and files run through the server and the generator.
Synthetic data only.
"""
import subprocess
import unittest

from tests.test_webapp import ROOT, require_node


class PageSaysWhatHoldsTest(unittest.TestCase):
    def run_case(self, name):
        done = subprocess.run([require_node(self), "tests/quote_truth_harness.cjs", name], cwd=ROOT, text=True, encoding="utf-8",
                              capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])

    def test_a_profile_that_lacks_a_part_keeps_nothing_of_the_former_company(self):
        self.run_case("company")

    def test_a_newer_version_of_the_profile_that_lacks_a_part_keeps_nothing_of_the_older_one(self):
        self.run_case("newest")

    def test_a_profile_file_of_blank_parts_is_no_company_profile(self):
        self.run_case("import")

    def test_an_undecided_line_reads_confirm_whatever_price_it_kept(self):
        self.run_case("pill")

    def test_output_stands_in_the_order_the_files_print(self):
        self.run_case("order")

    def test_an_output_emptied_by_a_quote_basis_change_says_so(self):
        self.run_case("emptied")


if __name__ == "__main__":
    unittest.main()
