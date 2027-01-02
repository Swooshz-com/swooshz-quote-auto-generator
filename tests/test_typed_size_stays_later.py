"""A line left at "Price to be discussed" stays so at another size staff type (#209 row 59): on Quote Basis, in Output, as the
answer to a size the AI left open, in a copy, and on a quote an earlier release left at "???". The page's own code runs
against the app's own server, through to the real Excel. Synthetic data only, no network and no paid AI.

Who may grant it, in which state, is the table in docs/ARCHITECTURE.md; tests/test_pricing_spatial_context.py holds the
server to it."""
import unittest

from tests import test_quote_line_decisions as line_decisions
from tests import test_saved_size_card as saved_quote

KNOWN = "2 open sides"  # No booth size, so the quote has no size card.
LATER = "Price to be discussed"
# In no pricing reference. crew and stools: the AI gave two sizes; vase: a number without a unit. Staff are asked for those.
LINES = {
    "canopy": ("bespoke mural canopy", 5, "nos", None),
    "crew": ("stage crew on site", 1, "lot", None, "days"),
    "stools": ("6 nos bar stool in white", 5, "nos", None),
    "vase": ("glass vase", 4, "", None),
}
ANSWERS = (["type", ["crew", "3 days"]], ["type", ["stools", "6 nos"]], ["type", ["vase", "4 sets"]])
CONFIRMED = (*ANSWERS, ["tick", None], ["confirm", None])
OUT, BACK = ["block", ["Unmatched", "Exclude"]], ["block", ["Unmatched", "Include"]]


class TypedSizeStaysLaterTest(unittest.TestCase):
    def setUp(self):
        self.quotes = saved_quote.SavedSizeCardTest("test_a_quote_without_a_card_is_saved_as_before")
        self.quotes.setUp()
        self.addCleanup(self.quotes.doCleanups)
        self.backend = self.enterContext(line_decisions.LocalBackend(self.quotes).running())
        self.made = 0

    def quote(self, *steps, lines=LINES):
        """What each step shows on a new quote with these lines, "{quote}" in a step being its id."""
        self.made += 1
        name = f"quote-typed-size-{self.made}"
        draft = self.quotes.analysis(name, KNOWN, more=lines)
        steps = [[step, name if value == "{quote}" else [name, *value[1:]] if isinstance(value, list) and value[0] == "{quote}" else value] for step, value in steps]
        return self.quotes.page(self.backend, ["analysed", [name, draft]], *steps, known=KNOWN)[1:]

    def assert_later(self, shown, **sizes):
        """The last two steps are a Confirm, edit or opened quote and its request: no price is asked for, and the Excel says so."""
        self.assertEqual(shown[-2].get("errors", []), [])
        billed = self.quotes.billed(shown[-1])
        self.assertEqual({line: billed[line] for line in sizes}, {line: (size, LATER) for line, size in sizes.items()})

    def test_a_size_typed_on_quote_basis_reaches_the_excel(self):
        typed, tick, confirm, request = ["type", ["canopy", "8"]], ["tick", None], ["confirm", None], ["request", None]
        sizes = {"canopy": "8 nos", "crew": "3 days", "stools": "6 nos", "vase": "4 sets"}
        for name, steps in {
            "typed, then ticked": (*ANSWERS, typed, tick, confirm),
            "ticked, then typed": (*ANSWERS, tick, typed, confirm),
            "typed after a Confirm, twice": (*CONFIRMED, ["type", ["canopy", "7"]], confirm, typed, confirm),
        }.items():
            with self.subTest(name):
                shown = self.quote(*steps, request, confirm, request, ["open", "{quote}"], confirm, request)
                for end, then in ((-5, "at once"), (-3, "confirmed again"), (None, "opened again")):
                    with self.subTest(then=then):
                        self.assertEqual(shown[:end][-2]["later"]["canopy"], [8, True])
                        self.assert_later(shown[:end], **sizes)

    def test_an_answer_to_an_open_size_is_priced_later(self):
        # stools: the size typed is the one its words hold, so the app takes it out of the words.
        for name, steps, sizes in (
            ("ticked, then answered", (["tick", None], *ANSWERS), {"crew": "3 days", "stools": "6 nos", "vase": "4 sets"}),
            ("answered and corrected", (["type", ["crew", "2 days"]], ["type", ["stools", "6 nos"]], ["type", ["vase", "4 sets"]], ["type", ["crew", "3 cartons"]],
                                        ["type", ["stools", "7 nos"]], ["type", ["vase", "9 lot"]]), {"crew": "3 cartons", "stools": "7 nos", "vase": "9 lot"}),
            ("the size shown is right", (["type", ["crew", "1 lot"]], ["type", ["stools", "5 nos"]], ["type", ["vase", "4 nos"]]),
             {"crew": "1 lot", "stools": "5 nos", "vase": "4 nos"}),
        ):
            with self.subTest(name):
                shown = self.quote(*steps, ["groups", None], ["tick", None], ["confirm", None], ["open", "{quote}"], ["confirm", None], ["request", None])
                self.assertEqual({line: shown[len(steps)][line] for line in LINES}, dict.fromkeys(LINES, "Unmatched"))
                self.assert_later(shown, canopy="5 nos", **sizes)
        # The size its words begin with, corrected once the row has lost it from its words and its line has not.
        for name, first, then, size in (("on Quote Basis", "6 nos", ["type", ["stools", "7 nos"]], "7 nos"), ("in Output", "6 nos", ["output", ["stools", "quantity", "7"]], "7 nos"),
                                        ("to it, in Output", "5 nos", ["output", ["stools", "quantity", "6"]], "6 nos")):
            with self.subTest(name):
                shown = self.quote(ANSWERS[0], ["type", ["stools", first]], ANSWERS[2], ["tick", None], ["confirm", None], then, ["confirm", None], ["request", None])
                self.assert_later(shown, stools=size)

    def test_a_size_typed_in_output_reaches_the_excel(self):
        edits = {
            "canopy": (["quantity", "8"],),
            "crew": (["unit", "cartons"],),
            "stools": (["quantity", "8"], ["unit", "sets"]),
            "vase": (["unit", "lot"], ["quantity", "8"]),
            "posts": (["quantity", "8"], ["quantity", "5"]),  # And back.
        }
        sizes = {"canopy": "8 nos", "crew": "3 cartons", "stools": "8 sets", "vase": "8 lot", "posts": "5 nos"}
        typed = [["output", [line, *edit]] for line, made in edits.items() for edit in made]
        confirm, request = ["confirm", None], ["request", None]
        shown = self.quote(*CONFIRMED, *typed, request, confirm, request, ["save", None], ["open", "{quote}"], confirm, request, lines={**LINES, "posts": ("bespoke rope posts", 5, "nos", None)})
        for step, edit in zip(typed, shown[len(CONFIRMED):]):
            with self.subTest(typed=step[1]):
                self.assertEqual((edit["done"], edit["later"], edit["errors"]), ("committed", True, []))
        for end, then in ((-6, "at once"), (-4, "confirmed again"), (None, "opened again")):
            with self.subTest(then=then):
                self.assert_later(shown[:end], **sizes)
        # The Dashboard goes on with the total of the priced lines: 36 sqm carpet at 14.40 and 12 sqm graphic at 21.
        _, saved = self.quotes.page(self.backend, ["open", f"quote-typed-size-{self.made}"], ["save", None], known=KNOWN)
        self.assertTrue(saved["saved"])
        total = self.backend.call("GET", f"/api/quote-sessions/quote-typed-size-{self.made}")[1]["quote_session"]["commercials"]
        self.assertEqual(total["subtotal"], 770.4, total)

    def test_a_line_with_a_time_in_its_words_stays_later_at_the_size_staff_type(self):
        """The offer the analysis made is for "22:00", the row reads it with a space: they are the same words (#334 row 57)."""
        crew = {"crew": ("bespoke access crew from 22:00 to 06:00", 3, "nos", None), "model": ("handmade site model 1:50", 2, "nos", None)}
        confirm, request = ["confirm", None], ["request", None]
        shown = self.quote(["tick", None], confirm, ["output", ["model", "quantity", "7"]], ["type", ["crew", "5"]], confirm, request,
                           ["open", "{quote}"], confirm, request, lines=crew)
        for end, then in ((-3, "at once"), (None, "opened again")):
            with self.subTest(then=then):
                self.assert_later(shown[:end], crew="5 nos", model="7 nos")

    def test_x_and_tick_on_a_block_keep_every_line_of_it(self):
        # Staff typed another size for two of the lines in Output. The block's X and tick, pressed one after the other, are an undo.
        typed = (["output", ["canopy", "quantity", "8"]], ["output", ["crew", "unit", "cartons"]])
        out, back, groups, confirm = ["block", ["Unmatched", "Exclude"]], ["block", ["Unmatched", "Include"]], ["groups", None], ["confirm", None]
        opened = (["save", None], ["open", "{quote}"])
        for name, *between in (("at once",), ("opened again between them", *opened), ("confirmed between them", confirm), ("confirmed and opened between them", confirm, *opened)):
            with self.subTest(name):
                shown = self.quote(*CONFIRMED, *typed, groups, out, groups, *between, back, groups, confirm, ["request", None])
                for now in (shown[-7 - len(between)], shown[-5 - len(between)], shown[-3]):
                    self.assertEqual({line: now[line] for line in LINES}, dict.fromkeys(LINES, "Unmatched"))
                self.assert_later(shown, canopy="8 nos", crew="3 cartons", stools="6 nos", vase="4 sets")
        with self.subTest("the tick alone"):  # The lines are ticked already, so Output stays as it is.
            shown = self.quote(*CONFIRMED, *typed, back, groups, ["sort", "category_name"], ["request", None])
            self.assertEqual({line: shown[-3][line] for line in LINES}, dict.fromkeys(LINES, "Unmatched"))
            self.assert_later(shown, canopy="8 nos", crew="3 cartons", stools="6 nos", vase="4 sets")

    def test_a_blocks_tick_puts_back_a_line_sized_again_in_an_output_that_waits_for_confirm(self):
        shown = self.quote(*CONFIRMED, ["output", ["canopy", "quantity", "3"]], ["keepOutput", None], ["type", ["crew", "4 days"]], ["save", None], ["open", "{quote}"],
                           ["olderOutput", None], ["output", ["canopy", "quantity", "4"]], OUT, ["groups", None], BACK, ["confirm", None], ["request", None])
        self.assertEqual(shown[-4]["canopy"], "Unmatched")
        self.assert_later(shown, canopy="4 nos", crew="4 days", stools="6 nos", vase="4 sets")

    def test_a_blocks_tick_puts_back_a_line_re_gave_other_words_after_its_x(self):
        confirm, marks, opened = ["confirm", None], ["marks", None], (["save", None], ["open", "{quote}"])
        revise, own_x = ["revise", ["canopy", {"text": "bespoke mural awning"}]], ["tag", ["canopy", "Exclude"]]
        for name, steps in {"opened again between them": (OUT, revise, *opened), "confirmed between them": (OUT, confirm, revise)}.items():
            with self.subTest(name):
                shown = self.quote(*CONFIRMED, *steps, ["groups", None], BACK, confirm)
                self.assertEqual(shown[-3]["canopy"], "Review")
                # Other words need a price, which Output asks for: the line does not leave the quote unsaid.
                self.assertIn("canopy", shown[-1]["later"])
                self.assertTrue(shown[-1]["errors"])
        for name, steps in {
            "a line X'd by itself before it moved": (OUT, ["tag", ["canopy", "Include"]], own_x, revise),
            "a line X'd again by itself after it moved": (OUT, revise, own_x),
            "the same, saved and opened again": (OUT, revise, *opened, own_x, *opened),
            "a line another block's X took over": (OUT, revise, ["block", ["Review", "Exclude"]]),
        }.items():
            with self.subTest(name + " stays out"):
                shown = self.quote(*CONFIRMED, *steps, BACK, marks, confirm)
                self.assertEqual([shown[-2][line][0] for line in ("canopy", "crew")], ["Exclude", "Custom"])
                self.assertNotIn("canopy", shown[-1]["later"])

    def test_a_blocks_tick_leaves_out_a_line_that_got_an_item_since_its_x(self):
        # Nobody saw that item's price: staff tick the line themselves.
        shown = self.quote(*CONFIRMED, OUT, ["revise", ["canopy", {"text": "carpet tile", "pricing_keyword": "carpet"}]], BACK, ["marks", None], ["confirm", None])
        self.assertEqual(shown[-2]["canopy"], ["Exclude", ""])
        self.assertNotIn("canopy", shown[-1]["later"])

    def test_an_x_pressed_again_changes_only_whose_x_it_is(self):
        # After a Confirm the Output and its files stay: nothing in the quote changed.
        shown = self.quote(*CONFIRMED, ["block", ["Unmatched", "Exclude"]], ["confirm", None], ["marks", None], ["tag", ["canopy", "Exclude"]], ["marks", None])
        before, after = shown[-3], shown[-1]
        self.assertEqual([before["canopy"], after["canopy"]], [["Exclude", "Unmatched"], ["Exclude", ""]])
        self.assertEqual({**after, "canopy": None}, {**before, "canopy": None})
        self.assertTrue(after["confirmed"])

    def test_the_block_noted_on_a_line_reaches_no_row_or_price(self):
        # It is for the block's tick alone: with and without it the quote is saved, and its Excel asked for, alike.
        again = (["tag", [line, "Exclude"]] for line in (*LINES, "sculpture"))
        shown = self.quote(*CONFIRMED, OUT, ["confirm", None], ["draft", None], ["request", None], *again, ["draft", None], ["request", None])

        def without(part, notes):
            if isinstance(part, dict):
                notes.append(part.get("block_x", ""))
                return {key: without(value, notes) for key, value in part.items() if key not in ("block_x", "savedAt")}
            return [without(each, notes) for each in part] if isinstance(part, list) else part
        noted, ended = [], []
        self.assertEqual([without(part, noted) for part in shown[-9:-7]], [without(part, ended) for part in shown[-2:]])
        self.assertEqual((set(noted), set(ended)), ({"", "Unmatched"}, {""}))

    def test_an_x_pressed_again_sends_only_its_line(self):
        shown = self.quote(*CONFIRMED, ["block", ["Unmatched", "Exclude"]], ["save", None], ["tagSaved", ["canopy", "Exclude"]], ["open", "{quote}"], ["marks", None])
        self.assertEqual(shown[-3]["sent"], ["/api/quote-sessions/line-decisions 200"])
        self.assertEqual([shown[-1][line] for line in ("canopy", "crew")], [["Exclude", ""], ["Exclude", "Unmatched"]])

    def test_a_size_typed_in_both_places_reaches_the_excel(self):
        shown = self.quote(*ANSWERS, ["type", ["canopy", "6"]], ["tick", None], ["confirm", None], ["output", ["canopy", "quantity", "8"]], ["output", ["crew", "unit", "cartons"]],
                           ["output", ["stools", "quantity", "9"]], ["confirm", None], ["request", None])
        self.assert_later(shown, canopy="8 nos", crew="3 cartons", stools="9 nos", vase="4 sets")
        # Quote Basis has the last word on a size changed there since, as for any other line.
        shown = self.quote(*CONFIRMED, ["output", ["canopy", "quantity", "8"]], ["type", ["canopy", "7"]], ["confirm", None], ["request", None])
        self.assert_later(shown, canopy="7 nos")

    def test_a_copy_keeps_the_typed_sizes_for_later(self):
        shown = self.quote(*ANSWERS, ["type", ["canopy", "6"]], ["tick", None], ["confirm", None], ["output", ["canopy", "quantity", "8"]], ["output", ["vase", "unit", "lot"]], ["save", None],
                           ["duplicate", ["{quote}", "quote-typed-size-copy"]], ["open", "quote-typed-size-copy"], ["request", None])
        self.assertTrue(shown[-3]["copied"])
        self.assert_later(shown, canopy="8 nos", crew="3 days", stools="6 nos", vase="4 lot")
        shown = self.quotes.page(self.backend, ["open", "quote-typed-size-copy"], ["output", ["canopy", "quantity", "3"]], ["confirm", None], ["request", None], known=KNOWN)
        self.assert_later(shown, canopy="3 nos", vase="4 lot")

    def test_a_quote_left_at_a_missing_price_by_an_earlier_release_can_be_put_right(self):
        confirm, request = ["confirm", None], ["request", None]
        # Typed in Output: saved as a row whose typed price ended, so Confirm goes on asking. Reset Draft there leaves it for later again.
        for name, edit, where, size in (("quantity", ["quantity", "8"], "output", "8 nos"), ("unit", ["unit", "sets"], "unit", "5 sets")):
            with self.subTest(name):
                shown = self.quote(*CONFIRMED, ["output", ["canopy", *edit]], ["lost", ["canopy", where]], ["save", None], ["open", "{quote}"], confirm,
                                   ["reset", None], ["output", ["canopy", *edit]], confirm, request)
                self.assertEqual([(step["later"]["canopy"][1], len(step["errors"])) for step in (shown[-5], shown[-4])], [(False, 1), (True, 0)])
                self.assert_later(shown, canopy=size)
        # Typed on Quote Basis: the line's tick does, as for a line that was never ticked; Confirm alone goes on asking.
        typed = (*ANSWERS, ["type", ["canopy", "8"]], ["tick", None], confirm, ["lost", ["canopy", "basis"]], ["save", None], ["open", "{quote}"])
        self.assertEqual(self.quote(*typed, confirm)[-1]["later"]["canopy"], [8, False])
        for name, again in {"ticked": (["tag", ["canopy", "Include"]],), "X'd and ticked": (["tag", ["canopy", "Exclude"]], ["tag", ["canopy", "Include"]]),
                            "another size and ticked": (["type", ["canopy", "9"]], ["type", ["canopy", "8"]], ["tag", ["canopy", "Include"]])}.items():
            with self.subTest(name):
                self.assert_later(self.quote(*typed, *again, confirm, request), canopy="8 nos")

    def test_a_line_that_may_not_be_priced_later_still_asks(self):
        for name, steps in {
            "other words in Output": (["output", ["canopy", "description", "bespoke mural awning"]],),
            "another section in Output": (["output", ["canopy", "section", "Synthetic Graphics"]],),
            "a size, then other words": (["output", ["canopy", "quantity", "8"]], ["output", ["canopy", "description", "bespoke mural awning"]]),
        }.items():
            with self.subTest(name):
                *_, edit, confirmed = self.quote(*CONFIRMED, *steps, ["confirm", None])
                self.assertEqual((edit["later"], confirmed["later"]["canopy"][1]), (False, False))
                self.assertTrue(edit["errors"])
        with self.subTest("a price that ended with its unit"):
            # Staff gave a price, so nothing goes to "Price to be discussed" without them.
            shown = self.quote(*ANSWERS, ["tick", None], ["price", ["canopy", 9]], ["confirm", None], ["output", ["canopy", "unit", "sets"]], ["confirm", None])
            self.assertEqual([step["later"] if isinstance(step["later"], bool) else step["later"]["canopy"][1] for step in shown[-3:]], [False] * 3)
            self.assertTrue(shown[-1]["errors"])

    def test_a_price_that_ended_with_its_unit_is_asked_for_until_staff_decide(self):
        # Staff gave the line a price in Output, then another unit. Nothing but staff may take the question away, whatever comes after.
        confirm, copy = ["confirm", None], "quote-typed-size-lapsed-"
        for name, *back in (("another unit",), ("and back", ["output", ["crew", "unit", "days"]])):
            own = copy + name.split()[-1]
            steps = [["output", ["crew", "unit", "sets"]], *back, confirm, confirm, ["sort", "category_name"], confirm, ["save", None],
                     ["open", "{quote}"], confirm, ["save", None], ["open", "{quote}"], ["duplicate", ["{quote}", own]], ["open", own], confirm, ["save", None], ["open", own], confirm,
                     ["output", ["crew", "quantity", "7"]], confirm, ["type", ["crew", "9"]], confirm, confirm, ["type", ["crew", "9 lot"]], confirm, confirm]
            shown = self.quote(*CONFIRMED, ["output", ["crew", "unit_price_override", "9"]], *steps, ["reset", None], ["tag", ["crew", "Include"]], confirm,
                               ["output", ["crew", "quantity", "3"]], confirm, ["request", None])
            for at, (step, then) in enumerate(zip(steps, shown[len(CONFIRMED) + 1:])):
                if step[0] in ("output", "confirm"):
                    with self.subTest(name, step=at, did=step):
                        self.assertEqual((then["later"] if step[0] == "output" else then["later"]["crew"][1], len(then["errors"])), (False, 1))
            with self.subTest(name, then="Reset Draft on Output and the line's tick, as Quote Basis has another size since"):
                self.assertEqual(shown[-4]["later"]["crew"], [9, True])
                self.assert_later(shown, crew="3 lot")

    def test_a_line_a_new_analysis_gave_other_words_is_left_for_later_by_its_own_tick(self):
        # The quote is analysed again, its lines are ticked, and it is opened again: Output still shows the older rows. What staff
        # type there is for the older item, so it says nothing of the new line under the same id.
        name, confirm, request = "quote-typed-size-reanalysed", ["confirm", None], ["request", None]
        older = {"canopy": ("brochure stand", 5, "nos", None), "posts": ("curved lounge edging", 2, "nos", None), "arch": ("carved timber sign", 1, "nos", None),
                 "vase": ("glass vase", 4, "nos", None), "lamp": ("paper lamp", 6, "nos", None), "swing": ("rope swing", 4, "nos", None)}
        newer = {**older, "swing": ("rope swing", 4, "sets", None), "canopy": ("lockable glass showcase", 5, "nos", None), "posts": ("folding stool", 2, "nos", None), "arch": ("neon slogan", 3, "nos", None)}
        first, second = (self.quotes.analysis(name, KNOWN, more=lines) for lines in (older, newer))
        typed = (["output", ["canopy", "unit_price_override", "95"]], ["output", ["posts", "quantity", "7"]], ["output", ["arch", "unit_price_override", "9"]], ["output", ["arch", "unit", "sets"]],
                 ["output", ["lamp", "unit_price_override", "9"]], ["output", ["lamp", "unit", "sets"]], ["output", ["swing", "unit", "lot"]])
        # The first Output: each row but the swing priced, and the vase's price ended with its unit, before the tick that leaves it for later.
        priced = (*(["output", [line, "unit_price_override", "80"]] for line in newer if line != "swing"), ["output", ["vase", "unit", "sets"]])
        shown = self.quotes.page(self.backend, ["analysed", [name, first]], ["tick", None], confirm, *priced, ["save", None], ["reanalysed", second], ["tick", None], ["save", None],
                                 ["open", name], ["olderOutput", None], *typed, confirm, request, ["save", None], ["open", name], confirm, request, ["reset", None], known=KNOWN)
        for end, then in ((-5, "at once"), (-1, "opened again")):
            with self.subTest(then=then):
                billed, confirmed = self.quotes.billed(shown[:end][-1], status="needs_confirmation"), shown[:end][-2]
                self.assertEqual({line: confirmed["later"][line] for line in newer}, {"canopy": [5, True], "posts": [2, True], "arch": [3, True], "vase": [4, True], "lamp": [6, False], "swing": [4, True]})
                self.assertEqual(len(confirmed["errors"]), 1, "the lamp, whose words are the same and whose price ended after its tick, goes on asking")
        self.assertEqual(({line for line, (_, later) in shown[-1]["later"].items() if line in newer and later}, shown[-1]["errors"]), (set(newer) - {"lamp"}, []), "Reset Draft on Output, where the lamp has its first price again")

    def test_a_unit_the_price_list_has_the_item_in_is_asked_for_its_price(self):
        # "synthetic carpet tile" is listed by the sqm: the server, which decides, stops the Excel, and Output asks for the price from then on.
        lines = {**LINES, "tile": ("synthetic carpet tile", 3, "nos", None)}
        *_, typed, request, _ = self.quote(*CONFIRMED, ["output", ["tile", "unit", "sqm"]], ["request", None], ["save", None], lines=lines)
        self.assertEqual(typed["size"], [3, "sqm"])
        self.quotes.billed(request, status="needs_confirmation")
        answer = {key: self.quotes.made[key] for key in ("status", "output_rows")}
        name, confirm = f"quote-typed-size-{self.made}", ["confirm", None]
        _, answered, _, _, confirmed, fixed, again = self.quotes.page(
            self.backend, ["open", name], ["answered", answer], ["save", None], ["open", name], confirm, ["output", ["tile", "unit", "nos"]], confirm, known=KNOWN)
        self.assertEqual([len(step["errors"]) for step in (answered, confirmed)], [1, 1])
        self.assertEqual(confirmed["later"]["tile"], [3, False])
        # Its first unit again: only staff leave a row for later that asks for a price.
        self.assertEqual((fixed["size"], again["later"]["tile"], len(again["errors"])), ([3, "nos"], [3, False], 1))


if __name__ == "__main__":
    unittest.main()
