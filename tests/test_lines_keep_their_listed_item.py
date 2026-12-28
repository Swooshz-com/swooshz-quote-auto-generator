"""A line the AI ties to a listed item keeps that item, its own words and its price (#446 rows 56, 59, 60 and 62).

A canned AI reply goes over the app's own routes, as in `tests/test_staff_and_api_same_quote.py`: for staff through the real
analysis, the page's own code, the price step and the workbook generator, up to the cells of the Excel. For the API it goes up to
the draft, because an API quote prices no listed line yet. All data is made up.
"""
import copy
import unittest
from unittest import mock

from tests import test_staff_and_api_same_quote as same
from tests import test_staff_lines_reach_excel as reach
from tests import test_webapp as existing
from webapp import quote_engine

s = reach.s
LATER = "Price to be discussed"


def listed(item_id, name, unit, price=20, **fields):
    """One made-up row of a price list, as an import saves it."""
    return {"id": item_id, "section": "Graphics", "description": name, "unit_hint": unit, "internal_cost": price / 2,
            "markup_multiplier": 2, "match_terms": [name.lower()], "object_families": [name.lower()], **fields}


HOARDINGS = (listed("by-m", "m timber hoarding", "m", 30), listed("by-sqm", "sqm timber hoarding", "sqm", 50))
CARPETS = (listed("plain", "Carpet", "sqm", 10), listed("heavy", "Carpet", "sqm", 24))
FURNITURE = (listed("sofa", "Two seater sofa", "nos", 80), listed("mat", "Woven floor mat", "sqm", 12))
LIGHTS = (listed("arm", "LED arm light", "nos", 15), listed("counter", "Reception counter", "nos", 300, object_families=["counter"]))


class ListedLinesTest(unittest.TestCase):
    """Each test's lines are {id: (words, the item the AI names, quantity, unit)}."""

    def setUp(self):
        self.path = same.StaffAndApiSameQuoteTest()
        self.addCleanup(self.path.doCleanups)
        with mock.patch.object(same, "large_picture", return_value=b""):
            self.path.setUp()

    def list_items(self, *items):
        """These items added to the price list, and the quote started on that list."""
        fixture, reference_id = self.path.fixture, self.path.world.authority.pricing_reference_id
        reference = fixture.storage.pricing_reference_detail(reference_id, source="company")
        fixture.storage.save_pricing_reference({**reference, "items": [*reference["items"], *items]})
        saved = fixture.storage.pricing_reference_detail(reference_id, source="company")
        snapshot = fixture.payload["quote_session"]["draft_state"]["quoteDetails"]["commercial_snapshot"]
        snapshot["pricing_basis"]["digest"] = saved["digest_sha256"]

    def replying(self, lines):
        return mock.patch.object(same, "LINES", {line_id: (*line, ()) for line_id, line in lines.items()})

    def as_drafted(self, draft):
        """Each line as the draft holds it: its item, its words and unit, and the items it offers instead."""
        rows = {row["source_basis_line_id"]: row for row in draft["line_items"]}
        said = {}
        for line in (line for section in draft["quote_basis_sections"] for line in section["lines"]):
            row = rows[line["id"]]
            self.assertEqual((line.get("pricing_keyword") or "", line["unit"]), (row.get("pricing_keyword") or "", row["unit"]))
            said[line["id"]] = (line.get("pricing_keyword") or "", line["text"], line["unit"],
                                [match["pricing_keyword"] for match in line.get("possible_pricing_matches", [])])
        return said

    def staff_draft(self, lines):
        self.request = copy.deepcopy(self.path.fixture.payload)
        self.request["quote_session"]["session_id"] = same.QUOTE
        with self.replying(lines):
            drafted = self.path.job("draft", self.path.saved(self.request, version=""))["result"]
        self.assertEqual(drafted["status"], "drafted", drafted)
        return drafted

    def api_draft(self, lines):
        with self.replying(lines):
            quote = self.path.world.create(self.path.world.straight())
            self.assertTrue(self.path.world.runner.run_once())
        return self.path.world.request(quote.request_id).json("basis_json")

    def assert_drafted(self, lines, expected):
        """The same draft for staff and for the API. Gives the staff draft."""
        staff = self.staff_draft(lines)
        self.assertEqual(self.as_drafted(staff), expected)
        self.assertEqual(self.as_drafted(self.api_draft(lines)), expected)
        return staff

    def excel(self, drafted, picks=()):
        """The staff Excel's cells (words, size, amount) for the draft's own lines, in the price list's order, once staff pick these
        offered items ({line id: item id}) and tick every line. None where a line still needs its price from staff."""
        path, request, picks = self.path, self.request, dict(picks)
        draft = {key: drafted[key] for key in ("line_items", "quote_basis_sections", "pricing_analysis_seal")}
        lines = [line["id"] for section in draft["quote_basis_sections"] for line in section["lines"]]
        ticked = reach.StaffLinesReachExcelTest.page(
            self, draft, *({"pick": {"id": line_id, "item": item}} for line_id, item in picks.items()),
            *({"tag": {"id": line_id, "tag": "Include"}} for line_id in (*lines, *reach.STANDARD_ROWS)))[-1]
        self.assertEqual(ticked["undecided"], [])
        request.update({**ticked["raw"], "pricing_analysis_seal": draft["pricing_analysis_seal"]})
        sync = existing.WebappServerTest()._ledger_sync
        if picks:
            chosen, session = path.saved(sync(request)), f"/api/quote-sessions/{same.QUOTE}"
            revisions = path.call("GET", session)["quote_session"]["pricing_ledger"]["rows"]
            path.call("POST", "/api/quote-sessions/pricing-selections", {**chosen, "pricing_selections": [
                {"source_basis_line_id": line_id, "catalog_item_id": item, "expected_revision": revisions.get(line_id, 0)}
                for line_id, item in picks.items()]})
        request["line_items"] = path.call("POST", "/api/line-items/normalize", path.saved(sync(request)))["line_items"]
        done = path.job("generate", path.saved(sync(request)))
        if done["status"] == "needs_review":
            return None
        self.assertEqual(done["status"], "completed", done)
        printed = path.printed()
        self.assertEqual(len(printed), len(lines) + len(reach.STANDARD_ROWS))
        return printed[:len(lines)]

    # Row 56: one name, two units

    def test_a_name_listed_in_two_units_keeps_the_item_the_ai_names(self):
        self.list_items(*HOARDINGS)
        drafted = self.assert_drafted(
            {"run": ("Timber hoarding, white", "by-m", 7, "m"), "face": ("[ sqm timber hoarding ] - grey", "by-sqm", 9, "sqm")},
            {"run": ("by-m", "[ m timber hoarding ] - White", "m", []), "face": ("by-sqm", "[ sqm timber hoarding ] - Grey", "sqm", [])})
        self.assertEqual(self.excel(drafted), [("m timber hoarding", "7 m", "210.0"), ("sqm timber hoarding", "9 sqm", "450.0")])

    def test_the_unit_decides_when_the_ai_names_the_one_that_does_not_fit(self):
        self.list_items(*HOARDINGS)
        drafted = self.assert_drafted(
            {"face": ("Timber hoarding, white", "by-m", 9, "sqm"), "count": ("Timber hoarding, blue", "by-m", 2, "nos")},
            {"face": ("by-sqm", "[ sqm timber hoarding ] - White", "sqm", []), "count": ("", "Timber hoarding, blue", "nos", [])})
        self.assertEqual(self.excel(drafted), [("sqm timber hoarding", "9 sqm", "450.0"), ("Timber hoarding, blue", "2 nos", LATER)])

    # Row 62: one name, one unit

    def test_two_items_the_ai_cannot_tell_apart_are_offered_to_staff(self):
        self.list_items(*CARPETS)
        lines = {"first": ("Carpet, grey", "heavy", 30, "sqm"), "second": ("Carpet, blue", "plain", 6, "sqm")}
        drafted = self.assert_drafted(lines, {"first": ("", "Carpet, grey", "sqm", ["heavy", "plain"]),
                                              "second": ("", "Carpet, blue", "sqm", ["plain", "heavy"])})
        self.assertEqual(self.excel(drafted, {"first": "plain", "second": "heavy"}), [("Carpet", "30 sqm", "300.0"), ("Carpet", "6 sqm", "144.0")])

    def test_two_items_of_one_name_wait_for_staff(self):
        self.list_items(*CARPETS)
        self.assertIsNone(self.excel(self.staff_draft({"first": ("Carpet, grey", "heavy", 30, "sqm")})))

    def test_the_item_the_ai_names_is_kept_where_the_list_tells_the_two_apart(self):
        plain, heavy = CARPETS
        self.list_items(plain, {**heavy, "match_terms": ["carpet", "with heavy underlay"]})
        drafted = self.assert_drafted({"first": ("Carpet, grey", "heavy", 30, "sqm"), "second": ("Carpet, blue", "plain", 6, "sqm")},
                                      {"first": ("heavy", "[ Carpet ] - Grey", "sqm", []), "second": ("plain", "[ Carpet ] - Blue", "sqm", [])})
        self.assertEqual(self.excel(drafted), [("Carpet", "6 sqm", "60.0"), ("Carpet", "30 sqm", "720.0")])

    def test_two_items_of_one_name_and_one_price_need_no_choice(self):
        plain, heavy = CARPETS
        self.list_items(plain, {**heavy, "internal_cost": plain["internal_cost"]})
        drafted = self.assert_drafted({"first": ("Carpet, grey", "heavy", 30, "sqm")}, {"first": ("heavy", "[ Carpet ] - Grey", "sqm", [])})
        self.assertEqual(self.excel(drafted), [("Carpet", "30 sqm", "300.0")])

    # Row 59: words in front of the name

    def test_words_in_front_of_a_listed_name_stay_as_those_behind_it_do(self):
        self.list_items(*FURNITURE)
        drafted = self.assert_drafted(
            {"front": ("Black two seater sofa", "sofa", 3, "nos"), "behind": ("Two seater sofa, black", "sofa", 2, "nos"),
             "both": ("Large woven floor mat, grey", "mat", 20, "sqm"), "bare": ("Woven floor mat", "mat", 5, "sqm")},
            {"front": ("sofa", "[ Two seater sofa ] - Black two seater sofa", "nos", []),
             "behind": ("sofa", "[ Two seater sofa ] - Black", "nos", []),
             "both": ("mat", "[ Woven floor mat ] - Large woven floor mat, grey", "sqm", []), "bare": ("mat", "[ Woven floor mat ]", "sqm", [])})
        # The Excel names a line at its list price by the listed name alone, whichever side its other words stand on.
        self.assertEqual(self.excel(drafted), [("Two seater sofa", "3 nos", "240.0"), ("Two seater sofa", "2 nos", "160.0"),
                                               ("Woven floor mat", "20 sqm", "240.0"), ("Woven floor mat", "5 sqm", "60.0")])

    # Row 60: words of place

    def test_a_word_of_place_does_not_cost_a_line_its_item(self):
        self.list_items(*LIGHTS)
        words = ("at", "near", "behind", "over", "above", "on")
        drafted = self.assert_drafted(
            {word: (f"LED arm light {word} the counter", "arm", count, "nos") for count, word in enumerate(words, 2)},
            {word: ("arm", f"[ LED arm light ] - LED arm light {word} the counter", "nos", []) for word in words})
        self.assertEqual(self.excel(drafted), [("LED arm light", f"{count} nos", f"{count * 15}.0") for count, _ in enumerate(words, 2)])

    # What stays as it was

    def test_a_line_of_another_object_takes_no_listed_price(self):
        self.list_items(*LIGHTS, *FURNITURE)
        lines = {"none": ("Hanging fabric sign", "", 2, "nos"), "other": ("Reception counter", "arm", 1, "nos"),
                 "turned": ("Counter on the LED arm light", "arm", 4, "nos"), "joined": ("LED arm light and counter", "arm", 5, "nos")}
        drafted = self.staff_draft(lines)
        self.assertEqual({line_id: said[:2] for line_id, said in self.as_drafted(drafted).items()},
                         {line_id: ("", words) for line_id, (words, *_) in lines.items()})
        self.assertFalse([row for row in drafted["line_items"] if row.get("effective_unit_price")])

    def test_names_that_begin_with_a_colour_a_size_or_a_place_word_are_read_whole(self):
        names = {"colour": ("White plinth", "nos"), "size": ("2m x 1m banner frame", "nos"), "place": ("Over door sign", "nos"),
                 "holds": ("Carpet on underlay", "sqm")}
        self.list_items(*(listed(item_id, name, unit) for item_id, (name, unit) in names.items()), listed("underlay", "Underlay", "sqm", 6))
        drafted = self.assert_drafted(
            {item_id: (f"{name}, matt", item_id, 2, unit) for item_id, (name, unit) in names.items()},
            {item_id: (item_id, f"[ {name} ] - Matt", unit, []) for item_id, (name, unit) in names.items()})
        self.assertEqual(self.excel(drafted), [(name, f"2 {unit}", "40.0") for name, unit in names.values()])

    def test_a_line_that_no_id_ties_to_an_item_takes_neither_of_two_that_share_its_name(self):
        # As when a saved quote's lines are read again: the words name both, so the line stays as it is.
        # The longer name is one that the words of a row alone can find.
        self.list_items(*CARPETS, *HOARDINGS, listed("long-m", "m straight timber partition", "m"), listed("long-sqm", "sqm straight timber partition", "sqm"))
        payload, auth = self.path.fixture.payload, self.path.fixture.auth
        lookup = s.pricing_catalog_runtime_lookup_for_payload(payload, payload["profile_id"], auth_session=auth)
        for name, unit in ((name, unit) for name in ("Carpet", "Timber hoarding", "Straight timber partition") for unit in ("sqm", "m", "nos", "")):
            with self.subTest(name=name, unit=unit):
                row = {"source_basis_line_id": "line-1", "section": "Graphics", "description": name, "quantity": 5, "unit": unit}
                sections = [{"id": "graphics", "title": "Graphics", "lines": [
                    {"id": "line-1", "tag": "Confirm", "text": name, "quantity": 5, "unit": unit}]}]
                [section] = s.quote_basis_sections_with_catalog_exact_lines(sections, [row], list(lookup.values()))
                [read] = s.normalize_line_items({**payload, "quote_session": {}, "line_items": [row]}, auth_session=auth)
                self.assertEqual([entry.get("pricing_keyword") or "" for entry in (*section["lines"], read)], ["", ""])


class PlaceWordTest(unittest.TestCase):
    def test_a_place_word_that_joins_the_words_of_one_thing_changes_nothing(self):
        lookup = s.pricing_catalog_runtime_lookup({"items": [
            listed("print", "Print on foam board", "sqm"), listed("board", "Foam board", "sqm"), listed("arm", "LED arm light", "nos"),
            listed("vinyl", "Vinyl print", "sqm"), listed("mount", "Canvas mounted vinyl print", "sqm")]})
        evidence = quote_engine.CatalogEvidence(list(lookup.values()))
        for words, item_id, refused in (
                ("Print on foam board", "print", False), ("Print on foam board, matt", "print", False),
                ("Foam board", "print", True), ("Print on foam board", "arm", True),
                # The other item takes words from both sides, so it is what the line is about, not where it stands.
                ("Vinyl print on mounted canvas", "vinyl", True), ("Vinyl print on foam board", "vinyl", True)):
            with self.subTest(words=words, item=item_id):
                self.assertEqual(quote_engine.catalog_line_contradicts_item(words, lookup[item_id], catalog_items=evidence), refused)


if __name__ == "__main__":
    unittest.main()
