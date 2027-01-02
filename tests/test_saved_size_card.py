"""The booth size card of Known details on a saved quote (#260): it is there again when the quote is opened in another
browser, and in a copy of the quote. The page's own code runs against the app's own server. Synthetic data only: the
analysis goes through the real Responses transport with a mocked opener, so no network and no paid AI."""
import copy
import csv
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests import test_known_details as known_details
from tests import test_quote_line_decisions as line_decisions
from tests import test_webapp as existing
from tests.test_libreoffice_workbook_values import workbook_cells

webapp = existing.webapp
KNOWN = "Booth is 7 m x 6 m"
SMALLER = "Booth is 5 m x 6 m"
COMPARE = ('import { copiedQuoteStateDifferences } from "./scripts/lib/copied-quote-state.mjs"; import fs from "node:fs"; '
           'console.log(JSON.stringify(copiedQuoteStateDifferences(...JSON.parse(fs.readFileSync(0, "utf8")))));')
# The booth and the carpet's quantity and amount: 36 sqm x 14.40 = 518.40 before Apply, 7 x 6 = 42 sqm x 14.40 = 604.80 after.
WAITING = {"card": "7m x 6m", "decision": None, "booth": "6m x 6m", "carpet": [36, 518.4]}
APPLIED = {"card": "", "decision": {"booth_size": "7m x 6m", "decision": "applied"}, "booth": "7m x 6m", "carpet": [42, 604.8]}
DISCARDED = {"card": "", "decision": {"booth_size": "7m x 6m", "decision": "discarded"}, "booth": "6m x 6m", "carpet": [36, 518.4]}


class SavedSizeCardTest(unittest.TestCase):
    def setUp(self):
        existing.own_request_counts(self)  # Together these tests save more than the 30 times a minute the app allows.
        self.drafts = known_details.KnownDetailsDraftTest("test_clear_reading_is_offered_and_nothing_applies_until_apply")
        self.drafts.setUp()
        self.addCleanup(self.drafts.doCleanups)
        existing.own_request_counts(self)

    def analysis(self, session_id, known=KNOWN, longer=None, mosaic=False, carpet=None, more=()):
        """The draft of an analysis that found no booth size, 36 sqm of carpet and the size in Known details, if any."""
        payload = self.drafts.payload(known)
        payload["quote_session"] = {"session_id": session_id}
        size = {"staff_booth_size": known_details.staff_reply(7 if known == KNOWN else 5, 6)} if known in (KNOWN, SMALLER) else {}
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6, **size})
        if carpet:  # The full-floor line has another item and other words.
            reply["quote_basis_sections"][0]["lines"][0].update(carpet, text=carpet["description"])
            reply["line_items"][0].update(carpet)
        reply["quote_basis_sections"][0]["lines"].append(
            {"id": "sculpture", "tag": "Confirm", "text": "bespoke kinetic sculpture plinth", "quantity": 1, "unit": "nos", "confidence_pct": 70})
        reply["line_items"].append({"source_basis_line_id": "sculpture", "section": "Flooring", "description": "bespoke kinetic sculpture plinth", "quantity": 1, "unit": "nos"})
        if mosaic:  # Two more in no pricing reference either: one of 2 nos, and one as large as the booth, 36 sqm, and 42 sqm in the card.
            pair = {"quantity": 2, "unit": "nos"}
            reply["quote_basis_sections"][0]["lines"].append({"id": "sundial", "tag": "Confirm", "text": "bespoke brass sundial", "confidence_pct": 70, **pair})
            reply["line_items"].append({"source_basis_line_id": "sundial", "section": "Flooring", "description": "bespoke brass sundial", **pair})
            words = {"quantity": 36, "unit": "sqm"}
            reply["quote_basis_sections"][0]["lines"].append({"id": "mosaic", "tag": "Confirm", "text": "bespoke hand laid pebble mosaic to full floor", "confidence_pct": 70, **words})
            reply["line_items"].append({"source_basis_line_id": "mosaic", "section": "Flooring", "description": "bespoke hand laid pebble mosaic to full floor", **words})
            platform = "Kinetic mirrored platform 6m x 6m x 100mm H"  # Its words state the size, so Apply changes them.
            reply["quote_basis_sections"][0]["lines"].append({"id": "platform", "tag": "Confirm", "text": platform, "confidence_pct": 70, **words})
            reply["line_items"].append({"source_basis_line_id": "platform", "section": "Flooring", "description": platform, **words})
        if more:  # Under the price list's own heading, so its items are offered for these lines.
            reply["quote_basis_sections"].append({"id": "synthetic-floors", "title": "Synthetic Floors", "lines": []})
        for line_id, (text, quantity, unit, item, *row_unit) in dict(more).items():  # The row's unit where it is not the line's.
            said = {"quantity": quantity, "unit": unit, "pricing_keyword": item}
            reply["quote_basis_sections"][-1]["lines"].append({"id": line_id, "tag": "Confirm", "text": text, "confidence_pct": 70, **said})
            reply["line_items"].append({"source_basis_line_id": line_id, "section": "Synthetic Floors", "description": text, **said, **({"unit": row_unit[0]} if row_unit else {})})
        draft, _ = self.drafts.run_draft(payload, reply)
        for part in (draft, draft.get("known_details_size_proposal", {}).get("applied")) if longer else ():
            longer(part)
        return draft

    def page(self, backend, *steps, known=KNOWN):
        """Runs the steps in the page's own code and gives what each one shows."""
        base = line_decisions.QuoteLineDecisionsTest().base_payload(backend, "quote-size-card")
        reference = next(item for item in backend.call("GET", "/api/profiles")[1]["pricing_references"] if item["id"] == base["pricing_reference"]["id"])
        details = base["draft_state"]["quoteDetails"]
        details["project"]["known_details"] = known
        snapshot = details["commercial_snapshot"]
        snapshot["pricing_basis"] = {"currency": "SGD", "source": reference["source"], "id": reference["id"], "digest": reference["digest_sha256"]}
        snapshot["presence"] = {key: "captured" if webapp.quote_commercial_value_is_present(value) else "intentional_empty"
                                for key, value in webapp.quote_commercial_snapshot_raw_values(details).items()}
        given = {"base_url": backend.runner.base_url, "headers": backend.headers, "details": details, "reference": reference,
                 "profile_id": base["draft_state"]["profileId"], "steps": steps}
        done = subprocess.run([existing.require_node(self), "tests/saved_size_card_harness.cjs"], input=json.dumps(given), text=True,
                              encoding="utf-8", capture_output=True, timeout=120, cwd=existing.ROOT)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        return json.loads(done.stdout)

    def test_a_card_not_answered_is_there_in_another_browser_and_works_as_before(self):
        with line_decisions.LocalBackend(self).running() as backend:
            first, saved, opened, applied, applied_opened = self.page(
                backend, ["analysed", ["quote-card-apply", self.analysis("quote-card-apply")]], ["save", None], ["open", "quote-card-apply"],
                ["decide", "apply"], ["open", "quote-card-apply"])
            self.assertEqual([first, saved["saved"], opened], [WAITING, True, WAITING])
            self.assertEqual([applied, applied_opened], [{**APPLIED, "saves": [200]}, APPLIED])
            _, _, discarded, discarded_opened = self.page(
                backend, ["analysed", ["quote-card-discard", self.analysis("quote-card-discard")]], ["save", None], ["decide", "discard"], ["open", "quote-card-discard"])
            self.assertEqual([discarded, discarded_opened], [{**DISCARDED, "saves": [200]}, DISCARDED])

    def test_a_quote_without_a_card_is_saved_as_before(self):
        with line_decisions.LocalBackend(self).running() as backend:
            _, draft = self.page(backend, ["analysed", ["quote-card-none", self.analysis("quote-card-none", "2 open sides")]], ["draft", None], known="2 open sides")
        self.assertNotIn("knownDetailsSize", draft)

    def test_a_copy_holds_the_card_without_its_sources_prices_or_receipts(self):
        with line_decisions.LocalBackend(self).running() as backend:
            _, _, copied = self.page(
                backend, ["analysed", ["quote-card-source", self.analysis("quote-card-source")]], ["save", None], ["duplicate", ["quote-card-source", "quote-card-copy"]])
            pair = [backend.call("GET", f"/api/quote-sessions/{name}")[1]["quote_session"] for name in ("quote-card-source", "quote-card-copy")]
            opened, applied = self.page(backend, ["open", "quote-card-copy"], ["decide", "apply"])
        self.assertTrue(copied["copied"])
        compared = subprocess.run([existing.require_node(self), "--input-type=module", "-e", COMPARE], input=json.dumps(pair), text=True,
                                  encoding="utf-8", capture_output=True, timeout=60, cwd=existing.ROOT)
        self.assertEqual(json.loads(compared.stdout or "null"), [], compared.stderr[-2000:])
        of_source, of_copy = (quote["draft_state"]["knownDetailsSize"]["proposal"]["applied"] for quote in pair)
        self.assertEqual([bool(part.get("pricing_analysis_seal")) for part in (of_source, of_copy)], [True, False])
        self.assertEqual([[row["pricing_authority"].get("price") for row in part["line_items"]] for part in (of_source, of_copy)], [[14.4, 21, None], [None, None, None]])
        # The plinth is in no pricing reference: its row has the server's receipt to price it later, in the copy one of its own.
        offers = [next(row for row in part["line_items"] if row["source_basis_line_id"] == "sculpture").get("unmatched_pricing_offer", "") for part in (of_source, of_copy)]
        self.assertTrue(all(re.fullmatch("[0-9a-f]{64}", offer) for offer in offers), offers)
        self.assertNotEqual(*offers)
        # The copy notes the lines its card holds at their catalogue price, so Quote Basis groups them the same after Apply.
        self.assertEqual([[note["source_basis_line_id"] for note in part.get("copied_matches", [])] for part in (of_source, of_copy)], [[], ["carpet", "graphic"]])
        # A copy has no catalogue price until its own Confirm.
        self.assertEqual([opened, applied], [{**WAITING, "carpet": [36, None]}, {**APPLIED, "carpet": [42, None], "saves": [200]}])

    def test_a_copys_card_has_its_own_receipt_for_its_own_quantity(self):
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-mosaic", self.analysis("quote-card-mosaic", mosaic=True)]], ["save", None],
                      ["duplicate", ["quote-card-mosaic", "quote-card-mosaic-copy"]])
            pair = [backend.call("GET", f"/api/quote-sessions/{name}")[1]["quote_session"]["draft_state"] for name in ("quote-card-mosaic", "quote-card-mosaic-copy")]
        rows = {(whose, place): {row["source_basis_line_id"]: row for row in held["line_items"]} for whose, draft in zip(("source", "copy"), pair)
                for place, held in (("quote", draft["originalAnalysisSnapshot"]), ("card", draft["knownDetailsSize"]["proposal"]["applied"]))}
        seen = {key: (own["mosaic"]["quantity"], bool(own["mosaic"].get("unmatched_pricing_offer")), bool(own["sculpture"].get("unmatched_pricing_offer"))) for key, own in rows.items()}
        # A receipt is signed for its quantity, so the card's 42 sqm needs one of its own beside the one of 36 sqm.
        self.assertEqual(seen, {("source", "quote"): (36, True, True), ("source", "card"): (42, True, True),
                                ("copy", "quote"): (36, True, True), ("copy", "card"): (42, True, True)})
        self.assertEqual(len({own["mosaic"]["unmatched_pricing_offer"] for own in rows.values()}), 4)

    def test_apply_on_a_copy_leaves_its_lines_in_their_groups(self):
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-groups", self.analysis("quote-card-groups", mosaic=True)]], ["save", None],
                      ["duplicate", ["quote-card-groups", "quote-card-groups-copy"]])
            source = self.page(backend, ["open", "quote-card-groups"], ["exclude", "graphic"], ["groups", None], ["decide", "apply"], ["groups", None])
            copied = self.page(backend, ["open", "quote-card-groups-copy"], ["exclude", "graphic"], ["groups", None], ["decide", "apply"], ["groups", None])
        # The plinth and the sundial are for "Price to be discussed", and the graphic is X'd. A copy has no prices of its own yet.
        expected = {"carpet": "Matched", "graphic": "Matched", "sculpture": "Unmatched", "sundial": "Unmatched", "mosaic": "Unmatched"}
        for name, shown in (("source", source), ("copy", copied)):
            for when, groups in (("before", shown[2]), ("after", shown[4])):
                with self.subTest(quote=name, apply=when):
                    self.assertEqual({line: groups[line] for line in expected}, expected)

    def test_a_blocks_tick_leaves_out_a_line_the_new_size_gave_an_item(self):
        # #209 row 122: nobody saw that item's price, so staff tick the line themselves.
        self.drafts.add_item_with_a_size_in_its_name("other", "nos synthetic sculpture")
        draft = self.analysis("quote-card-item")
        [sculpture] = [line for section in draft["known_details_size_proposal"]["applied"]["quote_basis_sections"] for line in section["lines"] if line.get("id") == "sculpture"]
        sculpture["pricing_keyword"] = "other"
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-item", draft]], ["save", None])
            shown = self.page(backend, ["open", "quote-card-item"], ["tick", None], ["block", ["Unmatched", "Exclude"]], ["marks", None], ["decide", "apply"],
                              ["groups", None], ["block", ["Unmatched", "Include"]], ["marks", None])
        self.assertEqual((shown[3]["sculpture"], shown[5]["sculpture"], shown[7]["sculpture"]), (["Exclude", "Unmatched"], "Review", ["Exclude", ""]))

    def test_a_resized_line_can_be_priced_later_after_apply_in_a_copy_and_after_reopening(self):
        # #385 row 40, #445 row 42: Confirm asked for a price: a copy had no receipt of the card's size, a line already confirmed
        # as "Price to be discussed" kept the old size's, and a quote from the store has its fields in another order, which was taken for a change staff made to the line whose words state the size.
        later = {"sculpture": [1, True], "sundial": [2, True], "mosaic": [42, True], "platform": [42, True]}
        end = (["decide", "apply"], ["tick", None], ["confirm", None], ["request", None])
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-end", self.analysis("quote-card-end", mosaic=True)]], ["save", None],
                      *(["duplicate", ["quote-card-end", f"quote-card-end-{copied}"]] for copied in ("copy", "two")))
            for name, steps in (("the quote opened again", (["open", "quote-card-end"], *end)), ("its copy", (["open", "quote-card-end-copy"], *end)),
                                ("a copy confirmed before Apply", (["open", "quote-card-end-two"], ["tick", None], ["confirm", None], *end)),
                                ("the quote confirmed before Apply", (["open", "quote-card-end"], ["tick", None], ["confirm", None], *end))):
                with self.subTest(name):
                    *_, done, request = self.page(backend, *steps)
                    self.assertEqual({line: done["later"][line] for line in later}, later)
                    self.assertEqual((done["confirmed"], done["errors"]), (True, []))
                    self.assertEqual(done["prices"]["carpet"], 14.4)
                    billed = self.billed(request)
                    self.assertEqual({line: billed[line] for line in ("carpet", "mosaic", "platform")},
                                     {"carpet": ("42 sqm", "604.80"), "mosaic": ("42 sqm", "Price to be discussed"), "platform": ("42 sqm", "Price to be discussed")})

    def billed(self, request, status="completed"):
        """What the Excel of this request bills: {line id: (quantity, amount)}; self.printed has the words of its cells and self.made the answer the page gets. Its customer fields are the drafts' own."""
        details = self.drafts.payload(KNOWN)
        request = {**details, **{key: request[key] for key in ("line_items", "quote_basis", "quote_basis_sections", "pricing_analysis_seal", "quote_session") if key in request}}
        with tempfile.TemporaryDirectory() as folder:
            made = webapp.run_quote_job(request, output_root=Path(folder) / "out", tmp_root=Path(folder) / "tmp")
            self.assertEqual(made["status"], status, made)
            self.made = made
            if status != "completed":
                return None
            self.printed = [text for text, _kind in workbook_cells((Path(made["output_dir"]) / "quotation.xlsx").read_bytes()).values()]
            with (Path(made["output_dir"]) / "pricing_matches.csv").open(encoding="utf-8-sig", newline="") as matches:
                return {row["source_basis_line_id"]: (row["quantity"], row["amount"]) for row in csv.DictReader(matches)}

    def test_a_ticked_line_whose_quantity_apply_changed_needs_one_more_tick(self):
        # #385 row 44 (owner, INT-SQAG-202612250014): the line kept its tick at the new quantity, so nobody looked at it again.
        before = {"carpet": ("ticked", 36), "graphic": ("left out", 12), "sculpture": ("ticked", 1), "sundial": ("ticked", 2), "mosaic": ("ticked", 40), "platform": ("ticked", 36)}
        after = {**before, "carpet": ("open", 42), "platform": ("open", 42)}  # Staff typed the mosaic's 40, and X'd the graphic.
        done = {**after, "carpet": ("ticked", 42), "platform": ("ticked", 42)}
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-tick", self.analysis("quote-card-tick", mosaic=True)]], ["save", None], ["duplicate", ["quote-card-tick", "quote-card-tick-copy"]])
            for name in ("quote-card-tick", "quote-card-tick-copy"):
                with self.subTest(quote=name):
                    shown = self.page(
                        backend, ["open", name], ["type", ["mosaic", "40"]], ["tick", None], ["tag", ["graphic", "Exclude"]], ["lines", None], ["decide", "apply"], ["lines", None],
                        ["confirm", None], ["open", name], ["lines", None], ["tag", ["carpet", "Include"]], ["tag", ["platform", "Include"]], ["price", ["mosaic", 5]], ["lines", None],
                        ["confirm", None], ["request", None])
                    lines = [{line: tuple(shown[step][line][:2]) for line in before} for step in (4, 6, 9, 13)]
                    self.assertEqual(lines, [before, after, after, done])  # The third is after opening the saved quote again.
                    self.assertEqual([shown[step]["block"] for step in (4, 6, 13)], ["", "Resolve all review lines before confirming quotation basis.", ""])
                    self.assertEqual((shown[7]["confirmed"], shown[14]["confirmed"], shown[14]["errors"]), (False, True, []))
                    self.assertEqual({line: shown[14]["later"][line] for line in ("sculpture", "platform", "mosaic")}, {"sculpture": [1, True], "platform": [42, True], "mosaic": [40, False]})
                    billed = self.billed(shown[15])
                    self.assertEqual((billed["carpet"], billed["mosaic"]), (("42 sqm", "604.80"), ("40 sqm", "200.00")))

    def test_the_booth_size_staff_typed_themselves_stays_after_apply(self):
        # Typed 40, then back to the analysed 36: the number is the operator's own, and Apply leaves it and its tick.
        with line_decisions.LocalBackend(self).running() as backend:
            shown = self.page(backend, ["analysed", ["quote-card-typed", self.analysis("quote-card-typed", mosaic=True)]], ["type", ["mosaic", "40"]], ["type", ["mosaic", "36"]],
                              ["tick", None], ["decide", "apply"], ["lines", None], ["draft", None])
        self.assertEqual(shown[5]["mosaic"][:2], ["ticked", 36])
        [row] = [row for row in shown[6]["lineItems"] if row["source_basis_line_id"] == "mosaic"]
        self.assertEqual(row["quantity"], 36)
        notes = [line["text"] for section in shown[6]["quoteBasisSections"] for line in section["lines"] if "Known details" in line["text"]]
        self.assertEqual(len(notes), 1)
        self.assertIn("2 full-floor lines were resized to match and 1 full-floor line kept the change staff made", notes[0])

    def test_one_confirm_prices_a_line_changed_with_re_before_apply(self):
        # #445 row 43: on a copy not confirmed yet the row kept 36 sqm beside its line's 42, and the first Confirm gave no price.
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-re", self.analysis("quote-card-re")]], ["save", None], ["duplicate", ["quote-card-re", "quote-card-re-copy"]])
            for name in ("quote-card-re", "quote-card-re-copy"):
                with self.subTest(quote=name):
                    *_, confirmed, request = self.page(
                        backend, ["open", name], ["revise", ["carpet", {"text": "[ sqm synthetic carpet tile ] - with foam underlay"}]], ["decide", "apply"], ["tick", None], ["confirm", None], ["request", None])
                    self.assertEqual((confirmed["confirmed"], confirmed["errors"], confirmed["prices"]["carpet"]), (True, [], 14.4))
                    self.assertEqual(self.billed(request)["carpet"], ("42 sqm", "604.80"))

    def test_a_price_row_without_a_unit_takes_its_lines_or_says_that_there_is_none(self):
        # #385 row 45: a size nobody gave a unit gets no price, but staff read that the reference had another unit, which is not so.
        floor = ("synthetic vinyl floor finish", 36, None, known_details.VINYL)
        lines = {"line-says": (floor[0], 36, "sqm", known_details.VINYL, None), "nobody-says": floor}
        with line_decisions.LocalBackend(self).running() as backend:
            _, _, first, second, _, last, request = self.page(
                backend, ["analysed", ["quote-no-unit", self.analysis("quote-no-unit", "2 open sides", more=lines)]], ["tick", None], ["confirm", None], ["confirm", None],
                ["price", ["nobody-says", 9]], ["confirm", None], ["request", None], known="2 open sides")
            for shown, price in ((first, None), (second, None), (last, 9)):
                self.assertEqual((shown["prices"]["line-says"], shown["prices"]["nobody-says"]), (10.4, price))
            asked = [[error.split(": ", 1)[1] for error in shown["errors"] if "nit" in error] for shown in (first, second)]
            self.assertEqual(asked, [["Unit price is required."], [
                "The analysis gave this item's quantity no unit, so the reference price was not used. Check the quantity and unit, then enter a price manually."]])
            billed = self.billed(request)
        self.assertEqual((billed["line-says"], billed["nobody-says"]), (("36 sqm", "374.40"), ("36 sqm", "324.00")))

    def test_a_line_x_ed_and_ticked_back_before_apply_gets_its_price_at_confirm(self):
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-back", self.analysis("quote-card-back")]], ["tag", ["carpet", "Exclude"]], ["save", None])
            _, _, _, _, opened, _, confirmed = self.page(
                backend, ["open", "quote-card-back"], ["tag", ["carpet", "Include"]], ["save", None], ["decide", "apply"], ["lines", None], ["tick", None], ["confirm", None])
        self.assertEqual(opened["carpet"][:2], ["open", 42])
        self.assertEqual((confirmed["later"]["carpet"], confirmed["prices"]["carpet"], confirmed["errors"]), ([42, False], 14.4, []))

    def test_an_item_for_another_size_is_taken_off_and_offered_again(self):
        # #385 row 38 (owner, INT-SQAG-202612250013): an item "up to 36 sqm" kept its price on a 42 sqm floor.
        note = ("The booth is now 42 sqm and was 36 sqm, past a size in the item's name, so this line lost its price, unless staff had typed one. "
                'Choose the item again or type a price: "sqm felt sheet up to 36 sqm" (Synthetic Floors)')
        with line_decisions.LocalBackend(self).running() as backend:
            self.drafts.add_item_with_a_size_in_its_name("limited", "sqm felt sheet up to 36 sqm")
            carpet = {"description": "sqm felt sheet up to 36 sqm", "pricing_keyword": "limited"}
            self.page(backend, ["analysed", ["quote-card-limit", self.analysis("quote-card-limit", carpet=carpet)]], ["save", None], ["duplicate", ["quote-card-limit", "quote-card-limit-copy"]])
            for name in ("quote-card-limit", "quote-card-limit-copy"):
                with self.subTest(quote=name):
                    shown = self.page(backend, ["open", name], ["tick", None], ["decide", "apply"], ["lines", None], ["choose", ["carpet", "limited"]], ["confirm", None], ["request", None],
                                      ["open", name], ["lines", None])
                    self.assertEqual(shown[3]["carpet"], ["open", 42, "sqm felt sheet up to 36 sqm", "limited"])
                    self.assertIn(note, shown[3]["findings"])
                    self.assertEqual((shown[5]["confirmed"], shown[5]["errors"], shown[5]["prices"]["carpet"]), (True, [], 14.4))
                    self.assertEqual(self.billed(shown[6])["carpet"], ("42 sqm", "604.80"))
            # Only ticked, the line gets no price: Output asks for one, as for every line with a match to choose.
            self.page(backend, ["analysed", ["quote-card-limit-two", self.analysis("quote-card-limit-two", carpet=carpet)]], ["save", None])
            *_, unpriced = self.page(backend, ["open", "quote-card-limit-two"], ["decide", "apply"], ["tick", None], ["confirm", None])
            self.assertEqual((unpriced["prices"]["carpet"], unpriced["later"]["carpet"]), (None, [42, False]))
            self.assertIn("Row 1: Unit price is required.", unpriced["errors"])
            # A quantity staff changed stays, and the price comes off all the same: the booth has passed the size its item names.
            self.page(backend, ["analysed", ["quote-card-limit-four", self.analysis("quote-card-limit-four", carpet=carpet)]], ["save", None])
            _, _, _, _, kept, _, confirmed = self.page(backend, ["open", "quote-card-limit-four"], ["revise", ["carpet", {"quantity": 30}]], ["tick", None],
                                                       ["decide", "apply"], ["lines", None], ["choose", ["carpet", "limited"]], ["confirm", None])
            self.assertEqual((kept["carpet"], kept["findings"][-1]), (["open", 30, "sqm felt sheet up to 36 sqm", "limited"], note))
            self.assertEqual((confirmed["later"]["carpet"], confirmed["prices"]["carpet"], confirmed["errors"]), ([30, False], 14.4, []))
            # A price staff typed stays.
            self.page(backend, ["analysed", ["quote-card-limit-three", self.analysis("quote-card-limit-three", carpet=carpet)]], ["save", None])
            *_, typed = self.page(backend, ["open", "quote-card-limit-three"], ["price", ["carpet", 20]], ["decide", "apply"], ["tick", None], ["confirm", None])
            self.assertEqual((typed["prices"]["carpet"], typed["later"]["carpet"]), (20, [42, False]))

    def test_an_item_for_another_size_sold_by_the_lot_or_piece_is_taken_off_to_the_excel(self):
        # PR 731 review M1: the ticked lot and pieces kept their tick and went out at a price listed for the old booth, without a word.
        items = {"lot": ("lot lighting package for booths up to 36 sqm", 1, "lot"), "crew": ("nos. installer crew for a booth of 20 - 40 sqm", 4, "nos"),
                 "patch": ("sqm felt patch up to 36 sqm", 10, "sqm"), "feet": ("lot rigging plan up to 400 sqft", 1, "lot"),
                 # Second review, M2: a size written as width x depth counts as its area.
                 "sides": ("lot truss package for booths up to 6m x 6m", 1, "lot"), "canopy": ("nos. canopy 6m x 6m", 2, "nos"),
                 # Third review, M3 and L6: a size said twice, which the booth jumps past, and one in feet.
                 "twice": ("lot sound package for booths up to 8m x 5m - 40 sqm", 1, "lot"), "again": ("nos. host team for booths up to 40 sqm - 8m x 5m", 3, "nos"),
                 "foot": ("lot power plan up to 20ft x 20ft", 1, "lot"),
                 # PR 762 review, M1: a letter in front of the size may be a height's or the package's own.
                 "letter": ("lot furniture package H 6m x 6m", 1, "lot"),
                 # Rows 55 to 57: a height between the sides in other words and after a count, and a letter behind other words.
                 "between": ("lot truss frame 6m x 4m tall x 6m", 1, "lot"), "counted": ("lot pergola 2 x 6m x 4mH x 6m", 1, "lot"),
                 "behind": ("lot 10W lamps, package H 6m x 6m deep", 1, "lot"),
                 "panel": ("nos. printed panel 3000 mm high, 2.5 sqm", 3, "nos"), "sheet": ("lot plywood sheet 18 mm", 1, "lot"),
                 # Within its range, and L7: watts and a height are no side of a booth.
                 "range": ("lot storage plan, 5m x 6m to 8m x 6m - 48 sqm", 1, "lot"), "lamp": ("nos. spotlight 4 x 10W", 5, "nos"), "wall": ("nos. backdrop 10m x 4m H", 2, "nos")}
        passed = ("lot", "crew", "patch", "feet", "sides", "canopy", "twice", "again", "foot", "letter", "between", "counted", "behind")
        with line_decisions.LocalBackend(self).running() as backend:
            for item, (name, _quantity, unit) in items.items():
                self.drafts.add_item_with_a_size_in_its_name(f"item-{item}", name, unit)
            more = {line: (name.split(" ", 1)[1], quantity, unit, f"item-{line}") for line, (name, quantity, unit) in items.items()}
            self.page(backend, ["analysed", ["quote-card-lot", self.analysis("quote-card-lot", more=more)]], ["save", None],
                      *(["duplicate", ["quote-card-lot", f"quote-card-lot-{copied}"]] for copied in ("copy", "two", "three")))
            for name, confirmed_first in (("quote-card-lot-copy", False), ("quote-card-lot-two", True), ("quote-card-lot", True)):
                with self.subTest(quote=name, confirmed_first=confirmed_first):
                    first = (["tick", None], ["confirm", None]) if confirmed_first else (["tick", None], ["lines", None])
                    shown = self.page(backend, ["open", name], *first, ["decide", "apply"], ["lines", None], ["tag", ["carpet", "Include"]], ["confirm", None],
                                      *(["choose", [line, f"item-{line}"]] for line in passed), ["confirm", None], ["request", None])
                    after, refused, confirmed, request = shown[4], shown[6], shown[-2], shown[-1]
                    self.assertEqual({line: (*after[line][:2], after[line][3]) for line in items},
                                     {line: ("open", quantity, f"item-{line}") if line in passed else ("ticked", quantity, "") for line, (_name, quantity, _unit) in items.items()})
                    [said] = [finding for finding in after["findings"] if finding.startswith("The booth is now 42 sqm and was 36 sqm")]
                    self.assertEqual(said.partition("type a price: ")[2], "; ".join(f'"{after[line][2]}" (Synthetic Floors)' for line in passed))
                    self.assertEqual(refused["confirmed"], False)
                    self.assertEqual((confirmed["confirmed"], confirmed["errors"]), (True, []))
                    billed = self.billed(request)
                    self.assertEqual({line: billed[line] for line in items if line != "feet"},
                                     {"lot": ("1 lot", "14.40"), "crew": ("4 nos", "57.60"), "patch": ("10 sqm", "144.00"), "panel": ("3 nos", "43.20"), "sheet": ("1 lot", "14.40"),
                                      "sides": ("1 lot", "14.40"), "canopy": ("2 nos", "28.80"), "twice": ("1 lot", "14.40"), "again": ("3 nos", "43.20"), "foot": ("1 lot", "14.40"), "letter": ("1 lot", "14.40"),
                                      "between": ("1 lot", "14.40"), "counted": ("1 lot", "14.40"), "behind": ("1 lot", "14.40"),
                                      "range": ("1 lot", "14.40"), "lamp": ("5 nos", "72.00"), "wall": ("2 nos", "28.80")})
            # Only ticked again, such a line has no price. One staff typed a price for keeps it, and one staff X'd stays left out, without its item.
            # A detail staff gave a line with Re stays behind the item's name (second review, L5).
            _, _, _, _, _, _, _, lines, _, _, done, *_, chosen, _, request = self.page(
                backend, ["open", "quote-card-lot-three"], ["revise", ["lot", {"text": f"[ {items['lot'][0]} ] - warm white"}]],
                ["revise", ["sides", {"text": f"[ {items['sides'][0]} ] - black"}]], ["price", ["lot", 500]], ["tick", None],
                ["tag", ["crew", "Exclude"]], ["decide", "apply"], ["lines", None], ["tag", ["crew", "Include"]], ["tick", None], ["confirm", None],
                *(["choose", [line, f"item-{line}"]] for line in passed if line != "lot"), ["lines", None], ["confirm", None], ["request", None])
            detailed = items["lot"][0] + " - warm white"
            self.assertEqual((lines["lot"][2], chosen["sides"][2]), (detailed, f"[ {items['sides'][0]} ] - black"))
            self.assertIn(f'"{detailed}" (Synthetic Floors)', " ".join(lines["findings"]))
            self.assertEqual(self.billed(request)["lot"], ("1 lot", "500.00"))
            self.assertIn(detailed, self.printed)
            self.assertEqual((lines["lot"][:2], lines["crew"][0]), (["open", 1], "left out"))
            self.assertNotIn("installer crew", " ".join(lines["findings"]))
            self.assertEqual({line: done["prices"][line] for line in items}, {**dict.fromkeys(items, 14.4), **dict.fromkeys(passed), "lot": 500})

    def test_an_item_for_the_old_booth_is_taken_off_to_the_excel_when_the_booth_shrinks(self):
        # PR 731 fourth review, M4: "3 - 36 sqm" was read as a range the smaller booth stays in, so the ticked lines went out at a price for the old booth.
        items = {"twice": ("lot furniture package 3 - 36 sqm (6m x 6m)", 1, "lot"), "tall": ("nos. rigging crew, 6 x 6 x 4m - 36 sqm", 4, "nos"), "once": ("lot audio package 3 - 36 sqm", 1, "lot"),
                 "end": ("lot storage plan, 20 to 36 sqm", 1, "lot"), "range": ("lot cleaning plan, tier 2 - 20 to 40 sqm", 1, "lot")}
        passed = ("twice", "tall", "once", "end")
        with line_decisions.LocalBackend(self).running() as backend:
            for item, (name, _quantity, unit) in items.items():
                self.drafts.add_item_with_a_size_in_its_name(f"item-{item}", name, unit)
            more = {line: (name.split(" ", 1)[1], quantity, unit, f"item-{line}") for line, (name, quantity, unit) in items.items()}
            self.page(backend, ["analysed", ["quote-card-shrunk", self.analysis("quote-card-shrunk", known=SMALLER, more=more)]], ["save", None],
                      ["duplicate", ["quote-card-shrunk", "quote-card-shrunk-copy"]], known=SMALLER)
            for name in ("quote-card-shrunk", "quote-card-shrunk-copy"):
                with self.subTest(quote=name):
                    _, _, _, after, _, refused, *_, confirmed, request = self.page(
                        backend, ["open", name], ["tick", None], ["decide", "apply"], ["lines", None], ["tag", ["carpet", "Include"]], ["confirm", None],
                        *(["choose", [line, f"item-{line}"]] for line in passed), ["confirm", None], ["request", None], known=SMALLER)
                    self.assertEqual({line: (after[line][0], after[line][3]) for line in items},
                                     {line: ("open", f"item-{line}") if line in passed else ("ticked", "") for line in items})
                    [said] = [finding for finding in after["findings"] if finding.startswith("The booth is now 30 sqm and was 36 sqm")]
                    self.assertEqual(said.partition("type a price: ")[2], "; ".join(f'"{after[line][2]}" (Synthetic Floors)' for line in passed))
                    self.assertEqual((refused["confirmed"], confirmed["confirmed"], confirmed["errors"]), (False, True, []))
                    billed = self.billed(request)
                    self.assertEqual({line: billed[line] for line in items},
                                     {"twice": ("1 lot", "14.40"), "tall": ("4 nos", "57.60"), "once": ("1 lot", "14.40"), "end": ("1 lot", "14.40"), "range": ("1 lot", "14.40")})

    def test_an_item_staff_chose_before_apply_goes_as_the_analysis_own_does(self):
        # PR 731 review L2: the item staff chose themselves kept its price at the passed size, and no note named the line.
        more = {"floor": ("felt sheet to full floor", 36, "sqm", ""), "store": ("felt sheet to the store", 10, "sqm", ""), "bar": ("felt sheet to the bar", 5, "sqm", "")}
        chosen = [["choose", [line, "limited"]] for line in ("floor", "store")]
        with line_decisions.LocalBackend(self).running() as backend:
            self.drafts.add_item_with_a_size_in_its_name("limited", "sqm felt sheet up to 36 sqm")
            self.page(backend, ["analysed", ["quote-card-own", self.analysis("quote-card-own", more=more)]], ["save", None], ["duplicate", ["quote-card-own", "quote-card-own-copy"]])
            for name, before in (("quote-card-own-copy", ()), ("quote-card-own", (["tick", None], ["confirm", None], ["save", None], ["open", "quote-card-own"]))):
                with self.subTest(quote=name):
                    opened, *shown = self.page(backend, ["open", name], *chosen, ["tick", None], *before, ["decide", "apply"], ["lines", None], ["choose", ["bar", "limited"]], ["tick", None],
                                               ["confirm", None], ["choose", ["floor", "limited"]], ["confirm", None], ["request", None], ["open", name], ["lines", None])
                    after, asked, confirmed, request, kept = shown[-9], shown[-6], shown[-4], shown[-3], shown[-1]
                    self.assertEqual((after["floor"], after["store"]), (["open", 42, "felt sheet to full floor", "limited"], ["open", 10, "felt sheet to the store", "limited"]))
                    self.assertTrue(after["findings"][-1].endswith('lost its price, unless staff had typed one. Choose the item again or type a price: '
                                                                   '"felt sheet to full floor" (Synthetic Floors); "felt sheet to the store" (Synthetic Floors)'), after["findings"])
                    # The one chosen after Apply stays as chosen, and so does the floor's once staff choose it again.
                    self.assertEqual({line: asked["prices"][line] for line in more}, {"floor": None, "store": None, "bar": 14.4})
                    self.assertEqual({line: confirmed["prices"][line] for line in more}, {"floor": 14.4, "store": None, "bar": 14.4})
                    self.assertEqual({line: kept[line][0] for line in more}, dict.fromkeys(more, "ticked"))

    def test_the_cards_line_can_be_priced_later_after_its_pricing_reference_changed(self):
        # The receipt of the applied 42 sqm is signed for the reference the card was made against, which the applied draft names.
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-later", self.analysis("quote-card-later", mosaic=True)]], ["save", None],
                      ["open", "quote-card-later"], ["decide", "apply"])
            draft = backend.call("GET", "/api/quote-sessions/quote-card-later")[1]["quote_session"]["draft_state"]
        payload = {**self.drafts.payload(KNOWN), "quote_session": {"session_id": "quote-card-later", "draft_state": draft}}
        [row] = [copy.deepcopy(row) for row in draft["lineItems"] if row["source_basis_line_id"] == "mosaic"]
        self.assertEqual(row["quantity"], 42)
        payload["line_items"] = [{**row, "deferred_pricing": row["unmatched_pricing_offer"]}]
        payload["quote_basis_sections"] = copy.deepcopy(draft["quoteBasisSections"])
        for line in (line for section in payload["quote_basis_sections"] for line in section["lines"] if line.get("id") == "mosaic"):
            line.update(tag="Custom", custom_confirmed=True)
        detail = webapp.exact_pricing_reference_authority(payload)["detail"]
        for name, reader in (("as it was", {}), ("changed", {"reference_reader": lambda *_args, **_kwargs: {**copy.deepcopy(detail), "currency": "USD"}})):
            with self.subTest(name):
                [later] = webapp.project_deferred_pricing(payload, payload["line_items"], **reader)
                self.assertRegex(later.get("deferred_pricing") or "", "^[0-9a-f]{64}$")

    def test_a_damaged_card_is_no_card(self):
        damages = {
            "a row that is nothing": lambda applied: applied["line_items"].append(None),
            "a row that is text": lambda applied: applied["line_items"].insert(0, "sqm"),
            "a row without fields": lambda applied: applied["line_items"].append({}),
            "rows that are no list": lambda applied: applied.update(line_items={"carpet": {}}),
            "no booth": lambda applied: applied.pop("project"),
        }
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-whole", self.analysis("quote-card-whole")]], ["save", None])
            whole = backend.call("GET", "/api/quote-sessions/quote-card-whole")[1]["quote_session"]
            sent = {key: whole[key] for key in ("customer_summary", "quote_company_profile", "pricing_reference", "commercials", "draft_state")}
            steps = []
            for number, change in enumerate(damages.values()):
                damaged = {**copy.deepcopy(sent), "session_id": f"quote-card-damaged-{number}", "status": {"quote_generated": False}, "expected_draft_version": ""}
                change(damaged["draft_state"]["knownDetailsSize"]["proposal"]["applied"])
                status, answer = backend.call("POST", "/api/quote-sessions", damaged)
                self.assertEqual(status, 200, answer)
                steps += [["open", damaged["session_id"]], ["duplicate", [damaged["session_id"], f"quote-card-damaged-copy-{number}"]]]
            shown = self.page(backend, *steps)
        for number, name in enumerate(damages):
            with self.subTest(name):
                self.assertEqual(shown[2 * number:2 * number + 2], [{**WAITING, "card": ""}, {"copied": True}])

    def test_a_card_made_before_the_floor_check_is_no_card(self):
        # Its lines were resized when every line as large as the booth was taken for the floor, so its Apply bills a wall at the
        # new floor's area without a word. Re-Analyse makes a new card. The earlier build kept its card in the browser's copy.
        without = {**WAITING, "card": ""}
        earlier = self.analysis("quote-card-earlier")
        del earlier["known_details_size_proposal"]["floor_checked"]
        with line_decisions.LocalBackend(self).running() as backend:
            first, updated = self.page(backend, ["analysed", ["quote-card-kept", self.analysis("quote-card-kept")]], ["updated", None])
            [finished] = self.page(backend, ["analysed", ["quote-card-earlier", earlier]])
        self.assertEqual([first, updated], [WAITING, {"adopted": True, "restored": True, **without}])
        self.assertEqual(finished, without)  # An analysis the earlier build finished.

    def test_a_long_quote_that_staff_shorten_is_saved_with_its_card(self):
        def longer(draft):
            match = {"unit_hint": "nos", "match_reason": "Synthetic words", "confidence_pct": 60}
            for number in range(700):
                line = {"id": f"long-{number}", "quantity": 1, "unit": "nos", "text": f"Synthetic long line {number}"}
                draft["quote_basis_sections"][0]["lines"].append({**line, "tag": "Confirm", "confidence_pct": 60, "possible_pricing_matches": [
                    {**match, "pricing_keyword": f"synthetic-item-{item}", "description": f"Synthetic item number {item}"} for item in range(24)]})
                draft["line_items"].append({"source_basis_line_id": line["id"], "section": "Flooring", "description": line["text"], "quantity": 1, "unit": "nos"})
            draft["quote_basis"] = webapp.quote_basis_from_sections(draft["quote_basis_sections"])

        with line_decisions.LocalBackend(self).running() as backend:
            _, refused, still_long, saved, opened = self.page(
                backend, ["analysed", ["quote-card-long", self.analysis("quote-card-long", longer=longer)]], ["save", None], ["shorten", None], ["save", None], ["open", "quote-card-long"])
        self.assertEqual([refused, still_long, saved], [{"saved": False, "status": 413}, False, {"saved": True, "status": 200}])
        self.assertEqual(opened, WAITING)


if __name__ == "__main__":
    unittest.main()
