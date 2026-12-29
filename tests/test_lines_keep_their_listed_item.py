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
# Each second item is the first and more, and costs more.
LONGER = (listed("print", "Direct print", "sqm", 20), listed("on-board", "Direct print on 5mm board", "sqm", 60),
          listed("wall", "Partition wall", "sqm", 30), listed("high-wall", "Partition wall over 3m high", "sqm", 55),
          listed("tv", "LED TV", "nos", 200), listed("on-stand", "LED TV on mobile floor stand", "nos", 320))
# Names that only their Chinese words tell apart: a light box and a screen.
CHINESE = (listed("box", "LED \u706f\u7bb1", "nos", 40), listed("screen", "LED \u5c4f\u5e55", "sqm", 500))
LIGHTS = (listed("arm", "LED arm light", "nos", 15), listed("counter", "Reception counter", "nos", 300, object_families=["counter"]))


class ListedLinesTest(unittest.TestCase):
    """Each test's lines are {id: (words, the item the AI names, quantity, unit)}."""

    row_items = {}  # {line id: the item its row names}, where that is not the line's own

    def setUp(self):
        existing.WebappServerTest().reset_rate_limit_state()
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
        return mock.patch.multiple(same, LINES={line_id: (*line, ()) for line_id, line in lines.items()}, ROW_ITEMS=self.row_items)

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
        steps = reach.StaffLinesReachExcelTest.page(
            self, draft, *({"pick": {"id": line_id, "item": item}} for line_id, item in picks.items()),
            *({"tag": {"id": line_id, "tag": "Include"}} for line_id in (*lines, *reach.STANDARD_ROWS)))
        self.buttons, self.picked, ticked = steps[0]["offers"], steps[len(picks)]["raw"], steps[-1]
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

    def test_search_words_that_staff_never_see_do_not_tell_two_items_apart(self):
        plain, heavy = CARPETS
        terms = [f"carpet {number}" for number in range(6)]
        for name, hidden in (("words the AI is not shown", {"match_terms": [*terms, "heavy"]}),
                             ("words an import added", {"match_terms": ["carpeting"], "aliases": ["floor carpet"], "object_families": ["carpet", "carpeting"]})):
            with self.subTest(name):
                self.setUp()
                self.list_items({**plain, "match_terms": terms}, {**heavy, "match_terms": terms, **hidden})
                drafted = self.assert_drafted({"first": ("Carpet, grey", "heavy", 30, "sqm")}, {"first": ("", "Carpet, grey", "sqm", ["heavy", "plain"])})
                self.assertEqual(self.excel(drafted, {"first": "plain"}), [("Carpet", "30 sqm", "300.0")])

    def test_the_offers_of_one_name_say_what_each_costs(self):
        self.list_items(*CARPETS)
        drafted = self.staff_draft({"first": ("Carpet, grey", "heavy", 30, "sqm")})
        self.assertEqual(self.excel(drafted, {"first": "plain"}), [("Carpet", "30 sqm", "300.0")])
        self.assertEqual(self.buttons["first"], ["Possible match: Carpet, 24.00 SGD per sqm", "Possible match: Carpet, 10.00 SGD per sqm"])
        [picked] = [line for section in self.picked["quote_basis_sections"] for line in section["lines"] if line["id"] == "first"]
        self.assertEqual((picked["pricing_keyword"], picked["catalog_unit_price"]), ("plain", 10))
        # Offers that nobody can mix up read as their names alone; those of one name and price say their section too.
        [line] = [line for section in drafted["quote_basis_sections"] for line in section["lines"] if line["id"] == "first"]
        for offers, words in (
                ([("m timber hoarding", "Walls", "m", 30), ("sqm timber hoarding", "Walls", "sqm", 50)], ["m timber hoarding", "sqm timber hoarding"]),
                ([("Carpet", "Floors", "sqm", 1200), ("carpet", "Stairs", "sqm", 1200), ("Carpet", "Floors", "m", 7.5), ("Rug", "Floors", "nos", 9)],
                 ["Carpet, 1,200.00 SGD per sqm, Floors", "carpet, 1,200.00 SGD per sqm, Stairs", "Carpet, 7.50 SGD per m", "Rug"]),
                ([("Carpet", "Floors", "sqm", None), ("Carpet", "Floors", "m", None)], ["Carpet, sqm", "Carpet, m"])):
            with self.subTest(offers=words):
                line["possible_pricing_matches"] = [
                    {"pricing_keyword": f"item-{index}", "description": name, "section": section, "unit": unit, "catalog_unit_price": price}
                    for index, (name, section, unit, price) in enumerate(offers)]
                [shown] = reach.StaffLinesReachExcelTest.page(self, {key: drafted[key] for key in ("line_items", "quote_basis_sections", "pricing_analysis_seal")})
                self.assertEqual(shown["offers"]["first"], [f"Possible match: {text}" for text in words])

    def test_a_line_and_its_row_that_name_one_item_each_are_offered_both(self):
        plain, heavy = CARPETS
        self.list_items({**plain, "remarks": ["No underlay"]}, {**heavy, "remarks": ["With heavy underlay"]}, *HOARDINGS)
        self.row_items = {"first": "heavy", "second": "by-sqm"}
        drafted = self.assert_drafted(
            {"first": ("Carpet, grey", "plain", 30, "sqm"), "second": ("Timber hoarding, white", "by-m", 9, "sqm")},
            {"first": ("", "Carpet, grey", "sqm", ["plain", "heavy"]), "second": ("by-sqm", "[ sqm timber hoarding ] - White", "sqm", [])})
        self.assertEqual(self.excel(drafted, {"first": "plain"}), [("Carpet", "30 sqm", "300.0"), ("sqm timber hoarding", "9 sqm", "450.0")])

    def test_names_that_only_another_script_tells_apart_are_two_names(self):
        self.list_items(*CHINESE)
        box, screen = (item["description"] for item in CHINESE)
        # The first two are measured as the screen is sold, the third names the box in its words and the screen by its id.
        lines = {"unit": (box, "box", 4, "sqm"), "english": ("LED light box", "box", 6, "sqm"), "words": (f"{box}, white", "screen", 2, ""), "right": (box, "box", 3, "nos")}
        drafted = self.staff_draft(lines)
        # The screen, sold by the area measured, is offered by its own name; it is never put on the line.
        self.assertEqual({line_id: (item, words, offers) for line_id, (item, words, _unit, offers) in self.as_drafted(drafted).items()},
                         {"unit": ("", box, ["screen"]), "english": ("", "LED light box", ["screen"]), "words": ("", f"{box}, white", []), "right": ("box", f"[ {box} ]", [])})
        self.assertIsNone(self.excel(drafted))

    def test_two_items_of_one_name_all_in_another_script_are_both_offered(self):
        name = "\u5730\u6bef"
        self.list_items(listed("rug", name, "sqm", 10), listed("thick-rug", name, "sqm", 24), listed("tile", "\u5730\u7816", "sqm", 30))
        drafted = self.assert_drafted({"rug": (name, "thick-rug", 5, "sqm"), "tile": ("\u5730\u7816", "tile", 2, "sqm"),
                                       "other": (name, "tile", 3, "sqm")},
                                      {"rug": ("", name, "sqm", ["thick-rug", "rug"]), "tile": ("tile", "[ \u5730\u7816 ]", "sqm", []),
                                       "other": ("", name, "sqm", [])})
        self.assertEqual(self.excel(drafted, {"rug": "rug"}), [
            (name, "5 sqm", "50.0"), ("\u5730\u7816", "2 sqm", "60.0"), (name, "3 sqm", LATER)])

    def test_the_item_the_ai_names_is_kept_where_the_list_tells_the_two_apart(self):
        plain, heavy = CARPETS
        self.list_items(plain, {**heavy, "remarks": ["With heavy underlay"]})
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

    def test_a_line_that_means_a_longer_listed_item_does_not_take_the_shorter_ones_price(self):
        self.list_items(*LONGER, *LIGHTS)
        lines = {"print": ("Direct print on board", "print", 3, "sqm"), "wall": ("Partition wall over 3m", "wall", 12, "sqm"),
                 "tv": ("LED TV on floor stand", "tv", 1, "nos"), "light": ("LED arm light over the counter", "arm", 2, "nos")}
        drafted = self.staff_draft(lines)
        api = self.api_draft(lines)
        self.assertEqual(self.as_drafted(drafted), self.as_drafted(api))
        self.assertEqual({line_id: said[:2] for line_id, said in self.as_drafted(drafted).items()},
                         {**{line_id: ("", lines[line_id][0]) for line_id in ("print", "wall", "tv")},
                          "light": ("arm", "[ LED arm light ] - LED arm light over the counter")})
        self.assertEqual(sorted(self.excel(drafted)), sorted([
            ("LED arm light", "2 nos", "30.0"), *((words, f"{quantity} {unit}", LATER) for words, item, quantity, unit in lines.values() if item != "arm")]))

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
            listed("vinyl", "Vinyl print", "sqm"), listed("mount", "Canvas mounted vinyl print", "sqm"),
            listed("track", "LED arm light track system", "nos"), listed("wall", "Partition wall", "sqm"), listed("high", "Partition wall above 3m high", "sqm"),
            listed("rail", "Light rail system", "nos"),
            listed("counter", "Reception counter with shelf", "nos", object_families=["counter", "counter with shelf"]),
            listed("sign", "Sign above door", "nos", object_families=["door", "sign above door"]),
            listed("spot", "Spotlight", "nos", object_families=["spotlight", "clamped counter spotlight"])]})
        evidence = quote_engine.CatalogEvidence(list(lookup.values()))
        for words, item_id, refused in (
                ("Print on foam board", "print", False), ("Print on foam board, matt", "print", False),
                ("Foam board", "print", True), ("Print on foam board", "arm", True),
                # The other item takes words from both sides, so it is what the line is about, not where it stands.
                ("Vinyl print on mounted canvas", "vinyl", True), ("Vinyl print on foam board", "vinyl", True),
                # So it is when it has this item's name and more, and the line leaves out the rest of it.
                ("Vinyl print on foam", "vinyl", True), ("Vinyl print on canvas", "vinyl", True), ("LED arm light on track", "arm", True),
                ("Partition wall above 4m tall", "wall", True),
                # An ordinary word that both names hold does not make them one.
                ("LED arm light on rail", "arm", False), ("LED arm light with bracket above the counter", "arm", False),
                ("LED arm light above the counter", "arm", False), ("LED arm light above the door", "arm", False),
                # A longer name of the same item is no other item.
                ("Spotlight above the counter", "spot", False)):
            with self.subTest(words=words, item=item_id):
                self.assertEqual(quote_engine.catalog_line_contradicts_item(words, lookup[item_id], catalog_items=evidence), refused)


if __name__ == "__main__":
    unittest.main()
