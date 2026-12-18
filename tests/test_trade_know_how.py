"""#446 S5: the industry trade know-how pack the draft prompt reads; synthetic data and a mocked provider only."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_pricing_catalog_prompt as catalog_prompt
from tests import test_webapp as existing
from tests.test_openai_draft_request_contract import synthetic_pdf

webapp = existing.webapp
from webapp import draft_input_budget  # noqa: E402
trade_know_how = webapp.trade_know_how


def pack_document(pack_id, label, general, duplicates):
    return {"schema_version": 1, "id": pack_id, "label": label,
            "general_tips": general, "duplicate_tips": duplicates}


INTERIOR = pack_document(
    "interior", "synthetic interior fit-outs",
    ["Interior tip one: count each joinery unit by piece.", "Interior tip two: measure skirting by length."],
    ["Interior duplicate tip: one room seen from two corners is one room."],
)


def write_pack(root, document, name=None):
    path = Path(root) / f"{name or document['id']}.json"
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")
    return path


class TradeKnowHowPackTest(unittest.TestCase):
    def test_exhibition_pack_loads_within_the_prompt_limit(self):
        pack = trade_know_how.active_pack()
        self.assertEqual(pack.id, "exhibition")
        self.assertRegex(pack.sha256, r"^sha256:[0-9a-f]{64}$")
        text = pack.prompt_text()
        self.assertLessEqual(len(text), trade_know_how.MAX_PACK_PROMPT_CHARS)
        # The pack sits inside the draft request's text reserve with room to spare.
        self.assertLess(len(text), draft_input_budget.DRAFT_PROMPT_TEXT_RESERVE_CHARS // 4)
        for tip in (*pack.general_tips, *pack.duplicate_tips):
            self.assertIn(tip, text)
        self.assertEqual(pack.evidence(), {"trade_know_how_pack": "exhibition", "trade_know_how_sha256": pack.sha256})

    def test_pack_schema_is_default_deny(self):
        good = pack_document("synthetic", "synthetic booths", ["A tip."], ["A duplicate tip."])
        cases = {
            "extra key": {**good, "matches": {"carpet": "floor"}},
            "nested map tip": {**good, "general_tips": [{"carpet": "synthetic-floors-carpet"}]},
            "list tip": {**good, "general_tips": [["carpet", "floor"]]},
            "missing list": {key: value for key, value in good.items() if key != "duplicate_tips"},
            "empty list": {**good, "duplicate_tips": []},
            "blank tip": {**good, "general_tips": ["  "]},
            "multi-line tip": {**good, "general_tips": ["one\ntwo"]},
            "long tip": {**good, "general_tips": ["x" * (trade_know_how.MAX_TIP_CHARS + 1)]},
            "too many tips": {**good, "general_tips": ["A tip."] * (trade_know_how.MAX_TIPS_PER_LIST + 1)},
            "bad id": {**good, "id": "Synthetic Pack"},
            "bad version": {**good, "schema_version": 2},
            "bool version": {**good, "schema_version": True},
            "not an object": ["A tip."],
        }
        for case, document in cases.items():
            with self.subTest(case=case), self.assertRaises(trade_know_how.TradeKnowHowError):
                trade_know_how.parse_pack(json.dumps(document).encode(), expected_id="synthetic")
        with self.assertRaises(trade_know_how.TradeKnowHowError):
            trade_know_how.parse_pack(json.dumps(good).encode(), expected_id="other")
        with self.assertRaises(trade_know_how.TradeKnowHowError):
            trade_know_how.parse_pack(b"\xff{}", expected_id="synthetic")
        self.assertEqual(trade_know_how.parse_pack(json.dumps(good).encode(), expected_id="synthetic").id, "synthetic")

    def test_a_second_industry_pack_needs_no_code_change(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_pack(root, INTERIOR)
        pack = trade_know_how.load_pack("interior", root)
        self.assertIn("Interior tip one", pack.prompt_text())
        self.assertIn("synthetic interior fit-outs", pack.prompt_text())
        with self.assertRaises(trade_know_how.TradeKnowHowError):
            trade_know_how.load_pack("missing", root)
        with self.assertRaises(trade_know_how.TradeKnowHowError):
            trade_know_how.load_pack("../exhibition", root)


class DraftPromptPackTest(unittest.TestCase):
    """The pack reaches the prompt the provider receives, single-pass and batched; evidence keeps id and digest."""

    # The S2 harness: a saved synthetic reference and a provider that can only pick ids the prompt shows it.
    setUp = catalog_prompt.PromptCatalogTest.setUp
    payload = catalog_prompt.PromptCatalogTest.payload
    reply = catalog_prompt.PromptCatalogTest.reply

    def pack_tip(self):
        return trade_know_how.active_pack().general_tips[0]

    def test_draft_prompt_carries_the_pack_and_is_never_built_without_one(self):
        payload = self.payload()
        tip = self.pack_tip()
        with_pack = existing.draft_prompt(payload)
        self.assertIn(tip, with_pack)
        self.assertIn("Trade know-how for exhibition booths", with_pack)
        # PR 534 G2 L4: no draft runs without a pack, so the builder has no path that leaves the tips out.
        with self.assertRaises(AttributeError):
            existing.draft_prompt(payload, trade_know_how_pack=None)
        # The pack text is instructions before the quote context, never inside its JSON.
        self.assertLess(with_pack.index(tip), with_pack.index("Quote context JSON: "))

    def test_full_draft_sends_the_pack_and_records_only_its_id_and_digest(self):
        result = webapp.draft_quote_basis(self.payload())
        self.assertEqual(result["status"], "drafted")
        [prompt] = self.prompts
        pack = trade_know_how.active_pack()
        for tip in (*pack.general_tips, *pack.duplicate_tips):
            self.assertIn(tip, prompt)
        summary = webapp.forensic_result_summary(result)
        self.assertEqual(summary["trade_know_how"], {"pack": "exhibition", "sha256": pack.sha256})
        self.assertNotIn(self.pack_tip(), json.dumps(summary))
        self.assertNotIn("trade_know_how_pack", summary["pricing_draft_counts"])

    def test_batched_synthesis_prompt_carries_the_pack(self):
        payload = self.payload()
        payload["images"] = [{"name": "synthetic-plan.pdf", "data_url": synthetic_pdf(webapp.MAX_RENDERED_PDF_PAGES + 1)},
                             *payload["images"]]
        result = webapp.draft_quote_basis(payload)
        self.assertEqual(result["status"], "drafted")
        [synthesis] = self.prompts
        self.assertIn("Synthesize a single quote basis", synthesis)
        self.assertIn(self.pack_tip(), synthesis)
        self.assertIn(trade_know_how.active_pack().duplicate_tips[0], synthesis)

    def test_switching_the_active_pack_changes_the_prompt_without_code_change(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        write_pack(root, INTERIOR)
        with mock.patch.object(trade_know_how, "PACKS_ROOT", root), \
                mock.patch.object(trade_know_how, "ACTIVE_PACK_ID", "interior"):
            result = webapp.draft_quote_basis(self.payload())
        self.assertEqual(result["status"], "drafted")
        [prompt] = self.prompts
        self.assertIn("Interior tip one", prompt)
        self.assertNotIn(self.pack_tip(), prompt)
        self.assertEqual(webapp.forensic_result_summary(result)["trade_know_how"]["pack"], "interior")

    def test_a_broken_pack_stops_the_draft_before_any_ai_call(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        broken = {**INTERIOR, "id": "exhibition", "general_tips": [{"carpet": "floor"}]}
        for case, setup in (("missing", lambda: None), ("broken", lambda: write_pack(root, broken))):
            with self.subTest(case=case):
                setup()
                self.send.reset_mock()
                webapp.write_local_log.reset_mock()
                with mock.patch.object(trade_know_how, "PACKS_ROOT", root):
                    with mock.patch.object(webapp, "set_job_state") as state:
                        webapp.finish_draft_job("synthetic-job", self.payload())
                result = state.call_args.kwargs["result"]
                self.send.assert_not_called()
                self.assertEqual(result["status"], "failed")
                failure = next(call.args[1] for call in webapp.write_local_log.call_args_list
                               if call.args[0] == "draft_failed")
                self.assertEqual(failure["request_validation_stage"], "trade_know_how")
                self.assertEqual(failure["request_validation_reason"], "pack_invalid")
                self.assertNotIn("carpet", json.dumps(failure))


if __name__ == "__main__":
    unittest.main()
