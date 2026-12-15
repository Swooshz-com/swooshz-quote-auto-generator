"""#334 row 4 (slice R1): no pricing id outside the selected pricing reference leaves a draft.

Synthetic reference and replies through the real draft path with a mocked provider only; no paid AI.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_webapp as existing
from tests.gateway_test_support import install_mock_responses_transport, json_response, revise_line_reply
from tests.test_openai_draft_request_contract import synthetic_pdf

webapp = existing.webapp
REFERENCE_ID = "synthetic-containment-reference"
FOREIGN_ID = "syn-made-up-99"
PANEL, STOOL = "syn-panel", "syn-stool"
REFERENCE_ROWS = [
    {"id": PANEL, "section": "Synthetic", "description": "synthetic wall panel", "unit_hint": "sqm",
     "sale_unit_price": 14.4, "match_terms": ["synthetic wall panel"], "object_families": ["wall panel"]},
    {"id": STOOL, "section": "Synthetic", "description": "synthetic bar stool", "unit_hint": "nos",
     "sale_unit_price": 21, "match_terms": ["synthetic bar stool"], "object_families": ["stool"]},
]
PANEL_TEXT = "[ synthetic wall panel ] - back wall"
SOFA_TEXT = "custom curved lounge sofa in teal"
STOOL_TEXT = "[ synthetic bar stool ] - counter"


def basis_line(line_id, text, quantity, unit, keyword=""):
    return {"id": line_id, "tag": "Confirm", "text": text, "quantity": quantity, "unit": unit,
            "confidence_pct": 80, **({"pricing_keyword": keyword} if keyword else {})}


def provider_row(line_id, text, quantity, unit, keyword):
    # The AI also states a price it may not set; the server drops it.
    return {"source_basis_line_id": line_id, "section": "Synthetic", "description": text,
            "quantity": quantity, "unit": unit, "pricing_keyword": keyword, "unit_price_override": 450}


def provider_reply(object_line_id, object_text, object_quantity, object_unit, *, line_keyword, row_keyword, project=None):
    """The walk's reply: one catalogue line, plus one object whose row names `row_keyword`."""
    return {
        "project": project or {"booth_width": 6, "booth_depth": 6},
        "quote_basis_sections": [{"id": "synthetic", "title": "Synthetic", "lines": [
            basis_line("panel", PANEL_TEXT, 12, "sqm", PANEL),
            basis_line(object_line_id, object_text, object_quantity, object_unit, line_keyword),
        ]}],
        "line_items": [
            provider_row("panel", PANEL_TEXT, 12, "sqm", PANEL),
            provider_row(object_line_id, object_text, object_quantity, object_unit, row_keyword),
        ],
    }


def sofa_reply(*, line_keyword="", row_keyword=FOREIGN_ID, project=None):
    return provider_reply("sofa", SOFA_TEXT, 1, "nos", line_keyword=line_keyword, row_keyword=row_keyword, project=project)


def foreign_id_paths(value, path=""):
    """Every place in a JSON value where the invented id appears."""
    if isinstance(value, dict):
        return [found for key, item in value.items() for found in foreign_id_paths(item, f"{path}.{key}")]
    if isinstance(value, list):
        return [found for index, item in enumerate(value) for found in foreign_id_paths(item, f"{path}[{index}]")]
    return [path] if isinstance(value, str) and FOREIGN_ID in value else []


def rows_by_line(result):
    return {row["source_basis_line_id"]: row for row in result["line_items"]}


def lines_by_id(result):
    return {line["id"]: line for section in result["quote_basis_sections"] for line in section["lines"]}


class PricingIdContainmentTest(unittest.TestCase):
    def setUp(self):
        install_mock_responses_transport(self)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        existing.write_test_pricing_reference(root, REFERENCE_ID, REFERENCE_ROWS)
        for patch in (
            mock.patch.object(webapp, "pricing_references_root", return_value=root),
            mock.patch.object(webapp, "bundled_pricing_references_root", return_value=root / "empty"),
            mock.patch.object(webapp, "profiles_root", return_value=existing.QUOTE_GENERATOR_FIXTURE_ROOT / "profiles"),
            mock.patch.object(webapp, "read_dotenv_value", side_effect=existing.synthetic_draft_dotenv_value),
            mock.patch.object(webapp, "write_local_log", return_value=True),
            mock.patch.object(webapp, "append_ai_attempt_telemetry", return_value={}),
        ):
            self.enterContext(patch)
        self.reply = None
        self.enterContext(mock.patch.object(webapp.urllib.request, "urlopen", side_effect=self.answer))

    def answer(self, request, **_kwargs):
        body = json.loads(request.data)
        parts = body["input"][0]["content"]
        if parts[0]["text"].startswith("Inspect each attached visual"):
            return json_response(body["model"], {"observations": ["Observed synthetic booth objects"] * (len(parts) - 1)})
        return json_response(body["model"], self.reply)

    def payload(self):
        payload = existing.valid_payload()
        payload.pop("pricing_reference", None)
        payload["pricing_reference_id"] = REFERENCE_ID
        payload["quote_basis_sections"] = []
        payload["line_items"] = []
        payload["quote_session"] = {"session_id": "quote-r1-containment"}
        return payload

    def draft(self, reply, payload=None):
        self.reply = reply
        result = webapp.draft_quote_basis(payload or self.payload())
        self.assertEqual(result["status"], "drafted")
        return result

    def assert_object_row_unmatched_without_id(self, row):
        self.assertEqual(row["pricing_keyword"], "")
        self.assertEqual(row["status"], "unmatched")
        self.assertEqual(row["pricing_authority"]["variant"], "none")
        self.assertEqual(row["pricing_authority"]["context"]["pricing_keyword"], "")
        for price_field in ("effective_unit_price", "unit_price_override", "catalog_unit_price", "approved_quote_amount"):
            self.assertNotIn(price_field, row)

    def assert_catalogue_row_priced(self, result):
        panel = rows_by_line(result)["panel"]
        self.assertEqual(panel["pricing_keyword"], PANEL)
        self.assertEqual(panel["pricing_authority"]["variant"], "catalog")
        self.assertEqual(panel["pricing_authority"]["catalog_item_id"], PANEL)
        self.assertEqual(panel["effective_unit_price"], 14.4)
        self.assertEqual(panel["pricing_basis_amount"], 172.8)

    def test_invented_id_on_a_line_item_is_cleared_and_the_row_stays_unmatched(self):
        # The G0 walk: the basis line has no id, its row names one the reference does not hold.
        result = self.draft(sofa_reply())
        self.assertEqual(foreign_id_paths(result), [])
        self.assert_object_row_unmatched_without_id(rows_by_line(result)["sofa"])
        self.assertEqual(lines_by_id(result)["sofa"]["tag"], "Custom")
        self.assertNotIn("pricing_keyword", lines_by_id(result)["sofa"])
        self.assert_catalogue_row_priced(result)

    def test_no_basis_line_and_row_pairing_lets_an_invented_id_through(self):
        cases = {
            "basis line names a valid id for another object": sofa_reply(line_keyword=STOOL),
            "basis line names the same invented id": sofa_reply(line_keyword=FOREIGN_ID),
            "basis line names an invented id, row names none": sofa_reply(line_keyword=FOREIGN_ID, row_keyword=""),
            "basis line quotes a reference row by id": provider_reply(
                "stool", STOOL_TEXT, 2, "nos", line_keyword=STOOL, row_keyword=FOREIGN_ID),
        }
        for name, reply in cases.items():
            with self.subTest(name):
                result = self.draft(reply)
                self.assertEqual(foreign_id_paths(result), [])
                object_line_id = "stool" if "quotes a reference row" in name else "sofa"
                # Clearing the id never grants a price: the pair stays unmatched as before.
                self.assert_object_row_unmatched_without_id(rows_by_line(result)[object_line_id])
                self.assertEqual(lines_by_id(result)[object_line_id]["tag"], "Custom")
                self.assert_catalogue_row_priced(result)

    def test_re_analyse_batched_and_applied_staff_size_drafts_hold_no_invented_id(self):
        first = self.draft(sofa_reply(row_keyword=""))
        re_analyse = self.payload()
        re_analyse["quote_basis_sections"] = first["quote_basis_sections"]
        re_analyse["line_items"] = first["line_items"]
        re_analyse["pricing_analysis_seal"] = first["pricing_analysis_seal"]
        batched = self.payload()
        batched["images"] = [{"name": "synthetic-plan.pdf", "data_url": synthetic_pdf(webapp.MAX_RENDERED_PDF_PAGES + 1)},
                             *batched["images"]]
        staff_size = self.payload()
        staff_size["project"].pop("booth_width", None)
        staff_size["project"].pop("booth_depth", None)
        staff_size["project"]["known_details"] = "Booth is 93 sqm, 2 open sides"
        staff_size_reply = sofa_reply(project={"booth_width": 6, "booth_depth": 6, "staff_booth_size": {
            "booth_width": None, "booth_depth": None, "booth_area_sqm": 93, "stated": "clear"}})
        for name, payload, reply in (
            ("re-analyse over a saved draft", re_analyse, sofa_reply()),
            ("batched large PDF synthesis", batched, sofa_reply()),
            ("applied staff booth size", staff_size, staff_size_reply),
        ):
            with self.subTest(name):
                result = self.draft(reply, payload)
                self.assertEqual(foreign_id_paths(result), [])
                self.assert_object_row_unmatched_without_id(rows_by_line(result)["sofa"])
                if name == "applied staff booth size":
                    applied = result["known_details_size_proposal"]["applied"]
                    self.assert_object_row_unmatched_without_id(rows_by_line(applied)["sofa"])

    def test_cleared_row_is_deferred_saved_and_briefed_like_a_row_sent_without_an_id(self):
        offers = {}
        for name, row_keyword in (("invented id", FOREIGN_ID), ("no id", "")):
            result = self.draft(sofa_reply(row_keyword=row_keyword))
            offers[name] = result
            self.assertTrue(rows_by_line(result)["sofa"].get("unmatched_pricing_offer"), name)
        result = offers["invented id"]
        self.assertEqual(
            {key: value for key, value in rows_by_line(result)["sofa"].items() if key != "unmatched_pricing_offer"},
            {key: value for key, value in rows_by_line(offers["no id"])["sofa"].items() if key != "unmatched_pricing_offer"},
        )
        # Staff confirm the line and defer its price; the saved state goes back through the
        # normalize route and into the generator brief.
        saved = self.payload()
        saved["quote_basis_sections"] = copy.deepcopy(result["quote_basis_sections"])
        saved["line_items"] = copy.deepcopy(result["line_items"])
        saved["pricing_analysis_seal"] = result["pricing_analysis_seal"]
        lines_by_id(saved)["sofa"]["custom_confirmed"] = True
        lines_by_id(saved)["panel"]["tag"] = "Include"
        sofa_row = rows_by_line(saved)["sofa"]
        sofa_row["deferred_pricing"] = sofa_row.pop("unmatched_pricing_offer")
        saved["quote_basis"] = webapp.quote_basis_from_sections(saved["quote_basis_sections"])
        priced = webapp.price_line_items(saved)
        self.assertIsNone(priced.blocked)
        self.assertEqual(foreign_id_paths(priced.line_items), [])
        reviewed = {row["source_basis_line_id"]: row for row in priced.line_items}
        self.assertEqual(reviewed["sofa"]["deferred_pricing"], sofa_row["deferred_pricing"])
        self.assertEqual(reviewed["sofa"]["pricing_authority"]["variant"], "none")
        saved["line_items"] = priced.line_items
        brief = webapp.payload_to_brief(saved)
        self.assertEqual(foreign_id_paths(brief), [])
        briefed = {row["source_basis_line_id"]: row for row in brief["line_items"]}
        self.assertEqual(briefed["sofa"]["deferred_pricing"], sofa_row["deferred_pricing"])
        self.assertEqual(briefed["sofa"]["pricing_keyword"], "")
        self.assertEqual(briefed["panel"]["pricing_keyword"], PANEL)

    def staff_priced_draft(self, first_reply, variant, object_line_id="sofa"):
        """A saved draft where staff set a Manual or Included price on the object row."""
        first = self.draft(first_reply)
        saved = self.payload()
        saved["quote_basis_sections"] = copy.deepcopy(first["quote_basis_sections"])
        saved["line_items"] = copy.deepcopy(first["line_items"])
        saved["pricing_analysis_seal"] = first["pricing_analysis_seal"]
        row = rows_by_line(saved)[object_line_id]
        row.pop("unmatched_pricing_offer", None)
        if variant == "manual":
            row["unit_price_override"] = 500
            row["price_mode"] = "Priced"
        else:
            row["price_mode"] = "Included"
            row["display_price"] = "Included"
        row["pricing_authority"] = webapp.build_pricing_authority(
            variant, row, price=500, reference_authority=webapp.exact_pricing_reference_authority(saved))
        return saved

    def assert_staff_price_kept(self, row, variant):
        self.assertEqual(row["pricing_keyword"], "")
        self.assertEqual(row["pricing_authority"]["variant"], variant)
        self.assertEqual(row["pricing_authority"]["context"]["pricing_keyword"], "")
        if variant == "manual":
            self.assertEqual(row["pricing_authority"]["price"], 500)
            self.assertEqual(row["effective_unit_price"], 500)
        else:
            self.assertEqual(row["price_mode"], "Included")
            self.assertEqual(row["approved_quote_amount"], 0)
        self.assertNotIn("catalog_unit_price", row)

    def test_re_analyse_keeps_a_staff_price_on_a_row_whose_invented_id_was_cleared(self):
        # G2 M1 on PR 516: the first draft cleared the invented id, staff priced the row, and
        # Re-analyse must keep that price whatever id the AI names for the row this time.
        for variant in ("manual", "included"):
            saved = self.staff_priced_draft(sofa_reply(), variant)
            self.assertEqual(rows_by_line(saved)["sofa"]["pricing_keyword"], "")
            for name, row_keyword in (
                ("AI repeats the invented id", FOREIGN_ID),
                ("AI names a different invented id", "syn-made-up-42"),
                ("AI names no id", ""),
            ):
                with self.subTest(variant=variant, case=name):
                    result = self.draft(sofa_reply(row_keyword=row_keyword), copy.deepcopy(saved))
                    self.assertEqual(foreign_id_paths(result), [])
                    self.assertNotIn("syn-made-up-42", json.dumps(result))
                    self.assert_staff_price_kept(rows_by_line(result)["sofa"], variant)
                    self.assert_catalogue_row_priced(result)

    def test_a_carried_staff_price_never_lets_the_row_take_its_basis_line_id(self):
        # The basis line quotes a reference row by id while the row names an invented one: the
        # row keeps the staff price and never takes the line's id or its catalogue price. The
        # draft is the one the AI would get by naming no id for the row.
        reply = provider_reply("stool", STOOL_TEXT, 2, "nos", line_keyword=STOOL, row_keyword=FOREIGN_ID)
        saved = self.staff_priced_draft(reply, "manual", "stool")
        result = self.draft(reply, copy.deepcopy(saved))
        self.assertEqual(foreign_id_paths(result), [])
        stool = rows_by_line(result)["stool"]
        self.assert_staff_price_kept(stool, "manual")
        self.assertNotIn("catalog_item_id", stool["pricing_authority"])
        self.assert_catalogue_row_priced(result)
        no_id = self.draft(provider_reply("stool", STOOL_TEXT, 2, "nos", line_keyword=STOOL, row_keyword=""), saved)
        self.assertEqual(result["line_items"], no_id["line_items"])
        self.assertEqual(result["quote_basis_sections"], no_id["quote_basis_sections"])

    def saved_before_the_rule(self, variant=None):
        """A saved draft as a draft made before the rule left it: the sofa row still names the
        invented id, in its pricing authority's row context too. Staff confirmed the sofa line and
        ticked the panel; `variant` is the staff price on the sofa row, if any."""
        if variant:
            saved = self.staff_priced_draft(sofa_reply(row_keyword=""), variant)
        else:
            first = self.draft(sofa_reply(row_keyword=""))
            saved = self.payload()
            for key in ("quote_basis_sections", "line_items", "pricing_analysis_seal"):
                saved[key] = copy.deepcopy(first[key])
            rows_by_line(saved)["sofa"].pop("unmatched_pricing_offer", None)
        sofa_row = rows_by_line(saved)["sofa"]
        sofa_row["pricing_keyword"] = FOREIGN_ID
        sofa_row["pricing_authority"] = webapp.build_pricing_authority(
            variant or "none", sofa_row, price=500, reference_authority=webapp.exact_pricing_reference_authority(saved))
        lines_by_id(saved)["sofa"].update(custom_pricing=True, custom_confirmed=True)
        lines_by_id(saved)["panel"]["tag"] = "Include"
        saved["quote_basis"] = webapp.quote_basis_from_sections(saved["quote_basis_sections"])
        self.assertEqual(foreign_id_paths(saved["line_items"]),
                         ["[1].pricing_keyword", "[1].pricing_authority.context.pricing_keyword"])
        return saved

    def test_a_saved_row_from_before_the_rule_loses_its_invented_id_on_the_normalize_route(self):
        # PR 516 G2 L1: rows saved from drafts made before the rule held the invented id, and the
        # normalize route and the generator brief carried it on. They now clear it as drafts do,
        # and nothing about the row's price changes.
        for variant in (None, "manual", "included"):
            with self.subTest(staff_price=variant):
                saved = self.saved_before_the_rule(variant)
                priced = webapp.price_line_items(saved)
                self.assertIsNone(priced.blocked)
                self.assertEqual(foreign_id_paths(priced.line_items), [])
                reviewed = {row["source_basis_line_id"]: row for row in priced.line_items}
                self.assertEqual(reviewed["panel"]["pricing_keyword"], PANEL)
                self.assertEqual(reviewed["panel"]["pricing_authority"]["variant"], "catalog")
                if variant:
                    self.assert_staff_price_kept(reviewed["sofa"], variant)
                else:
                    self.assertEqual(reviewed["sofa"]["pricing_keyword"], "")
                    self.assertEqual(reviewed["sofa"]["pricing_authority"]["variant"], "none")
                # The generator brief, from the saved rows as sent and from the normalized rows.
                for rows in (saved["line_items"], priced.line_items):
                    brief = webapp.payload_to_brief({**saved, "line_items": copy.deepcopy(rows)})
                    self.assertEqual(foreign_id_paths(brief), [])
                    briefed = {row["source_basis_line_id"]: row for row in brief["line_items"]}
                    self.assertEqual(briefed["panel"]["pricing_keyword"], PANEL)
                    self.assertEqual(briefed["sofa"]["pricing_keyword"], "")
                    if variant:
                        self.assert_staff_price_kept(briefed["sofa"], variant)
                # A second save of the cleared rows is stable.
                again = webapp.price_line_items({**saved, "line_items": copy.deepcopy(priced.line_items)})
                self.assertEqual(again.line_items, priced.line_items)

    def test_the_normalize_route_keeps_reference_ids_and_their_legacy_aliases(self):
        # Control: only an id the selected reference cannot resolve is cleared; a reference id and a
        # legacy alias the reference lookup still resolves are left to normalisation as before.
        lookup = {PANEL: {"id": PANEL}, "synthetic.panel": {"id": PANEL}}
        rows = [{"source_basis_line_id": "a", "pricing_keyword": PANEL},
                {"source_basis_line_id": "b", "pricing_keyword": "synthetic.panel"},
                {"source_basis_line_id": "c", "pricing_keyword": FOREIGN_ID}]
        kept_id, kept_alias, cleared = webapp.line_items_within_pricing_reference_lookup(copy.deepcopy(rows), lookup)
        self.assertEqual((kept_id, kept_alias), (rows[0], rows[1]))
        self.assertEqual(cleared["pricing_keyword"], "")
        # A lookup that could not be read judges nothing.
        self.assertEqual(webapp.line_items_within_pricing_reference_lookup(copy.deepcopy(rows), {}), rows)

    def test_basis_chat_revise_reply_cannot_carry_a_pricing_id(self):
        # The revise contract has no id field, and the revised line keeps the server's own id.
        payload = self.payload()
        payload["quote_basis_sections"] = [{"id": "synthetic", "title": "Synthetic", "lines": [
            basis_line("stool", STOOL_TEXT, 2, "nos", STOOL)]}]
        payload["basis_chat"] = {"question": "make it 3 stools", "scope": "line", "field": "synthetic",
                                 "line_index": 0, "line": f"Confirm: {STOOL_TEXT}"}
        payload["quote_basis"] = webapp.quote_basis_from_sections(payload["quote_basis_sections"])
        result = webapp.normalize_basis_chat_result(revise_line_reply(text=STOOL_TEXT, quantity=3), payload, "openrouter")
        self.assertEqual(result["type"], "proposal")
        self.assertEqual(foreign_id_paths(result), [])
        planted = revise_line_reply(text=STOOL_TEXT, quantity=3)
        planted["proposal"]["replacement_line"]["pricing_keyword"] = FOREIGN_ID
        with self.assertRaises(webapp.AIModelOutputError) as refused:
            webapp.normalize_basis_chat_result(planted, payload, "openrouter")
        self.assertEqual(refused.exception.diagnostics["failure_boundary"], "model_output_contract")
        self.assertEqual(refused.exception.diagnostics["response_contract_name"], "revise_line_v1")


class ForeignPricingIdRuleTest(unittest.TestCase):
    """The shared rule by itself, on rows normalisation already built."""

    def test_only_ids_outside_the_reference_are_cleared_and_the_authority_context_follows(self):
        canonical = webapp.pricing_reference_canonical_ids({PANEL: {"id": PANEL}, "legacy-panel": {"id": PANEL}})
        self.assertEqual(canonical, frozenset({PANEL}))
        foreign = {"source_basis_line_id": "sofa", "section": "Synthetic", "description": SOFA_TEXT, "unit": "nos",
                   "pricing_keyword": f" {FOREIGN_ID} "}
        foreign["pricing_authority"] = webapp.build_pricing_authority("none", foreign)
        valid = {"source_basis_line_id": "panel", "pricing_keyword": PANEL}
        empty = {"source_basis_line_id": "lamp", "pricing_keyword": ""}
        before = copy.deepcopy([foreign, valid, empty, "not a row"])
        cleared, kept_valid, kept_empty, kept_other = webapp.line_items_without_foreign_pricing_ids(
            [foreign, valid, empty, "not a row"], canonical)
        self.assertEqual(foreign_id_paths(cleared), [])
        self.assertEqual(cleared["pricing_keyword"], "")
        self.assertTrue(webapp.pricing_authority_context_matches(cleared["pricing_authority"], cleared))
        self.assertIs(kept_valid, valid)
        self.assertIs(kept_empty, empty)
        self.assertEqual(kept_other, "not a row")
        self.assertEqual([foreign, valid, empty, "not a row"], before)

    def test_an_alias_key_of_the_lookup_is_not_a_reference_id(self):
        canonical = webapp.pricing_reference_canonical_ids({PANEL: {"id": PANEL}, "legacy-panel": {"id": PANEL}})
        [row] = webapp.line_items_without_foreign_pricing_ids([{"pricing_keyword": "legacy-panel"}], canonical)
        self.assertEqual(row["pricing_keyword"], "")


if __name__ == "__main__":
    unittest.main()
