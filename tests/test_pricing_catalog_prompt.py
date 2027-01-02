"""#446 S2: the draft prompt carries every pricing reference row; synthetic data and a mocked provider only."""
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_webapp as existing
from tests.gateway_test_support import install_mock_responses_transport, json_response
from tests.test_openai_draft_request_contract import synthetic_pdf
from webapp import draft_input_budget as budget

webapp = existing.webapp
REFERENCE_ID = "synthetic-250-row-reference"
ROW_COUNT = 250


def row_id(number):
    return f"synthetic-row-{number:03d}"


def synthetic_rows(count=ROW_COUNT):
    return [{
        "id": row_id(number), "section": "Synthetic",
        "description": f"nos synthetic module {number:03d}", "unit_hint": "nos",
        "sale_unit_price": 10 + number, "match_terms": [f"synthetic module {number:03d}"],
        "object_families": [f"synthetic module {number:03d}"],
    } for number in range(1, count + 1)]


def prompt_catalog_ids(prompt):
    """The ids the model is shown: the `pricing_catalog` of the prompt's quote context JSON."""
    start = prompt.index("Quote context JSON: ") + len("Quote context JSON: ")
    context, _end = json.JSONDecoder().raw_decode(prompt[start:])
    return [row["id"] for row in context["pricing_catalog"]]


class PromptCatalogTest(unittest.TestCase):
    def setUp(self):
        install_mock_responses_transport(self)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        existing.write_test_pricing_reference(root, REFERENCE_ID, synthetic_rows())
        for patch in (
            mock.patch.object(webapp, "pricing_references_root", return_value=root),
            mock.patch.object(webapp, "bundled_pricing_references_root", return_value=root / "empty"),
            mock.patch.object(webapp, "profiles_root", return_value=existing.QUOTE_GENERATOR_FIXTURE_ROOT / "profiles"),
            mock.patch.object(webapp, "read_dotenv_value", side_effect=existing.synthetic_draft_dotenv_value),
            mock.patch.object(webapp, "write_local_log", return_value=True),
            mock.patch.object(webapp, "append_ai_attempt_telemetry", return_value={}),
        ):
            self.enterContext(patch)
        self.prompts = []
        self.send = self.enterContext(mock.patch.object(webapp.urllib.request, "urlopen", side_effect=self.reply))

    def payload(self):
        payload = existing.valid_payload()
        payload.pop("pricing_reference", None)
        payload["pricing_reference_id"] = REFERENCE_ID
        payload["quote_basis_sections"] = []
        payload["line_items"] = []
        return payload

    def reply(self, request, **_kwargs):
        """A provider that, like the model, can only choose ids the prompt showed it."""
        body = json.loads(request.data)
        parts = body["input"][0]["content"]
        prompt = parts[0]["text"]
        if prompt.startswith("Inspect each attached visual"):
            return json_response(body["model"], {"observations": ["Observed synthetic modules"] * (len(parts) - 1)})
        self.prompts.append(prompt)
        shown = set(prompt_catalog_ids(prompt))
        lines, rows = [], []
        for number in (5, 230):
            line_id = f"module-{number}"
            text = f"[ nos synthetic module {number:03d} ] - centre"
            keyword = row_id(number) if row_id(number) in shown else ""
            lines.append({"id": line_id, "tag": "Confirm", "text": text, "quantity": 2, "unit": "nos",
                          "confidence_pct": 90, **({"pricing_keyword": keyword} if keyword else {})})
            rows.append({"source_basis_line_id": line_id, "section": "Synthetic", "description": text,
                         "quantity": 2, "unit": "nos", "pricing_keyword": keyword})
        return json_response(body["model"], {
            "project": {"booth_width": 6, "booth_depth": 6},
            "quote_basis_sections": [{"id": "synthetic", "title": "Synthetic", "lines": lines}],
            "line_items": rows,
        })

    def test_all_250_rows_reach_the_draft_prompt(self):
        expected = [row_id(number) for number in range(1, ROW_COUNT + 1)]
        snapshot_payload = self.payload()
        snapshot_payload["_pricing_reference_snapshot"] = webapp.capture_pricing_reference_snapshot(snapshot_payload)
        self.assertIsNotNone(snapshot_payload["_pricing_reference_snapshot"])
        for source, payload in (("file", self.payload()), ("snapshot", snapshot_payload)):
            with self.subTest(source=source):
                catalog = webapp.prompt_catalog_for_payload(payload)
                self.assertEqual(prompt_catalog_ids(existing.draft_prompt(payload)), expected)
                self.assertEqual([row["id"] for row in catalog.rows], expected)
                self.assertEqual(catalog.forensic_counts(), {"catalog_rows_sent": ROW_COUNT, "catalog_rows_omitted": 0})

    def test_batched_synthesis_prompt_carries_every_row(self):
        payload = self.payload()
        payload["images"] = [{"name": "synthetic-plan.pdf", "data_url": synthetic_pdf(webapp.MAX_RENDERED_PDF_PAGES + 1)}, *payload["images"]]
        result = webapp.draft_quote_basis(payload)
        self.assertEqual(result["status"], "drafted")
        self.assertGreater(self.send.call_count, 1)
        [synthesis] = self.prompts
        self.assertIn("Synthesize a single quote basis", synthesis)
        self.assertEqual(len(prompt_catalog_ids(synthesis)), ROW_COUNT)
        # The reserve counts what the synthesis adds to the prompt, here with its short observations, and the index of as
        # many catalogue pictures as one draft sends.
        added = synthesis[synthesis.index("Synthesize a single quote basis"):]
        pictures = [{"index": 1, "id": "x" * 80, "section": "y" * 60, "description": "z" * 180, "source": "w" * 80}]
        index = webapp.catalog_visual_prompt_text(pictures * webapp.MAX_PROMPT_CATALOG_VISUAL_IMAGES)
        self.assertLess(len(added) + len(index), budget.DRAFT_ADDED_TEXT_CHARS)
        by_line = {row["source_basis_line_id"]: row for row in result["line_items"]}
        self.assertEqual(by_line["module-230"]["pricing_authority"]["variant"], "catalog")
        self.assertEqual(webapp.forensic_result_summary(result)["pricing_draft_counts"]["catalog_rows_sent"], ROW_COUNT)

    def test_row_230_is_matched_and_granted_like_row_5_with_sent_counts(self):
        result = webapp.draft_quote_basis(self.payload())
        self.assertEqual(result["status"], "drafted")
        self.assertEqual(self.send.call_count, 1)
        self.assertEqual(len(prompt_catalog_ids(self.prompts[0])), ROW_COUNT)
        by_line = {row["source_basis_line_id"]: row for row in result["line_items"]}
        for number in (5, 230):
            with self.subTest(row=number):
                row = by_line[f"module-{number}"]
                self.assertEqual(row["pricing_keyword"], row_id(number))
                self.assertEqual(row["pricing_authority"]["variant"], "catalog")
                self.assertEqual(row["pricing_authority"]["price"], 10 + number)
        seal = result.get("pricing_analysis_seal")
        self.assertIsNotNone(seal)
        approved = json.loads(json.dumps(result["quote_basis_sections"]))
        for section in approved:
            for line in section["lines"]:
                if line.get("id") in {"module-5", "module-230"}:
                    line["tag"] = "Include"
        reviewed = webapp.normalize_line_items_for_quote_basis_review({
            **self.payload(), "quote_basis_sections": approved,
            "line_items": result["line_items"], "pricing_analysis_seal": seal,
        })
        granted = {row["source_basis_line_id"]: row["pricing_basis_amount"] for row in reviewed}
        self.assertEqual(granted, {"module-5": 2 * 15, "module-230": 2 * 240})
        summary = webapp.forensic_result_summary(result)
        self.assertEqual(summary["pricing_draft_counts"]["catalog_rows_sent"], ROW_COUNT)
        self.assertEqual(summary["pricing_draft_counts"]["catalog_rows_omitted"], 0)

    def test_rows_left_out_of_the_analysis_are_told_to_staff(self):
        # PR 514 G2 L4: a save refuses a row with no description, so only an older saved reference can hold one.
        incomplete = [{**row, "description": blank} for row, blank in zip(synthetic_rows(), ("", "  "))]
        findings = {}
        for left_out in (0, 1, 2):
            existing.write_test_pricing_reference(
                webapp.pricing_references_root(), REFERENCE_ID, incomplete[:left_out] + synthetic_rows()[left_out:])
            result = webapp.draft_quote_basis(self.payload())
            self.assertEqual(webapp.forensic_result_summary(result)["pricing_draft_counts"]["catalog_rows_omitted"], left_out)
            self.assertEqual(len(prompt_catalog_ids(self.prompts[-1])), ROW_COUNT - left_out)
            findings[left_out] = result.get("analysis_findings")
        self.assertEqual(findings, {0: None, 1: [{"id": "pricing-reference-rows-left-out", "text": (
            "1 row of the pricing reference was left out of this analysis because it has no description, so no line "
            "could be matched to it. Ask an admin to add the description in Settings > Pricing Reference, then press "
            "Re-Analyse.")}], 2: [{"id": "pricing-reference-rows-left-out", "text": (
                "2 rows of the pricing reference were left out of this analysis because they have no description, so no "
                "line could be matched to them. Ask an admin to add the descriptions in Settings > Pricing Reference, "
                "then press Re-Analyse.")}]})

    def test_the_ai_is_told_that_an_items_price_pays_for_that_item_only(self):
        """#446 row 92: staff and API quotes share this prompt (`test_staff_and_api_same_quote`)."""
        prompt = existing.draft_prompt(self.payload())
        self.assertIn("Generic word overlap alone is not enough. An item's price pays for that item only. When a line asks only for a job done to such an item, or only for something "
                      "else used with it, do not choose that item: leave pricing_keyword empty, unless pricing_catalog lists that job or thing itself. ", prompt)

    def test_prompt_builder_never_builds_its_own_rows(self):
        # PR 514 G2 L5: a caller that passes no prompt catalogue cannot get a prompt that skipped the size stop.
        with self.assertRaises(TypeError):
            webapp.build_quote_draft_prompt(self.payload())

    def test_prompt_builder_runs_the_size_stop_itself(self):
        payload = self.payload()
        payload["_pricing_reference_snapshot"] = webapp.capture_pricing_reference_snapshot(payload)
        catalog = webapp.prompt_catalog_for_payload(payload)
        pack = webapp.trade_know_how.active_pack()
        fits = self.fitting_input_tokens(payload)
        self.assertEqual(prompt_catalog_ids(webapp.build_quote_draft_prompt(
            payload, prompt_catalog=catalog, input_tokens=fits, trade_know_how_pack=pack)),
            [row["id"] for row in catalog.rows])
        with self.assertRaises(webapp.OpenAIAnalysisError) as stopped:
            webapp.build_quote_draft_prompt(payload, prompt_catalog=catalog, input_tokens=fits - 1,
                                            trade_know_how_pack=pack)
        self.assertEqual(stopped.exception.diagnostics["request_validation_stage"], "pricing_catalog")
        self.assertEqual(stopped.exception.diagnostics["request_validation_reason"], "pricing_reference_too_large")

    # PR 514 G2 L2 (owner INT-SQAG-202612140001): the stop follows the draft route's own input size.
    def fitting_input_tokens(self, payload):
        """The smallest route input size whose stop lets this payload's catalogue through, read as a draft
        reads it: from the captured pricing reference snapshot."""
        captured = {**payload, "_pricing_reference_snapshot": webapp.capture_pricing_reference_snapshot(payload)}
        prompt_chars = len(json.dumps(webapp.prompt_catalog_for_payload(captured).rows, ensure_ascii=True))
        return webapp.DRAFT_INPUT_RESERVE_TOKENS + -(-prompt_chars // webapp.DRAFT_CHARS_PER_TOKEN)

    def with_input_tokens(self, standard, high_quality):
        values = {"OPENROUTER_DRAFT_INPUT_TOKENS": str(standard),
                  "OPENROUTER_DRAFT_HIGH_QUALITY_INPUT_TOKENS": str(high_quality)}
        return mock.patch.object(webapp, "read_dotenv_value",
                                 side_effect=lambda name: values.get(name, existing.synthetic_draft_dotenv_value(name)))

    def finish_job(self, payload):
        with mock.patch.object(webapp, "set_job_state") as state:
            webapp.finish_draft_job("synthetic-job", payload)
        return state.call_args.kwargs["result"]

    def test_each_draft_mode_stops_on_its_own_route_input_size(self):
        # The other mode's route is set too small, so a pass proves each mode reads only its own key.
        for mode, other_mode in (("standard", "high_quality"), ("high_quality", "standard")):
            payload = {**self.payload(), "analysis_mode": mode}
            fits = self.fitting_input_tokens(payload)
            for case, size in (("fits", fits), ("short", fits - 1)):
                with self.subTest(mode=mode, case=case):
                    self.send.reset_mock()
                    routes = {mode: size, other_mode: fits - 1 if case == "fits" else fits}
                    with self.with_input_tokens(routes["standard"], routes["high_quality"]):
                        if case == "fits":
                            result = webapp.draft_quote_basis(payload)
                            self.assertEqual(result["status"], "drafted")
                            self.assertEqual(self.send.call_count, 1)
                            continue
                        result = self.finish_job(payload)
                    self.send.assert_not_called()
                    self.assertEqual(result["status"], "failed")
                    self.assertEqual(result["limit_message"], webapp.PRICING_REFERENCE_TOO_LARGE_MESSAGE)

    def test_draft_route_with_no_room_beyond_the_reserve_is_a_configuration_error(self):
        # A route too small for the rest of a draft request fails as configuration, never as a too-large reference.
        for size in (1000, None):
            size = size or webapp.DRAFT_INPUT_RESERVE_TOKENS
            with self.subTest(size=size):
                self.send.reset_mock()
                webapp.write_local_log.reset_mock()
                with self.with_input_tokens(size, size):
                    result = self.finish_job(self.payload())
                self.send.assert_not_called()
                self.assertEqual(result["status"], "failed")
                self.assertNotEqual(result.get("limit_message"), webapp.PRICING_REFERENCE_TOO_LARGE_MESSAGE)
                failure = next(call.args[1] for call in webapp.write_local_log.call_args_list
                               if call.args[0] == "draft_failed")
                self.assertNotEqual(failure.get("request_validation_reason"), "pricing_reference_too_large")

    def test_reference_too_large_for_one_request_stops_before_any_ai_call(self):
        payload = self.payload()
        size = self.fitting_input_tokens(payload) - 1
        with self.with_input_tokens(size, size):
            result = self.finish_job(payload)
        self.send.assert_not_called()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["limit_message"], webapp.PRICING_REFERENCE_TOO_LARGE_MESSAGE)
        self.assertIn(webapp.PRICING_REFERENCE_TOO_LARGE_MESSAGE, result["errors"][0])
        self.assertIn(result["error_reference"], result["errors"][0])
        failure = next(call.args[1] for call in webapp.write_local_log.call_args_list if call.args[0] == "draft_failed")
        self.assertEqual(failure["request_validation_stage"], "pricing_catalog")
        self.assertEqual(failure["request_validation_reason"], "pricing_reference_too_large")
        self.assertEqual(failure["catalog_rows_total"], ROW_COUNT)
        self.assertEqual(failure["draft_input_tokens"], size)
        limit = (size - webapp.DRAFT_INPUT_RESERVE_TOKENS) * webapp.DRAFT_CHARS_PER_TOKEN
        self.assertEqual(failure["catalog_prompt_char_limit"], limit)
        self.assertGreater(failure["catalog_prompt_chars"], limit)
        self.assertNotIn("synthetic module", json.dumps(failure))

    def long_quote(self, line_count):
        """A quote of this many lines analysed again with its clarification answers, as the page sends it."""
        lines = [{"id": f"line-{number}", "tag": "Confirm", "text": f"synthetic fitting {number:04d} with trim and shelf",
                  "quantity": 12, "unit": "nos", "confidence_pct": 90} for number in range(line_count)]
        return {**self.payload(), "user_feedback": "Use these clarification answers to generate the final Quote Basis.",
                "quote_basis_sections": [{"id": "synthetic", "title": "Synthetic", "lines": lines}],
                "line_items": [{"section": "Synthetic", "quantity": 12, "unit": "nos", "description": line["text"],
                                "source_basis_line_id": line["id"]} for line in lines]}

    def stopped(self, payload, size):
        """What staff read and what the log keeps when this route input size stops the draft before any AI call."""
        self.send.reset_mock()
        webapp.write_local_log.reset_mock()
        with self.with_input_tokens(size, size):
            result = self.finish_job(payload)
        self.send.assert_not_called()
        self.assertEqual(result["status"], "failed")
        return result, next(call.args[1] for call in webapp.write_local_log.call_args_list if call.args[0] == "draft_failed")

    def test_a_quote_whose_own_text_is_too_long_is_told_so_and_not_to_shorten_the_pricing_reference(self):
        # PR 676 G2 L5: the reference fits this route on its own, with room to spare.
        size = self.fitting_input_tokens(self.payload()) + 5_000
        with self.with_input_tokens(size, size):
            self.assertEqual(webapp.draft_quote_basis(self.payload())["status"], "drafted")
        # Enough lines that their text alone passes the whole input, so the rows' own limit falls below zero.
        result, failure = self.stopped(self.long_quote(700), size)
        message = result["limit_message"]
        self.assertTrue(message.startswith("This quote's own text is too long for one AI analysis"), message)
        self.assertNotIn("pricing reference", message.lower())
        self.assertNotIn("admin", message.lower())
        self.assertNotRegex(message, "[0-9]")  # No row limit is named: the owner wants none.
        self.assertIn(message, result["errors"][0])
        self.assertIn(result["error_reference"], result["errors"][0])
        self.assertEqual((failure["request_validation_stage"], failure["request_validation_reason"]),
                         ("request_envelope", "quote_text_too_large"))
        self.assertEqual((failure["catalog_rows_total"], failure["draft_input_tokens"]), (ROW_COUNT, size))
        self.assertLess(failure["catalog_prompt_char_limit"], 0)
        over = failure["quote_text_chars"] - budget.DRAFT_PROMPT_TEXT_RESERVE_CHARS
        self.assertEqual(failure["catalog_prompt_char_limit"],
                         (size - budget.DRAFT_INPUT_RESERVE_TOKENS) * budget.DRAFT_CHARS_PER_TOKEN - over)
        self.assertNotIn("synthetic fitting", json.dumps(failure))

    def test_when_only_the_two_together_are_too_long_the_message_names_the_quote(self):
        # Neither part is too long alone. The quote passed the room kept for it and the reference did not, and
        # shortening the quote always lets the analysis run, which staff can do without an admin.
        fits = self.fitting_input_tokens(self.payload())
        quote = self.long_quote(200)
        result, failure = self.stopped(quote, fits)
        self.assertTrue(result["limit_message"].startswith("This quote's own text is too long"), result["limit_message"])
        self.assertGreater(failure["catalog_prompt_char_limit"], 0)
        self.assertLess(failure["quote_text_chars"] - budget.DRAFT_PROMPT_TEXT_RESERVE_CHARS,
                        (fits - budget.DRAFT_INPUT_RESERVE_TOKENS) * budget.DRAFT_CHARS_PER_TOKEN)
        # The message's advice works: the same quote with fewer lines runs on the same reference and route.
        with self.with_input_tokens(fits, fits):
            self.assertEqual(webapp.draft_quote_basis(self.long_quote(40))["status"], "drafted")
        # A reference too long on its own stays the reference's, however long the quote is: no quote would fit it.
        result, failure = self.stopped(quote, fits - 1)
        self.assertEqual(result["limit_message"], webapp.PRICING_REFERENCE_TOO_LARGE_MESSAGE)
        self.assertEqual(failure["request_validation_reason"], "pricing_reference_too_large")

    def test_a_row_outside_ascii_counts_a_token_for_each_character_it_is_sent_as(self):
        # The prompt sends such a character as an escape of six characters, and its digits can each be a token. At two
        # characters a token, a reference in Chinese could pass the stop and not fit the model (PR 526 G2 L3).
        words = "\u5c55\u53f0\u5730\u6bef"
        rows = [{**row, "description": f"nos {words} {number:03d}", "match_terms": [words]}
                for number, row in enumerate(synthetic_rows(), start=1)]
        existing.write_test_pricing_reference(webapp.pricing_references_root(), REFERENCE_ID, rows)
        payload = self.payload()
        payload["_pricing_reference_snapshot"] = webapp.capture_pricing_reference_snapshot(payload)
        catalog = webapp.prompt_catalog_for_payload(payload)
        text = json.dumps(catalog.rows, ensure_ascii=True)
        escapes = text.count("\\u")
        self.assertGreater(escapes, 8 * ROW_COUNT - 1)
        most_tokens = 6 * escapes + (len(text) - 6 * escapes + 1) // webapp.DRAFT_CHARS_PER_TOKEN
        fits = webapp.DRAFT_INPUT_RESERVE_TOKENS + most_tokens
        catalog.require_fits(fits)
        with self.assertRaises(webapp.OpenAIAnalysisError) as stopped:
            catalog.require_fits(fits - 1)
        self.assertEqual(stopped.exception.diagnostics["request_validation_reason"], "pricing_reference_too_large")


class DraftReserveTest(unittest.TestCase):
    """Each part of the input size kept free for the rest of a draft request (PR 526 G2 L3)."""

    def test_an_image_counts_at_least_what_the_provider_charges_for_the_largest_one(self):
        # OpenAI's image guide: 32 x 32 pixel patches, at most 2,500 of them at high detail, 1.2 tokens each.
        def tokens(width, height):
            return math.ceil(min(math.ceil(width / 32) * math.ceil(height / 32), 2_500) * 1.2)

        edge = webapp.AI_IMAGE_LONG_EDGE_PX
        self.assertEqual(tokens(edge, edge), 3_000)
        self.assertEqual(max(tokens(edge, side) for side in range(1, edge + 1)), tokens(edge, edge))
        self.assertGreaterEqual(budget.DRAFT_IMAGE_TOKENS, tokens(edge, edge))

    def test_the_reserve_holds_the_largest_request_of_either_kind(self):
        text = budget.DRAFT_PROMPT_TEXT_RESERVE_CHARS / budget.DRAFT_CHARS_PER_TOKEN
        # A closely printed A4 page holds some 4,000 characters, and an attached PDF is sent with its pages' text.
        pages = webapp.MAX_RENDERED_PDF_PAGES
        single = text + pages * 2 * 4_000 / budget.DRAFT_CHARS_PER_TOKEN + 3_000 * (
            webapp.MAX_REFERENCE_IMAGES + 2 * pages + webapp.MAX_PROMPT_CATALOG_VISUAL_IMAGES)
        observations = webapp.MAX_DRAFT_BATCH_CALLS * webapp.MAX_DRAFT_BATCH_RESULT_CHARS / budget.DRAFT_CHARS_PER_TOKEN
        synthesis = text + observations + 3_000 * webapp.MAX_PROMPT_CATALOG_VISUAL_IMAGES
        self.assertGreaterEqual(budget.DRAFT_INPUT_RESERVE_TOKENS, max(single, synthesis))

    def prompts(self, line_count, rows, input_tokens):
        """The prompt of a first analysis (no lines), or of one again on a quote of this many lines."""
        lines = [{"id": f"line-{number}", "tag": "Confirm", "text": f"synthetic module {number:03d} with trim and shelf " * 2,
                  "quantity": 12, "unit": "nos", "confidence_pct": 90} for number in range(line_count)]
        payload = existing.valid_payload()
        if lines:
            payload |= {"user_feedback": "Make the counter longer.",
                        "quote_basis_sections": [{"id": "synthetic", "title": "Synthetic", "lines": lines}],
                        "line_items": [{"section": "Synthetic", "quantity": 12, "unit": "nos", "description": line["text"],
                                        "source_basis_line_id": line["id"]} for line in lines]}
        with mock.patch.object(webapp, "profile_defaults_source_for_payload", return_value={}):
            return webapp.build_quote_draft_prompt(payload, prompt_catalog=webapp.PromptCatalog(rows, len(rows)), input_tokens=input_tokens,
                                                   trade_know_how_pack=webapp.trade_know_how.active_pack())

    def test_the_lines_of_a_long_quote_analysed_again_leave_the_reference_less_room(self):
        # Their text was never counted, so from some 80 lines on it could pass the reserve and not fit (PR 526 G2 L3).
        rows = synthetic_rows()
        row_chars = len(json.dumps(rows))
        alone = budget.DRAFT_INPUT_RESERVE_TOKENS + -(-row_chars // budget.DRAFT_CHARS_PER_TOKEN)
        for line_count in (0, 40):
            self.assertIn("Quote context JSON", self.prompts(line_count, rows, alone))
        text = len(self.prompts(200, rows, 10 * alone)) - row_chars + budget.DRAFT_ADDED_TEXT_CHARS
        self.assertGreater(text, budget.DRAFT_PROMPT_TEXT_RESERVE_CHARS)
        fits = budget.DRAFT_INPUT_RESERVE_TOKENS + -(-(row_chars + text - budget.DRAFT_PROMPT_TEXT_RESERVE_CHARS) // budget.DRAFT_CHARS_PER_TOKEN)
        self.prompts(200, rows, fits)
        with self.assertRaises(webapp.OpenAIAnalysisError) as stopped:
            self.prompts(200, rows, fits - 1)
        self.assertEqual(stopped.exception.diagnostics["request_validation_reason"], "quote_text_too_large")


if __name__ == "__main__":
    unittest.main()
