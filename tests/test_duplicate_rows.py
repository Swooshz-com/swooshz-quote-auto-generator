"""#446 S3: likely duplicate quote rows are flagged for staff, never merged or dropped; mocked provider only.

Owner answers (INT-SQAG-202612130005): Q5 flag a duplicated module pair for staff to remove one, no automatic
merge; Q7 the flag shows as text in the existing findings, no layout change.
"""
import copy
import json
import unittest
from unittest import mock

from tests import test_ai_basis_chat_stress as re_route
from tests import test_pricing_catalog_prompt as catalog_prompt
from tests import test_webapp as existing
from tests.gateway_test_support import json_response
from tests.test_openai_draft_request_contract import synthetic_pdf

webapp = existing.webapp
from webapp import duplicate_rows  # noqa: E402
row_id = catalog_prompt.row_id


def line(line_id, number, detail="", quantity=2, unit="nos", keyword=True, confidence=90):
    text = f"[ nos synthetic module {number:03d} ]" + (f" - {detail}" if detail else "")
    return {"id": line_id, "text": text, "quantity": quantity, "unit": unit, "confidence": confidence,
            "keyword": row_id(number) if keyword else ""}


class DuplicateRowsDraftTest(unittest.TestCase):
    """Full drafts (`draft_quote_basis`) against the S2 synthetic reference, with a scripted provider reply."""

    setUp_catalog = catalog_prompt.PromptCatalogTest.setUp
    payload = catalog_prompt.PromptCatalogTest.payload

    def setUp(self):
        self.reply_lines = []
        self.reply_findings = []
        self.reply_project = {}
        self.setUp_catalog()

    def reply(self, request, **_kwargs):
        body = json.loads(request.data)
        parts = body["input"][0]["content"]
        prompt = parts[0]["text"]
        if prompt.startswith("Inspect each attached visual"):
            return json_response(body["model"], {"observations": ["Observed synthetic modules"] * (len(parts) - 1)})
        self.prompts.append(prompt)
        lines, rows = [], []
        for spec in self.reply_lines:
            tag = "Confirm" if spec["keyword"] else "Custom"
            lines.append({"id": spec["id"], "tag": tag, "text": spec["text"], "quantity": spec["quantity"],
                          "unit": spec["unit"], "confidence_pct": spec["confidence"],
                          **({"pricing_keyword": spec["keyword"]} if spec["keyword"] else {})})
            rows.append({"source_basis_line_id": spec["id"], "section": "Synthetic", "description": spec["text"],
                         "quantity": spec["quantity"], "unit": spec["unit"], "pricing_keyword": spec["keyword"]})
        return json_response(body["model"], {
            "project": {"booth_width": 6, "booth_depth": 6, **self.reply_project},
            "quote_basis_sections": [{"id": "synthetic", "title": "Synthetic", "lines": lines}],
            "line_items": rows,
            **({"analysis_findings": self.reply_findings} if self.reply_findings else {}),
        })

    def draft(self, lines, payload=None, findings=()):
        self.reply_lines = lines
        self.reply_findings = list(findings)
        result = webapp.draft_quote_basis(payload or self.payload())
        self.assertEqual(result["status"], "drafted")
        return result

    @staticmethod
    def basis(result):
        return {basis_line["id"]: basis_line for section in result["quote_basis_sections"]
                for basis_line in section["lines"]}

    @staticmethod
    def duplicate_findings(result):
        # The final draft carries only the server's duplicate notes as findings (AI findings stay out, as before).
        # Each names its lines by id and holds no wording: the page words it from the lines as they stand.
        findings = result.get("analysis_findings", [])
        assert all(finding["id"].startswith("duplicate-rows-") and set(finding) == {"id", "line_ids", "confidence_pct"}
                   for finding in findings), findings
        return findings

    def assert_rows_kept(self, result, lines):
        # One provider row is one output row: nothing merged, dropped or split.
        self.assertEqual(sorted(row["source_basis_line_id"] for row in result["line_items"]),
                         sorted(spec["id"] for spec in lines))
        by_line = {row["source_basis_line_id"]: row for row in result["line_items"]}
        for spec in lines:
            self.assertEqual(by_line[spec["id"]]["quantity"], spec["quantity"])

    def test_one_module_listed_twice_is_flagged_and_both_rows_kept(self):
        lines = [line("view-a", 7, "reception counter"), line("view-b", 7, "reception counter"),
                 line("other", 9, "back wall")]
        result = self.draft(lines)
        self.assert_rows_kept(result, lines)
        basis = self.basis(result)
        self.assertEqual(basis["view-a"]["confidence"], duplicate_rows.DUPLICATE_CONFIDENCE_CAP)
        self.assertEqual(basis["view-b"]["confidence"], duplicate_rows.DUPLICATE_CONFIDENCE_CAP)
        self.assertEqual(basis["other"]["confidence"], 90)
        [finding] = self.duplicate_findings(result)
        self.assertEqual(finding["line_ids"], ["view-a", "view-b"])
        by_line = {row["source_basis_line_id"]: row for row in result["line_items"]}
        for line_id in ("view-a", "view-b"):
            self.assertEqual(by_line[line_id]["pricing_keyword"], row_id(7))
            self.assertEqual(by_line[line_id]["pricing_authority"]["variant"], "catalog")
        summary = webapp.forensic_result_summary(result)
        self.assertEqual(summary["pricing_draft_counts"]["duplicate_rows_flagged"], 1)
        self.assertNotIn("reception counter", json.dumps(summary))

    def test_genuine_repeats_are_not_flagged(self):
        cases = {
            "two identical counters at different places": [line("left", 7, "left counter"), line("right", 7, "right counter")],
            "one row with quantity 2": [line("pair", 7, "counters", quantity=2)],
            "same text, different quantity": [line("big", 7, "counter", quantity=3), line("small", 7, "counter", quantity=1)],
            "same text, different row": [line("first", 7, "counter"), line("second", 8, "counter")],
            "a colour each in Chinese": [line("white", 7, "\u767d\u8272 counter"), line("black", 7, "\u9ed1\u8272 counter")],
            "a colour each in Thai, one mark apart": [line("one", 7, "\u0e01\u0e34"), line("other", 7, "\u0e01\u0e35")],
        }
        for case, lines in cases.items():
            with self.subTest(case=case):
                self.prompts.clear()
                result = self.draft(lines)
                self.assert_rows_kept(result, lines)
                self.assertEqual(self.duplicate_findings(result), [])
                self.assertTrue(all(basis_line["confidence"] == 90 for basis_line in self.basis(result).values()))
                self.assertEqual(webapp.forensic_result_summary(result)["pricing_draft_counts"]["duplicate_rows_flagged"], 0)

    def test_unmatched_rows_listed_twice_are_flagged(self):
        lines = [line("custom-a", 7, "curved bench", keyword=False), line("custom-b", 7, "curved bench", keyword=False)]
        result = self.draft(lines)
        self.assert_rows_kept(result, lines)
        self.assertEqual([finding["line_ids"] for finding in self.duplicate_findings(result)], [["custom-a", "custom-b"]])

    def test_rows_in_another_script_listed_twice_are_flagged(self):
        lines = [line("custom-a", 7, "\u767d\u8272 \u524d\u53f0", keyword=False), line("custom-b", 7, "\u524d\u53f0, \u767d\u8272", keyword=False)]
        result = self.draft(lines)
        self.assertEqual([finding["line_ids"] for finding in self.duplicate_findings(result)], [["custom-a", "custom-b"]])

        self.assertEqual({self.basis(result)[line_id]["confidence"] for line_id in ("custom-a", "custom-b")},
                         {duplicate_rows.DUPLICATE_CONFIDENCE_CAP})

    def test_batched_and_reanalyse_drafts_flag_alike_without_repeating_the_finding(self):
        lines = [line("view-a", 7, "reception counter"), line("view-b", 7, "reception counter")]
        batched = self.payload()
        batched["images"] = [{"name": "synthetic-plan.pdf", "data_url": synthetic_pdf(webapp.MAX_RENDERED_PDF_PAGES + 1)},
                             *batched["images"]]
        first = self.draft(lines, batched)
        self.assertIn("Synthesize a single quote basis", self.prompts[-1])
        self.assert_rows_kept(first, lines)
        [finding] = self.duplicate_findings(first)
        # Re-analyse sends the current draft and the note as the page words it; the AI echoes it and keeps both lines.
        note = 'Possible duplicate: 2 lines read "Reception counter" with the same quantity (2 nos each).'
        again = {**self.payload(), "user_feedback": "Keep the counters as they are.",
                 "quote_basis_sections": first["quote_basis_sections"], "line_items": first["line_items"],
                 "analysis_findings": [{**finding, "text": note}]}
        second = self.draft(lines, again, findings=[{"id": "echo", "text": note},
                                                    {"id": "ai-note", "text": "Synthetic AI observation."}])
        self.assertIn("Keep the counters as they are.", self.prompts[-1])
        self.assertIn(json.dumps(note)[1:-1], self.prompts[-1])
        self.assert_rows_kept(second, lines)
        self.assertEqual(self.duplicate_findings(second), [finding])
        self.assertEqual(self.basis(second)["view-a"]["confidence"], duplicate_rows.DUPLICATE_CONFIDENCE_CAP)

    def test_one_carrier_takes_the_notes_to_the_page(self):
        # PR 534 G2 L3: normalisation leaves the AI's own findings alone; only the finished draft lists the notes.
        normalized = []
        normalize = webapp.normalize_ai_draft

        def record(*args, **kwargs):
            normalized.append(normalize(*args, **kwargs))
            return normalized[-1]

        with mock.patch.object(webapp, "normalize_ai_draft", record):
            result = self.draft([line("view-a", 7, "reception counter"), line("view-b", 7, "reception counter")],
                                findings=[{"id": "ai-note", "text": "Synthetic AI observation."}])
        self.assertEqual([finding["id"] for draft in normalized for finding in draft["analysis_findings"]], ["ai-note"])
        self.assertEqual([finding["line_ids"] for finding in self.duplicate_findings(result)], [["view-a", "view-b"]])

    def test_the_left_out_rows_note_stays_beside_the_duplicate_notes_when_a_size_is_applied(self):
        # PR 514 G2 L4: applying the Known details size replaces the draft's notes, and the same rows were left out.
        rows = catalog_prompt.synthetic_rows()
        catalog_prompt.existing.write_test_pricing_reference(
            webapp.pricing_references_root(), catalog_prompt.REFERENCE_ID, [{**rows[0], "description": ""}, *rows[1:]])
        payload = self.payload()
        payload["project"] = {**payload["project"], "known_details": "Booth is 93 sqm"}
        self.reply_project = {"staff_booth_size": {"booth_width": None, "booth_depth": None, "booth_area_sqm": 93, "stated": "clear"}}
        result = self.draft([line("view-a", 7, "reception counter"), line("view-b", 7, "reception counter")], payload)
        for shown in (result, result["known_details_size_proposal"]["applied"]):
            self.assertEqual([finding["id"] for finding in shown["analysis_findings"]],
                             ["pricing-reference-rows-left-out", "duplicate-rows-1"])

    def test_prompts_ask_for_places_and_one_line_per_object(self):
        payload = self.payload()
        payload["images"] = [{"name": "synthetic-plan.pdf", "data_url": synthetic_pdf(webapp.MAX_RENDERED_PDF_PAGES + 1)},
                             *payload["images"]]
        observations = []
        reply = self.reply

        def capture(request, **kwargs):
            body = json.loads(request.data)
            text = body["input"][0]["content"][0]["text"]
            if text.startswith("Inspect each attached visual"):
                observations.append(text)
            return reply(request, **kwargs)

        self.send.side_effect = capture
        self.draft([line("only", 7, "counter")], payload)
        self.assertTrue(observations)
        self.assertTrue(all("short label for its place in the booth" in text for text in observations))
        [synthesis] = self.prompts
        self.assertIn("name the same object at the same place in the booth are one object", synthesis)
        self.assertIn("give each line's text the place in the booth where that object stands", synthesis)


class DuplicateRowsReTest(unittest.TestCase):
    """Re replaces only the selected line: a reply that copies another line's text never adds a row."""

    setUp = re_route.ReviseLineRouteTest.setUp
    payload = re_route.ReviseLineRouteTest.payload
    run_job = re_route.ReviseLineRouteTest.run_job

    def test_re_reply_matching_another_line_keeps_one_line_per_row(self):
        payload = self.payload("wall", "make this the same as the 10W spotlights line")
        before = [(section["id"], [basis_line["id"] for basis_line in section["lines"]])
                  for section in payload["quote_basis_sections"]]
        job, bodies, _claims, _logs = self.run_job(payload, [re_route.proposal_reply(re_route.SPOT, quantity=12, unit="sqm")])
        self.assertEqual(len(bodies), 1)
        self.assertEqual(job["status"], "completed")
        sections = job["result"]["proposal"]["quote_basis_sections"]
        self.assertEqual([(section["id"], [basis_line["id"] for basis_line in section["lines"]]) for section in sections],
                         before)
        self.assertEqual(sum(len(section["lines"]) for section in sections),
                         sum(len(section["lines"]) for section in copy.deepcopy(re_route.REVISE_SECTIONS)))


class DuplicateRowCheckTest(unittest.TestCase):
    """The rule on its own: plain words, no stop list or synonyms, and excluded or informational lines left out."""

    def check(self):
        return duplicate_rows.DuplicateRowCheck(lambda quantity, unit: (quantity, unit))

    def test_rule_edges(self):
        sections = [{"id": "s", "title": "S", "lines": [
            {"id": "a", "tag": "Confirm", "text": "Speaker on stand", "confidence_pct": 80},
            {"id": "b", "tag": "Confirm", "text": "speaker  on STAND", "confidence_pct": 40},
            {"id": "c", "tag": "Exclude", "text": "Speaker on stand", "confidence_pct": 80},
            {"id": "d", "tag": "Confirm", "text": "Speaker on stand"},
            {"id": "e", "tag": "Confirm", "text": "Speakers on stands", "confidence_pct": 80},
        ]}]
        rows = [{"source_basis_line_id": line_id, "quantity": 1, "unit": "nos", "pricing_keyword": ""}
                for line_id in ("a", "b", "c", "e")]
        flagged, findings, extra = self.check().flag(sections, rows)
        by_id = {basis_line["id"]: basis_line for basis_line in flagged[0]["lines"]}
        # a and b only: c is excluded, d has no row (informational), e has other words (no plural folding).
        self.assertEqual(extra, 1)
        self.assertEqual((by_id["a"]["confidence_pct"], by_id["b"]["confidence_pct"]), (50, 40))
        self.assertEqual((by_id["c"]["confidence_pct"], by_id["e"]["confidence_pct"]), (80, 80))
        self.assertNotIn("confidence_pct", by_id["d"])
        self.assertEqual(findings, [{"id": "duplicate-rows-1", "line_ids": ["a", "b"], "confidence_pct": 50}])
        self.assertEqual(sections[0]["lines"][0]["confidence_pct"], 80, "the input sections are not changed")


if __name__ == "__main__":
    unittest.main()
