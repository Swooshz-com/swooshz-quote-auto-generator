"""What a customer reads of a quote line (#334 row 57): a time ("22:00") or a scale ("1:50") stays as it was written, and a
quote saved while a colon before a number became a space keeps its prices. The server and the page read one table,
tests/fixtures/line-texts.json. Synthetic data only, no network and no paid calls."""
import json
import time
import unittest

from scripts import generate_quote
from tests import test_webapp as existing
from tests.test_billable_row_size import run_harness

webapp = existing.webapp
TABLE = json.loads((existing.ROOT / "tests/fixtures/line-texts.json").read_text(encoding="utf-8"))


class LineTextsTest(unittest.TestCase):
    def page(self, name, values):
        return run_harness(self, {"output_rows": [], "lines": [], "summaries": [], name: values})[name]

    def test_a_colon_goes_only_with_the_words_it_was_left_over_from(self):
        texts = [entry["text"] for entry in TABLE["texts"]]
        for entry, from_page in zip(TABLE["texts"], self.page("cleaned_texts", texts), strict=True):
            with self.subTest(text=entry["text"]):
                read = {"page": from_page, "server": webapp.clean_customer_quote_line_text(entry["text"])}
                self.assertEqual(read, dict.fromkeys(read, entry["cleaned"]))
                self.assertEqual(webapp.clean_customer_quote_line_text(entry["cleaned"]), entry["cleaned"], "cleaned twice")

    def test_a_time_or_a_scale_is_never_taken_off_as_the_lines_own_count(self):
        for entry, from_page in zip(TABLE["counted"], self.page("counted_texts", TABLE["counted"]), strict=True):
            with self.subTest(text=entry["text"]):
                size = entry["quantity"], entry["unit"]
                read = {"page": from_page, "server": webapp.normalized_line_text_quantity_parts(entry["text"], *size)["text"]}
                self.assertEqual(read, dict.fromkeys(read, entry["words"]))

    def test_a_price_saved_before_colons_were_kept_holds_for_the_same_words(self):
        pairs = [(pair, same) for name, same in (("same_words", True), ("other_words", False)) for pair in TABLE[name]]
        for ((saved, now), same), from_page in zip(pairs, self.page("same_words", [pair for pair, _same in pairs]), strict=True):
            with self.subTest(saved=saved, now=now):
                old_context = {**webapp.pricing_authority_context({"unit": "nos"}), "description": saved}
                row = {"description": now, "unit": "nos"}
                authority = {"schema": webapp.PRICING_AUTHORITY_SCHEMA, "version": 1, "variant": "historical", "context": old_context}
                read = {"page's price": from_page[0], "page's words": from_page[1],
                        "server's price": webapp.pricing_authority_context_matches(authority, row),
                        "server's words": webapp.same_words_but_their_size(saved, now, "nos"),
                        "Excel's price": generate_quote.normalize_pricing_authority(authority, row, []) is not None}
                self.assertEqual(read, dict.fromkeys(read, same))

    def test_the_words_a_price_is_kept_for_stay_when_they_are_read_again(self):
        """Of two colons before a number only one went, so the kept words never matched their own line (#334 row 84)."""
        for name in ("text", "words"):
            texts = [entry[name] for entry in TABLE["price_words"]]
            for entry, from_page in zip(TABLE["price_words"], self.page("price_words", texts), strict=True):
                with self.subTest(text=entry[name]):
                    read = {"page": from_page, "server": webapp.pricing_authority_words(entry[name]),
                            "Excel": generate_quote.pricing_authority_words(entry[name])}
                    self.assertEqual(read, dict.fromkeys(read, entry["words"]))

    def test_a_long_run_of_colons_is_read_once(self):
        """A pattern that looks for the number from every colon of the run took 8 seconds on these."""
        for read in (webapp.pricing_authority_words, generate_quote.pricing_authority_words):
            with self.subTest(module=read.__module__):
                started = time.process_time()
                self.assertEqual(read(":" * 20_000 + "x"), ":" * 20_000 + "x")
                self.assertLess(time.process_time() - started, 2)


if __name__ == "__main__":
    unittest.main()
