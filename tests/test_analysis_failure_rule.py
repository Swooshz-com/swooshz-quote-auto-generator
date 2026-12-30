"""An analysis the app cannot use names the rule that refused it (#250, ERR-C35DE5D2 in the 83309d9 owner UAT).

An answer that says no upload pictures a booth, whatever lines it holds, or that has no quote basis is refused with reason
``no_quote_basis``, so the page can ask for booth renders; every failure record names the refusing rule or the error class. No model text, customer
data or key reaches the logs. Synthetic data, mocked provider, no paid AI.
"""
import json
import unittest
from unittest import mock

from tests import test_webapp as fixtures

webapp = fixtures.webapp
FAILURE_EVENTS = ("ai_call_attempt", "openai_draft_failed", "ai_draft_protected_mode_blocked")


def provider_answer(draft: dict) -> dict:
    return {"output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": json.dumps(draft)}]}],
            "model": fixtures.SYNTHETIC_DRAFT_CONFIG["OPENROUTER_DRAFT_MODEL"], "status": "completed"}


def failure_details(records: list[dict]) -> dict[str, dict]:
    found = {}
    for record in records:
        if record.get("event") in FAILURE_EVENTS:
            details = record.get("details", {})
            found[record["event"]] = details.get("details", details) if record["event"] == "ai_call_attempt" else details
    return found


class AnalysisFailureRuleTest(unittest.TestCase):
    def setUp(self):
        # The webapp suite's synthetic profile, catalogue and media setup for protected draft runs.
        self.helper = fixtures.WebappServerTest("test_run410_non_string_top_level_output_text_is_shape_failure")
        self.helper.setUp()
        self.addCleanup(self.helper.doCleanups)

    def run_draft(self, draft: dict, label: str):
        return self.helper._run_run410_protected_draft_fixture(provider_answer(draft), label)

    def test_answer_without_a_quote_basis_is_refused_as_no_quote_basis_and_names_its_rule(self):
        empty = {"quote_basis_sections": [], "line_items": [], "analysis_findings": [], "blocking_clarification_questions": [],
                 "project": {"booth_width": None, "booth_depth": None}}
        payload, result, records = self.run_draft(empty, "no-basis")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result.get("reason_code"), "no_quote_basis")
        self.assertEqual(result.get("error_code"), "DESIGN_REQUIRED")
        self.assertRegex(result["error_reference"], r"^ERR-[0-9A-F]{8}$")
        details = failure_details(records)
        self.assertEqual(set(details), set(FAILURE_EVENTS))
        for event, detail in details.items():
            with self.subTest(event=event):
                self.assertEqual(detail.get("normalization_rule"), "no_usable_quote_basis")
                self.assertEqual(detail.get("failure_boundary"), "application_normalization")
        serialized = json.dumps([result, records])
        for private in ("sk-test-observability", payload["client"]["name"], payload["images"][0]["data_url"]):
            self.assertNotIn(private, serialized)

    def test_an_answer_that_says_no_upload_shows_a_booth_is_refused_whatever_lines_it_holds(self):
        # ER-07 of the 7945aa1 rehearsal: a page of words gave a draft of 10 lines.
        lines = [{"id": "carpet", "tag": "Confirm", "text": "synthetic carpet tile", "quantity": 18, "unit": "sqm", "confidence_pct": 80}]
        rows = [{"section": "Floors", "quantity": 18, "unit": "sqm", "description": "synthetic carpet tile", "pricing_keyword": "",
                 "source_basis_line_id": "carpet", "price_mode": "Priced"}]
        drafted = {"quote_basis_sections": [{"id": "floors", "title": "Floors", "lines": lines}], "line_items": rows,
                   "analysis_findings": [], "project": {"booth_width": 6, "booth_depth": 3}}
        nothing = {**drafted, "quote_basis_sections": [], "line_items": []}
        unsized = {**drafted, "quote_basis_sections": [{"id": "floors", "title": "Floors", "lines": [{**lines[0], "quantity": None, "unit": None}]}], "line_items": []}
        refused = ("blocked", "no_quote_basis", "DESIGN_REQUIRED", "no_booth_shown", 1, 0)
        unsaid = ("drafted", None, None, None, 1, 1)
        for name, answer, expected in (
            ("no booth, with lines", {"booth_shown": False, **drafted}, refused),
            ("no booth, lines to size: never asked again", {"booth_shown": False, **unsized}, refused),
            ("no booth, nothing else", {"booth_shown": False}, refused),
            ("a booth", {"booth_shown": True, **drafted}, ("drafted", None, None, None, 1, 0)),
            # The AI saw the booth, so staff are not asked for booth renders.
            ("a booth, no lines", {"booth_shown": True, **nothing}, ("blocked", None, "ANALYSIS_FAILED", "booth_shown_without_lines", 1, 0)),
            # Only a real false refuses: a field the AI left out or filled with something else refuses no booth; the log says so.
            ("not said", drafted, unsaid),
            ("null", {"booth_shown": None, **drafted}, unsaid),
            ("the word false", {"booth_shown": "false", **drafted}, unsaid),
            ("0", {"booth_shown": 0, **drafted}, unsaid),
        ):
            with self.subTest(name):
                _, result, records = self.run_draft(answer, "booth-shown")
                calls = [record["details"] for record in records if record.get("event") == "ai_call_attempt"]
                rule = calls[-1].get("details", calls[-1]).get("normalization_rule")
                left_out = [record for record in records if record.get("event") == "draft_booth_shown_left_out"]
                self.assertEqual((result["status"], result.get("reason_code"), result.get("error_code"), rule, len(calls), len(left_out)), expected)
                self.assertNotIn("booth_shown", json.dumps(result))

    def test_the_prompt_asks_first_whether_an_upload_shows_a_booth(self):
        prompt = webapp.build_quote_draft_prompt(
            fixtures.valid_payload(), prompt_catalog=webapp.PromptCatalog([], 0), input_tokens=400_000,
            trade_know_how_pack=webapp.trade_know_how.active_pack())
        self.assertEqual(prompt.count(webapp.BOOTH_SHOWN_RULE), 1)
        self.assertLess(prompt.index("The JSON must start with booth_shown"), prompt.index("The JSON must have quote_basis_sections"))

    def test_an_error_inside_normalisation_names_its_class_without_its_text(self):
        answer = {"quote_basis_sections": [{"id": "floors", "title": "Floors", "lines": [
            {"id": "carpet", "tag": "Include", "text": "sqm synthetic carpet tile", "quantity": 36, "unit": "sqm", "confidence_pct": 90}]}],
            "line_items": [], "analysis_findings": [], "blocking_clarification_questions": [], "project": {"booth_width": 6, "booth_depth": 6}}
        with mock.patch.object(webapp, "unpack_ai_draft", side_effect=KeyError("PRIVATE_NORMALISATION_KEY")):
            _, result, records = self.run_draft(answer, "keyerror")
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("reason_code", result)
        self.assertEqual(result.get("error_code"), "ANALYSIS_FAILED")
        for event, detail in failure_details(records).items():
            with self.subTest(event=event):
                self.assertEqual(detail.get("normalization_rule"), "keyerror")
        self.assertNotIn("PRIVATE_NORMALISATION_KEY", json.dumps(records))

    def test_basis_lines_without_confidence_name_their_rule(self):
        sections = [{"id": "floors", "title": "Floors", "lines": [
            {"id": "carpet", "tag": "Include", "text": "sqm synthetic carpet tile", "quantity": 36, "unit": "sqm"}]}]
        with self.assertRaises(webapp.OpenAIAnalysisError) as raised:
            webapp.require_basis_confidence(sections)
        self.assertEqual(raised.exception.diagnostics.get("normalization_rule"), "missing_basis_confidence")
        self.assertEqual(webapp.safe_ai_output_diagnostics(raised.exception.diagnostics).get("normalization_rule"),
                         "missing_basis_confidence")

    def test_the_rule_is_a_kept_diagnostic_and_only_plain_names_pass(self):
        self.assertEqual(webapp.safe_ai_output_diagnostics({"normalization_rule": "no_usable_quote_basis"}),
                         {"normalization_rule": "no_usable_quote_basis"})
        self.assertEqual(webapp.safe_ai_output_diagnostics({"normalization_rule": "a rule with model text"}), {})


if __name__ == "__main__":
    unittest.main()
