"""The booth size card of Known details on a saved quote (#260): it is there again when the quote is opened in another
browser, and in a copy of the quote. The page's own code runs against the app's own server. Synthetic data only: the
analysis goes through the real Responses transport with a mocked opener, so no network and no paid AI."""
import copy
import json
import re
import subprocess
import unittest

from tests import test_known_details as known_details
from tests import test_quote_line_decisions as line_decisions
from tests import test_webapp as existing

webapp = existing.webapp
KNOWN = "Booth is 7 m x 6 m"
COMPARE = ('import { copiedQuoteStateDifferences } from "./scripts/lib/copied-quote-state.mjs"; import fs from "node:fs"; '
           'console.log(JSON.stringify(copiedQuoteStateDifferences(...JSON.parse(fs.readFileSync(0, "utf8")))));')
# The booth and the carpet's quantity and amount: 36 sqm x 14.40 = 518.40 before Apply, 7 x 6 = 42 sqm x 14.40 = 604.80 after.
WAITING = {"card": "7m x 6m", "decision": None, "booth": "6m x 6m", "carpet": [36, 518.4]}
APPLIED = {"card": "", "decision": {"booth_size": "7m x 6m", "decision": "applied"}, "booth": "7m x 6m", "carpet": [42, 604.8]}
DISCARDED = {"card": "", "decision": {"booth_size": "7m x 6m", "decision": "discarded"}, "booth": "6m x 6m", "carpet": [36, 518.4]}


class SavedSizeCardTest(unittest.TestCase):
    def setUp(self):
        self.drafts = known_details.KnownDetailsDraftTest("test_clear_reading_is_offered_and_nothing_applies_until_apply")
        self.drafts.setUp()
        self.addCleanup(self.drafts.doCleanups)
        existing.own_request_counts(self)

    def analysis(self, session_id, known=KNOWN, longer=None, mosaic=False):
        """The draft of an analysis that found no booth size, 36 sqm of carpet and the size in Known details, if any."""
        payload = self.drafts.payload(known)
        payload["quote_session"] = {"session_id": session_id}
        size = {"staff_booth_size": known_details.staff_reply(7, 6)} if known == KNOWN else {}
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6, **size})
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

    def test_a_copys_card_has_no_receipt_for_another_quantity(self):
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-mosaic", self.analysis("quote-card-mosaic", mosaic=True)]], ["save", None],
                      ["duplicate", ["quote-card-mosaic", "quote-card-mosaic-copy"]])
            pair = [backend.call("GET", f"/api/quote-sessions/{name}")[1]["quote_session"]["draft_state"] for name in ("quote-card-mosaic", "quote-card-mosaic-copy")]
        rows = {(whose, place): {row["source_basis_line_id"]: row for row in held["line_items"]} for whose, draft in zip(("source", "copy"), pair)
                for place, held in (("quote", draft["originalAnalysisSnapshot"]), ("card", draft["knownDetailsSize"]["proposal"]["applied"]))}
        seen = {key: (own["mosaic"]["quantity"], bool(own["mosaic"].get("unmatched_pricing_offer")), bool(own["sculpture"].get("unmatched_pricing_offer"))) for key, own in rows.items()}
        # A receipt is signed for its quantity, so the one of 36 sqm is no receipt for the card's 42 sqm.
        self.assertEqual(seen, {("source", "quote"): (36, True, True), ("source", "card"): (42, True, True),
                                ("copy", "quote"): (36, True, True), ("copy", "card"): (42, False, True)})

    def test_apply_on_a_copy_leaves_its_lines_in_their_groups(self):
        with line_decisions.LocalBackend(self).running() as backend:
            self.page(backend, ["analysed", ["quote-card-groups", self.analysis("quote-card-groups", mosaic=True)]], ["save", None],
                      ["duplicate", ["quote-card-groups", "quote-card-groups-copy"]])
            source = self.page(backend, ["open", "quote-card-groups"], ["exclude", "graphic"], ["groups", None], ["decide", "apply"], ["groups", None])
            copied = self.page(backend, ["open", "quote-card-groups-copy"], ["exclude", "graphic"], ["groups", None], ["decide", "apply"], ["groups", None])
        # The plinth and the sundial are for "Price to be discussed", and the graphic is X'd. A copy has no prices of its own yet.
        expected = {"carpet": "Matched", "graphic": "Matched", "sculpture": "Unmatched", "sundial": "Unmatched"}
        for name, shown in (("source", source), ("copy", copied)):
            for when, groups in (("before", shown[2]), ("after", shown[4])):
                with self.subTest(quote=name, apply=when):
                    self.assertEqual({line: groups[line] for line in expected}, expected)
        # The mosaic's 42 sqm has no receipt in the copy, so there it waits for staff until the next Confirm.
        self.assertEqual([(shown[2]["mosaic"], shown[4]["mosaic"]) for shown in (source, copied)], [("Unmatched", "Unmatched"), ("Unmatched", "Review")])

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
