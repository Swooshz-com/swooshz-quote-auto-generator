"""A line staff changed in Re on the server (#430 row 6): its item, its offers, its mark `own_words`, and what it prints."""
import copy
import json
import unittest
from unittest import mock

from tests.gateway_test_support import revise_line_reply
from tests import test_ai_basis_chat_stress as chat
from tests import test_booth_profile_lines as booth
from tests import test_webapp as existing
from webapp import server as webapp


def item(identity, name, unit="sqm", price=40):
    return {"id": identity, "description": name, "pricing_reference_description": name, "section": "Platforms", "unit_hint": unit,
            "sale_unit_price": price, "aliases": [], "match_terms": [], "object_families": []}


ALU, WOOD, ALU_200 = (item("alu", "sqm 100mm raised platform with aluminum edging"), item("wood", "sqm 100mm raised platform with wooden edging", price=45),
                      item("alu-200", "sqm 200mm raised platform with aluminum edging", price=55))
LISTED = {entry["id"]: entry for entry in (ALU, WOOD, ALU_200, item("no-smoking", "No smoking sign", "nos", 9))}
MARKED = "100mm raised platform with aluminum edging, full floor coverage"


def line(text="[ sqm 100mm raised platform with aluminum edging ] - White, at the back", **values):
    return {"id": "platform", "tag": "Include", "text": text, "quantity": 36, "unit": "sqm", "confidence": 90, "pricing_keyword": "alu",
            "catalog_description": ALU["description"], "pricing_reference_description": ALU["description"], "catalog_unit_price": 40, **values}


class RevisedLineOnTheQuoteTest(unittest.TestCase):
    def ask(self, current, text, message="change it please", catalogue=LISTED, **reply):
        """The request's own path: what the AI is sent, and the line it gives back."""
        payload = chat.stress_payload()
        payload["quote_basis_sections"] = [{"id": "floor", "title": "Floor", "lines": [current]}]
        payload["quote_basis"] = webapp.quote_basis_from_sections(payload["quote_basis_sections"])
        payload["basis_chat"] = {"question": message, "scope": "line", "field": "floor", "line_index": 0, "line": f"{current['tag']}: {current['text']}"}
        prompt = webapp.build_basis_chat_prompt(payload)
        sent = json.loads(prompt.split("Context JSON: ", 1)[1])["selected_line"]
        read = {"side_effect": ValueError("Selected pricing reference is not available.")} if catalogue is None else {"return_value": catalogue}
        with mock.patch.object(webapp, "pricing_catalog_runtime_lookup_for_payload", **read):
            result = webapp.normalize_basis_chat_result(revise_line_reply(text=text, **reply), payload, "openrouter")
        return sent, result["proposal"]["quote_basis_sections"][0]["lines"][0]

    def test_the_ai_gets_the_line_as_it_prints_and_the_remark_apart(self):
        sent, _line = self.ask(line(), MARKED)
        self.assertEqual((sent["text"], sent["remark"]), ("100mm raised platform with aluminum edging", "White, at the back"))
        sent, _line = self.ask(line(MARKED, own_words=True), "100mm raised platform with wooden edging")
        self.assertEqual(sent["text"], MARKED)
        self.assertNotIn("remark", sent)

    def test_the_same_item_in_other_words_keeps_its_item_and_is_marked(self):
        _sent, after = self.ask(line(), MARKED)
        self.assertEqual((after["text"], after["pricing_keyword"], after["own_words"], after["tag"]), (MARKED, "alu", True, "Include"))
        self.assertNotIn("custom_pricing", after)

    def test_another_listed_item_is_taken_with_its_own_price_and_never_the_old_one(self):
        _sent, after = self.ask(line(), "100mm raised platform with wooden edging, full floor coverage")
        self.assertEqual((after["pricing_keyword"], after["catalog_unit_price"], after["catalog_description"]), ("wood", 45, WOOD["description"]))

    def test_an_items_own_name_takes_the_mark_off_again(self):
        _sent, after = self.ask(line(MARKED, own_words=True), "100mm raised platform with aluminum edging")
        self.assertEqual((after["text"], after["pricing_keyword"]), (f"[ {ALU['description']} ]", "alu"))
        self.assertNotIn("own_words", after)

    def test_a_line_that_is_no_listed_item_loses_item_and_price_and_offers_those_like_it(self):
        _sent, after = self.ask(line(), "150mm raised platform with wooden edging", "make it a 150mm one with wooden edging")
        self.assertEqual((after["own_words"], after["custom_pricing"], after["custom_confirmed"]), (True, True, True))
        for gone in ("pricing_keyword", "catalog_description", "pricing_reference_description", "catalog_unit_price"):
            self.assertNotIn(gone, after)
        self.assertEqual([offer["pricing_keyword"] for offer in after["possible_pricing_matches"]][0], "wood")
        self.assertFalse(any("price" in key and key != "pricing_keyword" for offer in after["possible_pricing_matches"] for key in offer), after)

    def test_at_most_five_items_are_offered_and_only_those_confirm_would_take(self):
        many = {f"wood-{size}": item(f"wood-{size}", f"sqm {size}mm raised platform with wooden edging") for size in range(200, 900, 100)}
        _sent, after = self.ask(line(), "Raised platform with wooden edging", catalogue={**LISTED, **many})
        offers = [offer["pricing_keyword"] for offer in after["possible_pricing_matches"]]
        self.assertEqual(len(offers), 5)
        evidence = webapp.CatalogEvidence([*LISTED.values(), *many.values()])
        for offered in offers:
            self.assertFalse(webapp.catalog_line_contradicts_item(after["text"], {**LISTED, **many}[offered], catalog_items=evidence), offered)

    def test_a_bracketed_answer_prints_without_its_brackets(self):
        _sent, after = self.ask(line(), "[ sqm 100mm raised platform with aluminum edging ] - full floor coverage")
        self.assertEqual((after["text"], after["pricing_keyword"]), (MARKED, "alu"))

    def test_a_count_that_opens_an_items_name_is_no_new_quantity(self):
        pair = item("pair", "2 nos bar stool set", "nos", 45)
        current = line("[ 2 nos bar stool set ]", pricing_keyword="pair", unit="nos", quantity=4, catalog_description=pair["description"])
        for reply in ("2 nos bar stool set, for the pantry", "[ 2 nos bar stool set ] - for the pantry"):
            _sent, after = self.ask(current, reply, "for the pantry", catalogue={"pair": pair})
            self.assertEqual((after["text"], float(after["quantity"]), after.get("pricing_keyword")), ("2 nos bar stool set, for the pantry", 4, "pair"), reply)
        _sent, after = self.ask(current, "3 nos bar stool set", "make it 3", catalogue={"pair": pair})
        self.assertEqual(float(after["quantity"]), 3)

    def test_a_new_size_or_tag_alone_leaves_the_words_and_the_remark(self):
        _sent, after = self.ask(line(), "100mm raised platform with aluminum edging", "make it 40", quantity=40)
        self.assertEqual(after, {**line(), "quantity": 40})

    def test_without_a_readable_price_list_re_still_answers_with_no_item(self):
        _sent, after = self.ask(line(), MARKED, catalogue=None)
        self.assertEqual((after["text"], after["custom_pricing"]), (MARKED, True))
        self.assertNotIn("pricing_keyword", after)

    def test_a_word_that_is_also_a_unit_stays_on_the_line(self):
        sign = line("[ No smoking sign ]", pricing_keyword="no-smoking", unit="nos", quantity=2)
        sent, _line = self.ask(sign, "No smoking sign, red")
        self.assertEqual(sent["text"], "No smoking sign")
        self.assertEqual(webapp.without_its_unit("Set of 4 chairs", "set"), "Set of 4 chairs")
        self.assertEqual(webapp.without_its_unit("nos. bar stool", "nos"), "bar stool")

    def test_the_quote_prints_a_marked_lines_own_words_and_any_other_lines_item(self):
        row = {"source_basis_line_id": "platform", "section": "Floor", "description": "raised platform", "quantity": 36, "unit": "sqm"}
        named = f"[ {ALU['description']} ]"
        for name, current, printed, row_reads in (
                ("marked", line(MARKED, own_words=True), MARKED, MARKED), ("not marked", line(named), ALU["description"], named)):
            sections = [{"id": "floor", "title": "Floor", "lines": [current]}]
            with self.subTest(name):
                [aligned] = webapp.line_items_aligned_to_quote_basis([], sections, LISTED, approved_only=True)
                self.assertEqual(aligned["description"], printed)
                [resolved] = webapp.line_items_with_resolved_basis_catalog([copy.deepcopy(row)], sections, LISTED)
                self.assertEqual((resolved["description"], resolved["pricing_keyword"]), (row_reads, "alu"))
                [shown] = webapp.quote_basis_sections_with_catalog_exact_lines(sections, [dict(row, pricing_keyword="alu")], list(LISTED.values()))
                self.assertEqual(webapp.printed_words(shown["lines"][0], ALU["description"]), printed)

    def test_the_mark_is_saved_and_only_true_is_one(self):
        marked = line(MARKED, own_words=True)
        [read] = webapp.normalize_basis_lines(marked)
        self.assertIs(read["own_words"], True)
        self.assertIn("own_words", webapp.QUOTE_SESSION_COMMERCIAL_BASIS_LINE_FIELDS)
        for value in (False, "true", 1, None):
            self.assertNotIn("own_words", webapp.normalize_basis_lines({**marked, "own_words": value})[0])


class WordsTypedInOutputTest(unittest.TestCase):
    """The server's answer on words staff type into a row of Output: the page asks about it (test_re_prints_browser)."""

    def setUp(self):
        self.reset_rate_limit_state()
        self.addCleanup(self.reset_rate_limit_state)

    reset_rate_limit_state = existing.WebappServerTest.reset_rate_limit_state
    http_json = existing.WebappServerTest.http_json

    def ask(self, *bodies):
        token = {webapp.configured_csrf_header_name(): webapp.csrf_token_for_cookie_header("")}
        with existing.LocalRunnerServer() as runner, mock.patch.object(
                webapp, "pricing_catalog_runtime_lookup_for_payload", return_value=LISTED):
            return [self.http_json(runner, "POST", "/api/line-items/listed-item", body=body, headers=token) for body in bodies]

    def test_words_that_are_another_listed_item_give_the_line_as_that_item(self):
        [answer] = self.ask({"line": line(MARKED, own_words=True), "words": "100mm raised platform with wooden edging, by the door"})
        self.assertEqual(answer["status"], 200)
        given = answer["body"]["line"]
        self.assertEqual({key: given.get(key) for key in ("id", "text", "own_words", "pricing_keyword", "catalog_unit_price", "unit", "tag")},
                         {"id": "platform", "text": "100mm raised platform with wooden edging, by the door", "own_words": True,
                          "pricing_keyword": "wood", "catalog_unit_price": 45, "unit": "sqm", "tag": "Include"})
        self.assertEqual(webapp.parse_float_or_none(given["quantity"]), 36)

    def test_the_lines_own_item_no_item_and_an_open_choice_give_nothing_to_ask(self):
        answers = self.ask(*({"line": line(MARKED, own_words=True), "words": words} for words in (
            "100mm raised platform with aluminum edging, by the door", "Hanging banner", "150mm raised platform with wooden edging")))
        self.assertEqual([(answer["status"], answer["body"]["line"]) for answer in answers], [(200, None)] * 3)

    def test_words_or_a_line_that_cannot_be_read_are_refused(self):
        answers = self.ask(*({"line": of, "words": words} for of, words in (
            (line(), ""), (line(), None), (line(), "x" * (webapp.REVISE_LINE_TEXT_MAX_CHARS + 1)), ("words", "chair"), ({}, "chair"))))
        self.assertEqual([(answer["status"], answer["body"]["errors"]) for answer in answers], [(400, ["The typed words are not valid."])] * 5)


class OnlyReMarksALineTest(unittest.TestCase):
    setUp = booth.BoothProfileLineTest.setUp
    reply = booth.BoothProfileLineTest.reply

    def test_an_ai_draft_for_staff_or_for_an_api_quote_never_carries_the_mark(self):
        # Both read the AI's reply here (webapp/quote_steps.py).
        reply = self.reply({"text": "Synthetic shelf", "own_words": True, "quantity": 2, "unit": "nos"})
        result, _prompt = self.drafts.run_draft(self.drafts.payload(""), reply)
        self.assertEqual(result["status"], "drafted", result.get("errors"))
        self.assertIn("Synthetic shelf", json.dumps(result))
        self.assertNotIn("own_words", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
