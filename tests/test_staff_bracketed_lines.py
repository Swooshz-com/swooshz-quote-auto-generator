"""A staff quote's line whose name the AI wrote in square brackets, `[ name ] - detail` (#446).

A canned AI reply goes through the real staff analysis and draft (`tests/quote_steps_support.py`); only the network
call is replaced. The name is shown, and the line reads as the same words do without brackets: its size and its place on
the page stay. All data is made up.
"""
import json
import unittest
from unittest import mock

from tests import quote_steps_support as sup
from tests import test_webapp as existing
from tests.gateway_test_support import FixtureHttpResponse, responses_envelope
from webapp import quote_engine, quote_steps

s = sup.s


class StaffBracketedLinesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = cls.enterClassContext(sup.composed_world())
        storage, reference_id = cls.world.fixture.storage, cls.world.authority.pricing_reference_id
        reference = storage.pricing_reference_detail(reference_id, source="company")
        storage.save_pricing_reference({**reference, "items": [*reference["items"], existing.with_required_pricing_metadata({
            "id": "straight-wall", "section": "Graphics", "description": "Straight timber wall", "unit_hint": "m",
            "internal_cost": 60, "markup_multiplier": 2}), existing.with_required_pricing_metadata({
            "id": "woven-mat", "section": "Flooring", "description": "Woven floor mat", "unit_hint": "sqm",
            "internal_cost": 20, "markup_multiplier": 2})]})
        cls.world.details["session_id"] = "quote-" + "a1" * 12  # As the page sends it: the draft then holds its price-later offers.

    def draft(self, lines, *, tag="Confirm", keyword=None, row_keyword=None, row_words=None, ids=True):
        """These lines (id: words, quantity, unit) in one staff draft: each line and row as the page gets them, the draft's own
        price-later offers included. The AI names `keyword` on each line and, unless `row_keyword` is given, on its row.
        Without `ids` its reply gives the lines none, nor a row."""
        lines = {**lines, "platform": ("Synthetic raised platform", 36, "sqm")}
        body = {
            "project": {"booth_width": 6, "booth_depth": 6}, "analysis_findings": [],
            "quote_basis_sections": [{"id": "graphics", "title": "Graphics", "lines": [
                {"id": line_id, "tag": tag, "text": text, "confidence_pct": 90, "quantity": quantity, "unit": unit,
                 "pricing_keyword": keyword} for line_id, (text, quantity, unit) in lines.items()]}],
            "line_items": [
                {"source_basis_line_id": line_id, "section": "Graphics", "description": (row_words or {}).get(line_id, text),
                 "quantity": quantity, "unit": unit, "pricing_keyword": row_keyword or keyword or "", "price_mode": "Priced",
                 "display_price": None} for line_id, (text, quantity, unit) in lines.items()],
        }

        if not ids:
            for line in body["quote_basis_sections"][0]["lines"][:-1]:
                del line["id"]
            del body["line_items"][:-1]

        def answer(request):
            return FixtureHttpResponse(responses_envelope(json.loads(request.data)["model"], json.dumps(body)))
        with sup.real_provider_path(self.world, answer):
            quote = self.world.create(self.world.staff()).request_id
            self.world.runner.run_once()
        record = self.world.request(quote)
        self.assertEqual(record.state, "awaiting_confirmation")
        self.findings = record.json("basis_json").get("analysis_findings")
        self.payload = {**self.world.steps._payload(record), **quote_steps.confirmed_basis(record.json("basis_json"))}
        rows = {row["source_basis_line_id"]: row for row in self.payload["line_items"]}
        return {line["id"]: (line, rows[line["id"]]) for section in self.payload["quote_basis_sections"]
                for line in section["lines"] if line["id"] != "platform"}

    def offered(self, line, row):
        """The page's own check for "Price to be discussed" (app.js `basisUnmatchedOffer`)."""
        return bool(row.get("unmatched_pricing_offer") and not line.get("pricing_keyword")
                    and not line.get("possible_pricing_matches") and line["text"] == row["description"])

    def test_a_count_cut_from_the_words_leaves_its_unit(self):
        # "28 nos" went from the words and nothing kept the unit.
        for tag in ("Confirm", "Include", "Exclude"):
            with self.subTest(tag=tag):
                line, row = self.draft({"arch": ("[ Cane arch ] - 28 nos", 28, None)}, tag=tag)["arch"]
                self.assertEqual((line["text"], line["unit"], row["description"], row["unit"]),
                                 ("Cane arch", "nos", "Cane arch", "nos"))

    def test_the_name_is_shown_where_the_line_stays_the_line_it_was(self):
        lines = {"sofa": ("[ Two seater sofa ] - grey", 4, "nos"), "ring": ("[ Hanging ring sign ] - Two sided", 5, "nos"),
                 "shelf": ("[ Glass shelf ] - 3 nos per cabinet", 12, "nos")}
        words = {"sofa": "Two seater sofa - grey", "ring": "Hanging ring sign - Two sided",
                 "shelf": "Glass shelf - 3 nos per cabinet"}
        for tag in ("Confirm", "Custom"):
            with self.subTest(tag=tag):
                drafted = self.draft(lines, tag=tag)
                self.assertEqual({line_id: (line["text"], row["description"]) for line_id, (line, row) in drafted.items()},
                                 {line_id: (said, said) for line_id, said in words.items()})
                self.assertEqual({self.offered(line, row) for line, row in drafted.values()}, {True})

    def test_a_line_staff_can_price_is_never_hidden_as_a_booth_size(self):
        # With the name in front these read as the booth's own size, and the page left them out of the quote.
        lines = {"carpet": ("[ Floor area carpet ] - 6m x 6m needle punch, grey", 1, "lot"),
                 "size-in-name": ("[ Booth floor area 6m x 6m ] - needle punch carpet", 1, "lot"),
                 "area": ("[ Floor area ] - 36 sqm needle punch carpet", 31, "sqm"),
                 "platform-size": ("[ Stand size platform ] - 100mm high, 6m x 6m", 2, "lot"),
                 "takeoff": ("[ Booth carpet ] - grey, area takeoff 36 sqm", 3, "lot")}
        for tag, keyword in (("Confirm", None), ("Custom", None), ("Confirm", "no-such-row")):
            with self.subTest(tag=tag, keyword=keyword):
                drafted = self.draft(lines, tag=tag, keyword=keyword)
                self.assertEqual(set(drafted), set(lines))
                for line_id, (line, _) in drafted.items():
                    self.assertFalse(s.is_informational_dimension_basis_line(line), (line_id, line["text"]))

    def test_an_item_whose_detail_is_only_the_booth_s_size_keeps_its_name(self):
        # Without its name the line read "booth size 6m x 6m", and the page showed it as the booth's own size (#446 row 28).
        lines = {"screen": ("[ Timber screen ] - booth size 6m x 6m", 1, "lot")}
        for keyword in (None, "no-such-row"):
            with self.subTest(keyword=keyword):
                [(line, _)] = self.draft(lines, keyword=keyword).values()
                self.assertFalse(s.is_informational_dimension_basis_line(line), line["text"])
                self.assertEqual(line["text"], "Timber screen - booth size 6m x 6m")

    def test_a_name_that_mentions_a_standard_service_is_shown(self):
        # The page leaves out only a line that says nothing its standard row does not, so a joined name is safe (#446 row 35).
        lines = {"desk": ("[ Project management desk ] - white", 1, "nos"), "bin": ("[ Waste disposal bin ] - steel", 2, "nos")}
        self.assertEqual({line_id: line["text"] for line_id, (line, _) in self.draft(lines).items()},
                         {"desk": "Project management desk - white", "bin": "Waste disposal bin - steel"})

    def test_a_name_like_a_listed_item_is_shown_and_its_line_is_no_repeat(self):
        # "Straight timber wall" is listed. Without their names both lines read "grey", as one line written twice (row 31).
        lines = {"low": ("[ Straight timber wall, low ] - grey", 2, "m"), "arch": ("[ Timber wall arch ] - grey", 2, "m")}
        words = {"low": "Straight timber wall, low - grey", "arch": "Timber wall arch - grey"}
        for tag, keyword in (("Confirm", None), ("Custom", None), ("Confirm", "no-such-row"), ("Custom", "no-such-row")):
            with self.subTest(tag=tag, keyword=keyword):
                drafted = self.draft(lines, tag=tag, keyword=keyword)
                self.assertEqual({line_id: row["description"] for line_id, (_, row) in drafted.items()}, words)
                self.assertFalse(self.findings)  # Nothing is flagged as a likely repeat.
                for line, row in drafted.values():  # Staff pick the listed item, or type a price.
                    self.assertEqual([match["pricing_keyword"] for match in line["possible_pricing_matches"]], ["straight-wall"])
                    self.assertFalse(row.get("pricing_keyword"))

    def test_a_line_with_no_match_to_show_can_be_priced_later_with_or_without_brackets(self):
        # The wall is listed by the metre in Graphics: a line in sqm shows no item to pick, nor does one like the floor mat here.
        for words, unit, matches, later in (("Curved timber wall - grey", "m", ["straight-wall"], False),
                                            ("Curved timber wall - grey", "sqm", [], True), ("Woven floor mat - grey", "sqm", [], True),
                                            ("Cane arch - grey", "m", [], True)):
            name, detail = words.split(" - ")
            for text in (words, f"[ {name} ] - {detail}"):
                with self.subTest(text=text, unit=unit):
                    [(line, row)] = self.draft({"named": (text, 2, unit)}).values()
                    self.assertEqual((line["text"], row["description"]), (words, words))
                    self.assertEqual([match["pricing_keyword"] for match in line.get("possible_pricing_matches", [])], matches)
                    self.assertEqual(self.offered(line, row), later)
        [(line, row)] = self.draft({"others": ("[ Counter by others ] - white", 1, "nos")}).values()
        self.assertEqual((line["text"], self.offered(line, row)), ("Counter by others - white", False))  # Staff settle whose it is.

    def test_a_line_the_ai_ties_to_the_wrong_listed_item_keeps_its_whole_name(self):
        # Row 47: the name went where it is any listed item's, not only the refused one's. Row 45: where the line names a listed
        # item and its row one the list does not hold, any name went, the line's before Confirm and the row's after it.
        lines = {"sofa": ("[ Two seater sofa ] - in oak", 4, "nos"), "wall": ("[ Straight timber wall ] - in oak", 5, "nos"),
                 "low": ("[ Straight timber wall ] - in ash", 6, "m")}
        words = {"sofa": "Two seater sofa - in oak", "wall": "Straight timber wall - in oak", "low": "Straight timber wall - in ash"}
        for tag in ("Confirm", "Custom"):
            for keyword, row_keyword in (("woven-mat", None), ("woven-mat", "no-such-row"), ("straight-wall", "no-such-row")):
                with self.subTest(tag=tag, keyword=keyword, row_keyword=row_keyword):
                    drafted = self.draft(lines, tag=tag, keyword=keyword, row_keyword=row_keyword)
                    self.assertEqual({line_id: (line["text"], row["description"], row.get("pricing_keyword") or "") for line_id, (line, row) in drafted.items()},
                                     {line_id: (said, said, "") for line_id, said in words.items()})
                    # Staff pick the listed wall where it fits, and can price each other line later.
                    self.assertEqual({line_id: (len(line.get("possible_pricing_matches", [])), self.offered(line, row))
                                      for line_id, (line, row) in drafted.items()}, {"sofa": (0, True), "wall": (0, True), "low": (1, False)})
                    for line, _ in drafted.values():
                        line["custom_confirmed"] = True  # As once staff accept each line without a price.
                    priced = self.world.cores.price(self.payload, self.world.fixture.auth)
                    self.assertIsNone(priced.blocked)
                    self.assertEqual({row["source_basis_line_id"]: (row["description"], row.get("effective_unit_price")) for row in priced.line_items
                                      if row["source_basis_line_id"] in words}, {line_id: (said, None) for line_id, said in words.items()})

    def test_two_lines_without_an_id_stay_two_lines(self):
        # Row 29: the page showed one sign, of 4 nos, and nothing said that the other 9 were gone. Neither has a "Price to be
        # discussed" offer: the draft makes one only from a row of the AI's own, for a line with an id too (row 43).
        lines = {"first": ("Hanging ring sign", 4, "nos"), "second": ("Hanging ring sign", 9, "nos")}
        drafted = self.draft(lines, ids=False)
        self.assertEqual([(line["text"], float(line["quantity"]), row["quantity"], self.offered(line, row)) for line, row in drafted.values()],
                         [("Hanging ring sign", 4, 4, True), ("Hanging ring sign", 9, 9, True)])

    def test_confirm_keeps_the_words_staff_gave_a_row_whose_item_left_the_price_list(self):
        # Only the draft gives such a row its line's words: after it, the row's words can be staff's own.
        self.draft({"sofa": ("[ Two seater sofa ] - grey", 4, "nos")})
        [line] = [line for section in self.payload["quote_basis_sections"] for line in section["lines"] if line["id"] == "sofa"]
        [row] = [row for row in self.payload["line_items"] if row["source_basis_line_id"] == "sofa"]
        line["custom_confirmed"] = True
        row.update(pricing_keyword="left-the-list", description="Sofa from the client's store")
        priced = self.world.cores.price(self.payload, self.world.fixture.auth)
        self.assertIsNone(priced.blocked)
        self.assertEqual([(row["description"], row["quantity"], row.get("effective_unit_price")) for row in priced.line_items
                          if row["source_basis_line_id"] == "sofa"], [("Sofa from the client's store", 4, None)])

    def test_a_name_in_brackets_stays_priced_later_when_the_price_list_changes(self):
        # The analysis' receipt proves the line's words with the name in them, also for a changed price list (#209). Once
        # that list holds an item staff see as the possible match, they are asked; one whose words refuse it, white for grey, is
        # shown to no one, so the line stays (INT-SQAG-202612250015). A line without an id has no receipt.
        fixture, words = self.world.fixture, {"arch": "Cane arch - grey", "ring": "Hanging ring sign - Two sided"}
        drafted = self.draft({"arch": ("[ Cane arch ] - grey", 2, "nos"), "ring": ("[ Hanging ring sign ] - Two sided", 5, "nos")})
        self.assertEqual({line_id: row["description"] for line_id, (_, row) in drafted.items()}, words)
        reference = s.exact_pricing_reference_authority(self.payload, auth_session=fixture.auth)
        analysed = json.loads(json.dumps(self.payload["line_items"]))

        def later(*items, currency="EUR"):
            """The lines still priced later once the list has another currency and these items too."""
            changed = {**reference["detail"], "currency": currency, "items": [*reference["detail"]["items"], *items]}
            request = {**self.payload, "quote_session": {"session_id": self.world.details["session_id"], "draft_state": {
                "originalAnalysisSnapshot": {"line_items": analysed, "pricing_analysis_seal": {
                    "reference": {"digest": s.pricing_reference_catalog_digest(reference["detail"])}}}}}}
            for section in request["quote_basis_sections"]:
                for line in section["lines"]:
                    line["custom_confirmed"] = True
            request["line_items"] = [{**row, "deferred_pricing": row["unmatched_pricing_offer"]} if row.get("unmatched_pricing_offer")
                                     else {**row, "deferred_pricing": "0" * 64} for row in analysed]
            rows = s.project_deferred_pricing(request, request["line_items"], fixture.auth, reference_reader=lambda *_args, **_kwargs: changed)
            return {row["source_basis_line_id"] for row in rows if row.get("deferred_pricing")} - {"platform"}

        self.assertEqual(later(), {"arch", "ring"})
        for name, still in (("Cane arch", {"ring"}), ("Cane arch, white", {"arch", "ring"})):
            self.assertEqual(later({"id": "cane-arch", "section": "Graphics", "description": name, "unit_hint": "nos", "sale_unit_price": 80}), still)
        self.draft({"first": ("Hanging ring sign", 4, "nos"), "second": ("Hanging ring sign", 9, "nos")}, ids=False)
        analysed = json.loads(json.dumps(self.payload["line_items"]))
        self.assertEqual(later(), {row["source_basis_line_id"] for row in analysed} - {"platform"})
        self.assertEqual(len(later()), 2)

    def test_a_custom_line_whose_row_holds_only_the_name_keeps_its_price_later_offer(self):
        lines = {"sofa": ("[ Two seater sofa ] - grey", 4, "nos"), "ring": ("[ Hanging ring sign ] - Two sided", 5, "nos")}
        drafted = self.draft(lines, tag="Custom", row_words={"sofa": "Two seater sofa", "ring": "Hanging ring sign"})
        for line_id, words in (("sofa", "Two seater sofa - grey"), ("ring", "Hanging ring sign - Two sided")):
            with self.subTest(line=line_id):
                line, row = drafted[line_id]
                self.assertEqual((line["text"], row["description"]), (words, words))
                self.assertTrue(self.offered(line, row))

    def test_a_row_in_other_words_keeps_its_price_later_offer(self):
        # The row names an item the reference does not hold: it takes its line's words, as a row that names none does.
        lines = {"sofa": ("[ Two seater sofa ] - grey", 4, "nos")}
        for keyword in ("no-such-row", None):
            for words in ("grey", "Two seater sofa", "Upholstered seat"):
                with self.subTest(keyword=keyword, words=words):
                    [(line, row)] = self.draft(lines, tag="Confirm", keyword=keyword, row_words={"sofa": words}).values()
                    self.assertEqual((line["text"], row["description"], self.offered(line, row)), (*["Two seater sofa - grey"] * 2, True))

    def test_the_unit_beside_the_count_in_the_detail_is_kept(self):
        for unit in ("nos", "sqm", "pcs", "lot", "sets"):  # Of these only "sets" cost the line its name.
            with self.subTest(unit=unit):
                [(line, row)] = self.draft({"arch": (f"[ Lit arch ] - 28 {unit} two sided", 28, None)}).values()
                kept = s.normalize_pricing_unit(unit)
                self.assertEqual((float(line["quantity"]), line["unit"], line["text"]), (28, kept, "Lit arch - two sided"))
                self.assertEqual((row["unit"], row["description"]), (kept, "Lit arch - two sided"))

    def test_a_name_in_brackets_reads_the_price_list_no_more_than_the_same_words_without_them(self):
        # Each line was compared with the whole price list twice more, with its name and without it (row 34).
        calls, names = [], ("Velvet sofa", "Rope net", "Cane arch", "Hanging swing")
        for text in ("[ {} ] - grey, two sided", "{} - grey, two sided"):
            with mock.patch.object(quote_engine, "catalog_match_tokens", side_effect=quote_engine.catalog_match_tokens) as reads:
                self.draft({f"line-{number}": (text.format(name), 2, "nos") for number, name in enumerate(names)})
            calls.append(reads.call_count)
        self.assertGreater(calls[1], 0)
        self.assertLessEqual(calls[0], calls[1])

    def test_a_name_that_starts_with_a_unit_stays_whole(self):
        # #446 row 55: a line with no unit read only "grey", with nothing to press. The unit is read as in the same words without
        # brackets, and on an API quote.
        lines = {"beam": ("[ m length x 2 x 3 beam ] - grey", 4, None)}
        for tag in ("Confirm", "Custom"):
            with self.subTest(tag=tag):
                [(line, row)] = self.draft(lines, tag=tag).values()
                self.assertEqual((line.get("unit") or "", row.get("unit") or "", row["description"]), ("m length", "m length", "m length x 2 x 3 beam - grey"))
        # Also where the detail starts with another unit.
        [(line, row)] = self.draft({"chairs": ("[ Set of chairs ] - sqm grey", 5, None)}).values()
        self.assertEqual((line["text"], row["description"]), ("Set of chairs - sqm grey",) * 2)


if __name__ == "__main__":
    unittest.main()
