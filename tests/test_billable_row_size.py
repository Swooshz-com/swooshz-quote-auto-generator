"""#334 row 5 (slice R3): every billable Output row has a quantity and unit, and notes stay out of Output.

Owner answers INT-SQAG-202612130012: Q4 (a) a billable row with no size defaults to 1 nos (the API keeps
unknown sizes null); Q6 (a) the existing total area may say "excludes N lines priced later" when Output
has deferred rows. A note is a contract flag the AI sets (`note`), never a list of words.

Synthetic data only. The fake AI reply runs through the real Responses transport, the draft contract,
sizing, normalisation and finalisation; no network and no paid calls.
"""
import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_booth_profile_lines as booth
from tests import test_known_details as known
from tests import test_webapp as existing
from webapp import ai_response_contracts as contracts

webapp = existing.webapp

NOTE_TEXT = "Provisional footprint 6m x 3m"
CONFIRM_NOTE_TEXT = "Floor construction to be confirmed"


def generation_payload(*rows):
    payload = existing.valid_payload()
    payload["line_items"] = [*payload["line_items"], *rows]
    return payload


def size_errors(errors):
    return [error for error in errors if "quantity" in error.lower() or "unit" in error.lower()]


class GenerationRefusesRowsWithoutSizeTest(unittest.TestCase):
    """T1, T2: generation refuses any row without a positive quantity and a unit, naming the row."""

    def setUp(self):
        helper = existing.WebappServerTest("test_local_mutable_storage_defaults_stay_inside_repo")
        helper.setUp()
        self.addCleanup(helper.doCleanups)

    def test_a_sized_payload_still_generates(self):
        # Control: the baseline and a sized Included row are accepted.
        self.assertEqual(webapp.validate_generation_payload(existing.valid_payload()), [])
        sized_included = {"section": "Floor Design", "quantity": "1", "unit": "nos", "description": "Synthetic included rug",
                          "pricing_keyword": "", "price_mode": "Included", "display_price": "Included"}
        self.assertEqual(webapp.validate_generation_payload(generation_payload(sized_included)), [])

    def test_rows_without_a_size_are_refused_by_row(self):
        cases = {
            "included, no size": {"section": "Floor Design", "quantity": "", "unit": "", "description": "Synthetic included rug",
                                  "pricing_keyword": "", "price_mode": "Included", "display_price": "Included"},
            "display price, no size": {"section": "Floor Design", "quantity": "", "unit": "",
                                       "description": "Synthetic venue power", "pricing_keyword": "",
                                       "display_price": "By organiser"},
            "priced, no unit": {"section": "Floor Design", "quantity": "12", "unit": "",
                                "description": "Needle punch carpet in colour",
                                "pricing_keyword": "needle punch carpet in colour"},
        }
        for name, extra in cases.items():
            with self.subTest(case=name):
                payload = generation_payload(extra)
                errors = webapp.validate_generation_payload(payload)
                self.assertEqual(size_errors(errors), ["Line item 2 needs a positive quantity and a unit."])
                # POST /api/generate answers a blocked job with 400, and no workbook is made.
                with tempfile.TemporaryDirectory() as folder:
                    result = webapp.run_quote_job(payload, output_root=Path(folder) / "out", tmp_root=Path(folder) / "tmp")
                    self.assertEqual(result["status"], "blocked")
                    self.assertIn("Line item 2 needs a positive quantity and a unit.", result["errors"])
                    self.assertEqual(list(Path(folder).rglob("*.xlsx")), [])


class NoteLinesStayOutOfOutputTest(unittest.TestCase):
    """T4: a line the AI marks as a note is never sized, re-asked or billed; a staff size makes it a row."""

    setUp = booth.BoothProfileLineTest.setUp
    reply = booth.BoothProfileLineTest.reply

    def note_line(self, result):
        return next(line for line in self.drafts.basis_lines(result) if line.get("id") == "extra-0")

    def test_a_note_line_is_kept_in_quote_basis_but_never_sized_or_given_a_row(self):
        for text in (NOTE_TEXT, CONFIRM_NOTE_TEXT):
            for size in ({"quantity": None, "unit": None}, {"quantity": 18, "unit": "sqm"}):
                reply = self.reply({"text": text, "note": True, **size}, linked=size["quantity"] is not None)
                # run_draft also checks the draft made exactly one AI send: no quantity re-ask for the note.
                result, prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
                with self.subTest(text=text, size=size):
                    line = self.note_line(result)
                    self.assertIs(line.get("note"), True)
                    self.assertNotIn("quantity", line)
                    self.assertNotIn("unit", line)
                    self.assertFalse(any(row.get("source_basis_line_id") == "extra-0" for row in result["line_items"]))
                    self.assertFalse(webapp.basis_line_allows_quote_output({**line, "tag": "Include"}))
                    self.assertEqual(self.drafts.row(result, known.CARPET)["quantity"], 36)
        self.assertIn("note", prompt)

    def test_a_note_never_reaches_the_quote_after_staff_include_it(self):
        reply = self.reply({"text": NOTE_TEXT, "note": True, "quantity": None, "unit": None}, linked=False)
        result, _prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
        sections = copy.deepcopy(result["quote_basis_sections"])
        for section in sections:
            for line in section["lines"]:
                line["tag"] = "Include"
        payload = {**existing.valid_payload(), "quote_basis_sections": sections,
                   "line_items": copy.deepcopy(result["line_items"])}
        descriptions = [item["description"] for item in webapp.normalize_line_items(payload)]
        self.assertNotIn(NOTE_TEXT, descriptions)

    def test_a_note_staff_size_by_hand_becomes_a_quote_line(self):
        # Control: a size staff set makes the note a real row; the mark alone never removes it.
        [line] = webapp.normalize_basis_lines({"id": "n1", "tag": "Include", "text": NOTE_TEXT, "note": True,
                                               "quantity": 2, "unit": "nos"})
        self.assertIs(line["note"], True)
        self.assertTrue(webapp.basis_line_allows_quote_output(line))
        for unsized in ({"quantity": "", "unit": ""}, {"quantity": 2, "unit": ""}, {"quantity": 0, "unit": "nos"}):
            with self.subTest(unsized=unsized):
                self.assertFalse(webapp.basis_line_allows_quote_output({**line, **unsized}))

    def test_a_note_the_ai_matched_to_the_catalogue_stays_a_quote_line(self):
        # Control: a catalogue match wins over the mark, as it does for the booth profile.
        reply = self.reply({"text": "sqm synthetic carpet note", "note": True, "pricing_keyword": known.CARPET})
        reply["line_items"][-1]["pricing_keyword"] = known.CARPET
        result, _prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
        self.assertNotIn("note", self.note_line(result))
        self.assertEqual(sum(row.get("source_basis_line_id") == "extra-0" for row in result["line_items"]), 1)

    def test_a_physical_line_keeps_its_size_and_rule(self):
        # Control: a sized physical line (no mark) is untouched.
        result, _prompt = self.drafts.run_draft(self.drafts.payload(""), self.reply({"text": "Synthetic back wall", "quantity": 4,
                                                                                    "unit": "nos"}))
        line = self.note_line(result)
        self.assertEqual((float(line["quantity"]), line["unit"]), (4, "nos"))
        self.assertTrue(webapp.basis_line_allows_quote_output({**line, "tag": "Include"}))

    def test_contract_carries_the_note_mark_and_accepts_replies_without_it(self):
        schema = contracts.DRAFT_SYNTHESIS.text_format()["format"]["schema"]
        line = schema["properties"]["quote_basis_sections"]["items"]["properties"]["lines"]["items"]
        self.assertEqual(line["properties"]["note"]["type"], ["boolean", "null"])
        self.assertIn("note", line["required"])
        older = {"id": "a", "tag": "Confirm", "text": "Synthetic", "confidence_pct": 50, "quantity": 1, "unit": "nos",
                 "quantity_estimated": None, "pricing_keyword": None}
        field = dict(dict(contracts.DRAFT_SYNTHESIS.root.fields)["quote_basis_sections"].item.fields)["lines"].item
        missing = []
        field.inspect(older, "", missing)
        self.assertEqual(missing, [])
        self.assertTrue(contracts.DRAFT_SYNTHESIS.admit({**booth_reply(), "quote_basis_sections": [
            {"id": "s", "title": "S", "lines": [older]}]}))


def booth_reply():
    return {"project": {"booth_width": 6, "booth_depth": 6}, "quote_basis_sections": [], "line_items": [],
            "analysis_findings": []}


class SizelessPhysicalLineDefaultTest(unittest.TestCase):
    """T5: a physical line the AI and the re-ask left without a size gets 1 nos with the Est. mark."""

    setUp = booth.BoothProfileLineTest.setUp
    reply = booth.BoothProfileLineTest.reply

    def test_the_booth_size_rule_falls_back_to_one_nos(self):
        parsed = self.reply({"text": "Synthetic hanging banner", "quantity": None, "unit": None}, linked=False)
        with mock.patch.object(webapp, "raw_draft_catalog_entries", return_value={}):
            webapp.complete_predicted_quantities(parsed, {}, None)
        line = parsed["quote_basis_sections"][0]["lines"][-1]
        self.assertEqual((line["quantity"], line["unit"]), (1, "nos"))
        self.assertEqual(line["quantity_estimate"], {"quantity": 1, "unit": "nos"})
        [row] = [row for row in parsed["line_items"] if row["source_basis_line_id"] == "extra-0"]
        self.assertEqual((row["quantity"], row["unit"]), (1, "nos"))

    def test_a_note_is_never_sized_by_the_rule(self):
        parsed = self.reply({"text": CONFIRM_NOTE_TEXT, "quantity": None, "unit": None, "note": True}, linked=False)
        with mock.patch.object(webapp, "raw_draft_catalog_entries", return_value={}):
            webapp.complete_predicted_quantities(parsed, {}, None)
        line = parsed["quote_basis_sections"][0]["lines"][-1]
        self.assertIs(line["note"], True)
        self.assertNotIn("quantity", line)
        self.assertFalse(any(row["source_basis_line_id"] == "extra-0" for row in parsed["line_items"]))


def run_harness(test, data):
    node = existing.require_node(test)
    completed = subprocess.run([node, "tests/billable_row_size_harness.cjs"], input=json.dumps(data),
                               cwd=str(existing.ROOT), text=True, capture_output=True, check=False)
    test.assertEqual(completed.returncode, 0, completed.stderr)
    return json.loads(completed.stdout)


def deferred_row(index):
    return {"description": f"Synthetic custom item {index}", "quantity": 1, "unit": "nos", "price_mode": "Priced",
            "pricing_keyword": "", "unit_price_override": "", "deferred_pricing": "a" * 64,
            "pricing_authority": {"variant": "none"}}


PRICED_ROW = {"description": "Synthetic carpet", "quantity": 12, "unit": "sqm", "price_mode": "Priced",
              "pricing_keyword": "syn-carpet", "unit_price_override": "",
              "pricing_authority": {"variant": "catalog", "catalog_item_id": "syn-carpet", "price": 10}}


class OutputSizeAndTotalTextTest(unittest.TestCase):
    """T6, T8 and the note rule in the Quote Basis's own copy (app.js)."""

    def test_output_rows_built_from_quote_basis_default_to_one_nos(self):
        result = run_harness(self, {
            "output_rows": [
                {"id": "a", "tag": "Include", "text": "Synthetic stool"},
                {"id": "b", "tag": "Include", "text": "Synthetic stool", "quantity": "", "unit": ""},
                {"id": "c", "tag": "Include", "text": "Synthetic stool", "quantity": 0, "unit": "sets"},
                {"id": "d", "tag": "Include", "text": "Synthetic stool", "quantity": 3, "unit": ""},
                {"id": "e", "tag": "Include", "text": "Synthetic carpet", "quantity": 12, "unit": "sqm"},
            ],
            "lines": [], "summaries": [],
        })
        self.assertEqual(result["output_rows"], [
            {"quantity": 1, "unit": "nos"}, {"quantity": 1, "unit": "nos"}, {"quantity": 1, "unit": "sets"},
            {"quantity": 3, "unit": "nos"}, {"quantity": 12, "unit": "sqm"},
        ])

    def test_quote_basis_keeps_an_unsized_note_out_of_output(self):
        lines = [
            {"tag": "Include", "text": NOTE_TEXT, "note": True},
            {"tag": "Include", "text": NOTE_TEXT, "note": True, "quantity": 2, "unit": "nos"},
            {"tag": "Include", "text": "Synthetic stool"},
            {"tag": "Include", "text": NOTE_TEXT, "note": True, "quantity": 2},
        ]
        result = run_harness(self, {"output_rows": [], "lines": lines, "summaries": []})
        self.assertEqual(result["allows_output"], [False, True, True, False])
        # Confirm neither fills a size into a note nor waits on one.
        self.assertEqual(result["needs_quantity"], [False, False, True, False])

    def test_the_total_says_how_many_lines_are_priced_later(self):
        result = run_harness(self, {"output_rows": [], "lines": [], "summaries": [
            [PRICED_ROW, deferred_row(1), deferred_row(2)],
            [PRICED_ROW, deferred_row(1)],
            [PRICED_ROW],
        ]})
        self.assertEqual(result["total_labels"], [
            "Total excl. 2 lines", "Total excl. 1 line", "Total"])


if __name__ == "__main__":
    unittest.main()
