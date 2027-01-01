"""#334 row 5 (slice R3): every billable Output row has a quantity and unit, and notes stay out of Output.

Owner answers INT-SQAG-202612130012: Q4 (a) a billable row with no size defaults to 1 nos (the API keeps
unknown sizes null); Q6 (a) the existing total area may say "excludes N lines priced later" when Output
has deferred rows. A note is a contract flag the AI sets (`note`), never a list of words, and a size in a note's words is only words.

Synthetic data only. The fake AI reply runs through the real Responses transport, the draft contract,
sizing, normalisation and finalisation; no network and no paid calls.
"""
import copy
import json
import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import test_ai_basis_chat_stress as re_route
from tests import test_booth_profile_lines as booth
from tests import test_known_details as known
from tests import test_webapp as existing
from webapp import ai_response_contracts as contracts

webapp = existing.webapp

NOTE_TEXT = "Provisional footprint 6m x 3m"
CONFIRM_NOTE_TEXT = "Floor construction to be confirmed"
# A note has no size fields, so a size the AI read stays in its words, often at their start.
LEADING_SIZE_NOTE_TEXT = "36 sqm floor area assumed, to be confirmed"
LEADING_SIZE_NOTE_TEXTS = (
    LEADING_SIZE_NOTE_TEXT,
    "18 sqm provisional storage footprint, to be confirmed",
    "2 nos power points assumed by organiser",
    "1 lot rigging is by organiser",
)


# The other ways a note's words can hold a size that a reader of rows takes for its quantity.
OTHER_SIZE_NOTE_TEXTS = (
    "36 m\u00b2 floor area assumed",
    "1,200 sqm hall area assumed",
    "0 nos power points assumed by organiser",
    "2 nos 3 sets of power points assumed",
    "[ Synthetic plinth ] - 36 sqm assumed",
    "[ 36 sqm plinth ]",
)

# One table for both readers of a leading size, the server's and the page's: the words, then what is read.
LEADING_SIZES = (
    ("36 sqm carpet", ("carpet", 36, "sqm")),
    ("36 SQM carpet", ("carpet", 36, "sqm")),
    ("36 m2 carpet", ("carpet", 36, "sqm")),
    ("36 m^2 carpet", ("carpet", 36, "sqm")),
    ("36 m\u00b2 carpet", ("carpet", 36, "sqm")),
    ("36 M\u00b2 carpet", ("carpet", 36, "sqm")),
    ("36 m \u00b2 carpet", ("carpet", 36, "sqm")),
    ("36\u00a0m\u00b2 carpet", ("carpet", 36, "sqm")),
    ("36 m\u00b2: carpet", ("carpet", 36, "sqm")),
    ("36 m\u00b2, carpet", ("carpet", 36, "sqm")),
    ("36 m\u00b2 of carpet", ("carpet", 36, "sqm")),
    ("36 sq m carpet", ("carpet", 36, "sqm")),
    ("36 sq.m. carpet", ("carpet", 36, "sqm")),
    ("1,200.5 sqm carpet", ("carpet", 1200.5, "sqm")),
    ("6 m length of truss", ("truss", 6, "m length")),
    ("6 m run truss", ("truss", 6, "m length")),
    ("2 nos. stools", ("stools", 2, "nos")),
    ("2 no. stools", ("stools", 2, "nos")),
    ("2 pcs stools", ("stools", 2, "nos")),
    ("2 pieces of fabric", ("fabric", 2, "nos")),
    ("2 units - stools", ("stools", 2, "nos")),
    ("1 lot rigging", ("rigging", 1, "lot")),
    ("3 sets of lights", ("lights", 3, "set")),
    ("3 each stools", ("stools", 3, "each")),
    ("3 ea stools", ("stools", 3, "each")),
    ("2 nos 3 sets of lights", ("3 sets of lights", 2, "nos")),
    # No size to read: no space before the unit, a length, nothing after it, zero, or not at the start.
    ("36m\u00b2 carpet", None),
    ("36sqm carpet", None),
    ("3 m high wall", None),
    ("6m x 3m wall", None),
    ("36 sqm", None),
    ("36 m\u00b2", None),
    ("0 nos stools", None),
    ("-2 nos stools", None),
    ("36 sqms carpet", None),
    ("Carpet 36 m\u00b2", None),
    ("[ 36 sqm carpet ]", None),
    ("\uff13\uff16 sqm carpet", None),
)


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


def billed_from_the_page(test, line, **size):
    """The sizes in the final brief of the row the page builds and sends once staff accept the line."""
    accepted = {**line, "tag": "Custom", "custom_pricing": True, "custom_confirmed": True, **size}
    [read] = run_harness(test, {"output_rows": [], "lines": [], "summaries": [], "read_lines": [accepted]})["read_lines"]
    test.assertEqual(read["allows_output"], bool(read["sent_row"]))
    if not read["sent_row"]:
        return []
    row = {"source_basis_line_id": line["id"], "section": "Flooring", "pricing_keyword": "", "price_mode": "Priced",
           "unit_price_override": "10", **read["sent_row"]}
    sections = [{"id": "flooring", "title": "Flooring", "lines": [accepted]}]
    final = webapp.normalize_line_items_for_final_brief({
        **existing.valid_payload(), "quote_basis_sections": sections, "line_items": [row]})
    return [(row["quantity"], row["unit"]) for row in final]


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

    def test_a_note_whose_words_start_with_a_size_keeps_them_and_is_never_billed(self):
        for text in (*LEADING_SIZE_NOTE_TEXTS, *OTHER_SIZE_NOTE_TEXTS):
            with self.subTest(text=text):
                result = self.note_draft(text)
                line = self.note_line(result)
                self.assertEqual((line["text"], line.get("quantity"), line.get("unit")), (text, None, None))
                self.assertFalse(any(row.get("source_basis_line_id") == "extra-0" for row in result["line_items"]))
                self.assertEqual(self.quote_rows_once_staff_accept(result), [])
                # Saved and read again (reopen, autosave), it is still the same note.
                self.assertEqual(webapp.normalize_basis_lines(copy.deepcopy(line)), [line])

    def note_draft(self, text):
        reply = self.reply({"text": text, "note": True, "quantity": None, "unit": None}, linked=False)
        result, _prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
        self.assertEqual(result["status"], "drafted", result.get("errors"))
        return result

    def test_the_size_staff_type_on_a_note_is_the_one_billed_by_every_route(self):
        # Confirm and the final brief on the server's own rows, then the final brief on the row the page sends.
        for text in (*LEADING_SIZE_NOTE_TEXTS, *OTHER_SIZE_NOTE_TEXTS):
            for quantity, unit in ((40, "sqm"), (2, "nos")):
                with self.subTest(text=text, typed=(quantity, unit)):
                    result = self.note_draft(text)
                    typed = {"quantity": quantity, "unit": unit}
                    server_rows = self.quote_rows_once_staff_accept(result, **typed)
                    self.assertEqual([row[1:] for row in server_rows], [(quantity, unit)])
                    self.assertEqual(billed_from_the_page(self, self.note_line(result), **typed), [(quantity, unit)])

    def test_the_page_sends_the_staff_size_of_a_note_matched_to_the_catalogue(self):
        # With a match the row takes the words in a leading bracket, and those can start with a size too.
        lines = [{"id": "n1", "tag": "Include", "note": True, "text": text, "quantity": 40, "unit": "sqm",
                  "pricing_keyword": known.CARPET} for text in (*LEADING_SIZE_NOTE_TEXTS, *OTHER_SIZE_NOTE_TEXTS)]
        read = run_harness(self, {"output_rows": [], "lines": [], "summaries": [], "read_lines": lines})["read_lines"]
        for line, page in zip(lines, read, strict=True):
            with self.subTest(text=line["text"]):
                self.assertEqual((page["sent_row"]["quantity"], page["sent_row"]["unit"]), (40, "sqm"))

    def test_a_size_in_the_words_of_a_notes_own_row_never_blocks_the_draft(self):
        # The AI may still write a row for a note, linked by any of its identity fields or by its words only.
        text = "1,200 sqm hall area assumed"
        for link in ("source_basis_line_id", "id", "source_line_item_id", None):
            with self.subTest(link=link):
                reply = self.reply({"text": text, "note": True, "quantity": None, "unit": None}, linked=False)
                row = {"section": "Flooring", "description": text, "quantity": 30, "unit": "sqm"}
                reply["line_items"].append({**row, link: "extra-0"} if link else row)
                result, _prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
                self.assertEqual(result["status"], "drafted", result.get("errors"))
                self.assertEqual(self.note_line(result)["text"], text)
                self.assertFalse(any("hall area" in row["description"] for row in result["line_items"]))

    def test_a_matched_line_marked_as_a_note_still_refuses_a_second_size_in_its_words(self):
        # Control: a catalogue match makes it a quote line, so its words and fields must still agree.
        reply = self.reply({"text": "36 sqm synthetic carpet", "note": True, "quantity": 30, "pricing_keyword": known.CARPET},
                           linked=False)
        with self.assertRaises(webapp.AIModelOutputError) as refused:
            webapp.admit_provider_quote_draft(reply, require_confidence=True)
        self.assertEqual(refused.exception.diagnostics["response_contract_reason"], "quantity_conflict")

    def unlinked_row_draft(self, text, *more_lines, row_words=None, row_match=""):
        """A draft whose AI reply has a row for a note but left out the link to it."""
        reply = self.reply({"text": text, "note": True, "quantity": None, "unit": None}, *more_lines, linked=False)
        reply["line_items"].append({"source_basis_line_id": "", "section": "Flooring", "description": row_words or text,
                                    "quantity": 36, "unit": "sqm", "pricing_keyword": row_match})
        result, _prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
        self.assertEqual(result["status"], "drafted")
        self.assertEqual(self.note_line(result)["text"], text)
        return result

    def test_an_unlinked_row_the_ai_wrote_for_a_note_is_dropped(self):
        for text in (LEADING_SIZE_NOTE_TEXT, NOTE_TEXT):
            with self.subTest(text=text):
                rows = self.unlinked_row_draft(text)["line_items"]
                self.assertEqual([row["source_basis_line_id"] for row in rows], ["carpet", "graphic"])

    def test_an_unlinked_row_without_the_size_in_the_notes_words_is_dropped(self):
        # The AI wrote the row with the note's words but moved their size into the row's fields.
        for text, words in ((LEADING_SIZE_NOTE_TEXT, "floor area assumed, to be confirmed"),
                            ("2 nos 3 sets of power points assumed", "power points assumed")):
            with self.subTest(text=text):
                rows = self.unlinked_row_draft(text, row_words=words)["line_items"]
                self.assertEqual([row["source_basis_line_id"] for row in rows], ["carpet", "graphic"])

    def test_a_quote_line_with_a_notes_words_without_their_size_keeps_its_row(self):
        # Control: a quote line has those very words, so the row is that line's and never the note's.
        words = "floor area assumed, to be confirmed"
        rows = self.unlinked_row_draft(LEADING_SIZE_NOTE_TEXT, {"text": words, "quantity": 36, "unit": "sqm"},
                                       row_words=words)["line_items"]
        self.assertEqual([row["source_basis_line_id"] for row in rows], ["carpet", "graphic", "extra-1"])
        # Matched to the catalogue, that row would otherwise make the note a quote line, billed as soon as staff accept it.
        result = self.unlinked_row_draft(LEADING_SIZE_NOTE_TEXT, {"text": words, "quantity": 36, "unit": "sqm", "pricing_keyword": known.CARPET},
                                         row_words=words, row_match=known.CARPET)
        self.assertIs(self.note_line(result).get("note"), True)
        self.assertFalse(any(row["source_basis_line_id"] == "extra-0" for row in result["line_items"]))

    def test_a_quote_line_with_a_notes_words_keeps_its_row(self):
        # Control: dropping the note's unlinked row never costs an unmarked line of the same words its own row.
        rows = self.unlinked_row_draft(NOTE_TEXT, {"text": NOTE_TEXT, "quantity": 36, "unit": "sqm"})["line_items"]
        self.assertEqual([row["source_basis_line_id"] for row in rows], ["carpet", "graphic", "extra-1"])

    def quote_rows_once_staff_accept(self, result, **size):
        """The note's rows in the quote once staff accept every line, with the size they typed on the note."""
        sections = copy.deepcopy(result["quote_basis_sections"])
        for section in sections:
            for line in section["lines"]:
                line.update({"tag": "Custom", "custom_pricing": True, "custom_confirmed": True, **size}
                            if line.get("id") == "extra-0" else {"tag": "Include"})
        payload = {**self.drafts.payload(""), "quote_basis_sections": sections, "line_items": copy.deepcopy(result["line_items"])}
        # Confirm builds the rows; the final brief reads them again, so the size must hold there too.
        confirmed = webapp.normalize_line_items_for_quote_basis_review(payload)
        final = webapp.normalize_line_items_for_final_brief({**payload, "line_items": copy.deepcopy(confirmed)})
        self.assertEqual(sum(row.get("source_basis_line_id") != "extra-0" for row in confirmed), 2)
        sizes = [[(row["description"], row["quantity"], row["unit"]) for row in rows
                  if row.get("source_basis_line_id") == "extra-0"] for rows in (confirmed, final)]
        self.assertEqual(sizes[0], sizes[1])
        return sizes[0]

    def test_a_note_never_reaches_the_quote_after_staff_include_it(self):
        reply = self.reply({"text": LEADING_SIZE_NOTE_TEXT, "note": True, "quantity": None, "unit": None}, linked=False)
        result, _prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
        self.assertEqual(self.quote_rows_once_staff_accept(result), [])
        # Control: the size staff type, not the one in the words, makes it one row of that size.
        self.assertEqual(self.quote_rows_once_staff_accept(result, quantity=2, unit="nos"),
                         [("floor area assumed, to be confirmed", 2, "nos")])

    def test_a_note_staff_size_by_hand_becomes_a_quote_line(self):
        # Control: a size staff set makes the note a real row; the mark alone never removes it.
        [line] = webapp.normalize_basis_lines({"id": "n1", "tag": "Include", "text": NOTE_TEXT, "note": True,
                                               "quantity": 2, "unit": "nos"})
        self.assertIs(line["note"], True)
        self.assertTrue(webapp.basis_line_allows_quote_output(line))
        for unsized in ({"quantity": "", "unit": ""}, {"quantity": 0, "unit": "nos"}):
            with self.subTest(unsized=unsized):
                self.assertFalse(webapp.basis_line_allows_quote_output({**line, **unsized}))
        # A quantity with no unit is still staff's quantity: the line is never left out of the quote without a word.
        self.assertTrue(webapp.basis_line_allows_quote_output({**line, "unit": ""}))
        # The size in the words never replaces the one staff typed.
        [line] = webapp.normalize_basis_lines({"id": "n1", "tag": "Include", "text": LEADING_SIZE_NOTE_TEXT, "note": True,
                                               "quantity": 2, "unit": "nos"})
        self.assertEqual((line["text"], float(line["quantity"]), line["unit"]), (LEADING_SIZE_NOTE_TEXT, 2, "nos"))
        self.assertTrue(webapp.basis_line_allows_quote_output(line))

    def test_an_unmarked_line_still_gives_its_leading_size_to_its_fields(self):
        # Control: only the note mark keeps a size in the words.
        [line] = webapp.normalize_basis_lines({"id": "p1", "tag": "Include", "text": "36 sqm synthetic carpet"})
        self.assertEqual((line["text"], float(line["quantity"]), line["unit"]), ("synthetic carpet", 36, "sqm"))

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


class ReviseNoteTest(re_route.ReviseRouteFixture, unittest.TestCase):
    """Re on a note: the real job with a synthetic reply, the page's own Apply row, then the final brief."""

    def re_job(self, line, message, text, *, after="", raw_reply=None, **reply):
        sections = [{"id": "flooring", "title": "Flooring", "lines": [copy.deepcopy(line)]}]
        payload = {**existing.valid_payload(), "quote_basis_sections": sections,
                   "quote_basis": webapp.quote_basis_from_sections(sections),
                   "basis_chat": {"question": message, "scope": "line", "field": "flooring", "line_index": 0,
                                  "line": f"{line['tag']}: {line['text']}", "quantity": line.get("quantity"),
                                  "unit": line.get("unit")}}
        if after:
            payload["basis_chat"]["continues_job_id"] = after
        job, bodies, _claims, logs = self.run_job(payload, [raw_reply or re_route.proposal_reply(text, **reply)])
        self.assertEqual(len(bodies), 1)
        return job, logs

    def revise(self, line, message, text, **reply):
        job, logs = self.re_job(line, message, text, **reply)
        self.assertEqual(job["result"]["type"], "proposal", [details for event, details in logs if event == "basis_chat_failed"])
        return job["result"]["proposal"]["quote_basis_sections"][0]["lines"][0]

    def assert_refused(self, line, message, text, rule="note_size_unconfirmed", *, meant=None, **reply):
        """Re asks again and proposes nothing, so nothing on the line changes. `meant`: the words it asks about."""
        job, logs = self.re_job(line, message, text, **reply)
        said = job["result"].get("question", "")
        words = meant or re.findall(r"what you meant by (.+)\? If you want", said)[:1]
        says = words and (f"Sorry, I did not understand that. Could you please explain what you meant by {''.join(words)}? "
                          'If you want a new quantity, just tell me like this: "make it 12".')
        self.assert_re_asks_again(job, logs, rule, says or None)
        return job

    @staticmethod
    def drafted(text, **size):
        """The line the server returns for a note the AI drafted, with the size staff typed on it, if any."""
        [line] = webapp.normalize_basis_lines({"id": "n1", "tag": "Confirm", "text": text, "note": True, "confidence": 60})
        return {**line, **size}

    def test_re_on_a_note_takes_a_size_only_from_the_replys_own_fields(self):
        assumed, provisional = "36 sqm floor area assumed", "36 sqm floor area provisional"
        square, hall = "36 m\u00b2 floor area", "1,200 sqm hall area"
        reword, two = "say provisional instead of assumed", {"quantity": 2, "unit": "nos"}
        cases = {
            # name: (note, typed size, message, reply, size after Re)
            "wording only": (assumed, {}, reword, {"text": provisional}, None),
            "include only": (assumed, {}, "include this line", {"text": assumed, "tag": "Include"}, None),
            "wording only, staff typed 2 nos": (assumed, two, reword, {"text": provisional}, (2, "nos")),
            "make it 3, staff typed 2 nos": (assumed, two, "make it 3", {"text": assumed, "quantity": 3}, (3, "nos")),
            "a size given in the fields": (assumed, {}, "quote it as 40 sqm", {"text": assumed, "quantity": 40, "unit": "sqm"},
                                           (40, "sqm")),
            # New words alone stay words: the note is not billed until a size is typed or given in the fields.
            "a size given only in the words": (assumed, {}, "change it to 40 sqm", {"text": "40 sqm floor area assumed"}, None),
            "superscript unit": (f"{square} assumed", {"quantity": 40, "unit": "sqm"}, reword,
                                 {"text": f"{square} provisional"}, (40, "sqm")),
            "thousands": (f"{hall} assumed", {}, reword, {"text": f"{hall} provisional"}, None),
            # The AI moves the size in the words into its fields, though staff only asked for other words.
            "wording only, the AI sizes it": (assumed, {}, reword, {"text": "floor area provisional", "quantity": 36, "unit": "sqm"}, None),
            "wording only, the AI sizes it and keeps the words": (assumed, {}, reword,
                                                                  {"text": provisional, "quantity": 36, "unit": "sqm"}, None),
            "wording only, staff typed 2 nos, the AI sizes it": (assumed, two, reword,
                                                                 {"text": provisional, "quantity": 36, "unit": "sqm"}, (2, "nos")),
            # A count with no unit on a note with none is a number of items.
            "make it 3, no size yet": (assumed, {}, "make it 3", {"text": assumed, "quantity": 3}, (3, "nos")),
        }
        for name, (note, typed, message, reply, size) in cases.items():
            with self.subTest(case=name):
                before = self.drafted(note, **typed)
                line = self.revise(before, message, **reply)
                self.assertEqual((line["text"], line["note"]), (reply["text"], True))
                self.assertEqual((line.get("quantity"), line.get("unit")), size or (None, None))
                self.assertEqual(billed_from_the_page(self, line), [size] if size else [])
                if size and typed:
                    # A row staff already had in Output takes the same size and words when Re is applied.
                    row = {"description": "floor area assumed", **typed, "source_basis_line_id": "n1", "section": "Flooring",
                           "price_mode": "Priced", "pricing_keyword": ""}
                    [applied] = run_harness(self, {"output_rows": [], "lines": [], "summaries": [], "revisions": [
                        {"row": row, "before": before, "line": line}]})["revised_rows"]
                    words = "floor area assumed" if reply["text"] == assumed else "floor area provisional"
                    self.assertEqual(applied, {"description": words, "quantity": size[0], "unit": size[1]})

    def test_re_on_a_sized_note_bills_the_size_staff_asked_for(self):
        # The reply reads the message right; the size after Re and on the quote is that one, never part of it.
        assumed, panels = "36 sqm floor area assumed", "Access panels to be reviewed"
        count, area = {"quantity": 3, "unit": "nos"}, {"quantity": 40, "unit": "sqm"}
        for before, typed, message, quantity, unit in (
                (assumed, count, "make it 40 sqm", 40, "sqm"),
                (assumed, count, "make it 40sqm please", 40, "sqm"),
                (assumed, count, "make it 40 square metres", 40, "sqm"),
                (assumed, count, "make it 40 sq metres", 40, "sqm"),
                (assumed, count, "make it 1,200 sq. m", 1200, "sqm"),
                (panels, count, "make it 12 metres", 12, "m"),
                (panels, count, "make it 12 metres run", 12, "m run"),
                (panels, count, "make it 1 set", 1, "sets"),
                (panels, count, "make it 3 sets", 3, "sets"),
                (panels, count, "make it 2 lots", 2, "lot"),
                (panels, area, "make it 1 piece", 1, "nos"),
                (panels, area, "make it 5 panels", 5, "nos"),
                (assumed, {"quantity": 36, "unit": "nos"}, "this should be in square metres", 36, "sqm"),
                (assumed, {"quantity": 36, "unit": "nos"}, "make it 36 sqm", 36, "sqm")):
            with self.subTest(typed=typed, message=message):
                line = self.revise(self.drafted(before, **typed), message, before, quantity=quantity, unit=unit)
                self.assertEqual((line["text"], line["quantity"], line["unit"]), (before, quantity, unit))
                self.assertEqual(billed_from_the_page(self, line), [(quantity, unit)])

    def test_a_size_and_new_words_together_on_a_sized_note(self):
        line = self.revise(self.drafted(NOTE_TEXT, quantity=3, unit="nos"), "make it 2 sets and call it service panels",
                           "Service panels", quantity=2, unit="sets")
        self.assertEqual((line["text"], line["quantity"], line["unit"]), ("Service panels", 2, "sets"))

    def test_a_reply_that_repeats_a_sized_notes_own_size_keeps_it(self):
        panels, count = "Access panels to be reviewed", {"quantity": 3, "unit": "nos"}
        for message, text in (("make the 3 panels white", "White access panels to be reviewed"),
                              ("say it needs 3 sets of hinges each", "Access panels, 3 sets of hinges each"),
                              ("say they are 36 mm thick", "Access panels, 36 mm thick")):
            with self.subTest(message=message):
                line = self.revise(self.drafted(panels, **count), message, text, **count)
                self.assertEqual((line["text"], line["quantity"], line["unit"]), (text, 3, "nos"))
        # Staff asked for sets and the reply says nos again: not the size asked for, so nothing changes.
        self.assert_refused(self.drafted(panels, **count), "make it 3 sets and white", "White access panels", **count)

    def test_the_first_size_on_a_note(self):
        assumed = "36 sqm floor area assumed"
        for message, text, reply in (
                ("quote 40 square metres", assumed, {"quantity": 40, "unit": "sqm"}),
                # The AI is asked for the words without their size, so it may leave the old one out.
                ("quote 40 sqm", "floor area assumed", {"quantity": 40, "unit": "sqm"}),
                ("quote 5 panels", assumed, {"quantity": 5, "unit": "nos"}),
                ("include it as 2 sets", assumed, {"quantity": 2, "unit": "sets", "tag": "Include"}),
                # The size its words already hold counts once staff write it out and ask for nothing else.
                ("the 36 sqm is confirmed, quote it", assumed, {"quantity": 36, "unit": "sqm"})):
            with self.subTest(message=message):
                line = self.revise(self.drafted(assumed), message, text, **reply)
                self.assertEqual((line["text"], line["quantity"], line["unit"]), (text, reply["quantity"], reply["unit"]))
                self.assertEqual(billed_from_the_page(self, line), [(reply["quantity"], reply["unit"])])

    def test_the_size_staff_gave_in_an_earlier_message_counts(self):
        note = self.drafted(NOTE_TEXT)
        asked, _logs = self.re_job(note, "make it 40", "", raw_reply=re_route.revise_line_reply(
            "clarification", question="40 of which unit?"))
        line = self.revise(note, "square metres", NOTE_TEXT, after=asked["job_id"], quantity=40, unit="sqm")
        self.assertEqual((line["quantity"], line["unit"]), (40, "sqm"))

    def test_re_that_only_changes_words_never_sizes_a_note(self):
        # The AI moves the size out of the note's words into its fields, though staff only asked for other words.
        assumed, size = "36 sqm floor area assumed", {"quantity": 36, "unit": "sqm"}
        for typed in ({}, {"quantity": 2, "unit": "nos"}, {"quantity": 36, "unit": "nos"}):
            for message, text in (
                    ("say provisional instead of assumed", "floor area provisional"),
                    ("mention the booth is 6m x 6m", "floor area of the 6m x 6m booth assumed"),
                    ("mention the booth is 6m x 6m", f"{assumed}, booth 6m x 6m"),
                    ("say the floor is 36 mm thick", "floor area, 36 mm thick, assumed")):
                with self.subTest(typed=typed, message=message, text=text):
                    line = self.revise(self.drafted(assumed, **typed), message, text, **size)
                    self.assertEqual((line["text"], line.get("quantity"), line.get("unit")),
                                     (text, typed.get("quantity"), typed.get("unit")))
                    self.assertEqual(billed_from_the_page(self, line), [tuple(typed.values())] if typed else [])

    def test_a_size_on_a_note_the_message_does_not_settle_changes_nothing(self):
        assumed, panels = "36 sqm floor area assumed", "Access panels to be reviewed"
        none, count, floor = {}, {"quantity": 3, "unit": "nos"}, {"quantity": 36, "unit": "sqm"}
        for why, before, typed, message, text, reply in (
                ("a count in words", panels, count, "make it one lot", panels, {"quantity": 1, "unit": "lot"}),
                ("a count in words and a new name", panels, none, "make it three and call them service panels",
                 "Service panels to be reviewed", {"quantity": 3, "unit": "nos"}),
                ("the reply has another unit", panels, count, "make it 40 sqm", panels, {"quantity": 40, "unit": "nos"}),
                ("the reply has another unit, typed with a dot", panels, count, "make it 40 sq. m", panels, {"quantity": 40, "unit": "nos"}),
                ("the reply leaves the unit out", panels, count, "make it 40 sqm", panels, {"quantity": 40}),
                ("a unit staff did not name", panels, count, "bill it by area", panels, {"unit": "sqm"}),
                ("two sizes are not an area to bill", assumed, none, "quote it as 6m x 5m", f"{assumed}, 6m x 5m",
                 {"quantity": 30, "unit": "sqm"}),
                # The number went into the new words: wording or a size to bill, the message cannot say which.
                ("a new size in the words", assumed, none, "say the hall is 40 sqm", f"{assumed}, hall 40 sqm",
                 {"quantity": 40, "unit": "sqm"}),
                ("a new size in a sized note's words", assumed, count, "say the hall is 40 sqm", f"{assumed}, hall 40 sqm",
                 {"quantity": 40, "unit": "sqm"}),
                ("a thickness in a sized note's words", panels, count, "say they are 36 mm thick", "Access panels, 36 mm thick",
                 {"quantity": 36, "unit": "nos"}),
                ("new words and the first size at once", assumed, none, "say the hall is 40 sqm", "hall floor area assumed",
                 {"quantity": 40, "unit": "sqm"}),
                # Staff name the size the words hold, to change those words.
                ("the words' own size, reworded", assumed, none, "say the 36 sqm is provisional", "floor area provisional", floor),
                ("the words' own size, reworded and kept", assumed, count, "say the 36 sqm is provisional",
                 "36 sqm floor area provisional", floor),
                ("the words' own size, taken out", assumed, none, "take the 36 sqm out of the words", "floor area assumed", floor),
                ("the words' own size, to name the line", assumed, none, "include the 36 sqm line", assumed, {**floor, "tag": "Include"})):
            with self.subTest(why=why):
                self.assert_refused(self.drafted(before, **typed), message, text, **reply)

    def test_a_reply_never_leaves_out_a_part_of_the_size_staff_asked_for(self):
        assumed, panels, service = "36 sqm floor area assumed", "Access panels to be reviewed", "Service panels"
        none, count, area = {}, {"quantity": 3, "unit": "nos"}, {"quantity": 40, "unit": "sqm"}
        for why, before, typed, message, text, reply in (
                ("the unit without its number", panels, count, "make it 40 sqm", panels, {"unit": "sqm"}),
                ("the unit on the old number", panels, count, "make it 40 sqm", panels, {"quantity": 3, "unit": "sqm"}),
                ("another unit without its number", panels, area, "make it 2 sets", panels, {"unit": "sets"}),
                ("the number apart from its unit", panels, count, "make it 40, in sqm", panels, {"unit": "sqm"}),
                ("the number in words", panels, count, "make it forty sqm", panels, {"unit": "sqm"}),
                ("a unit in the words only", panels, area, "mention 3 sets of hinges", "Access panels, 3 sets of hinges", {"unit": "sets"}),
                ("a unit in the words only, in words", panels, count, "mention three sets of hinges",
                 "Access panels, three sets of hinges, 2 nos", {"unit": "lot"}),
                ("a unit staff did not ask for", panels, area, "not sqm or sets, use nos", panels, {"unit": "sets"}),
                ("a verb is no unit", panels, count, "set the unit to sqm", panels, {"unit": "sets"}),
                ("square metres are no metres", panels, count, "the unit is square metres", panels, {"unit": "m"}),
                ("new words without the size", panels, count, "make it 40 sqm and call them service panels", service, {}),
                ("new words with the old size", panels, count, "make it forty sqm and call them service panels", service, count),
                ("new words without the first size", panels, none, "make it three and call them service panels", service, {}),
                ("the size in the words only", assumed, count, "make it 40 sqm", "40 sqm floor area assumed", {}),
                ("a tick without the size", panels, none, "include it as 2 sets", panels, {"tag": "Include"}),
                ("the words' own size, in words", assumed, none, "quote thirty-six sqm and call it provisional",
                 "36 sqm floor area provisional", {"quantity": 36, "unit": "sqm"})):
            with self.subTest(why=why):
                self.assert_refused(self.drafted(before, **typed), message, text, **reply)

    def test_new_words_and_a_new_unit_alone_are_taken(self):
        assumed, panels = "36 sqm floor area assumed", "Access panels to be reviewed"
        none, count, area = {}, {"quantity": 3, "unit": "nos"}, {"quantity": 40, "unit": "nos"}
        for before, typed, message, text, reply, size in (
                # A unit staff name without a number goes with the size the note has.
                (panels, area, "unit should be metres", panels, {"unit": "m"}, (40, "m")),
                (panels, area, "unit should be metres", panels, {"quantity": 40, "unit": "metres"}, (40, "m")),
                (panels, area, "unit should be rolls", panels, {"unit": "rolls"}, (40, "rolls")),
                (panels, area, "wrong unit, sqm", panels, {"unit": "sqm"}, (40, "sqm")),
                (panels, area, "set it to sqm", panels, {"unit": "sqm"}, (40, "sqm")),
                (panels, area, "bill the 40 as sets", panels, {"unit": "sets"}, (40, "sets")),
                # A number that is on the line, before or after, is wording.
                (panels, count, "the three panels are white", "White access panels", {}, (3, "nos")),
                (panels, count, "mention three sets of hinges", "Access panels, 3 sets of hinges", {}, (3, "nos")),
                (assumed, none, "say the 36 sqm is provisional", "36 sqm floor area provisional", {}, None),
                (assumed, none, "say the hall is one hundred and twenty sqm", f"{assumed}, hall one hundred and twenty sqm", {}, None),
                (panels, none, "this one is for hall 2", "Access panels, hall 2", {}, None),
                # A line staff take out bills nothing, whatever number they give as the reason.
                (panels, count, "exclude it, we have 5 already", panels, {"tag": "Exclude"}, (3, "nos"))):
            with self.subTest(message=message, reply=reply):
                line = self.revise(self.drafted(before, **typed), message, text, **reply)
                self.assertEqual((line["text"], line.get("quantity"), line.get("unit")), (text, *(size or (None, None))))
                if reply.get("tag") == "Exclude":
                    self.assertEqual(line["tag"], "Exclude")
                else:
                    self.assertEqual(billed_from_the_page(self, line), [size] if size else [])

    def test_a_number_that_only_words_the_note_is_no_size(self):
        """A time of day, and the sentences the wording is split into (#334 row 46)."""
        panels, split, late = "Access panels to be reviewed", "Access panels. To be reviewed.", "Access panels, from 10 pm"
        none, count = {}, {"quantity": 3, "unit": "nos"}
        for typed, message, text, reply in (
                (count, "split the wording into two sentences", split, {}),
                (count, "split the wording into 2 sentences", split, count),
                (none, "split the wording into two sentences", split, {}),
                (count, "split it into 2 sentences", split, {}),
                (count, "put it into one sentence", "White access panels to be reviewed", {}), (count, "put it into 1 sentence", "White access panels", {}),
                (count, "add access from 22:00", late, {}),
                (count, "add access from 22:00", late, count),
                (none, "add access from 22:00", late, {}),
                (count, "add access from 22:00 to 06:30", "Access panels, from 10 pm to 6.30 a.m.", {}),
                (count, "add access from ten pm", late, {})):
            with self.subTest(typed=typed, message=message, reply=reply):
                line = self.revise(self.drafted(panels, **typed), message, text, **reply)
                self.assertEqual((line["text"], line.get("quantity"), line.get("unit")), (text, *(typed.values() or (None, None))))
                self.assertEqual(billed_from_the_page(self, line), [tuple(typed.values())] if typed else [])
        # A size beside such a number is still the size.
        for message, text in (("make it 5 and split the wording into two sentences", split), ("make it 10, access from 22:00", late)):
            with self.subTest(message=message):
                size = int(message.split()[2].strip(","))
                line = self.revise(self.drafted(panels, **count), message, text, quantity=size)
                self.assertEqual((line["text"], line["quantity"], line["unit"]), (text, size, "nos"))
                self.assertEqual(billed_from_the_page(self, line), [(size, "nos")])

    def test_a_number_that_may_be_a_size_never_goes_missing(self):
        panels, white, split = "Access panels to be reviewed", "White access panels", "Access panels. To be reviewed."
        late, count = "Access panels, from 10 pm", {"quantity": 3, "unit": "nos"}
        for message, text, reply in (
                # Any word that is no unit may name what the note bills.
                ("make it 5", white, {}), ("5 m wide", white, {}), ("two pieces", white, {}), ("make it 5 panels", white, {}),
                ("make it two cabinets", white, {}), ("split it into 5 panels", split, {}), ("split it into two lots", split, {}),
                ("make it 5 cabinets words in bold", white, {}), ("put in 5 cabinets words in bold", white, {}),
                ("make it 5 in short sentences", split, {}), ("make it 40 sqm in two sentences", split, {}),
                # The size beside a time or a count of sentences, also where both are the same number.
                ("make it 5 and split it into two sentences", split, {}), ("make it 2 and split it into two sentences", split, {}),
                ("make it five and two sentences", split, {}), ("make it 5, access from 22:00", late, {}),
                ("make it 10, access from 22:00", late, {}), ("make it 22, access from 22:00", "Access panels, from 22:00", {}),
                # A time the line does not show may be a size.
                ("make it 10:50", white, {}), ("make it 10:50 m", panels, {"quantity": 10, "unit": "m"}), ("make it 1:50", white, {}),
                ("add access from 22:00", "Access panels, from 8 pm", {}), ("make it 10.50", white, {}), ("5 amber ones", white, {}),
                # Sentences that the new words do not have.
                ("split it into two sentences", white, {}), ("split it into 5 sentences", split, {}), ("make it 2 sentences", split, {}),
                # And the reply cannot make a size of a number that is none.
                ("split the wording into 2 sentences", split, {"quantity": 2}), ("split the wording into 2 sentences", panels, {"quantity": 2}),
                ("add access from 22:00", late, {"quantity": 22}), ("add access from 22:00", panels, {"quantity": 22, "unit": "nos"}),
                ("add access from 10 pm", late, {"quantity": 10})):
            with self.subTest(message=message, reply=reply):
                self.assert_refused(self.drafted(panels, **count), message, text, **reply)

    def test_a_size_beside_a_time_or_a_split_is_not_met_by_a_like_number_on_the_line(self):
        rows, panels, split = "Two rows of chairs to be confirmed", "Access panels to be reviewed", " and split the wording into two sentences"
        for text, message, words in (
                (rows, "client wants 2 of these, access from 22:00", "Two rows of chairs, from 10 pm"),
                (rows, "make it 2 and split it into 4 sentences", "Two rows of chairs. White. New. To be confirmed."),
                (panels, "make it 10 pcs" + split, "Access panels. From 10 pm."),
                (panels, "make it 10 pcs" + split, "Access panels (10 pcs). To be reviewed.")):
            with self.subTest(message=message, words=words):
                self.assert_refused(self.drafted(text, quantity=3, unit="nos"), message, words)
        # A reply that shows every number as staff typed it is taken, as without a time.
        words = "Access panels, from 22:00 on 5 January"
        line = self.revise(self.drafted(panels, quantity=3, unit="nos"), "add access from 22:00 on 5 January", words)
        self.assertEqual((line["quantity"], line["unit"]), (3, "nos"))

    def test_a_place_number_or_a_count_of_words_may_be_what_staff_ask_for(self):
        """"A 4th panel" asks for one more, and a sign maker bills words: the size is taken, or missed aloud."""
        panels, letters = "Access panels to be reviewed", "Logo lettering to be confirmed"
        vinyl, sentences = "Vinyl text on wall to be confirmed", "Three sentences of vinyl text"
        for text, message, size, words in (
                (panels, "add a 4th panel", 4, "White access panels"), (panels, "we need a 4th one", 4, "Access panels"),
                (panels, "add a 4th panel and split the wording into two sentences", 4, "Access panels. To be reviewed."),
                (letters, "put in 5 acrylic words", 5, "Acrylic lettering to be confirmed"),
                (letters, "put in 5 words", 5, "White lettering"), ("Signs to be confirmed", "put in 2 word signs", 2, "Word signs"),
                (vinyl, "make it 4 paragraphs", 4, "Vinyl text on wall"), (vinyl, "put in 4 sentences", 4, "Vinyl text. On wall."),
                (vinyl, "make it into 4 sentences of white vinyl", 4, "White vinyl. Text. On. Wall."),
                (sentences, "change it into 5 sentences", 5, "White vinyl text")):
            with self.subTest(text=text, message=message):
                note = self.drafted(text, quantity=3, unit="nos")
                self.assert_refused(note, message, words)
                line = self.revise(note, message, text, quantity=size)
                self.assertEqual((line["text"], line["quantity"], line["unit"]), (text, size, "nos"))
                self.assertEqual(billed_from_the_page(self, line), [(size, "nos")])

    def test_a_time_the_note_already_has_is_no_answer_to_a_size(self):
        count = {"quantity": 3, "unit": "nos"}
        for time, size in (("10 pm", 10), ("22:00", 22), ("9:30", 9)):
            note = self.drafted(f"Access panels to be reviewed, from {time}", **count)
            split = f"Access panels. To be reviewed, from {time}"
            for message in (f"make it {size}", f"add {size} pcs and split the wording into two sentences"):
                with self.subTest(note=note["text"], message=message):
                    self.assert_refused(note, message, split)
                    self.assertEqual(self.revise(note, message, split, quantity=size)["quantity"], size)
            with self.subTest(time=time):
                self.assertEqual(self.revise(note, "split the wording into two sentences", split)["quantity"], 3)
        # A time that the reply changes may be what staff meant.
        note, later = self.drafted("Access panels, from 9 pm", **count), "Access panels, from 10 pm"
        for message in ("change the 9 to 10", "make it 10"):
            with self.subTest(message=message):
                line = self.revise(note, message, later)
                self.assertEqual((line["text"], line["quantity"]), (later, 3))

    def test_two_numbers_side_by_side_are_no_time(self):
        """"Hall 5 36 sqm" is no 5:36 (#334 row 63)."""
        for text, message, words in (
                ("Hall 5 36 sqm carpet to be confirmed", "blue carpet for hall 5", "Hall 5 36 sqm blue carpet to be confirmed"),
                ("Hall 5: 36 sqm carpet to be confirmed", "blue carpet for hall 5", "Hall 5: 36 sqm blue carpet to be confirmed"),
                ("Phase 1 20 nos chairs to be confirmed", "phase 1 chairs are white", "Phase 1 20 nos white chairs to be confirmed"),
                ("Booth 12: 30 sqm raised floor to be confirmed", "booth 12 floor in grey", "Booth 12: 30 sqm raised floor in grey")):
            for size in ({"quantity": 3, "unit": "nos"}, {}):
                with self.subTest(message=message, size=size):
                    line = self.revise(self.drafted(text, **size), message, words)
                    self.assertEqual((line["text"], line.get("quantity")), (words, size.get("quantity")))
        # A note saved while 22:00 became "22 00" is still changed as before.
        for message, words in (("make it white", "White access panels, from 22 00"), ("say access after 22:00", "Access panels, access after 22:00")):
            with self.subTest(message=message):
                line = self.revise(self.drafted("Access panels, from 22 00", quantity=3, unit="nos"), message, words)
                self.assertEqual((line["text"], line["quantity"]), (words, 3))

    def test_a_size_the_reply_only_writes_in_the_words_is_said_to_be_missing(self):
        """No size is ever set from the words, so the reply is refused (#334 row 60)."""
        panels, count = "Access panels to be reviewed", {"quantity": 3, "unit": "nos"}
        note = self.drafted(panels, **count)
        for message in ("make it 10 pcs", "make it 10 pcs and split it into 2 sentences", "make it 10", "10 panels", "make them white, 10 pcs"):
            for words in ("Access panels (10 pcs). To be reviewed.", "10 white access panels. To be reviewed.", "Access panels, total 10 nos. To be reviewed.",
                          "White access panels. To be reviewed, from 10 pm."):
                with self.subTest(message=message, words=words):
                    self.assert_refused(note, message, words)
        self.assert_refused(note, "make the panels 10", "Access panels 10, to be reviewed")
        self.assert_refused(note, "10 white ones", "White access panels, from 10 pm. To be reviewed.")
        line = self.revise(note, "make it 10 pcs and split it into 2 sentences", "Access panels. To be reviewed.", quantity=10, unit="nos")
        self.assertEqual((line["quantity"], line["unit"]), (10, "nos"))

    def test_a_number_in_the_notes_words_does_not_answer_a_size(self):
        """"Level 2" is no answer to "make it 2" (#334 row 64)."""
        level, floor = "Lighting truss, level 2", "36 sqm floor area assumed"
        for text, typed, message, words in (
                (level, 3, "make it 2", level), (level, 3, "make it 2", "White lighting truss, level 2"), (level, 3, "2 nos", "Lighting truss"),
                (level, None, "make it 2", "White lighting truss, level 2"), (floor, 3, "make it 36 sqm", "36 sqm floor area, white"),
                (floor, None, "quote 36 sqm", "36 sqm floor area, white")):
            with self.subTest(text=text, typed=typed, message=message):
                size = {"quantity": typed, "unit": "nos"} if typed else {}
                self.assert_refused(self.drafted(text, **size), message, words)

    def test_a_number_that_names_a_place_or_a_part_is_wording(self):
        panels, truss, hall = "Access panels to be reviewed", "Lighting truss, level 2", "Hall 5: 36 sqm carpet to be confirmed"
        for text, message, words in (
                (panels, "move it to level 5", "Access panels, level 5"), (panels, "it is on the 5th floor", "Access panels at level 5"),
                (panels, "say they are 36 mm thick", "Access panels, 36 mm thick"), (panels, "mention two coats of paint", "Access panels, two coats of paint"),
                (panels, "mention the booth is 6m x 6m", "Access panels, booth 6m x 6m"), (panels, "scale 1:50", "Access panels, scale 1:50"),
                (panels, "access 9 to 5", "Access panels, 9 am to 5 pm"), (panels, "ready by 5 January", "Access panels, ready by 5 Jan"),
                ("Hall carpet", "say it is in hall 5", "Hall 5 carpet"),
                (truss, "white one at level 2", "White lighting truss, level 2"), (truss, "change level 2 to 3", "Lighting truss, level 3"),
                (hall, "rename hall 5 to hall 6", "Hall 6: 36 sqm carpet to be confirmed"), (hall, "change 36 sqm to 40", "Hall 5: 40 sqm carpet to be confirmed"),
                (hall, "the 36 sqm is provisional", "Hall 5: 36 sqm carpet, provisional"), (hall, "say 36 sqm needle punch", "Hall 5: 36 sqm needle punch carpet"),
                (hall, "drop 36 sqm", "Hall 5 carpet to be confirmed")):
            for size in ({"quantity": 3, "unit": "nos"}, {}):
                with self.subTest(message=message, words=words, size=size):
                    line = self.revise(self.drafted(text, **size), message, words)
                    self.assertEqual((line["text"], line.get("quantity")), (words, size.get("quantity")))

    def test_a_request_for_other_words_may_be_worded_another_way(self):
        """The answer moves a number, or says it in other words: it names the same place or measures the same thing."""
        panels, truss = "Access panels to be reviewed", "Lighting truss at level 2, to be confirmed"
        hall, doors, count = "Hall 5: 36 sqm carpet to be confirmed", "Glass doors, client to confirm", {"quantity": 3, "unit": "nos"}
        for text, message, words in (
                (panels, "18mm plywood", "18mm plywood access panels to be reviewed"),
                (panels, "600mm wide", "600mm wide access panels to be reviewed"),
                (panels, "size is 600 x 900mm", "600 x 900mm access panels to be reviewed"),
                (panels, "2.1m high", "2.1m high access panels to be reviewed"),
                (panels, "make them 2.1m high", "Access panels 2.1mH to be reviewed"),
                (panels, "height is 2.4m", "Access panels, 2.4m high, to be reviewed"),
                (doors, "height 2.4m", "2.4m high glass doors, client to confirm"),
                (truss, "hang it at 4.5m", "Lighting truss at level 2, hung at 4.5m, to be confirmed"),
                # Each number of a list has the name in front of the first.
                (panels, "for halls 5 and 6", "Access panels for halls 5 and 6, to be reviewed"),
                (panels, "for halls 5 and 6", "Access panels for hall 5 and hall 6, to be reviewed"),
                (panels, "between hall 5 and 6", "Access panels between hall 5 and 6, to be reviewed"),
                (doors, "rooms 3, 5 and 7", "Glass doors for room 3, room 5 and room 7, client to confirm"),
                (doors, "rooms 4 and 5", "Rooms 4 and 5 glass doors, client to confirm"),
                # A name cut short, with its stop or without.
                (panels, "booth no. 12", "Access panels for booth no. 12, to be reviewed"),
                (panels, "booth no. 12", "Access panels, booth 12, to be reviewed"),
                (doors, "unit no. 12", "Glass doors for unit 12, client to confirm"),
                (doors, "revision 2", "Glass doors to rev. 2, client to confirm"),
                (panels, "version 2 of the drawing", "Access panels per drawing v2, to be reviewed"),
                (panels, "on the 5th floor", "5th floor access panels to be reviewed"),
                (panels, "on the 5th floor", "Level 5 access panels to be reviewed"),
                (panels, "24 hours notice", "Access panels to be reviewed with 24-hour notice"),
                (panels, "2 hour fire rated", "2-hour fire-rated access panels to be reviewed"),
                (panels, "13A socket next to it", "Access panels next to 13A socket, to be reviewed"),
                (doors, "60 kg closers", "60kg closer glass doors, client to confirm"),
                (panels, "each has 2 locks", "Access panels with 2 locks each, to be reviewed"),
                (panels, "13A socket next to it", "Access panels with 13 amp socket next to them, to be reviewed"),
                (panels, "to be reviewed on 12 March", "Access panels to be reviewed on March 12"),
                (panels, "mention that 2 are spare", "Access panels to be reviewed (2 spare)"),
                (doors, "the width is 900mm", "900mm wide glass doors, client to confirm"),
                ("Access panels with 2 locks each", "2 locks in black each", "Access panels with 2 black locks each"),
                (hall, "hall 6 instead of 5", "Hall 6: 36 sqm carpet to be confirmed"),
                (hall, "swap 36 for 42", "Hall 5: 42 sqm carpet to be confirmed")):
            with self.subTest(message=message, words=words):
                line = self.revise(self.drafted(text, **count), message, words)
                self.assertEqual((line["text"], line["quantity"], line["unit"]), (words, 3, "nos"))

    def test_a_size_beside_such_a_request_is_still_missed(self):
        panels, count = "Access panels to be reviewed", {"quantity": 3, "unit": "nos"}
        for message, words in (
                ("make it 10, for halls 5 and 6", "Access panels for halls 5 and 6, to be reviewed"),
                ("make it 6 for halls 4 and 5", "Access panels for halls 4 and 5, to be reviewed (6 pcs)"),
                ("10x 600mm panels", "10x 600mm access panels to be reviewed"),
                ("10 white ones", "10 white access panels to be reviewed"),
                ("bill it at 10 m", "10m long access panels to be reviewed"), ("make it 10 m", "10m access panels to be reviewed"),
                ("make it 10pr", "10pr access panels to be reviewed"),
                ("add a 4th panel, on the 5th floor", "5th floor access panels to be reviewed"),
                ("make it 40 sqm", "Access panels, 40 sqm, to be reviewed"),
                ("hang the frame at 6m", "6m access panels to be reviewed"),
                # The number of a place and the same number again, for the size.
                ("quote for hall 2 and 2 access panels please", "Access panels for hall 2, to be reviewed"),
                ("for hall 2 and 2 sets", "Access panels for hall 2, to be reviewed"),
                ("6 panels between grid 4 and 6", "Access panels between grids 4 and 6, to be reviewed")):
            with self.subTest(message=message, words=words):
                self.assert_refused(self.drafted(panels, **count), message, words)
        self.assert_refused(self.drafted("Ten spotlights to be confirmed"), "add a 10th one, in white", "White ten spotlights to be confirmed")
        # The size of the words or the size to bill: the message does not say.
        self.assert_refused(self.drafted("Hall 5: 36 sqm carpet to be confirmed", **count), "it should be 40 sqm", "Hall 5: 40 sqm carpet to be confirmed")

    def test_the_number_of_a_place_is_no_size(self):
        """The 2 of "make it 10 for hall 2", where the answer has the 10 nowhere. With or without a time, however it is written."""
        panels = "Access panels to be reviewed"
        for size in ({"quantity": 3, "unit": "nos"}, {}):
            note = self.drafted(panels, **size)
            for asked, wrong in (("make it 10 for hall 2", 2), ("make it 10 nos for hall 2", 2), ("change to 10, at booth 4", 4), ("hall 2 needs 10", 2),
                                 ("we need 10 on the 5th floor", 5), ("order 10, 18mm thick", 18), ("make it 10 for halls 2 and 4", 4)):
                for time, words in (("", panels), (", access from 22:00", f"{panels}, access from 22:00"), (", access from 10pm", f"{panels}, access from 22:00"),
                                    (", access 22:00 to 6 pm", f"{panels}, access 22:00 to 18:00")):
                    with self.subTest(size=size, message=asked + time):
                        self.assert_refused(note, asked + time, words, quantity=wrong, unit="nos")
                        if size or not time:
                            line = self.revise(note, asked + time, words, quantity=10, unit="nos")
                            self.assertEqual((line["text"], line["quantity"], line["unit"]), (words, 10, "nos"))
        for asked, wrong in (("it's 10 for hall 2", 2), ("20 white ones, order from supplier 3", 3), ("for zone 7 or 8 and 20 white ones", 8),
                             ("level 5, 7x", 5), ("3 units, 900 x 2100mm", 900), ("qty 12, 240V lock", 240), ("on the 5th floor and 20 white ones", 5),
                             ("8 panels, see dwg 14", 14), ("8 panels, 90 degree opening", 90), ("revision 3, 20 white ones", 3), ("qty 12 level 2 lobby", 2),
                             ("20 white ones, rooms 3, 5 and 7", 5), ("it's 1, level 7", 7), ("it\u2019s 36 by 22 January", 22), ("\u6539\u621012\u4e2a, notice of 24 hours", 24), ("6 units, 3 coats of varnish", 3), ("make it 8 m, 48 hours notice", 48), ("we need 10 by 2 January", 2)):
            with self.subTest(message=asked):
                self.assert_refused(self.drafted(panels, quantity=4, unit="nos"), asked, panels, quantity=wrong, unit="nos")
        # The size is the one staff ask for, whatever else they give a number.
        for message, right in (("should be 5 not 3, 2 m high", 5), ("by 5 January quantity 2", 2), ("notice of 24 hours, 10 pcs", 10), ("supply 10, unit no. 12", 10),
                               ("8 white ones, should be 2.4m tall", 8), ("total is 10, height 2.4m", 10), ("2 white ones, on the 5th floor", 2), ("mount at 1.2m, 10 white ones", 10), ("make the screens 6, 2 coats each", 6),
                               ("for zones 7 or 8 and 6 instead of 3", 6), ("quote for the booth 36 pcs, 2 coats", 36),
                               ("6 white ones, lot no. 9", 6), ("mount at 1.2m, qty 2", 2), ("make the panels 4, each 10 kg", 4), ("add a 4th panel, 10 hinges", 4)):
            with self.subTest(message=message):
                self.assertEqual(self.revise(self.drafted(panels, quantity=3, unit="nos"), message, panels, quantity=right, unit="nos")["quantity"], right)

    def test_each_small_rule_for_numbers_changes_an_answer(self):
        """One request for each small part of the rules: without that part the answer turns (#334 row 80)."""
        panels, shelves = "Access panels to be reviewed", "Shelves for product display, to be confirmed"
        chairs, lighting = "Two rows of chairs to be confirmed", "Lighting to be confirmed"
        carpet = "Hall 5: 36 sqm carpet to be confirmed"
        refused = "refused"
        cases = {
            # name: (note, message, reply words, reply quantity, quantity after Re)
            "10x is a count, not a letter of the 10": (carpet, "10x by 5 January", carpet, 5, refused),
            "the words of a clause lose a plural s": (
                panels, "mention that 2 are spare", "Access panels to be reviewed, including 2 spares", None, 4),
            "digits on the line are not missing": (
                shelves, "final 12, 2 days notice", "Shelves for product display, to be confirmed, 2 days notice", 12, 12),
            "order asks for a size": (chairs, "order 12, level 2", chairs, 2, refused),
            "want asks for a size": (shelves, "we want 6 not 4, for hall 2", shelves, 2, refused),
            "instead names nothing": (shelves, "3 instead on 20 Jan", shelves, 20, refused),
            "degree and degrees are one word": (
                panels, "30 degree slope", "Access panels at 30 degrees, to be reviewed", None, 4),
            "lights and lighting are two words": (lighting, "add 6 lights", "6 lighting items to be confirmed", None, refused),
            # A number the line writes in words is not the size the reply left out.
            "a size the line has in words is missing": (chairs, "level 10, increase to 2", chairs, 10, refused),
        }
        for name, (note, message, words, asked, after) in cases.items():
            with self.subTest(case=name):
                before = self.drafted(note, quantity=4, unit="nos")
                size = {} if asked is None else {"quantity": asked, "unit": "nos"}
                if after == refused:
                    self.assert_refused(before, message, words, **size)
                else:
                    line = self.revise(before, message, words, **size)
                    self.assertEqual((line["text"], line["quantity"], line["unit"]), (words, after, "nos"))

    def test_re_says_which_words_it_did_not_understand(self):
        """With a number that may or may not be the size, Re quotes what staff typed around each one (#334 row 83)."""
        shelves = self.drafted("Shelves for product display, to be confirmed", quantity=4, unit="nos")
        for message, meant in (
                ("please do 12 by 5 Jan", '"do 12 by 5 Jan"'),
                ("make it 4000K", '"4000K"'),
                ("actually 12, not 8", '"actually 12" and "not 8"'),
                ("client confirmed 12, 2 days notice", '"confirmed 12" and "2 days"'),
                ("12pcs by 5 Jan", '"12pcs by 5 Jan"'),
                ("ten for hall two", '"ten for hall two"'),
                ("\u6539\u621012\uff0c\u4e0d\u662f8", '"\u6539\u621012\uff0c\u4e0d\u662f8"'),
                ("\u6539\u621012\u4e2a\uff0c\u8c22\u8c22", '"\u6539\u621012\u4e2a"'),
                ("12\n8", '"12" and "8"'),
                ("12 - for hall 2", '"12" and "hall 2"'),
                ("<b>12</b> by 5 Jan", '"<b>12</b> by 5 Jan"')):
            with self.subTest(message=message):
                self.assert_refused(shelves, message, f"White {shelves['text'].lower()}", meant=meant)

    def test_re_asks_for_the_quantity_where_no_words_can_be_quoted(self):
        shelves = self.drafted("Shelves for product display, to be confirmed", quantity=4, unit="nos")
        plain = re_route.RE_SAYS["note_size_unconfirmed"]
        for name, message in (
                ("a plain number", "12"), ("asked plainly", "make it 12"), ("asked plainly, with a date", "make it 12 by 5 Jan"),
                ("a size with its unit", "12pcs"), ("many numbers", "hall 1, hall 2, hall 3"),
                ("long words", f"{'x' * 30}12{'y' * 30} by 5 Jan"), ("a quote mark", 'say "12" by 5 Jan'),
                ("bold", "**12** by 5 Jan"), ("code", "`12` by 5 Jan"), ("a backslash", "12\\n5 by Jan")):
            with self.subTest(case=name):
                job, logs = self.re_job(shelves, message, f"White {shelves['text'].lower()}")
                self.assert_re_asks_again(job, logs, "note_size_unconfirmed", plain)
        # A number in an earlier message may be the one that is not settled, so Re does not point at this message's.
        for earlier in ("make it 40", "we need forty"):
            with self.subTest(earlier=earlier):
                asked = self.re_job(shelves, earlier, "", raw_reply=re_route.revise_line_reply(
                    "clarification", question="For which hall?"))[0]["job_id"]
                job, logs = self.re_job(shelves, "do 12 by 5 Jan", f"White {shelves['text'].lower()}", after=asked)
                self.assert_re_asks_again(job, logs, "note_size_unconfirmed", plain)

    def test_a_number_in_words_ends_with_its_line(self):
        """A message over lines is refused with a reply like any other, however the line breaks came in (#334 row 83)."""
        shelves = self.drafted("Shelves for product display, to be confirmed", quantity=4, unit="nos")
        for message, meant in (
                ("For hall two\nten racks, 5 Jan", None), ("For hall two\r\nten racks, 5 Jan", None),
                ("For hall two and\nten racks, 5 Jan", None),
                ("Racks\tten\r\nTables\ttwo\r\nHall five\r\nTwo chairs by 5 Jan", None),
                ("one hundred and\nfifty for hall 5", '"one hundred and" and "fifty for hall 5"'),
                ("Shelves: ten\nTwo for hall 5", '"ten" and "Two for hall 5"'),
                ("for hall 5 we have ten\r\ntwo are spare", '"hall 5 we have ten" and "two are"'),
                ("please do twenty\nfive by 5 Jan", '"do twenty" and "five by 5 Jan"'),
                ("please do twenty-\nfive by hall B", '"do twenty" and "five by"')):
            with self.subTest(message=message):
                if meant:
                    self.assert_refused(shelves, message, f"White {shelves['text'].lower()}", meant=meant)
                else:
                    job, logs = self.re_job(shelves, message, f"White {shelves['text'].lower()}")
                    self.assert_re_asks_again(job, logs, "note_size_unconfirmed", re_route.RE_SAYS["note_size_unconfirmed"])

    def test_re_quotes_nothing_where_a_number_does_not_end_in_its_clause(self):
        """The sentence of a refusal never stops the job, also with a number pattern that reads on past a mark."""
        shelves = self.drafted("Shelves for product display, to be confirmed", quantity=4, unit="nos")
        reads_on = re.compile(r"\btwo; ten\b")
        with mock.patch.object(webapp, "REVISE_WORDED_NUMBER_RE", reads_on), \
                mock.patch.object(webapp, "revise_worded_number_spans", lambda text: [
                    (webapp.Decimal(12), *match.span()) for match in reads_on.finditer(webapp.clean_multiline(text))]):
            job, logs = self.re_job(shelves, "hall two; ten racks by 5 Jan", f"White {shelves['text'].lower()}")
        self.assert_re_asks_again(job, logs, "note_size_unconfirmed", re_route.RE_SAYS["note_size_unconfirmed"])

    def test_a_reply_to_a_refusal_is_checked_on_its_own(self):
        """The numbers of a refused message neither count as a size nor ask for one."""
        shelves = self.drafted("Shelves for product display, to be confirmed", quantity=4, unit="nos")
        blue = f"Blue {shelves['text'].lower()}"
        refused = self.assert_refused(shelves, "please do 12 by 5 Jan", blue, meant='"do 12 by 5 Jan"')["job_id"]
        line = self.revise(shelves, "change the colour to blue", blue, after=refused)
        self.assertEqual((line["text"], line["quantity"]), (blue, 4))
        line = self.revise(shelves, "make it 12", shelves["text"], after=refused, quantity=12)
        self.assertEqual((line["text"], line["quantity"]), (shelves["text"], 12))
        # "It is the deadline" names no size, so the 12 is not taken from the message Re refused.
        self.assert_refused(shelves, "it is the deadline", shelves["text"], after=refused, quantity=12)
        # A question the AI asked still has its first message: that 12 is asked for, and an answer without it is refused.
        asked = self.re_job(shelves, "make it 12", "", raw_reply=re_route.revise_line_reply(
            "clarification", question="For which hall?"))[0]["job_id"]
        again = self.assert_refused(shelves, "hall B", blue, after=asked)["job_id"]
        self.assert_refused(shelves, "in blue", blue, after=again)
        self.assertEqual(self.revise(shelves, "in blue", blue, after=again, quantity=12)["quantity"], 12)

    def test_each_reason_has_its_own_words(self):
        door = {"id": "n1", "tag": "Include", "text": "Synthetic door", "quantity": 1, "unit": "nos", "confidence": 60}
        for rule, message, reply in (
                ("number_unstated", "make it wider", {"text": "Synthetic door, 900mm wide"}),
                ("unchanged", "make it white", {"text": "Synthetic door"}),
                ("text_empty", "remove the words", {"text": "Include:"}),
                ("text_too_long", "say more", {"text": "x" * 2001}),
                ("schema_shape", "make it white", {"raw_reply": {"intent": "proposal"}})):
            with self.subTest(rule=rule):
                self.assert_refused(door, message, reply.pop("text", ""), rule, **reply)

    def test_words_after_a_tag_word_are_kept(self):
        """"; note:" would start a line of its own, on the page too, so the words stay behind a comma."""
        door = {"id": "n1", "tag": "Include", "text": "Synthetic door", "quantity": 1, "unit": "nos", "confidence": 60}
        panels, kept = self.drafted("Access panels to be reviewed", quantity=3, unit="nos"), []
        for before in (door, panels):
            for word in ("note", "extra", "exclude", "confirm", "Needs pricing"):
                for rest in ("2 spare keys", "spare keys", "22:00 access"):
                    with self.subTest(note=before.get("note"), word=word, rest=rest):
                        line = self.revise(before, f"make it white; {word}: {rest}", f"White {before['text'].lower()}; {word}: {rest}")
                        self.assertEqual((line["text"], line["tag"], line["quantity"]),
                                         (f"White {before['text'].lower()}, {word}: {rest}", before["tag"], before["quantity"]))
                        kept.append(line)
        shown = run_harness(self, {"output_rows": [], "lines": [], "summaries": [], "read_lines": kept})["read_lines"]
        self.assertEqual([line["text"] for line in shown], [line["text"] for line in kept])

    def test_many_blank_lines_in_a_reply_never_stall_the_server(self):
        # The time once grew with the cube of the blank lines: 400 took seconds, and nobody else was served meanwhile.
        for blank_lines in (400, 2000):
            text = "White door" + "\n" * blank_lines + "2 spare keys"
            started = time.perf_counter()
            self.assertEqual(webapp.basis_text_of_one_line(text), text)
            self.assertLess(time.perf_counter() - started, 0.5, blank_lines)
            self.assertEqual(webapp.basis_text_of_one_line(f"White door{chr(10) * blank_lines}note: keys"), "White door, note: keys")
        door = {"id": "n1", "tag": "Include", "text": "Synthetic door", "quantity": 1, "unit": "nos", "confidence": 60}
        started = time.perf_counter()
        line = self.revise(door, "make it white, with spare keys", "White synthetic door" + "\n" * 1900 + "with spare keys")
        self.assertLess(time.perf_counter() - started, 5)
        self.assertEqual((line["text"].split(), line["quantity"]), ("White synthetic door with spare keys".split(), 1))

    def test_an_hour_is_never_the_size_of_a_line(self):
        """On any line, however the time is written (#334 row 61). A size asked for beside it still counts."""
        door = {"id": "n1", "tag": "Include", "text": "Synthetic door", "quantity": 1, "unit": "nos", "confidence": 60}
        for time, hour in (("22:00", 22), ("22:00", 10), ("10 pm", 10), ("10pm", 10), ("9:30", 30)):
            words = f"Synthetic door, open from {time}"
            with self.subTest(time=time, hour=hour):
                self.assert_refused(door, f"open from {time}", words, rule="number_unstated", quantity=hour)
                self.assert_refused({**door, "text": words}, "make it blue", f"Blue {words}", rule="number_unstated", quantity=hour)
                line = self.revise(door, f"make it {hour}, open from {time}", words, quantity=hour)
                self.assertEqual((line["text"], line["quantity"]), (words, hour))

    def test_only_the_same_time_of_day_may_be_written_another_way(self):
        # Any line: the reply's own numbers must be stated, and 22:00 states 10 pm.
        door = {"id": "n1", "tag": "Include", "text": "Synthetic door", "quantity": 1, "unit": "nos", "confidence": 60}
        self.assertEqual(self.revise(door, "open from 22:00", "Synthetic door, open from 10 pm")["text"], "Synthetic door, open from 10 pm")
        for text in ("Synthetic door, open from 9 pm", "Synthetic door, open from 10 am", "Synthetic door, open from 10 pm, 10 hinges"):
            with self.subTest(text=text):
                self.assert_refused(door, "open from 22:00", text, rule="number_unstated")

    def test_a_count_that_a_notes_words_already_hold_is_still_a_size(self):
        # "3" is in the words before and after: it did not go into new words, so staff ask for a count.
        racks = "3 tier display racks"
        line = self.revise(self.drafted(racks), "make it 3", racks, quantity=3)
        self.assertEqual((line["text"], line["quantity"], line["unit"]), (racks, 3, "nos"))
        self.assertEqual(billed_from_the_page(self, line), [(3, "nos")])

    def test_re_on_a_line_whose_own_words_start_with_a_size_bills_the_size_staff_set(self):
        # 5 nos of "2 nos stool set": the AI repeats the name, so its words never replace the quantity.
        name = "2 nos synthetic stool set"
        before = {"id": "n1", "tag": "Include", "text": name, "quantity": 5, "unit": "nos", "confidence": 60}
        for message, reply, size in (
                ("say it is for the hall", {"text": f"{name}, hall"}, (5, "nos")),
                ("make it 7", {"text": name, "quantity": 7, "unit": "nos"}, (7, "nos"))):
            with self.subTest(message=message):
                line = self.revise(before, message, **reply)
                self.assertEqual((line["text"], line["quantity"], line["unit"]), (reply["text"], *size))
                self.assertEqual(billed_from_the_page(self, line), [size])

    def test_re_on_an_unmarked_line_still_reads_the_size_in_the_replys_words(self):
        # Control: only the note mark makes a size in the words plain wording.
        [line] = webapp.normalize_basis_lines({"id": "n1", "tag": "Confirm", "text": "36 sqm synthetic carpet", "confidence": 60})
        line = self.revise(line, "make it 40 sqm", "40 sqm synthetic carpet")
        self.assertEqual((line["text"], line["quantity"], line["unit"]), ("synthetic carpet", 40, "sqm"))


class NamedRowSizeTest(re_route.ReviseRouteFixture, unittest.TestCase):
    """The words a price was given for, or a catalogue name, are never read for a size (#334 row 47)."""

    def test_a_name_that_starts_with_a_size_keeps_its_words_its_size_and_its_price(self):
        name = "2 nos synthetic stool set"
        typed = {"unit_price_override": 50, "pricing_authority": {
            "schema": "swooshz.pricing-authority.v1", "version": 1, "variant": "manual", "price": 50, "currency": "SGD",
            "context": {"source_basis_line_id": "stool", "section": "Furniture", "description": name, "unit": "nos", "pricing_keyword": ""}}}
        fixture = existing.WebappServerTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with mock.patch.dict(os.environ, fixture._ledger_env(), clear=False), existing.LocalRunnerServer() as runner:
            headers = fixture._ledger_runner_headers(runner)
            request, _draft = fixture._ledger_analysis([("stool", "Furniture", "Synthetic stools for the lounge", 2, "nos", None)])
            for source, fields, size, answer in (
                    ("a typed price", typed, (2, "nos"), (name, 2, "nos", 50)),
                    ("a catalogue name", {"catalog_description": name}, (2, "nos"), (name, 2, "nos", None)),
                    ("a name from the price list", {"pricing_reference_description": name}, (2, "nos"), (name, 2, "nos", None)),
                    # The size in a name does not fill a blank one.
                    ("a catalogue name, no size", {"catalog_description": name}, ("", ""), (name, None, "", None)),
                    # Control: in words that are no name, the size said again leaves them.
                    ("plain words", {}, (2, "nos"), ("synthetic stool set", 2, "nos", None))):
                with self.subTest(source=source):
                    sent = {"source_basis_line_id": "stool", "section": "Furniture", "description": name, "price_mode": "Priced",
                            "pricing_keyword": "", "quantity": size[0], "unit": size[1], **fields}
                    body = fixture._ledger_post(runner, headers, "/api/line-items/normalize", {**request, "line_items": [sent]})["body"]
                    [row] = body["line_items"]
                    self.assertEqual((row["description"], row["quantity"], row["unit"], row.get("unit_price_override")), answer)

    def test_a_name_that_starts_with_a_size_reaches_the_workbook_whole(self):
        # The final brief of a quote with no commercial record of its own reads its rows again.
        name = "2 nos synthetic stool set"
        line = {"id": "stool", "tag": "Custom", "text": "Synthetic stools", "quantity": 2, "unit": "nos", "confidence": 60,
                "custom_pricing": True, "custom_confirmed": True}
        for source, fields, words in (("a catalogue name", {"catalog_description": name}, name),
                                      ("a name from the price list", {"pricing_reference_description": name}, name),
                                      ("plain words", {}, "synthetic stool set")):
            with self.subTest(source=source):
                [row] = webapp.normalize_line_items_for_final_brief({
                    **existing.valid_payload(), "quote_basis_sections": [{"id": "f", "title": "Furniture", "lines": [line]}],
                    "line_items": [{"source_basis_line_id": "stool", "section": "Furniture", "description": name, "pricing_keyword": "",
                                    "price_mode": "Priced", "unit_price_override": "50", "quantity": 2, "unit": "nos", **fields}]})
                self.assertEqual((row["description"], row["quantity"], row["unit"]), (words, 2, "nos"))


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
                               cwd=str(existing.ROOT), encoding="utf-8", capture_output=True, check=False)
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
    """T6, T8, the note rule and the header status in the page's own copy (app.js)."""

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
        # The last is a note staff gave a quantity and no unit: it is billed, never dropped without a word.
        self.assertEqual(result["allows_output"], [False, True, True, True])
        # Confirm neither fills a size into a note nor waits on one.
        self.assertEqual(result["needs_quantity"], [False, False, True, False])

    def test_a_note_keeps_the_size_in_its_words_and_uses_only_the_one_staff_typed(self):
        lines = [
            *({"id": "n1", "tag": "Include", "text": text, "note": True} for text in LEADING_SIZE_NOTE_TEXTS),
            {"id": "n1", "tag": "Include", "text": LEADING_SIZE_NOTE_TEXT, "note": True, "quantity": 2, "unit": "nos"},
            # Controls: an unmarked line gives its leading size to its fields; the booth profile keeps its words.
            {"id": "p1", "tag": "Include", "text": "36 sqm synthetic carpet"},
            {"id": "b1", "tag": "Include", "text": "36 sqm booth, corner", "booth_profile": True},
        ]
        result = run_harness(self, {"output_rows": [], "lines": [], "summaries": [], "read_lines": lines})["read_lines"]
        self.assertEqual([(line["text"], line["quantity"], line["unit"]) for line in result], [
            *((text, None, None) for text in LEADING_SIZE_NOTE_TEXTS),
            (LEADING_SIZE_NOTE_TEXT, 2, "nos"),
            ("synthetic carpet", 36, "sqm"),
            ("36 sqm booth, corner", None, None),
        ])
        self.assertEqual([line["allows_output"] for line in result[:6]], [False, False, False, False, True, True])
        # The Output row, and the row sent to the server from it, hold the size staff typed.
        for name in ("row", "sent_row"):
            with self.subTest(name=name):
                self.assertEqual(result[4][name], {"description": "floor area assumed, to be confirmed",
                                                   "quantity": 2, "unit": "nos"})
                self.assertEqual(result[5][name], {"description": "synthetic carpet", "quantity": 36, "unit": "sqm"})

    def test_the_server_and_the_page_read_leading_sizes_alike(self):
        page = run_harness(self, {"output_rows": [], "lines": [], "summaries": [],
                                  "leading_sizes": [text for text, _read in LEADING_SIZES]})["leading_sizes"]
        for (text, expected), page_read in zip(LEADING_SIZES, page, strict=True):
            expected = expected and dict(zip(("text", "quantity", "unit"), expected))
            with self.subTest(text=text, reader="server"):
                self.assertEqual(webapp.leading_quantity_prefix(text), expected)
            with self.subTest(text=text, reader="page"):
                self.assertEqual(page_read, expected)

    def test_an_included_row_without_a_size_is_not_shown_as_ready(self):
        included = {"description": "Synthetic storage room", "section": "S", "price_mode": "Included",
                    "unit_price_override": "Included", "amount": "Included", "pricing_keyword": ""}
        sizes = ({"quantity": "", "unit": ""}, {"quantity": "", "unit": "nos"}, {"quantity": 0, "unit": "nos"},
                 {"quantity": 1, "unit": ""}, {"quantity": 1, "unit": "nos"})
        headers = run_harness(self, {"output_rows": [], "lines": [], "summaries": [],
                                     "headers": [[{**included, **size}] for size in sizes]})["headers"]
        waiting = {"valid": False, "status": "Needs pricing", "priced": 0}
        self.assertEqual(headers, [waiting] * 4 + [{"valid": True, "status": "Ready", "priced": 1}])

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
