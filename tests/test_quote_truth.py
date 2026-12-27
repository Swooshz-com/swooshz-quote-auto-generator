"""What a quote, its page and its files say (#445 rows 55 and 56, #446 row 57, #167 rows 15 and 16).

The page's rules run in Node on the production functions; words and files run through the server and the generator.
Synthetic data only.
"""
import subprocess
import unittest

from tests.test_webapp import ROOT, require_node, webapp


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

    def test_the_note_about_lines_that_read_alike_reads_every_script(self):
        self.run_case("duplicates")


class WordsOfAnotherScriptTest(unittest.TestCase):
    """A listed item's line keeps the words the AI wrote for it in every script, not only in a-z."""

    NAME = "standard reception counter"

    def test_words_in_any_script_stay_beside_the_listed_name(self):
        for words in ("\u767d\u8272\u524d\u53f0", "\u0421\u0442\u043e\u0439\u043a\u0430 \u0440\u0435\u0441\u0435\u043f\u0448\u043d", "\u0e40\u0e04\u0e32\u0e19\u0e4c\u0e40\u0e15\u0e2d\u0e23\u0e4c", "\uc811\uc218 \ub370\uc2a4\ud06c",
                      "\u767d\u8272 counter \u5e26\u706f", "\u524d\u53f0 2 \u7c73"):
            with self.subTest(words=words):
                self.assertEqual(webapp.display_description_from_catalog_reference(self.NAME, words), f"[ {self.NAME} ] - {words[:1].upper() + words[1:]}")
        self.assertEqual(webapp.display_description_from_catalog_reference(self.NAME, f"{self.NAME} \u5e26\u706f"), f"[ {self.NAME} ] - \u5e26\u706f")

    def test_a_name_said_again_is_still_said_once(self):
        for name, words in ((self.NAME, "Counter"), (self.NAME, self.NAME.upper()), ("\u524d\u53f0", "\u524d\u53f0"), ("Caf\u00e9 table", "Caf\u00e9 table"), ("sqm carpet", "m\u00b2")):
            with self.subTest(name=name, words=words):
                self.assertEqual(webapp.display_description_from_catalog_reference(name, words), f"[ {name} ]")


if __name__ == "__main__":
    unittest.main()
