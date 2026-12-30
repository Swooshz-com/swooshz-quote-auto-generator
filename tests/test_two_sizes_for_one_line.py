"""The AI gives two sizes for one line: staff are asked for that line's quantity and the rest of the analysis stays.

It used to refuse the whole paid analysis. The app never chooses: the line is marked, a finding names both sizes, and
Confirm waits (tests/test_quote_truth.py for the page, tests/test_basis_confirmation.py for the server). Synthetic data
only; the fake AI reply runs through the real transport, draft contract, sizing and normalisation.
"""
import copy
import json
import re
import subprocess
import unittest
from dataclasses import replace

from tests import test_known_details as known
from tests import test_webapp as existing

webapp = existing.webapp
STOOL = {"id": "stool", "tag": "Confirm", "text": "Bar stool in white", "quantity": 5, "unit": "nos", "confidence_pct": 90, "pricing_keyword": ""}


class TwoSizesForOneLineTest(unittest.TestCase):
    def setUp(self):
        self.drafts = known.KnownDetailsDraftTest("run_draft")
        self.drafts.setUp()
        self.addCleanup(self.drafts.doCleanups)

    def draft(self, line, row):
        """The analysis of the carpet, the graphic and one line whose own size and row are the given ones."""
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6})
        line = {**STOOL, **line}
        reply["quote_basis_sections"].append({"id": "furniture", "title": "Furniture", "lines": [line]})
        reply["line_items"].append({"source_basis_line_id": line.get("id", ""), "section": "Furniture", "description": line["text"],
                                    "quantity": line["quantity"], "unit": line["unit"], "pricing_keyword": "", **row})
        result, _prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
        return result

    def stool(self, result):
        return next(line for line in self.drafts.basis_lines(result) if line.get("id") == "stool")

    def taken(self, finding, line, typed):
        """What the page's quantity box makes of each text typed on this line, and of the size the line shows."""
        done = subprocess.run([existing.require_node(self), "tests/quote_truth_harness.cjs", "typedSizes"], cwd=existing.ROOT, text=True, encoding="utf-8",
                              input=json.dumps({"findings": [finding], "line": line, "typed": typed}), capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return json.loads(done.stdout)

    def test_a_second_size_asks_staff_and_loses_no_other_line(self):
        cases = {
            "the words count": ({"text": "6 nos bar stool in white"}, {}, 5, "nos", "5 nos and 6 nos"),
            "the words measure the thing": ({"text": "12 sqm storage room", "quantity": 1}, {}, 1, "nos", "1 nos and 12 sqm"),
            "only the row's words": ({}, {"description": "6 nos bar stool in white"}, 5, "nos", "5 nos and 6 nos"),
            "line and row": ({}, {"quantity": 6}, 5, "nos", "5 nos and 6 nos"),
            "line and row in other units": ({}, {"unit": "sqm"}, 5, "nos", "5 nos and 5 sqm"),
            "only one says its unit": ({"unit": ""}, {"quantity": 6, "unit": "nos"}, 5, "nos", "5 nos and 6 nos"),
            "units outside the short list": ({"text": "3 lots graphic hire", "quantity": 3, "unit": "days"}, {}, 3, "days", "3 days and 3 lot"),
            "another unit and script": ({"text": "7 nos \u5427\u53f0\u6905", "unit": "\u5f20"}, {}, 5, "\u5f20", "5 \u5f20 and 7 nos"),
        }
        for name, (line, row, quantity, unit, sizes) in cases.items():
            with self.subTest(case=name):
                result = self.draft(line, row)
                self.assertEqual(result["status"], "drafted", result.get("errors"))
                stool = self.stool(result)
                self.assertEqual((float(stool["quantity"]), stool["unit"], stool["text"]), (quantity, unit, {**STOOL, **line}["text"]))
                self.assertEqual(stool["quantity_estimate"], {"quantity": quantity, "unit": unit, "asked": True})
                words = " If its words name another size, correct them with Re." if "text" in line else ""
                # No line_ids: a page opened before an update drops a note that names one line there (its rule is run below).
                self.assertEqual(result["analysis_findings"], [{
                    "id": "asked-quantity-stool", "asked_line_id": "stool",
                    "text": f"The AI gave more than one size for \"{stool['text']}\": {sizes}.{words} Click its quantity and type the right one with its unit."}])
                self.assertEqual(self.drafts.row(result, known.CARPET)["quantity"], 36)
                self.assertEqual(self.drafts.row(result, known.GRAPHIC)["quantity"], 12)
                others = [line for line in self.drafts.basis_lines(result) if line.get("id") in {"carpet", "graphic"}]
                self.assertEqual([line.get("quantity_estimate") for line in others], [None, None])

    def test_every_size_the_finding_and_the_line_show_can_be_typed(self):
        # A unit with a number in it was refused in the box, so staff could not accept what the finding itself said (PR 766 L1).
        for unit in ("A1 sheets", "ft2", "20ft containers", "sets of 4", "pack 6", "boxes 2 x 3", "%", "\u5f20", "sheets and pins", "m x 6m"):
            with self.subTest(unit=unit):
                result = self.draft({"quantity": 1200, "unit": unit}, {"quantity": 3})
                [finding], line = result["analysis_findings"], self.stool(result)
                shown = re.search(r'white": (.+)\. Click', finding["text"]).group(1)
                self.assertEqual(shown, f"1200 {unit} and 3 {unit}")
                typed = [f"1200 {unit}", f"1,200 {unit}", f"3 {unit}"]
                self.assertEqual(self.taken(finding, line, typed), [{"quantity": quantity, "unit": unit} for quantity in (1200, 1200, 3, 1200)])

    def test_a_size_that_cannot_be_read_is_asked_for_and_not_shown(self):
        # Analysis Findings showed "5,5 nos" as an answer, and the box refuses it on purpose (#445 row 61).
        words = " If its words name another size, correct them with Re."
        for size in ("5,5 nos", "0 nos"):
            for name, line, row, more in (("the line's words", {"text": f"{size} bar stool in white"}, {}, words), ("the row's words", {}, {"description": f"{size} bar stool in white"}, ""),
                                          ("a side of the item in its name", {"text": f"{size}: bar stool 2x3 and 6x3 and glass"}, {}, words)):
                with self.subTest(size=size, where=name):
                    result = self.draft(line, row)
                    self.assertEqual(result["status"], "drafted", result.get("errors"))
                    [finding], stool = result["analysis_findings"], self.stool(result)
                    item = stool["text"].removeprefix(size).lstrip(": ")
                    self.assertEqual(finding["text"], f'The AI gave no clear size for "{item}": check the files.{more} Click its quantity and type the right one with its unit.')
                    self.assertEqual((float(stool["quantity"]), stool["unit"], webapp.basis_line_size_is_asked(stool)), (5, "nos", True))
                    # The box takes the size the line shows, and neither the unreadable one nor a side in the item's own words.
                    self.assertEqual(self.taken(finding, stool, [size, "6x3", "6 days"]), [None, None, {"quantity": 6, "unit": "days"}, {"quantity": 5, "unit": "nos"}])

    def test_a_number_or_a_unit_alone_is_not_shown_as_a_size(self):
        for line, row in (({}, {"quantity": None, "unit": "sqm"}), ({"unit": ""}, {"quantity": 6})):
            with self.subTest(row=row):
                self.assertEqual([finding["text"] for finding in self.draft(line, row)["analysis_findings"]],
                                 ['The AI gave no clear size for "Bar stool in white": check the files. Click its quantity and type the right one with its unit.'])

    def test_one_size_said_twice_asks_nothing(self):
        for line, row in (({}, {}), ({"text": "5 nos bar stool in white"}, {}), ({"quantity": 1200, "unit": "sqm", "text": "1,200 sqm bar stool in white"}, {}),
                          ({"unit": ""}, {"unit": "nos"}), ({"unit": "cartons"}, {"unit": "cartons"})):
            with self.subTest(line=line):
                result = self.draft(line, row)
                self.assertEqual(result["status"], "drafted", result.get("errors"))
                self.assertNotIn("asked", self.stool(result).get("quantity_estimate") or {})
                self.assertNotIn("analysis_findings", result)

    def test_a_number_without_a_unit_asks_for_it(self):
        # It could be neither priced nor left to price later: a unit staff typed on Quote Basis ended at "???".
        result = self.draft({"quantity": 7, "unit": ""}, {})
        stool = self.stool(result)
        self.assertEqual(stool["quantity_estimate"], {"quantity": 7, "unit": "nos", "asked": True})
        [finding] = [finding["text"] for finding in result["analysis_findings"]]
        self.assertEqual(finding, 'The AI gave no unit for "Bar stool in white": 7. Click its quantity and type the right one with its unit.')
        self.assertEqual(result["analysis_findings"][0]["asked_line_id"], "stool")
        # At the size staff are asked about it may be left to price later, as any other line.
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6})
        reply["quote_basis_sections"].append({"id": "furniture", "title": "Furniture", "lines": [{**STOOL, "quantity": 7, "unit": ""}]})
        reply["line_items"].append({"source_basis_line_id": "stool", "section": "Furniture", "description": STOOL["text"], "quantity": 7, "unit": ""})
        drafted = webapp.normalize_ai_draft(reply, self.drafts.payload(""))
        self.assertEqual(drafted["_unmatched_source_measurements"]["stool"], [7, "nos"])
        # A listed item names its own unit.
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6})
        for entry in (reply["quote_basis_sections"][0]["lines"][0], reply["line_items"][0]):
            entry["unit"] = ""
        listed, _prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
        self.assertEqual(self.drafts.row(listed, known.CARPET)["unit"], "sqm")
        self.assertNotIn("analysis_findings", listed)

    def test_the_ai_cannot_set_the_mark_itself(self):
        mark = {"quantity": 5, "unit": "nos", "asked": True}
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6})
        reply["quote_basis_sections"][0]["lines"][0]["quantity_estimate"] = mark
        reply["line_items"][0]["quantity_estimate"] = mark
        reply["_asked_sizes"] = {"carpet": "Synthetic words the AI wrote."}
        webapp.complete_predicted_quantities(reply, self.drafts.payload(""), None)
        self.assertEqual(reply["_asked_sizes"], {})
        self.assertNotIn("quantity_estimate", reply["quote_basis_sections"][0]["lines"][0])
        self.assertNotIn("quantity_estimate", reply["line_items"][0])

    def test_a_line_without_an_id_is_named_by_the_one_it_gets(self):
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6})
        line = {key: value for key, value in STOOL.items() if key != "id"}
        reply["quote_basis_sections"].append({"id": "furniture", "title": "Furniture", "lines": [{**line, "text": "6 nos bar stool in white"}]})
        result, _prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
        self.assertEqual(result["status"], "drafted", result.get("errors"))
        [asked] = [line for line in self.drafts.basis_lines(result) if (line.get("quantity_estimate") or {}).get("asked")]
        self.assertTrue(asked["id"])
        self.assertEqual([finding["asked_line_id"] for finding in result["analysis_findings"]], [asked["id"]])

    def test_a_listed_item_stays_asked_at_the_size_it_shows(self):
        # The item's own unit, and a booth size staff typed, can change what the line shows after the AI answered.
        for known_details, line, row, shown in (("", {}, {"quantity": 40}, (36, "sqm")), ("", {"unit": "m2"}, {"quantity": 40}, (36, "sqm")),
                                                ("Booth is 48 sqm", {}, {"quantity": 40}, (48, "sqm"))):
            with self.subTest(known_details=known_details, line=line):
                staff_size = {"staff_booth_size": known.staff_reply(area=48)} if known_details else {}
                reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6, **staff_size})
                reply["quote_basis_sections"][0]["lines"][0].update(line)
                reply["line_items"][0].update(row)
                result, _prompt = self.drafts.run_draft(self.drafts.payload(known_details), reply)
                self.assertEqual(result["status"], "drafted", result.get("errors"))
                if known_details:  # What staff get when they press Apply on the size card.
                    result = result["known_details_size_proposal"]["applied"]
                carpet = next(line for line in self.drafts.basis_lines(result) if line.get("id") == "carpet")
                self.assertEqual((float(carpet["quantity"]), carpet["unit"]), shown)
                self.assertTrue(webapp.basis_line_size_is_asked(carpet), carpet)
                self.assertIn("carpet", [finding.get("asked_line_id") for finding in result["analysis_findings"]])

    def test_an_api_quote_has_no_one_to_ask_and_is_refused_as_before(self):
        payload = self.drafts.payload("")
        snapshot = webapp.capture_pricing_reference_snapshot(payload, auth_session=None)
        self.assertIsNotNone(snapshot)
        payload["_pricing_reference_snapshot"] = replace(snapshot, for_api_quote=True)
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6})
        reply["line_items"][0]["quantity"] = 40
        before = copy.deepcopy(reply)
        webapp.ask_staff_about_two_sizes(reply, payload)
        self.assertEqual(reply, before)
        self.assertEqual(webapp.ask_staff_for_sizes(reply["quote_basis_sections"], [], {"carpet": "Synthetic."}, payload), [])
        with self.assertRaises(webapp.AIModelOutputError):
            webapp.admit_provider_quote_draft(reply, require_confidence=True)


if __name__ == "__main__":
    unittest.main()
