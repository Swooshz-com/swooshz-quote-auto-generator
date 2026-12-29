"""#334 rows 3 and 4 (slice R2): the server's quote outcome contract.

`webapp/quote_outcome.py` sorts a draft's lines into Detected, Matched, Review and Unmatched, gives
each line its price-ref id, size, quantity rule, confidence and price status, and totals only the
priced lines. The Quote Basis (app.js `basisPricingGroup`) keeps its own copy of the grouping; the
parity test runs that copy on the same drafts. Synthetic data only; no paid AI.
"""
import copy
import json
import subprocess
import unittest

from tests import test_pricing_id_containment as containment
from tests import test_webapp as existing

webapp = existing.webapp
from webapp import quote_outcome  # noqa: E402

RECEIPT = "a" * 64
OTHER_RECEIPT = "b" * 64
CANONICAL_IDS = frozenset({"syn-panel", "syn-stool"})


def authority(variant, *, price=None, item_id="", currency="SGD"):
    value = {"variant": variant}
    if variant in {"catalog", "manual", "included"}:
        value.update(price=0.0 if variant == "included" else price, currency=currency)
    if variant == "catalog":
        value["catalog_item_id"] = item_id
    return value


def line(line_id, text, quantity=None, unit=None, *, tag="Include", **extra):
    value = {"id": line_id, "text": text, "tag": tag, **extra}
    if quantity is not None:
        value["quantity"] = quantity
    if unit is not None:
        value["unit"] = unit
    return value


def row(line_id, text, quantity, unit, variant, *, section="Synthetic", **extra):
    price = extra.pop("price", None)
    item_id = extra.pop("item_id", "")
    currency = extra.pop("currency", "SGD")
    return {"source_basis_line_id": line_id, "section": section, "description": text, "quantity": quantity,
            "unit": unit, "pricing_authority": authority(variant, price=price, item_id=item_id, currency=currency),
            **extra}


def draft(lines, rows, *, title="Synthetic", project=None):
    return {"project": project or {}, "quote_basis_sections": [{"id": "synthetic", "title": title, "lines": lines}],
            "line_items": rows}


def five_line_draft():
    """One line per outcome the plan names: matched and priced, review, deferred unmatched, included,
    and a booth fact that belongs under Detected."""
    return draft(
        [
            line("panel", "[ synthetic wall panel ] - back wall", 12, "sqm", pricing_keyword="syn-panel", confidence=90),
            line("sofa", "custom curved lounge sofa", 1, "nos", tag="Custom", custom_pricing=True, custom_confirmed=True,
                 confidence_pct=60),
            line("lamp", "synthetic floor lamp", 2, "nos", tag="Custom", custom_pricing=True, custom_confirmed=True,
                 quantity_estimate={"quantity": 2, "unit": "nos"}),
            line("power", "synthetic power point", 1, "nos"),
            line("size", "Booth size 6m x 6m", tag="Confirm"),
        ],
        [
            row("panel", "[ synthetic wall panel ] - back wall", 12, "sqm", "catalog", price=14.4, item_id="syn-panel",
                pricing_keyword="syn-panel"),
            row("sofa", "custom curved lounge sofa", 1, "nos", "none", possible_pricing_matches=[]),
            row("lamp", "synthetic floor lamp", 2, "nos", "none", deferred_pricing=RECEIPT),
            row("power", "synthetic power point", 1, "nos", "included"),
        ],
        project={"booth_width": 6, "booth_depth": "6", "booth_area_sqm": 36},
    )


def by_id(outcome):
    return {entry["line_id"]: entry for bucket in quote_outcome.BUCKETS for entry in outcome[bucket]}


class QuoteOutcomeContractTest(unittest.TestCase):
    def build(self, value, canonical_ids=CANONICAL_IDS):
        return webapp.draft_quote_outcome(copy.deepcopy(value), canonical_ids)

    def test_each_line_gets_its_bucket_and_price_status_and_only_priced_lines_count(self):
        outcome = self.build(five_line_draft())
        self.assertEqual([entry["line_id"] for entry in outcome["matched"]], ["panel", "power"])
        self.assertEqual([entry["line_id"] for entry in outcome["review"]], ["sofa"])
        self.assertEqual([entry["line_id"] for entry in outcome["unmatched"]], ["lamp"])
        self.assertEqual(outcome["detected"], {"line_ids": ["size"], "booth_width": 6.0, "booth_depth": 6.0,
                                               "booth_area_sqm": 36.0})
        lines = by_id(outcome)
        self.assertEqual({key: entry["price_status"] for key, entry in lines.items()},
                         {"panel": "priced", "power": "included", "sofa": "unresolved", "lamp": "deferred"})
        self.assertEqual((lines["panel"]["unit_price"], lines["panel"]["amount"]), (14.4, 172.8))
        for key in ("power", "sofa", "lamp"):
            self.assertIsNone(lines[key]["amount"], key)
            self.assertIsNone(lines[key]["unit_price"], key)
        self.assertEqual(outcome["totals"], {
            "currency": "SGD", "known_subtotal": 172.8, "priced_line_count": 1, "included_line_count": 1,
            "deferred_line_count": 1, "unresolved_line_count": 1, "billable_line_count": 4, "complete": False,
        })

    def test_each_line_carries_its_price_ref_id_size_rule_evidence_and_confidence(self):
        lines = by_id(self.build(five_line_draft()))
        panel, sofa, lamp, power = (lines[key] for key in ("panel", "sofa", "lamp", "power"))
        self.assertEqual(panel, {
            "line_id": "panel", "section_id": "synthetic", "bucket": "matched", "billable": True,
            "price_ref_id": "syn-panel", "quantity": 12.0, "unit": "sqm", "quantity_rule": "stated",
            "evidence_refs": [], "confidence": 90, "price_status": "priced", "unit_price": 14.4, "amount": 172.8,
        })
        # A price-ref id comes from a catalogue grant only, never from a keyword or another variant.
        self.assertIsNone(power["price_ref_id"])
        self.assertIsNone(sofa["price_ref_id"])
        self.assertEqual(sofa["confidence"], 60)
        self.assertIsNone(power["confidence"])
        # The Est. mark the server set and the Quote Basis keeps is the AI-estimate rule.
        self.assertEqual(lamp["quantity_rule"], "ai_estimate")
        self.assertEqual(power["quantity_rule"], "stated")

    def test_a_size_the_estimate_no_longer_matches_is_not_an_ai_estimate(self):
        value = five_line_draft()
        value["quote_basis_sections"][0]["lines"][2]["quantity"] = 3
        value["line_items"][2]["quantity"] = 3
        self.assertEqual(by_id(self.build(value))["lamp"]["quantity_rule"], "stated")
        # A line with no size of its own takes its row's, as the Quote Basis does.
        value["quote_basis_sections"][0]["lines"][3].pop("quantity")
        self.assertEqual(by_id(self.build(value))["power"]["quantity"], 1.0)
        value["line_items"][3]["quantity"] = None
        self.assertIsNone(by_id(self.build(value))["power"]["quantity_rule"])

    def test_a_price_that_no_grant_gave_is_unresolved_never_zero(self):
        cases = {
            "a stated price on an unmatched row": row("x", "synthetic item", 2, "nos", "none",
                                                      unit_price_override=450, effective_unit_price=450),
            "a historical price": row("x", "synthetic item", 2, "nos", "historical", effective_unit_price=30),
            "a catalogue grant for an id outside the reference": row(
                "x", "synthetic item", 2, "nos", "catalog", price=21, item_id="syn-made-up-99"),
            "a catalogue grant naming no id": row("x", "synthetic item", 2, "nos", "catalog", price=21),
            "a manual grant without a price": row("x", "synthetic item", 2, "nos", "manual"),
            "a manual grant with a negative price": row("x", "synthetic item", 2, "nos", "manual", price=-5),
            "a manual grant with a text price": row("x", "synthetic item", 2, "nos", "manual", price="free"),
            "no row at all": None,
            "a deferral receipt that is not one": row("x", "synthetic item", 2, "nos", "none", deferred_pricing="yes"),
        }
        for name, value in cases.items():
            with self.subTest(name):
                outcome = self.build(draft([line("x", "synthetic item", 2, "nos")], [value] if value else []))
                entry = by_id(outcome)["x"]
                self.assertEqual(entry["price_status"], "unresolved")
                self.assertIsNone(entry["amount"])
                self.assertIsNone(entry["unit_price"])
                self.assertIsNone(entry["price_ref_id"])
                self.assertEqual(outcome["totals"]["known_subtotal"], None)
                self.assertEqual(outcome["totals"]["unresolved_line_count"], 1)
                self.assertFalse(outcome["totals"]["complete"])

    def test_a_priced_line_needs_a_size(self):
        for name, quantity, unit in (("no quantity", None, "nos"), ("zero", 0, "nos"), ("no unit", 2, "")):
            for variant, item_id in (("manual", None), ("catalog", "syn-stool")):
                with self.subTest(name, variant=variant):
                    value = draft([line("x", "synthetic item", quantity, unit)],
                                  [row("x", "synthetic item", quantity, unit, variant, price=21, item_id=item_id or "")])
                    entry = by_id(self.build(value))["x"]
                    self.assertEqual((entry["bucket"], entry["price_status"], entry["amount"]),
                                     ("review", "unresolved", None))
                    # A catalogue grant's id is the line's price-ref id before the line has a size.
                    self.assertEqual(entry["price_ref_id"], item_id)

    def test_totals_count_only_lines_bound_for_output_and_never_mix_currencies(self):
        value = draft(
            [line("a", "item a", 2, "nos"), line("b", "item b", 1, "nos", tag="Exclude"),
             line("c", "item c", 1, "nos", tag="Confirm"), line("d", "item d", 3, "sqm")],
            [row("a", "item a", 2, "nos", "manual", price=10.005), row("b", "item b", 1, "nos", "manual", price=99),
             row("c", "item c", 1, "nos", "none"), row("d", "item d", 3, "sqm", "manual", price=5, currency="MYR")],
        )
        outcome = self.build(value)
        lines = by_id(outcome)
        self.assertEqual({key: entry["billable"] for key, entry in lines.items()},
                         {"a": True, "b": False, "c": False, "d": True})
        # The grant's price is in cents (10.01), and the line is rounded half-up as the quote engine does.
        self.assertEqual((lines["a"]["unit_price"], lines["a"]["amount"]), (10.01, 20.02))
        # A second currency is never summed with the first; that line stays unresolved.
        self.assertEqual(lines["d"]["price_status"], "unresolved")
        self.assertEqual(outcome["totals"], {
            "currency": "SGD", "known_subtotal": 20.02, "priced_line_count": 1, "included_line_count": 0,
            "deferred_line_count": 0, "unresolved_line_count": 1, "billable_line_count": 2, "complete": False,
        })
        complete = self.build(draft([line("a", "item a", 2, "nos"), line("p", "item p", 1, "nos", tag="Include")],
                                    [row("a", "item a", 2, "nos", "manual", price=10),
                                     row("p", "item p", 1, "nos", "included")]))
        self.assertEqual(complete["totals"]["known_subtotal"], 20.0)
        self.assertTrue(complete["totals"]["complete"])
        empty = self.build(draft([line("c", "item c", 1, "nos", tag="Confirm")], [row("c", "item c", 1, "nos", "none")]))
        self.assertFalse(empty["totals"]["complete"])
        self.assertIsNone(empty["totals"]["currency"])

    def test_an_included_line_with_no_size_is_unresolved(self):
        # #334 row 5 and PR 542 G2 L1 (b): the workbook refuses an Included row with no size, so the
        # outcome never calls it priced at nothing; it keeps its bucket.
        for name, (size, row_size) in {
            "no size": ((None, None), (None, "")),
            "no unit": ((1, None), (1, "")),
            "zero": ((0, "nos"), (0, "nos")),
        }.items():
            with self.subTest(case=name):
                outcome = self.build(draft([line("a", "item a", 2, "nos"), line("p", "item p", *size)],
                                           [row("a", "item a", 2, "nos", "manual", price=10),
                                            row("p", "item p", *row_size, "included")]))
                entry = by_id(outcome)["p"]
                self.assertEqual((entry["bucket"], entry["price_status"]), ("matched", "unresolved"))
                self.assertEqual(outcome["totals"]["unresolved_line_count"], 1)
                self.assertFalse(outcome["totals"]["complete"])
        sized = by_id(self.build(draft([line("p", "item p", 1, "nos")], [row("p", "item p", 1, "nos", "included")])))
        self.assertEqual(sized["p"]["price_status"], "included")

    def test_api_callers_see_only_the_bucket_and_price_status(self):
        # Owner answer Q5 (INT-SQAG-202612130012): quantity rule, evidence, confidence and the
        # price-ref id stay internal.
        lines = by_id(self.build(five_line_draft()))
        self.assertEqual(quote_outcome.caller_line_view(lines["panel"]), {"bucket": "matched", "price_status": "priced"})
        self.assertEqual(quote_outcome.caller_line_view(lines["lamp"]), {"bucket": "unmatched", "price_status": "deferred"})

    def test_counts_hold_numbers_only(self):
        canary = "CANARY-outcome-text-77"
        value = five_line_draft()
        for section in value["quote_basis_sections"]:
            for entry in section["lines"]:
                entry["text"] = f"{entry['text']} {canary}"
        for entry in value["line_items"]:
            entry["description"] = f"{entry['description']} {canary}"
        counts = quote_outcome.outcome_counts(self.build(value))
        self.assertNotIn(canary, json.dumps(counts))
        self.assertEqual(counts, {
            "detected": 1, "matched": 2, "review": 1, "unmatched": 1, "billable": 4,
            "priced": 1, "included": 1, "deferred": 1, "unresolved": 1,
        })
        self.assertTrue(all(type(number) is int for number in counts.values()))

    def test_malformed_drafts_give_an_empty_outcome(self):
        for value in ({}, {"quote_basis_sections": "x", "line_items": None},
                      {"quote_basis_sections": [None, {"lines": [None, "x"]}], "line_items": ["x", None]}):
            with self.subTest(value=value):
                outcome = self.build(value)
                self.assertEqual([outcome[bucket] for bucket in quote_outcome.BUCKETS], [[], [], []])
                self.assertEqual(outcome["detected"]["line_ids"], [])
                self.assertEqual(outcome["totals"]["billable_line_count"], 0)


def parity_drafts():
    """Every branch of the grouping rule, as drafts the two copies both read."""
    text = "synthetic item"
    sofa = "custom curved lounge sofa"
    offer = {"unmatched_pricing_offer": RECEIPT}
    unmatched_row = lambda **extra: {**row("u", sofa, 1, "nos", "none", **offer), **extra}  # noqa: E731
    unmatched_line = lambda **extra: line("u", sofa, 1, "nos", tag="Custom", **extra)  # noqa: E731
    return [
        five_line_draft(),
        draft([line("a", text, 2, "nos")], [row("a", text, 2, "nos", "catalog", price=1, item_id="syn-panel")]),
        draft([line("a", text, 2, "nos")], [row("a", text, 2, "nos", "manual", price=1)]),
        draft([line("a", text)], [row("a", text, 2, "nos", "manual", price=1)]),  # size from the row
        draft([line("a", text, "", "nos")], [row("a", text, 2, "nos", "manual", price=1)]),  # blank, no fallback
        draft([line("a", text, 2, "")], [row("a", text, 2, "nos", "manual", price=1)]),  # unit from the row
        # No unit on the line or its row (#334 row 12).
        *(draft([line("a", text, 2, unit)], [row("a", text, 2, unit, variant, price=1, item_id="syn-panel")])
          for unit in (None, "") for variant in ("catalog", "manual", "included")),
        draft([line("u", sofa, 1, tag="Custom")], [unmatched_row(unit="")]),
        draft([line("a", text, 2, "m2")], [row("a", text, 2, "sqm", "catalog", price=1, item_id="syn-panel")]),
        draft([line("a", text, "1,200", "nos")], [row("a", text, 1200, "nos", "manual", price=1)]),
        draft([line("a", text, "included", "nos")], [row("a", text, 2, "nos", "manual", price=1)]),
        draft([line("a", text, 0, "nos")], [row("a", text, 0, "nos", "manual", price=1)]),
        draft([line("a", text, -1, "nos")], [row("a", text, -1, "nos", "manual", price=1)]),
        draft([line("a", text)], [row("a", text, None, "", "included")]),
        draft([line("a", text, 2, "nos")], [row("a", text, 2, "nos", "historical")]),
        draft([line("a", text, 2, "nos")], [row("a", text, 2, "nos", "Catalog", price=1)]),  # exact variant
        draft([line("a", text, 2, "nos")], []),
        draft([line("a", text, 2, "nos")], [row("a", text, 2, "nos", "manual", price=1)] * 2),  # two rows
        draft([line("", text, 2, "nos")], [row("", text, 2, "nos", "manual", price=1)]),  # no id
        draft([line("a", text, 2, "nos", source_line_item_id="r")], [row("r", text, 2, "nos", "manual", price=1)]),
        draft([unmatched_line()], [unmatched_row()]),
        draft([unmatched_line()], [unmatched_row(unmatched_pricing_offer=None, deferred_pricing=OTHER_RECEIPT)]),
        draft([unmatched_line()], [unmatched_row(unmatched_pricing_offer="A" * 64)]),
        draft([unmatched_line()], [unmatched_row(unmatched_pricing_offer=RECEIPT + "\n")]),
        draft([unmatched_line()], [unmatched_row(unmatched_pricing_offer=12)]),
        draft([unmatched_line(pricing_keyword="syn-stool")], [unmatched_row()]),
        draft([unmatched_line(possible_pricing_matches=[{"id": "syn-stool"}])], [unmatched_row()]),
        draft([unmatched_line(possible_pricing_matches=[])], [unmatched_row()]),
        draft([unmatched_line()], [unmatched_row(section="Elsewhere")]),
        draft([unmatched_line()], [unmatched_row()], title="  Synthetic "),  # canonical section text
        draft([unmatched_line()], [unmatched_row(description="another sofa")]),
        draft([line("u", "  custom  curved lounge sofa ", 1, "nos", tag="Custom")], [unmatched_row()]),
        draft([unmatched_line()], [unmatched_row(quantity=2)]),
        draft([unmatched_line()], [unmatched_row(unit="sets")]),
        draft([line("u", sofa, 1, "pcs", tag="Custom")], [unmatched_row()]),  # same unit, other spelling
        draft([line("u", sofa, tag="Custom")], [unmatched_row()]),  # no size on the line
        draft([unmatched_line()], [row("u", sofa, 1, "nos", "manual", price=3, **offer)]),
        draft([line("b", "Booth footprint 6m x 3m", tag="Confirm"), line("p", "booth profile", booth_profile=True),
               line("k", "Booth size 6m x 3m", pricing_keyword="syn-panel")], []),
        *(draft([line("c", words, quantity, "sqm", tag="Confirm", **mark)], [])  # the booth's own fact, or an item
          for words in ("Booth floor area 6m x 6m needle punch carpet", "Booth size defaults to 10m x 10m; confirm")
          for quantity in (None, "", 0, "0", -1, 36, "36.0", "1,200", "36 sqm") for mark in ({}, {"booth_profile": True})),
    ]


class QuoteOutcomeParityTest(unittest.TestCase):
    """The server's buckets are the Quote Basis's groups, line for line."""

    def test_the_server_and_the_quote_basis_group_every_line_alike(self):
        node = existing.require_node(self)
        drafts = parity_drafts()
        completed = subprocess.run([node, "tests/quote_outcome_parity_harness.cjs"], input=json.dumps(drafts),
                                   cwd=str(existing.ROOT), text=True, capture_output=True, check=False, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        browser = json.loads(completed.stdout)
        names = {"detected": "Detected", "matched": "Matched", "review": "Review", "unmatched": "Unmatched"}
        seen = set()
        for index, (value, groups) in enumerate(zip(drafts, browser, strict=True)):
            outcome = webapp.draft_quote_outcome(copy.deepcopy(value), CANONICAL_IDS)
            server = [{"line_id": line_id, "group": "Detected"} for line_id in outcome["detected"]["line_ids"]]
            server += [{"line_id": entry["line_id"], "group": names[bucket]}
                       for bucket in quote_outcome.BUCKETS for entry in outcome[bucket]]
            key = lambda entry: (entry["line_id"], entry["group"])  # noqa: E731
            with self.subTest(draft=index):
                self.assertEqual(sorted(server, key=key), sorted(groups, key=key))
            seen.update(entry["group"] for entry in groups)
        # The table reaches every group, so agreement is not agreement on one answer.
        self.assertEqual(seen, set(names.values()))


class DraftOutcomeForensicsTest(unittest.TestCase):
    """A real draft (mocked provider) records its bucket counts in the forensic summary, numbers only."""

    # The containment test's synthetic reference and mocked provider, without its own tests.
    setUp = containment.PricingIdContainmentTest.setUp
    answer = containment.PricingIdContainmentTest.answer
    payload = containment.PricingIdContainmentTest.payload
    draft = containment.PricingIdContainmentTest.draft

    def test_the_forensic_summary_of_a_draft_records_bucket_counts_only(self):
        result = self.draft(containment.sofa_reply())
        outcome = webapp.draft_quote_outcome(result, CANONICAL_IDS)
        self.assertEqual([entry["line_id"] for entry in outcome["matched"]], ["panel"])
        self.assertEqual([entry["line_id"] for entry in outcome["review"]], [])
        self.assertEqual([entry["line_id"] for entry in outcome["unmatched"]], ["sofa"])
        panel = by_id(outcome)["panel"]
        self.assertEqual((panel["price_ref_id"], panel["price_status"], panel["amount"]), ("syn-panel", "priced", 172.8))
        summary = webapp.forensic_result_summary({**result, "status": "completed"})
        self.assertEqual(summary["quote_outcome_counts"], {
            "detected": 0, "matched": 1, "review": 0, "unmatched": 1, "billable": 0,
            "priced": 0, "included": 0, "deferred": 0, "unresolved": 0,
        })
        encoded = json.dumps(summary["quote_outcome_counts"])
        for text in (containment.SOFA_TEXT, containment.PANEL_TEXT, containment.PANEL):
            self.assertNotIn(text, encoded)

    def test_a_generation_result_records_no_outcome_counts(self):
        summary = webapp.forensic_result_summary({"status": "completed", "files": []})
        self.assertNotIn("quote_outcome_counts", summary)


if __name__ == "__main__":
    unittest.main()
