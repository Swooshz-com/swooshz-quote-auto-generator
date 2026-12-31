"""A price staff gave a line stays through Re-Analyse when the new analysis writes the same line, whatever staff changed on
their own row. Analysis Findings names a price that is not kept, and one that was given for other words or in another section
(#445 row 50). It stays too when staff give the row other words or another section in Output (#430 row 8).
The page's own code, synthetic data, no network."""
import copy
import json
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor

from tests import test_webapp as fixtures
from webapp import server

NAMED = "Re-Analyse wrote the line anew, so the price given in Output was not kept for {}. Check its price in Output after Confirm."
OWN_WORDS = "Re-Analyse put its own words or section back and kept the price given for yours: {}. Check its price in Output after Confirm."
GONE = "Re-Analyse found no line for {}, so its price is not in the quote."


def draft(**changed):
    """The analysis' answer: each line's section, words, quantity, unit and the item of the price list it names."""
    lines = {"carpet": ("Floors", "Synthetic carpet tile", 36, "sqm", "carpet-item"), "graphic": ("Graphics", "Synthetic wall graphic", 9.5, "sqm", "graphic-item"),
             "mural": ("Bespoke works", "Hand painted mural", 4, "sqm", ""), **changed}
    lines = {line_id: line for line_id, line in lines.items() if line}
    prices = {"carpet-item": 14.4, "graphic-item": 21, "banner-item": 55}
    titles = list(dict.fromkeys(line[0] for line in lines.values()))
    return {
        "quote_basis_sections": [{"id": title.lower().replace(" ", "-"), "title": title, "lines": [
            {"id": line_id, "tag": "Include", "text": words, "quantity": quantity, "unit": unit, "confidence": 90, "pricing_keyword": item}
            for line_id, (section, words, quantity, unit, item) in lines.items() if section == title]} for title in titles],
        "line_items": [{"source_basis_line_id": line_id, "section": section, "description": words, "quantity": quantity, "unit": unit, "pricing_keyword": item,
                        **({"catalog_price": prices[item]} if item else {})} for line_id, (section, words, quantity, unit, item) in lines.items()],
    }


def edit(line_id, **fields):
    return [{"edit": {"id": line_id, "field": field, "value": value}} for field, value in fields.items()]


class TypedPricesAfterAnalysisTest(unittest.TestCase):
    AGAIN, RESET = {"adopt": draft()}, {"reset": True}

    def after(self, *steps):
        """Each line's price after the last step, and the page then. The quote is analysed and confirmed first."""
        done = subprocess.run([fixtures.require_node(self), "tests/standard_service_rows_harness.cjs"], cwd=fixtures.ROOT, capture_output=True, text=True, encoding="utf-8",
                              input=json.dumps({"sent": True, "steps": [{"adopt": draft()}, {"confirmed": True}, *copy.deepcopy(list(steps))]}), timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        page = json.loads(done.stdout)["steps"][-1]
        return {row["source_basis_line_id"]: (row["variant"], row["price"]) for row in page["line_items"] if not row["source_basis_line_id"].startswith("standard-")}, page

    def after_each(self, cases):
        """Each case with, in place of its steps (its last part), the run that says what came of them. Four pages at a time."""
        with ThreadPoolExecutor(max_workers=4) as pool:
            return [(*case, pool.submit(self.after, *steps)) for *case, steps in cases]

    @staticmethod
    def named(*steps):
        return [next(iter(step)) for step in steps]

    def test_a_price_stays_on_its_line_whatever_words_or_section_staff_gave_the_row(self):
        """The row reads as the analysis has it again, so a price given for other words is named: never on another item without a word."""
        listed, unlisted = {"carpet": ("catalog", 14.4), "graphic": ("catalog", 21), "mural": (None, None)}, "mural"
        priced = (
            ("the price alone", "carpet", {}, "99", ""),
            ("words", "graphic", {"description": "Printed wall graphic, matt"}, "99", '"Synthetic wall graphic" (SGD 99.00, given for "Printed wall graphic, matt")'),
            ("section", "graphic", {"section": "Front counter"}, "99", '"Synthetic wall graphic" (SGD 99.00, given for it in "Front counter")'),
            ("words and section", "graphic", {"section": "Front counter", "description": "Counter print"}, "99", '"Synthetic wall graphic" (SGD 99.00, given for "Counter print" in "Front counter")'),
            ("another item on a line without one", unlisted, {"description": "LED video wall 3m x 2m, hired"}, "5000", '"Hand painted mural" (SGD 5,000.00, given for "LED video wall 3m x 2m, hired")'),
            ("words and Included", "carpet", {"description": "Carpet, sky blue"}, "Included", '"Synthetic carpet tile" (Included, given for "Carpet, sky blue")'),
        )
        orders = ([self.AGAIN], [self.AGAIN, self.AGAIN], [self.RESET, self.AGAIN], [self.AGAIN, self.RESET], [{"analyse": {"draft": draft(), "after_refresh": True}}],
                  [self.AGAIN, {"apply_size": {**draft(), "project": {"booth_width": 6, "booth_depth": 6}}}])
        for name, line_id, kept, said, then, run in self.after_each([(name, line_id, kept, said, self.named(*order), [*edit(line_id, **fields, unit_price_override=kept), *order])
                                                                     for name, line_id, fields, kept, said in priced for order in orders]):
            with self.subTest(name, then=then):
                prices, page = run.result()
                self.assertEqual(prices[line_id], ("included", 0) if kept == "Included" else ("manual", float(kept)))
                self.assertEqual([prices[other] for other in prices if other != line_id and listed[other][0]], [listed[other] for other in prices if other != line_id and listed[other][0]])
                self.assertEqual(page["findings"], [OWN_WORDS.format(said)] if said else [])
                self.assertEqual(page["findings_sent"], [])  # The AI is not sent what staff priced.

    def test_each_note_is_true_for_the_quote_as_the_last_analysis_left_it(self):
        """More than one Re-Analyse without a Confirm between them: a note about a price says what came of it at the last one,
        and still names it by the words staff gave it for."""
        typed = edit("graphic", description="Printed wall graphic, matt", unit_price_override="99")
        mine, own = '"Printed wall graphic, matt" (SGD 99.00)', '"Synthetic wall graphic" (SGD 99.00, given for "Printed wall graphic, matt")'
        left_out, other = {"adopt": draft(graphic=None)}, {"adopt": draft(graphic=("Graphics", "Synthetic hanging banner", 2, "sqm", "graphic-item"))}
        opened = [self.AGAIN, {"reopened": True}]
        cases = (
            ("kept, then its line is left out", [self.AGAIN, left_out], None, GONE.format(mine)),
            ("kept twice, then its line is left out", [self.AGAIN, self.AGAIN, left_out], None, GONE.format(mine)),
            ("kept, then another line under its number", [self.AGAIN, other], ("catalog", 21), NAMED.format(mine)),
            ("left out, then back", [left_out, self.AGAIN], ("catalog", 21), NAMED.format(mine)),
            ("kept, left out, then back", [self.AGAIN, left_out, self.AGAIN], ("catalog", 21), NAMED.format(mine)),
            ("another line, then left out", [other, left_out], None, GONE.format(mine)),
            ("another line, then its own words again", [other, self.AGAIN], ("catalog", 21), NAMED.format(mine)),
            ("kept, reworded with Re, then written anew", [self.AGAIN, {"reword": {"id": "graphic", "text": "Printed laminate panel"}}, self.AGAIN], ("catalog", 21), NAMED.format(mine)),
            ("kept, then Reset Draft", [self.AGAIN, self.RESET, self.AGAIN], ("manual", 99), OWN_WORDS.format(own)),
            ("opened again, its Output as before", [*opened, self.AGAIN], ("manual", 99), OWN_WORDS.format(own)),
            ("typed anew before the second one", [*opened, *edit("graphic", unit_price_override="77"), self.AGAIN], ("manual", 77), OWN_WORDS.format(own.replace("99.00", "77.00"))),
            ("typed anew, then left out", [*opened, *edit("graphic", unit_price_override="77"), left_out], None, GONE.format(mine.replace("99.00", "77.00"))),
        )
        for name, price, said, run in self.after_each([(name, price, said, [*typed, *steps]) for name, steps, price, said in cases]):
            with self.subTest(name):
                prices, page = run.result()
                self.assertEqual((prices.get("graphic"), page["findings"], page["findings_sent"]), (price, [said], []))

    def test_a_note_about_prices_ends_with_the_analysis_after_the_next_confirm(self):
        reworded = edit("graphic", description="Printed wall graphic, matt", unit_price_override="99")
        self.assertEqual(self.after(*reworded, self.AGAIN, {"confirmed": True}, self.AGAIN)[1]["findings"], [])

    def test_several_prices_are_named_in_one_note_each_that_a_saved_quote_keeps_whole(self):
        both = [*edit("graphic", description="Wall print", unit_price_override="99"), *edit("mural", description="Mural by hand", unit_price_override="88.8")]
        self.assertEqual(self.after(*both, self.AGAIN)[1]["findings"], ["Re-Analyse put its own words or section back and kept the prices given for yours: "
            '"Synthetic wall graphic" (SGD 99.00, given for "Wall print"), "Hand painted mural" (SGD 88.80, given for "Mural by hand"). Check their prices in Output after Confirm.'])
        priced = [*edit("graphic", unit_price_override="99"), *edit("mural", unit_price_override="88.8")]
        self.assertEqual(self.after(*priced, {"adopt": draft(graphic=None, mural=None)})[1]["findings"],
                         ['Re-Analyse found no lines for "Synthetic wall graphic" (SGD 99.00), "Hand painted mural" (SGD 88.80), so their prices are not in the quote.'])
        self.assertEqual(self.after(*priced, {"adopt": draft(graphic=("Graphics", "Synthetic banner", 2, "sqm", ""), mural=("Bespoke works", "Woven screen", 1, "sqm", ""))})[1]["findings"],
                         ['Re-Analyse wrote the lines anew, so the prices given in Output were not kept for "Synthetic wall graphic" (SGD 99.00), "Hand painted mural" (SGD 88.80). '
                          "Check their prices in Output after Confirm."])
        long = {f"long-{n}": ("Bespoke works", f"W{n} " + "W" * 200, 1, "sqm", "") for n in range(25)}
        edits = [step for n in range(25) for step in edit(f"long-{n}", section=f"T{n} " + "T" * 90, description=f"V{n} " + "V" * 200, unit_price_override="999999.99")]
        [said] = self.after({"adopt": draft(**long)}, {"confirmed": True}, *edits, {"adopt": draft(**long)})[1]["findings"]
        self.assertIn(" and 5 more. Check their prices", said)
        self.assertLess(len(said), server.SAVED_DRAFT_TEXT_MAX_CHARS)

    def test_a_price_for_another_unit_or_another_line_is_never_put_on_the_new_one_and_is_named(self):
        typed = edit("graphic", unit_price_override="99")
        lost = (
            ("staff priced it by the set", edit("graphic", unit="sets", unit_price_override="99"), draft(), '"Synthetic wall graphic" (SGD 99.00)'),
            ("the new line has other words", typed, draft(graphic=("Graphics", "Synthetic hanging banner", 2, "sqm", "graphic-item")), '"Synthetic wall graphic" (SGD 99.00)'),
            ("the new line has another item", typed, draft(graphic=("Graphics", "Synthetic wall graphic", 9.5, "sqm", "banner-item")), '"Synthetic wall graphic" (SGD 99.00)'),
            ("the new line has another unit", typed, draft(graphic=("Graphics", "Synthetic wall graphic", 2, "nos", "graphic-item")), '"Synthetic wall graphic" (SGD 99.00)'),
            ("the same words are another line now", typed, draft(graphic=None, print=("Graphics", "Synthetic wall graphic", 9.5, "sqm", "graphic-item")), '"Synthetic wall graphic" (SGD 99.00)'),
            ("Included on other words", edit("graphic", unit_price_override="Included"), draft(graphic=("Graphics", "Synthetic hanging banner", 2, "sqm", "graphic-item")), '"Synthetic wall graphic" (Included)'),
        )
        for name, named, then, run in self.after_each([(name, named, self.named(*order), [*steps, *order]) for name, steps, answer, named in lost
                                                       for order in ([{"adopt": answer}], [self.RESET, {"adopt": answer}], [{"adopt": answer}, self.RESET])]):
            with self.subTest(name, then=then):
                prices, page = run.result()
                self.assertNotIn(prices.get("graphic", ("gone",))[0], ("manual", "included"))
                self.assertEqual((page["findings"], page["findings_sent"]), ([NAMED.format(named)], []))

    def test_the_price_of_a_line_the_new_analysis_does_not_have_is_named_as_gone(self):
        named = GONE.format('"Synthetic wall graphic" (SGD 99.00)')
        for order in ([], [self.RESET]):
            prices, page = self.after(*edit("graphic", unit_price_override="99"), *order, {"adopt": draft(graphic=None)})
            self.assertNotIn("graphic", prices)
            self.assertEqual((page["findings"], page["findings_sent"]), ([named], []))

    def test_a_price_given_for_a_line_staff_changed_in_quote_basis_asks_again_and_is_named(self):
        """Re on Quote Basis makes it another line; the analysis writes the old one, which never takes the new one's price."""
        changed = [{"basis_quantity": {"id": "graphic", "value": "3"}}, {"reword": {"id": "graphic", "text": "Printed laminate panel"}}, {"confirmed": True}]
        for name, steps in (("priced before Re", [*edit("graphic", unit_price_override="99"), *changed]), ("priced after Re", [*changed, *edit("graphic", unit_price_override="99")])):
            with self.subTest(name):
                prices, page = self.after(*steps, self.AGAIN)
                self.assertEqual((prices["graphic"], page["findings"]), (("catalog", 21), [NAMED.format('"Printed laminate panel" (SGD 99.00)')]))

    def test_a_price_that_a_change_of_unit_in_quote_basis_ended_is_named(self):
        """Quote Basis set Output aside, and its line has another unit since: the next Confirm would not put the price back."""
        prices, page = self.after(*edit("graphic", unit_price_override="99"), {"basis_quantity": {"id": "graphic", "value": "3"}}, {"reword": {"id": "graphic", "unit": "nos"}}, self.AGAIN)
        self.assertEqual((prices["graphic"], page["findings"]), (("catalog", 21), [NAMED.format('"Synthetic wall graphic" (SGD 99.00)')]))

    def test_a_price_typed_in_output_as_reopened_before_the_next_confirm_is_kept_or_named(self):
        """A re-analysed quote opened again shows the Output of before, with the rows staff had."""
        typed = edit("graphic", unit_price_override="99")
        self.assertEqual(self.after(*typed, {"basis_quantity": {"id": "carpet", "value": "3"}}, {"reopened": True}, *edit("graphic", unit_price_override="77"), self.AGAIN)[0]["graphic"], ("manual", 77))

    def test_the_price_a_row_has_last_counts(self):
        """Use reference price, or a deleted row, leaves no typed price behind for the next analysis."""
        priced = edit("graphic", description="Printed wall graphic, matt", unit_price_override="99")
        self.assertEqual(self.after(*priced, *edit("graphic", unit_price_override="77"), self.AGAIN)[0]["graphic"], ("manual", 77))
        self.assertEqual(self.after(*priced, self.AGAIN, {"confirmed": True}, *edit("graphic", unit_price_override="Included"), self.AGAIN)[0]["graphic"], ("included", 0))
        typed = edit("graphic", unit_price_override="99")
        # Typed in this Output, typed before the last Confirm (so that it is on the quote's own line too), and kept by an analysis.
        before = (("typed now", typed), ("typed before the last Confirm", [*typed, {"confirmed": True}]), ("kept by an analysis", [*typed, self.AGAIN, {"confirmed": True}]))
        for name, then, run in self.after_each([(name, self.named(last, *order), [*earlier, last, *order]) for name, earlier in before
                                                for last in ({"use_reference": "graphic"}, {"delete_row": "graphic"})
                                                for order in ([self.AGAIN], *([] if name == "kept by an analysis" else [[self.RESET, self.AGAIN]]))]):
            with self.subTest(name, then=then):
                prices, page = run.result()
                self.assertEqual((prices["graphic"], page["findings"]), (("catalog", 21), []))

    def test_a_list_price_chosen_after_an_analysis_kept_the_typed_one_stays_at_reset_draft(self):
        """Reset Draft goes back to the last analysis, which had kept the typed price: the choice after it is the later one,
        and no note names the price it ended (#445 row 57). In Output after the next Confirm, and in the older Output of a
        quote opened again before it."""
        words, chosen = {"description": "Printed wall graphic, matt"}, {"use_reference": "graphic"}
        after = ([self.RESET], [self.RESET, self.RESET], [self.RESET, self.AGAIN], [self.RESET, {"confirmed": True}, self.AGAIN], [{"confirmed": True}, self.RESET],
                 [{"basis_quantity": {"id": "carpet", "value": "3"}}, self.RESET], [self.AGAIN, self.RESET])
        cases = [(kept, way, self.named(*order), [*edit("graphic", **fields), self.AGAIN, {way: True}, chosen, *order])
                 for kept, fields in (("the price alone", {"unit_price_override": "99"}), ("words too", {**words, "unit_price_override": "99"}), ("Included", {**words, "unit_price_override": "Included"}))
                 for way in ("confirmed", "reopened") for order in after]
        for kept, way, then, run in self.after_each(cases):
            with self.subTest(kept, way=way, then=then):
                prices, page = run.result()
                self.assertEqual((prices, page["findings"]), ({"carpet": ("catalog", 14.4), "graphic": ("catalog", 21), "mural": (None, None)}, []))

    def test_a_list_price_chosen_before_the_price_list_changed_asks_for_todays_at_reset_draft(self):
        prices, page = self.after(*edit("graphic", unit_price_override="99"), self.AGAIN, {"confirmed": True}, {"use_reference": "graphic"}, {"price_list_changed": True}, self.RESET)
        self.assertEqual((prices["graphic"], page["findings"]), (("historical", None), []))

    def test_a_list_price_chosen_for_another_item_or_unit_is_not_put_on_the_line_reset_draft_brings_back(self):
        """Re gave the line another item or unit before the list price was chosen. Reset Draft puts the analysis' own line back,
        with the price typed for that one."""
        by_the_piece = {"adopt": draft(graphic=("Graphics", "Synthetic wall graphic", 2, "nos", "graphic-item"), print=("Graphics", "Synthetic wall graphic, printed", 1, "sqm", "graphic-item"))}
        with_banner = {"adopt": draft(banner=("Graphics", "Synthetic hanging banner", 1, "sqm", "banner-item"))}
        for name, analysis, change, listed in (("item", with_banner, {"text": "Synthetic hanging banner", "pricing_keyword": "banner-item"}, 55), ("unit", by_the_piece, {"unit": "sqm"}, 21)):
            with self.subTest(name):
                steps = [analysis, {"confirmed": True}, *edit("graphic", unit_price_override="99"), analysis, {"confirmed": True},
                         {"reword": {"id": "graphic", **change}}, {"tag": {"id": "graphic", "tag": "Include"}}, {"confirmed": True}, {"use_reference": "graphic"}]
                self.assertEqual(self.after(*steps)[0]["graphic"], ("catalog", listed))
                self.assertEqual(self.after(*steps, self.RESET)[0]["graphic"], ("manual", 99))

    def test_reset_draft_still_puts_back_what_no_list_price_was_chosen_for(self):
        both = [*edit("graphic", description="Wall print", unit_price_override="99"), *edit("carpet", description="Carpet, sky blue", unit_price_override="88.8"), self.AGAIN, {"confirmed": True}]
        prices, page = self.after(*both, {"use_reference": "graphic"}, {"basis_quantity": {"id": "graphic", "value": "3"}}, self.RESET)
        self.assertEqual((prices["carpet"], prices["graphic"]), (("manual", 88.8), ("catalog", 21)))
        self.assertEqual(page["findings"], [OWN_WORDS.format('"Synthetic carpet tile" (SGD 88.80, given for "Carpet, sky blue")')])
        self.assertEqual([line["quantity"] for section in page["sections"] for line in section["lines"] if line["id"] == "graphic"], [9.5])
        # Another price typed after it is not the list price: the kept one is back on Quote Basis, and the later one with the next Confirm.
        self.assertEqual(self.after(*both, *edit("graphic", unit_price_override="77"), self.RESET)[0]["graphic"], ("manual", 99))

    def test_a_price_typed_in_the_quotes_own_currency_stays_in_it(self):
        typed = [{"edit": {"id": "graphic", "field": "description", "value": "Printed wall graphic, matt"}},
                 {"edit": {"id": "graphic", "field": "unit_price_override", "value": "61", "denomination": "quote"}}]
        prices, page = self.after({"currency": "USD"}, *typed, self.AGAIN)
        self.assertEqual((prices["graphic"], page["counts"]["graphic"], page["findings"]), (("manual", 61), True,
                         [OWN_WORDS.format('"Synthetic wall graphic" (USD 61.00, given for "Printed wall graphic, matt")')]))

    def test_a_typed_price_stays_at_new_words_and_a_new_section_in_output_and_a_new_unit_asks(self):
        asked, typed = ("historical", None), ("manual", 99)
        cases = (
            ("words", {"description": "Matt finish, by the entrance"}, typed),
            ("words the page tidies", {"description": "Matt  finish: 12 m2 , by the entrance"}, typed),
            ("no words", {"description": ""}, typed),
            ("section", {"section": "Front Counter"}, typed),
            ("a section the page tidies", {"section": "front counter & bar"}, typed),
            ("quantity", {"quantity": "7"}, typed),
            ("words, section and quantity", {"description": "Matt finish", "section": "Front Counter", "quantity": "7"}, typed),
            ("the same unit in other letters", {"unit": "m2"}, typed),
            ("unit", {"unit": "nos"}, asked),
            ("words, then unit", {"description": "Matt finish", "unit": "nos"}, asked),
            ("unit, then words", {"unit": "nos", "description": "Matt finish"}, asked),
            ("a unit away and back", [*edit("graphic", unit="nos"), *edit("mural", unit="nos"), *edit("graphic", unit="sqm"), *edit("mural", unit="sqm")], asked),
        )
        runs = []
        for line_id in ("graphic", "mural"):  # With an item of the price list, and without one.
            for name, change, price in cases:
                steps = [step for step in change if step["edit"]["id"] == line_id] if isinstance(change, list) else edit(line_id, **change)
                runs.append((line_id, name, price, [*edit(line_id, unit_price_override="99"), *steps]))
        for line_id, name, price, run in self.after_each(runs):
            with self.subTest(name, line=line_id):
                prices, page = run.result()
                self.assertEqual((prices[line_id], page["counts"][line_id]), (price, True))
                shown = next(row for row in page["output_rows"] if row["source_basis_line_id"] == line_id)
                self.assertEqual(((shown["pricing_authority"] or {}).get("variant"), (shown["pricing_authority"] or {}).get("price")), price)

    def test_only_a_price_staff_typed_stays_at_new_words(self):
        """A price of the price list asks again, also one a click put back; Included stays at every edit, at a section or words the page tidies too."""
        asked, included = ("historical", None), ("included", 0)
        changes = {"words": {"description": "Matt finish: 12 m2 , by the entrance"}, "section": {"section": "front counter & bar"}, "unit": {"unit": "nos"}}
        put_back = [*edit("graphic", unit_price_override="99"), {"use_reference": "graphic"}]
        runs = [(name, kind, price, [*first, *edit("graphic", **change)]) for name, change in changes.items()
                for kind, first, price in (("listed", [], asked), ("put back", put_back, asked), ("Included", edit("graphic", unit_price_override="Included"), included))]
        for name, kind, price, run in self.after_each(runs):
            with self.subTest(name, kind=kind):
                self.assertEqual(run.result()[0]["graphic"], price)

    def test_a_price_in_a_currency_the_quote_no_longer_has_goes_on_not_counting_at_new_words(self):
        typed = [{"currency": "USD"}, {"edit": {"id": "graphic", "field": "unit_price_override", "value": "61", "denomination": "quote"}}, {"currency": "SGD"}]
        words = edit("graphic", description="Matt finish", section="Front Counter")
        prices, page = self.after(*typed, *words)
        self.assertEqual((prices["graphic"], page["counts"]["graphic"]), (("manual", 61), False))
        prices, page = self.after(*typed, *words, {"currency": "USD"})
        self.assertEqual((prices["graphic"], page["counts"]["graphic"]), (("manual", 61), True))
        self.assertEqual(self.after(*typed, *edit("graphic", unit="nos"))[0]["graphic"], ("historical", None))


if __name__ == "__main__":
    unittest.main()
