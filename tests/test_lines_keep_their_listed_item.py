"""A line the AI ties to a listed item keeps that item, its own words and its price (#446 rows 56, 59, 60 and 62), and one whose
words leave open whether it is that item waits for staff, who are offered the items it may be (#446 rows 63 to 66).

A canned AI reply goes over the app's own routes, as in `tests/test_staff_and_api_same_quote.py`: for staff through the real
analysis, the page's own code, the price step and the workbook generator, up to the cells of the Excel. For the API it goes up to
the draft: a line without its item gets no price after it (`tests/test_service_price_grants.py`). All data is made up.
"""
import contextlib
import copy
import json
import re
import unittest
from unittest import mock

from tests import test_staff_and_api_same_quote as same
from tests import test_staff_lines_reach_excel as reach
from tests import test_webapp as existing
from tests.test_unmatched_line_cost import calls_made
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
TILE = listed("tile", "Synthetic carpet tile", "sqm", 14)
# A screen and a longer item that is one, with the short labels an import gives them, or with their whole names as labels.
SCREENS = (listed("tv", "LED TV", "nos", 200, object_families=["led_tv"]),
           listed("tv-stand", "LED TV on mobile floor stand", "nos", 320, object_families=["mobile_tv_stand"]))
SCREENS_BY_NAME = tuple(listed(item["id"], item["description"], "nos", item["internal_cost"] * 2) for item in SCREENS)
PARTITIONS = tuple(listed(item_id, name, "sqm", price, object_families=["partition"]) for item_id, name, price in (
    ("z-white", "Partition wall, white, with door", 70), ("wall", "Partition wall", 30),
    ("a-white", "Partition wall, white, with window", 80), ("blue", "Partition wall, blue, with door", 75)))
TABLES = (listed("table", "Table", "nos", 40), listed("round", "Round table", "nos", 55))
GLASS, WOOD, CARPET, NO = "\u73bb\u7483", "\u6728\u677f", "\u5730\u6bef", "\u65e0"
# Pairs of names, and whether they are one name: every dash a word processor or a Chinese keyboard writes is a hyphen, or a minus sign in
# front of a number.
ALIKE = (*((f"{thing} {dash} blue", f"{thing} - blue", True) for thing, dash in zip(
             ("Sofa", "Chair", "Stool", "Bench", "Shelf", "Plinth", "Ottoman", "Armchair"), "\u2010\u2011\u2012\u2013\u2014\u2015\ufe63\uff0d")),
         ("Pop\u2011up wall", "Pop up wall", True), ("Truss F34-300", "Truss F34 300", True), ("Panel 5\u201310", "Panel 5 10", True), ("Tent peg (steel)", "Tent peg steel", True),
         ("Freezer -5 deg", "Freezer 5 deg", False), ("Chiller \u22125 deg", "Chiller 5 deg", False), ("Cooler \u22125 deg", "Cooler -5 deg", True),
         ("Icebox \uff0d5 deg", "Icebox 5 deg", False))
LIGHTS = (listed("arm", "LED arm light", "nos", 15), listed("counter", "Reception counter", "nos", 300, object_families=["counter"]))


def as_before_these_rules():
    """The matching of the version before rows 63 to 66: nothing is left open, and nothing that was refused is allowed."""
    def shown(item):
        return [item["section"], item["unit_hint"], item["pricing_reference_description"], item["remarks"]]

    patches = contextlib.ExitStack()
    for module in (s, quote_engine):
        patches.enter_context(mock.patch.object(module, "items_a_line_may_mean", lambda *_args: []))
    patches.enter_context(mock.patch.object(s.ItemsNamedByTheReply, "shown", staticmethod(shown)))
    for allowance in ("names_this_longer_item_in_part", "names_this_item_and_a_longer_one"):
        patches.enter_context(mock.patch.object(quote_engine, allowance, lambda *_args: False))
    patches.enter_context(mock.patch.object(quote_engine, "without_the_name_behind_a_relation", lambda _line, detail, *_args: detail))
    return patches


class ListedLines(unittest.TestCase):
    """What a test needs to draft, page and print made-up lines: {id: (words, the item the AI names, quantity, unit)}."""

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
        self.price_list = saved = fixture.storage.pricing_reference_detail(reference_id, source="company")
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

    def page(self, draft, *steps, price_list=None):
        """What the page holds and shows after each step: the draft taken over, then these."""
        kept = {key: draft[key] for key in ("line_items", "quote_basis_sections", "pricing_analysis_seal")}
        return reach.StaffLinesReachExcelTest.page(self, kept, *steps, price_list=price_list or self.price_list)

    def buttons_of(self, draft, price_list=None):
        """{line id: the words on its offers}."""
        return {line_id: [words.removeprefix("Possible match: ") for words in offers]
                for line_id, offers in self.page(draft, price_list=price_list)[0]["offers"].items()}

    def excel(self, drafted, picks=()):
        """The staff Excel's cells (words, size, amount) for the draft's own lines, in the price list's order, once staff pick these
        offered items ({line id: item id}), type each size the page asks for as it shows it, tick every line and confirm. None where
        a line still needs its price from staff."""
        path, request, picks = self.path, self.request, dict(picks)
        draft = {key: drafted[key] for key in ("line_items", "quote_basis_sections", "pricing_analysis_seal")}
        drafted_lines = [line for section in draft["quote_basis_sections"] for line in section["lines"]]
        lines = [line["id"] for line in drafted_lines]
        asked = {line["id"]: f"{line['quantity']} {line['unit']}" for line in drafted_lines if (line.get("quantity_estimate") or {}).get("asked")}
        steps = self.page(
            draft, *({"pick": {"id": line_id, "item": item}} for line_id, item in picks.items()),
            *({"basis_quantity": {"id": line_id, "value": size}} for line_id, size in asked.items()),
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
        sync(request)["quote_session"]["draft_state"]["basisConfirmed"] = True
        done = path.job("generate", path.saved(request))
        if done["status"] == "needs_review":
            return None
        self.assertEqual(done["status"], "completed", done)
        printed = path.printed()
        self.assertEqual(len(printed), len(lines) + len(reach.STANDARD_ROWS))
        return printed[:len(lines)]

    def made_again(self):
        """The Excel's cells once the quote that excel() left is checked and made again; None where it needs review."""
        path, sync, request, answers = self.path, existing.WebappServerTest()._ledger_sync, copy.deepcopy(self.request), {}
        request["line_items"] = path.call("POST", "/api/line-items/normalize", path.saved(sync(request)))["line_items"]
        path.routes.job(answers, "generate", {"type": "generate", "payload": path.saved(sync(request)), "job_id": "job-made-again"})
        done = json.loads(answers["generate: poll"][1])
        if done["status"] == "needs_review":
            return None
        self.assertEqual(done["status"], "completed", done)
        return path.printed()[:-len(reach.STANDARD_ROWS)]


class ListedLinesTest(ListedLines):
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
        # Those that also cost the same say their section; a price that an older quote kept for an item no longer listed is not shown.
        [line] = [line for section in drafted["quote_basis_sections"] for line in section["lines"] if line["id"] == "first"]
        for offers, words in (
                ([("m timber hoarding", "Walls", "m", 30), ("sqm timber hoarding", "Walls", "sqm", 50)],
                 ["m timber hoarding, 30.00 SGD per m", "sqm timber hoarding, 50.00 SGD per sqm"]),
                ([("Carpet", "Floors", "sqm", 1200), ("carpet", "Stairs", "sqm", 1200), ("Carpet", "Floors", "m", 7.5), ("Rug", "Floors", "nos", 9)],
                 ["Carpet, 1,200.00 SGD per sqm, Floors", "carpet, 1,200.00 SGD per sqm, Stairs", "Carpet, 7.50 SGD per m", "Rug, 9.00 SGD per nos"]),
                ([("Carpet", "Floors", "sqm", None), ("Carpet", "Floors", "m", None), ("Rug", "", "", None)], ["Carpet, sqm", "Carpet, m", "Rug"])):
            with self.subTest(offers=words):
                line["possible_pricing_matches"] = [
                    {"pricing_keyword": f"item-{index}", "description": name, "section": section, "unit": unit, "catalog_unit_price": 77}
                    for index, (name, section, unit, _price) in enumerate(offers)]
                items = [listed(f"item-{index}", name, unit, price, section=section) for index, (name, section, unit, price) in enumerate(offers) if price]
                self.assertEqual(self.buttons_of(drafted, {**self.price_list, "items": items})["first"], words)

    def test_every_offer_says_the_price_and_unit_the_line_gets(self):
        # Row 75: one offer, offers of two names, one of the AI's own item and a longer one, and one that only the line's words brought up.
        lines = {"work": ("Removal of synthetic carpet tile", "tile", 40, "sqm"), "screen": ("LED TV on stand", "tv", 2, "nos"),
                 "wall": ("[ Partition wall ] - White, at entrance", "wall", 9, "sqm"), "unnamed": ("Carpet tile, synthetic, grey", "", 6, "sqm")}
        offered = {"work": ["tile"], "screen": ["tv", "tv-stand"], "wall": ["wall", "z-white", "a-white"], "unnamed": ["tile"]}
        for pick in (0, 1, -1):  # Every offer, over the three: the amount in the Excel is the price on its button times the quantity.
            with self.subTest(pick=pick):
                self.setUp()
                self.list_items(TILE, *SCREENS, *PARTITIONS)
                drafted = self.staff_draft(lines)
                self.assertEqual({line_id: said[3] for line_id, said in self.as_drafted(drafted).items()}, offered)
                printed = self.excel(drafted, {line_id: offers[pick % len(offers)] for line_id, offers in offered.items()})
                prices = {line_id: re.fullmatch(r"Possible match: .+, ([\d.,]+) SGD per (\w+)", words[pick % len(words)]).groups() for line_id, words in self.buttons.items() if words}
                self.assertEqual(sorted((f"{lines[line_id][2]} {unit}", float(price) * lines[line_id][2]) for line_id, (price, unit) in prices.items()),
                                 sorted((size, float(amount)) for _name, size, amount in printed))
        # The price list changed after the analysis: the buttons say what the items cost now, and nothing for one that is gone.
        changed = {"tile": {"internal_cost": 8}, "tv": {"unit_hint": "lot"}}
        items = [{**item, **changed.get(item["id"], {})} for item in self.price_list["items"] if item["id"] != "tv-stand"]
        now = self.buttons_of(drafted, {**self.price_list, "items": items})
        self.assertEqual((now["work"], now["screen"]), (["Synthetic carpet tile, 16.00 SGD per sqm"], ["LED TV, 200.00 SGD per lot", "LED TV on mobile floor stand, nos"]))
        # The line holds the price of the button pressed, or none, whatever price an older quote kept on it.
        for line_id, item, price in (("work", "tile", 16), ("screen", "tv", 200), ("screen", "tv-stand", None)):
            with self.subTest(pressed=item):
                [line] = [line for section in drafted["quote_basis_sections"] for line in section["lines"] if line["id"] == line_id]
                line["catalog_unit_price"] = 77
                picked = self.page(drafted, {"pick": {"id": line_id, "item": item}}, price_list={**self.price_list, "items": items})[-1]["raw"]
                [line] = [line for section in picked["quote_basis_sections"] for line in section["lines"] if line["id"] == line_id]
                self.assertEqual((line["pricing_keyword"], line.get("catalog_unit_price")), (item, price))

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

    # Row 84: an area written out

    def test_an_area_written_out_reads_sqm_on_the_page_and_in_the_excel(self):
        self.list_items(listed("turf", "Turf mat 6 square metres", "nos", 40), listed("rug", "Rug sold by the square metre", "sqm", 30))
        lines = {"metres": ("Mesh ceiling, 24 square metres, white", "", 24, "sqm"), "meters": ("Net ceiling, 25 Square Meters", "", 25, "sqm"), "short": ("Silk ceiling (26 sq metres)", "", 26, "sqm"),
                 "stays": ("Power cable, 4 sq mm", "", 3, "nos"), "size": ("[ Turf mat 6 square metres ] - 6 square metres each", "turf", 2, "nos"),
                 "name": ("Rug sold by the square metre, 27 square metres", "rug", 27, "sqm")}
        words = {"metres": "Mesh ceiling, 24 sqm, white", "meters": "Net ceiling, 25 sqm", "short": "Silk ceiling (26 sqm)", "stays": "Power cable, 4 sq mm",
                 "size": "[ Turf mat 6 square metres ] - 6 square metres each", "name": "[ Rug sold by the square metre ] - 27 sqm"}
        drafted = self.staff_draft(lines)
        for path, draft in (("staff", drafted), ("api", self.api_draft(lines))):
            with self.subTest(path):
                self.assertEqual({line_id: said[:2] for line_id, said in self.as_drafted(draft).items()}, {line_id: (lines[line_id][1], text) for line_id, text in words.items()})
        output = {row["source_basis_line_id"]: row["description"] for row in self.page(drafted)[0]["raw"]["line_items"]}
        self.assertEqual([output[line_id] for line_id in ("metres", "meters", "short", "stays")], [words[line_id] for line_id in ("metres", "meters", "short", "stays")])
        self.assertEqual({name for name, _size, _amount in self.excel(drafted)},
                         {*(words[line_id] for line_id in ("metres", "meters", "short", "stays")), "Turf mat 6 square metres", "Rug sold by the square metre"})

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

    # Row 63: work on a listed item, or a thing beside it

    def test_a_longer_item_that_a_word_of_relation_tells_apart_is_offered(self):
        self.list_items(listed("labour", "Labour", "nos", 180, object_families=["labour"]), listed("late", "Labour after office hours", "nos", 270, object_families=["night_work"]),
                        listed("clean", "Booth cleaning", "lot", 60, object_families=["booth_cleaning"]), listed("clean-show", "Booth cleaning during event", "lot", 90, object_families=["event_cleaning"]),
                        listed("send", "Delivery", "lot", 100, object_families=["delivery"]), listed("send-early", "Delivery before 8am", "lot", 160, object_families=["early_delivery"]),
                        listed("light", "Wall light", "nos", 40, object_families=["wall_light"]), listed("light-out", "Wall light for outside use", "nos", 95, object_families=["weatherproof_light"]),
                        listed("spot", "Spotlight", "nos", 25, object_families=["spotlight"]), listed("spot-out", "Spotlight, outside", "nos", 65, object_families=["weatherproof_spot"]))
        lines = {"late": ("Labour after midnight", "labour", 3, "nos"), "show": ("Booth cleaning during show days", "clean", 2, "lot"), "early": ("[ Delivery ] - Before opening", "send", 5, "lot"),
                 "wall": ("Wall light, outside, by entrance", "light", 4, "nos"), "own": ("[ Spotlight, outside ] - Spotlight, outside, by entrance", "spot-out", 6, "nos")}
        offers = {"late": ["labour", "late"], "show": ["clean", "clean-show"], "early": ["send", "send-early"], "wall": ["light", "light-out"], "own": ["spot-out", "spot"]}
        for path in (self.staff_draft, self.api_draft):
            with self.subTest(path.__name__):
                self.assertEqual({line_id: (item, offered) for line_id, (item, _words, _unit, offered) in self.as_drafted(path(lines)).items()},
                                 {line_id: ("", offered) for line_id, offered in offers.items()})

    def test_a_word_of_relation_in_front_of_the_thing_does_not_hide_what_a_name_or_a_line_is_about(self):
        self.list_items(listed("light", "Wall light", "nos", 40, object_families=["wall_light"]), listed("light-out", "LED outside wall light", "nos", 95, object_families=["weatherproof_light"]),
                        listed("day", "Labour", "nos", 180, object_families=["labour"]), listed("late", "Weekend after hours labour", "nos", 270, object_families=["night_work"]),
                        listed("clean", "Booth cleaning", "lot", 60, object_families=["booth_cleaning"]), listed("clean-show", "Daily during show booth cleaning", "lot", 90, object_families=["event_cleaning"]),
                        listed("stool", "Bar stool", "nos", 23, object_families=["bar_stool"]))
        lines = {"wall": ("Wall light, outside, by entrance", "light", 4, "nos"), "night": ("Labour after hours", "day", 3, "nos"),
                 "show": ("Booth cleaning during show", "clean", 2, "lot"), "cover": ("White outside cover for bar stool", "stool", 5, "nos"),
                 "two": ("White outside cover beneath bar stool", "stool", 6, "nos")}  # Row 83: two rarer words, and only a colour in front of the first.
        offers = {"wall": ["light", "light-out"], "night": ["day", "late"], "show": ["clean", "clean-show"], "cover": ["stool"], "two": ["stool"]}
        drafted, api = self.staff_draft(lines), self.api_draft(lines)
        for path, draft in (("staff", drafted), ("api", api)):
            with self.subTest(path):
                self.assertEqual({line_id: (item, offered) for line_id, (item, _words, _unit, offered) in self.as_drafted(draft).items()},
                                 {line_id: ("", offered) for line_id, offered in offers.items()})
        with self.subTest("excel"):
            self.assertIsNone(self.excel(drafted))  # No line goes out before staff pick.

    def test_work_on_a_listed_item_or_a_thing_for_it_waits_for_staff(self):
        self.list_items(TILE)
        lines = {"work": ("Removal of synthetic carpet tile, night", "tile", 40, "sqm"),
                 "beside": ("Skirting for synthetic carpet tile at 2 sides", "tile", 12, "sqm"),
                 "bracketed": ("[ Synthetic carpet tile ] - Underlay for synthetic carpet tile", "tile", 9, "sqm")}
        drafted = self.assert_drafted(lines, {
            "work": ("", "Removal of synthetic carpet tile, night", "sqm", ["tile"]),
            "beside": ("", "Skirting for synthetic carpet tile at 2 sides", "sqm", ["tile"]),
            "bracketed": ("", "Underlay for synthetic carpet tile", "sqm", ["tile"])})
        self.assertFalse([row for row in drafted["line_items"] if row.get("effective_unit_price")])
        self.assertEqual(sorted(self.excel(drafted, dict.fromkeys(lines, "tile"))), sorted(
            [("Synthetic carpet tile", "40 sqm", "560.0"), ("Synthetic carpet tile", "12 sqm", "168.0"), ("Synthetic carpet tile", "9 sqm", "126.0")]))

    def test_work_on_an_item_waits_however_the_line_and_the_name_are_worded(self):
        self.list_items(TILE, SCREENS[0], listed("banner", "Pull up banner", "nos", 85), listed("finish", "Laminate finish", "sqm", 25),
                        listed("desk", "Registration desk", "nos", 260), listed("round", "Round table", "nos", 55))
        lines = {"second": ("Labour for removal of synthetic carpet tile", "tile", 40, "sqm"), "use": ("Wall bracket for use with LED TV", "tv", 2, "nos"),
                 "third": ("Transport to site of registration desk", "desk", 1, "nos"), "start": ("To supply cover for LED TV", "tv", 3, "nos"),
                 # "Graphic" is a word of the item's section, not of its name.
                 "section": ("Graphic design for pull up banner", "banner", 4, "nos"), "material": ("Removal of laminate finish", "finish", 12, "sqm"),
                 "size": ("36 sqm of removal of synthetic carpet tile", "tile", 36, "sqm"), "part": ("4 legs of round table", "round", 5, "nos"),
                 "one": ("1 removal of synthetic carpet tile", "tile", 6, "sqm"), "hyphen": ("Clip-on light for synthetic carpet tile", "tile", 7, "sqm")}
        drafted = self.staff_draft(lines)
        self.assertEqual({line_id: (item, offers[:1]) for line_id, (item, _words, _unit, offers) in self.as_drafted(drafted).items()},
                         {line_id: ("", [item]) for line_id, (_words, item, _quantity, _unit) in lines.items()})
        self.assertFalse([row for row in drafted["line_items"] if row.get("effective_unit_price")])
        self.assertEqual({line_id: said[0] for line_id, said in self.as_drafted(self.api_draft(lines)).items()}, dict.fromkeys(lines, ""))
        self.assertIn(("Synthetic carpet tile", "40 sqm", "560.0"), self.excel(drafted, {line_id: line[1] for line_id, line in lines.items()}))

    def test_a_thing_that_any_word_of_relation_ties_to_an_item_waits_for_staff(self):
        self.list_items(TILE, listed("board", "Distribution board", "nos", 180))
        words = "beneath underneath within upon outside atop after before during throughout beyond toward towards via alongside opposite".split()
        lines = {word: (f"Cover plate {word} distribution board", "board", number, "nos") for number, word in enumerate(words, 2)}
        right = {"right": ("Distribution board, off white, alongside stage", "board", 1, "nos"), "tile": ("Peel off synthetic carpet tile within booth", "tile", 30, "sqm")}
        drafted = self.staff_draft({**lines, **right})
        self.assertEqual({line_id: (item, offers) for line_id, (item, _words, _unit, offers) in self.as_drafted(drafted).items()},
                         {**dict.fromkeys(words, ("", ["board"])), "right": ("board", []), "tile": ("tile", [])})
        self.assertIn(("Distribution board", "2 nos", "360.0"), self.excel(drafted, dict.fromkeys(words, "board")))

    def test_sizes_and_words_of_relation_do_not_make_two_things_one(self):
        # Row 78. A cover of 300mm shares nothing but a size with the truss, 8 x 9 is no "9 lights", and both shelves only stand over something.
        self.list_items(listed("truss", "Truss 300mm", "m", 48), listed("raft", "Rigging raft", "nos", 60, object_families=["raft"]),
                        listed("raft-9m", "Rigging raft 9m wide", "nos", 90, object_families=["sized_raft"]),
                        listed("shelf", "Shelf", "nos", 30, object_families=["shelf"]), listed("shelf-over", "Shelf over counter", "nos", 50, object_families=["counter_shelf"]))
        drafted = self.staff_draft({"cover": ("Cover 300mm for truss", "truss", 7, "m"), "raft": ("Rigging raft, 9 nos", "raft", 9, "nos"), "shelf": ("Shelf over sink", "shelf", 4, "nos")})
        self.assertEqual({line_id: (item, offers) for line_id, (item, _words, _unit, offers) in self.as_drafted(drafted).items()},
                         {"cover": ("", ["truss"]), "raft": ("raft", []), "shelf": ("shelf", [])})
        self.assertEqual({(name, amount) for name, _size, amount in self.excel(drafted, {"cover": "truss"})}, {("Truss 300mm", "336.0"), ("Rigging raft", "540.0"), ("Shelf", "120.0")})

    def test_a_line_that_says_its_own_item_is_not_there_waits_for_staff(self):
        # Row 71.
        self.list_items(listed("gazebo", "Gazebo", "nos", 90), listed("sign", "No smoking sign", "nos", 8))
        lines = {"not": ("[ Gazebo ] - Not a gazebo", "gazebo", 2, "nos"), "without": ("Gazebo not included", "gazebo", 3, "nos"),
                 "sides": ("[ Gazebo ] - No sides", "gazebo", 4, "nos"), "colour": ("Gazebo, not white", "gazebo", 5, "nos"), "sign": ("No smoking sign, A4", "sign", 6, "nos")}
        drafted = self.assert_drafted(lines, {
            "not": ("", "Not a gazebo", "nos", ["gazebo"]), "without": ("", "Gazebo not included", "nos", ["gazebo"]),
            "sides": ("gazebo", "[ Gazebo ] - No sides", "nos", []), "colour": ("gazebo", "[ Gazebo ] - Not white", "nos", []), "sign": ("sign", "[ No smoking sign ] - A4", "nos", [])})
        self.assertEqual({row["source_basis_line_id"] for row in drafted["line_items"] if row.get("effective_unit_price")}, {"sides", "colour", "sign"})
        self.assertEqual(sorted(size_and_amount for _name, *size_and_amount in self.excel(drafted, {"not": "gazebo", "without": "gazebo"})),
                         [["2 nos", "180.0"], ["3 nos", "270.0"], ["4 nos", "360.0"], ["5 nos", "450.0"], ["6 nos", "48.0"]])

    def test_a_line_waits_where_only_its_row_leaves_the_item_open(self):
        lookup = s.pricing_catalog_runtime_lookup({"items": [TILE]})
        reply = s.ItemsNamedByTheReply({}, lookup, [{"id": "work", "text": "Synthetic carpet tile", "pricing_keyword": "tile"}],
                                       [{"source_basis_line_id": "work", "description": "Removal of synthetic carpet tile", "pricing_keyword": "tile"}])
        self.assertEqual(reply.choices, {"work": ["tile"]})

    def test_a_quantity_in_front_says_nothing_about_what_a_line_is(self):
        self.list_items(TILE, listed("truss", "Lighting truss", "m", 48))
        lines = {"pcs": ("4 pcs of synthetic carpet tile", "tile", 4, "sqm"), "sets": ("2 sets of synthetic carpet tile", "tile", 2, "sqm"),
                 "units": ("3 units of synthetic carpet tile", "tile", 3, "sqm"), "run": ("6 m run of lighting truss", "truss", 6, "m"),
                 "dotted": ("5 nos. of synthetic carpet tile", "tile", 5, "sqm")}
        drafted = self.staff_draft(lines)
        self.assertEqual({line_id: said[0] for line_id, said in self.as_drafted(drafted).items()}, {line_id: line[1] for line_id, line in lines.items()})
        self.assertEqual(sorted(amount for _words, _size, amount in self.excel(drafted)), sorted(["56.0", "28.0", "42.0", "288.0", "70.0"]))

    def test_a_line_left_open_holds_the_excel_until_staff_pick(self):
        self.list_items(TILE)
        self.assertIsNone(self.excel(self.staff_draft({"work": ("Removal of synthetic carpet tile, night", "tile", 40, "sqm")})))

    def test_a_line_about_the_item_itself_keeps_it_whatever_it_stands_in_relation_to(self):
        self.list_items(TILE, listed("finish", "Laminate finish", "sqm", 25))
        lines = {"detail": ("[ Synthetic carpet tile ] - For the lounge", "tile", 2, "sqm"), "size": ("36 sqm of synthetic carpet tile", "tile", 36, "sqm"),
                 "place": ("Synthetic carpet tile for the lounge", "tile", 3, "sqm"), "install": ("Supply and install synthetic carpet tile", "tile", 4, "sqm"),
                 "only": ("Laminate finish to partition wall", "finish", 5, "sqm")}
        drafted = self.staff_draft(lines)
        self.assertEqual({line_id: said[0] for line_id, said in self.as_drafted(drafted).items()}, {line_id: line[1] for line_id, line in lines.items()})
        self.assertEqual(sorted(amount for _words, _size, amount in self.excel(drafted)), sorted(["28.0", "504.0", "42.0", "56.0", "125.0"]))

    def test_a_line_left_open_takes_no_item_that_only_its_row_names(self):
        self.list_items(TILE, FURNITURE[1])
        self.row_items = {"work": "mat"}
        drafted = self.staff_draft({"work": ("Removal of synthetic carpet tile", "tile", 40, "sqm")})
        self.assertEqual(self.as_drafted(drafted)["work"], ("", "Removal of synthetic carpet tile", "sqm", ["tile"]))
        self.assertFalse([row for row in drafted["line_items"] if row.get("effective_unit_price")])

    # Row 64: one name, written in two ways

    def test_names_that_differ_only_in_a_hyphen_or_brackets_are_both_offered(self):
        self.list_items(listed("door", "Roll-up door", "nos", 90), listed("door-2", "Roll up door", "nos", 140),
                        listed("peg", "Tent peg (steel)", "nos", 4), listed("peg-2", "Tent peg steel", "nos", 9),
                        listed("cold", "Freezer -5 deg", "nos", 60), listed("warm", "Freezer 5 deg", "nos", 80))
        drafted = self.assert_drafted(
            {"door": ("Roll-up door, white", "door-2", 2, "nos"), "peg": ("Tent peg steel, long", "peg", 5, "nos"), "sign": ("Freezer -5 deg, white", "cold", 3, "nos")},
            {"door": ("", "Roll-up door, white", "nos", ["door-2", "door"]), "peg": ("", "Tent peg steel, long", "nos", ["peg", "peg-2"]),
             "sign": ("cold", "[ Freezer -5 deg ] - White", "nos", [])})
        self.assertEqual([size_and_amount for _name, *size_and_amount in self.excel(drafted, {"door": "door", "peg": "peg-2"})],
                         [["2 nos", "180.0"], ["5 nos", "45.0"], ["3 nos", "180.0"]])
        self.assertEqual(self.buttons["door"] + self.buttons["peg"], [f"Possible match: {words}" for words in (
            "Roll up door, 140.00 SGD per nos", "Roll-up door, 90.00 SGD per nos", "Tent peg (steel), 4.00 SGD per nos", "Tent peg steel, 9.00 SGD per nos")])

    def test_the_server_and_the_page_read_the_same_names_as_one(self):
        self.list_items(*(listed(f"{side}-{number}", name, "nos", price) for number, (*names, _alike) in enumerate(ALIKE) for side, name, price in zip("ab", names, (30, 40))))
        drafted = self.staff_draft({f"line-{number}": (f"{name}, painted", f"a-{number}", 2, "nos") for number, (name, _other, _alike) in enumerate(ALIKE)})
        self.assertEqual({line_id: offers for line_id, (_item, _words, _unit, offers) in self.as_drafted(drafted).items()},
                         {f"line-{number}": [f"a-{number}", f"b-{number}"] if alike else [] for number, (*_names, alike) in enumerate(ALIKE)})
        # On the page, two offers of one name at one price say their section. All of the pairs, on one line that waits for staff.
        offers = [listed(f"{section}-{number}", name, "nos", 30, section=section) for number, (*names, _alike) in enumerate(ALIKE) for name, section in zip(names, ("Walls", "Stairs"))]
        [line] = [line for section in drafted["quote_basis_sections"] for line in section["lines"] if line["id"] == "line-0"]
        line["possible_pricing_matches"] = [{"pricing_keyword": item["id"], "description": item["description"], "section": item["section"], "unit": "nos"} for item in offers]
        self.assertEqual(self.buttons_of(drafted, {**self.price_list, "items": offers})["line-0"], [
            f"{name}, 30.00 SGD per nos{f', {section}' if alike else ''}" for *names, alike in ALIKE for name, section in zip(names, ("Walls", "Stairs"))])

    def test_names_that_differ_only_in_capitals_a_stop_or_the_unit_in_front_are_both_offered(self):
        self.list_items(listed("gaz", "Gazebo", "nos", 10), listed("gaz-caps", "GAZEBO", "nos", 24),
                        listed("tar", "Tarpaulin", "sqm", 11), listed("tar-stop", "Tarpaulin.", "sqm", 25),
                        listed("cork", "Cork matting", "sqm", 12), listed("cork-unit", "sqm cork matting", "sqm", 26))
        drafted = self.assert_drafted(
            {"caps": ("Gazebo, grey", "gaz-caps", 32, "nos"), "stop": ("Tarpaulin, grey", "tar-stop", 33, "sqm"), "unit": ("Cork matting, brown", "cork-unit", 31, "sqm")},
            {"caps": ("", "Gazebo, grey", "nos", ["gaz-caps", "gaz"]), "stop": ("", "Tarpaulin, grey", "sqm", ["tar-stop", "tar"]),
             "unit": ("", "Cork matting, brown", "sqm", ["cork-unit", "cork"])})
        self.assertEqual([size_and_amount for _name, *size_and_amount in self.excel(drafted, {"caps": "gaz", "stop": "tar", "unit": "cork"})],
                         [["32 nos", "320.0"], ["33 sqm", "363.0"], ["31 sqm", "372.0"]])
        self.assertEqual({line_id: [text.removeprefix("Possible match: ") for text in self.buttons[line_id]] for line_id in ("caps", "stop", "unit")}, {
            "caps": ["GAZEBO, 24.00 SGD per nos", "Gazebo, 10.00 SGD per nos"], "stop": ["Tarpaulin., 25.00 SGD per sqm", "Tarpaulin, 11.00 SGD per sqm"],
            "unit": ["sqm cork matting, 26.00 SGD per sqm", "Cork matting, 12.00 SGD per sqm"]})

    def test_names_that_a_sign_a_unit_or_a_section_tells_apart_stay_two_names(self):
        self.list_items(listed("low", "Gantry <3m", "nos", 10), listed("high", "Gantry >3m", "nos", 24), *HOARDINGS,
                        listed("graphic", "Tarpaulin", "sqm", 11), listed("floor", "TARPAULIN", "sqm", 25, section="Flooring"))
        lines = {"sign": ("Gantry >3m, white", "high", 2, "nos"), "unit": ("Timber hoarding, white", "by-m", 3, "m"), "section": ("Tarpaulin, white", "graphic", 4, "sqm")}
        self.assertEqual({line_id: (item, offers) for line_id, (item, _words, _unit, offers) in self.as_drafted(self.staff_draft(lines)).items()},
                         {"sign": ("high", []), "unit": ("by-m", []), "section": ("graphic", [])})

    # Row 65: a longer listed item, said in part

    def test_a_line_that_says_some_of_a_longer_item_is_offered_both(self):
        self.list_items(*SCREENS, *PARTITIONS)
        drafted = self.assert_drafted(
            {"screen": ("LED TV on stand", "tv", 2, "nos"), "wall": ("[ Partition wall ] - White, at entrance", "wall", 9, "sqm")},
            {"screen": ("", "LED TV on stand", "nos", ["tv", "tv-stand"]),
             # The longer ones that say white, and not the blue one. They stand as in the price list, and the line keeps its name.
             "wall": ("", "Partition wall - White, at entrance", "sqm", ["wall", "z-white", "a-white"])})
        self.assertEqual(sorted(self.excel(drafted, {"screen": "tv-stand", "wall": "a-white"})), sorted(
            [("LED TV on mobile floor stand", "2 nos", "640.0"), ("Partition wall, white, with window", "9 sqm", "720.0")]))

    def test_a_longer_item_is_offered_where_a_word_of_relation_stands_in_front_of_the_thing(self):
        # Row 81. The labels differ, as an import may give them: with the longer name as a label the words rule the shorter item out.
        self.list_items(listed("curtain", "Curtain", "nos", 12, object_families=["curtain"]), listed("made", "Made to measure curtain", "nos", 30, object_families=["tailored_drape"]),
                        listed("spot", "Spotlight", "nos", 25, object_families=["spotlight"]), listed("lit-shelf", "Display shelf with spotlight", "nos", 90, object_families=["lit_shelf"]))
        drafted = self.assert_drafted(
            {"plain": ("Curtain, made to measure", "curtain", 2, "nos"), "hyphen": ("[ Curtain ] - Made-to-measure, grey", "curtain", 3, "nos"),
             "right": ("Curtain, white, made in one piece", "curtain", 4, "nos"), "place": ("Spotlight over display shelf", "spot", 5, "nos"),
             "colour": ("Curtain in grey, made to measure", "curtain", 6, "nos")},
            {"plain": ("", "Curtain, made to measure", "nos", ["curtain", "made"]), "hyphen": ("", "Curtain - Made-to-measure, grey", "nos", ["curtain", "made"]),
             "right": ("curtain", "[ Curtain ] - White, made in one piece", "nos", []), "place": ("spot", "[ Spotlight ] - Over display shelf", "nos", []),
             "colour": ("", "Curtain in grey, made to measure", "nos", ["curtain", "made"])})
        self.assertEqual({row["source_basis_line_id"] for row in drafted["line_items"] if row.get("effective_unit_price")}, {"right", "place"})
        self.assertEqual(sorted(self.excel(drafted, {"plain": "made", "hyphen": "curtain", "colour": "made"})), sorted(
            [("Made to measure curtain", "2 nos", "60.0"), ("Curtain", "3 nos", "36.0"), ("Curtain", "4 nos", "48.0"), ("Spotlight", "5 nos", "125.0"), ("Made to measure curtain", "6 nos", "180.0")]))

    def test_a_line_that_names_a_listed_part_of_its_item_keeps_its_price(self):
        # "Cushion for bar stool" is a thing for the stool, no longer name of it.
        self.list_items(listed("stool", "Bar stool", "nos", 25, object_families=["bar_stool"]), listed("cushion", "Cushion for bar stool", "nos", 6, object_families=["seat_pad"]),
                        listed("table", "Round table", "nos", 45, object_families=["round_table"]), listed("cloth", "Cloth for round table", "nos", 9, object_families=["tablecloth"]),
                        listed("wall", "Partition wall", "sqm", 60, object_families=["partition"]), listed("laminate", "Laminate finish to partition wall", "sqm", 35, object_families=["surface"]))
        lines = {"no": ("Bar stool, no cushion", "stool", 2, "nos"), "others": ("Round table, cloth by others", "table", 3, "nos"), "without": ("Partition wall, no laminate", "wall", 4, "sqm"),
                 "front": ("White laminate partition wall", "wall", 5, "sqm"), "bracket": ("[ Bar stool ] - No cushion", "stool", 6, "nos"), "part": ("Bar stool cushion, grey", "stool", 7, "nos")}
        drafted = self.staff_draft(lines)
        for path, draft in (("staff", drafted), ("api", self.api_draft(lines))):
            for line_id, (item_id, words, _unit, offers) in self.as_drafted(draft).items():
                with self.subTest(path, words=words):
                    self.assertEqual((item_id, offers), ("", ["stool", "cushion"]) if line_id == "part" else (lines[line_id][1], []))
        self.assertEqual(sorted(size_and_amount for _name, *size_and_amount in self.excel(drafted, {"part": "cushion"})),
                         [["2 nos", "50.0"], ["3 nos", "135.0"], ["4 sqm", "240.0"], ["5 sqm", "300.0"], ["6 nos", "150.0"], ["7 nos", "42.0"]])

    def test_a_part_and_a_denied_item_wait_and_an_item_that_has_the_part_is_priced(self):
        """Rows 85, 87, 88 and 89 from the AI's answer to the Excel, and as an API draft."""
        self.list_items(listed("platform", "Platform", "nos", 65, object_families=["platform"]), listed("ramp", "Ramp to platform", "nos", 85, object_families=["access_slope"]),
                        listed("curtain", "Curtain", "nos", 12, object_families=["curtain"]), listed("made", "Made to measure curtain", "nos", 30, object_families=["tailored_drape"]))
        lines = {"part": ("Platform ramp 1m wide", "platform", 2, "nos"), "has": ("Platform has ramp", "platform", 3, "nos"), "excl": ("Platform excl ramp", "platform", 4, "nos"),
                 "piece": ("Curtain made in one piece, measure on site", "curtain", 5, "nos"), "others": ("Curtain, white, by others", "curtain", 6, "nos"),
                 "needed": ("No curtain needed", "curtain", 7, "nos"), "why": ("Curtain not included: client brings own", "curtain", 8, "nos"), "dash": ("Curtain not required\u2014see plan", "curtain", 9, "nos"),
                 "marks": ("Platform\uff08ramp by others\uff09\uff0cgrey", "platform", 10, "nos")}
        open_lines = {"part": ["platform", "ramp"], "piece": ["curtain", "made"], **dict.fromkeys(("others", "needed", "why", "dash"), ["curtain"])}
        staff, api = self.staff_draft(lines), self.api_draft(lines)
        for draft in (staff, api):
            said = self.as_drafted(draft)
            self.assertEqual({line_id: (each[0], each[3]) for line_id, each in said.items()},
                             {line_id: ("", open_lines[line_id]) if line_id in open_lines else (line[1], []) for line_id, line in lines.items()})
            self.assertEqual(said["marks"][1], "[ Platform ] - \uff08ramp by others\uff09\uff0cgrey")
        printed = self.excel(staff, {"part": "ramp", **{line_id: "curtain" for line_id in open_lines if line_id != "part"}})
        self.assertEqual(sorted((size, amount) for _words, size, amount in printed), sorted(
            [("2 nos", "170.0"), ("3 nos", "195.0"), ("4 nos", "260.0"), ("5 nos", "60.0"), ("6 nos", "72.0"), ("7 nos", "84.0"), ("8 nos", "96.0"), ("9 nos", "108.0"), ("10 nos", "650.0")]))

    def test_a_thing_that_another_side_brings_waits_and_a_size_or_a_code_keeps_the_price(self):
        """Rows 90, 91, 93 and 96 from the AI's answer to the Excel, and as an API draft."""
        self.list_items(listed("platform", "Platform", "nos", 65, object_families=["platform"]), listed("ramp", "Ramp to platform", "nos", 85, object_families=["access_slope"]),
                        listed("tv", "TV monitor", "nos", 200, object_families=["screen_unit"]), listed("bracket", "Wall bracket for TV monitor", "nos", 20, object_families=["fixing_kit"]),
                        listed("carpet", f"sqm {CARPET}", "sqm", 9, object_families=["floor_cover"]))
        waits = {"round": ("Platform (1.2m x 0.5m by client)", "platform", 13, "nos"), "comma": ("Platform, 2 nos. by client", "platform", 14, "nos"), "size": ("[ Platform ] - 3m x 3m by client", "platform", 11, "nos"), "behind": ("Platform by client 3m x 3m", "platform", 12, "nos"), "client": ("Platform by client", "platform", 2, "nos"), "own": ("Client's own platform", "platform", 3, "nos"), "us": ("[ Platform ] - Not provided by us", "platform", 4, "nos"),
                 "brackets": ("Platform {by others}", "platform", 5, "nos"), "no": (f"\u4e0d\u8981 {CARPET}", "carpet", 6, "sqm"), "brings": (f"{CARPET} \u5ba2\u6237\u81ea\u5907", "carpet", 7, "sqm")}
        priced = {"white": ("Platform, white by client", "platform", 15, "nos"), "inches": ('TV monitor 55" + wall bracket 40cm deep', "tv", 8, "nos"), "print": ("Platform, design by client", "platform", 9, "nos"), "for": (f"\u4e3a\u5ba2\u6237\u63d0\u4f9b{CARPET}", "carpet", 10, "sqm")}
        lines = {**waits, **priced}
        staff = self.staff_draft(lines)
        for draft in (staff, self.api_draft(lines)):
            self.assertEqual({line_id: (said[0], said[3]) for line_id, said in self.as_drafted(draft).items()},
                             {line_id: ("", [line[1]]) if line_id in waits else (line[1], []) for line_id, line in lines.items()})
        self.assertEqual({row["source_basis_line_id"] for row in staff["line_items"] if row.get("effective_unit_price")}, set(priced))
        printed = self.excel(staff, {line_id: line[1] for line_id, line in waits.items()})
        self.assertEqual(sorted((size, amount) for _words, size, amount in printed), sorted(
            [("2 nos", "130.0"), ("3 nos", "195.0"), ("4 nos", "260.0"), ("5 nos", "325.0"), ("6 sqm", "54.0"), ("7 sqm", "63.0"), ("8 nos", "1600.0"), ("9 nos", "585.0"), ("10 sqm", "90.0"), ("11 nos", "715.0"), ("12 nos", "780.0"), ("13 nos", "845.0"), ("14 nos", "910.0"), ("15 nos", "975.0")]))

    def test_work_on_an_item_has_its_price_only_where_the_ai_names_the_item(self):
        """Row 92: the code compares words and cannot tell work from a thing, so the AI is told (`test_pricing_catalog_prompt`)."""
        self.list_items(listed("platform", "Platform", "nos", 65, object_families=["stage_deck"]))
        lines = {"named": ("Dismantle platform", "platform", 3, "nos"), "left": ("Dismantle platform", "", 4, "nos"), "other": ("Dismantling of platform", "", 5, "nos")}
        drafted = self.staff_draft(lines)
        for draft in (drafted, self.api_draft(lines)):
            self.assertEqual({line_id: (said[0], said[3]) for line_id, said in self.as_drafted(draft).items()},
                             {"named": ("platform", []), "left": ("", ["platform"]), "other": ("", ["platform"])})
        self.assertIsNone(self.excel(drafted))

    def test_a_line_with_a_typed_price_keeps_its_items_name_through_another_analysis(self):
        """Row 61: the new analysis changes only the detail. The row names its item by its id alone."""
        first = {"floor": ("[ sqm vinyl floor finish ] - Red", "vinyl", 10, "sqm"), "light": ("[ LED arm light ] - Red", "arm", 3, "nos")}
        again = {"floor": ("[ sqm vinyl floor finish ] - Blue", "vinyl", 10, "sqm"), "light": ("[ LED arm light ] - Blue", "arm", 3, "nos")}
        other = {"floor": again["floor"], "light": ("Tall floodlight on tripod", "", 3, "nos")}
        for kind, price, amounts in (("manual", {"price": 77.77}, ("777.7", "233.31")), ("included", {}, ("Included", "Included"))):
            with self.subTest(kind):
                self.setUp()
                self.list_items(listed("vinyl", "sqm vinyl floor finish", "sqm", 9), listed("arm", "LED arm light", "nos", 15))
                self.excel(self.staff_draft(first))
                authority = s.exact_pricing_reference_authority(self.request, auth_session=self.path.fixture.auth)
                for row in self.request["line_items"]:
                    if row["source_basis_line_id"] in first:
                        row["pricing_authority"] = s.build_pricing_authority(kind, row, reference_authority=authority, **price)
                        row.update({"unit_price_override": 77.77} if price else {"price_mode": "Included", "unit_price_override": "Included"})
                sent = copy.deepcopy(self.request)

                def analysed(lines, job):
                    answers = {}
                    with self.replying(lines):
                        self.path.routes.job(answers, "draft", {"type": "draft", "payload": self.path.saved(copy.deepcopy(sent)), "job_id": f"job-{kind}-{job}"})
                    return json.loads(answers["draft: poll"][1])["result"]

                said = self.as_drafted(analysed(again, "again"))
                self.assertEqual((said["floor"][:2], said["light"][:2]), (("vinyl", "[ sqm vinyl floor finish ] - Blue"), ("arm", "[ LED arm light ] - Blue")))
                # A line that is another thing now takes neither the name nor the price.
                light = next(row for row in analysed(other, "other")["line_items"] if row["source_basis_line_id"] == "light")
                self.assertEqual((light.get("pricing_keyword") or "", light.get("effective_unit_price")), ("", None))
                # Confirm of the priced rows, and the Excel: each keeps what staff gave it.
                self.assertEqual([amount for _words, _size, amount in self.made_again()], list(amounts))
                # A quote saved while the fault was there, its lines without the name: Confirm still leaves the rows as staff priced them.
                lost = copy.deepcopy(self.request)
                for line in (line for section in lost["quote_basis_sections"] for line in section["lines"] if line["id"] in first):
                    for key in ("pricing_keyword", "catalog_description", "pricing_reference_description", "catalog_unit_price"):
                        line.pop(key, None)
                    line.update(text="Blue", tag="Custom", custom_pricing=True, custom_confirmed=True)
                kept = self.path.call("POST", "/api/line-items/normalize", self.path.saved(existing.WebappServerTest()._ledger_sync(lost)))
                self.assertEqual([(row["pricing_authority"]["variant"], row.get("effective_unit_price")) for row in kept["line_items"] if row["source_basis_line_id"] in first],
                                 [(kind, price.get("price"))] * 2)

    def test_a_line_whose_words_rule_the_shorter_item_out_is_still_priced_later(self):
        # Where the longer item's labels hold its whole name, the words rule the shorter one out, as they did before.
        self.list_items(*SCREENS_BY_NAME)
        drafted = self.assert_drafted({"line": ("LED TV on stand", "tv", 2, "nos")}, {"line": ("", "LED TV on stand", "nos", [])})
        self.assertEqual(self.excel(drafted), [("LED TV on stand", "2 nos", LATER)])

    def test_a_line_that_says_part_of_its_longer_item_waits_whatever_it_says_of_the_rest(self):
        # The words rule the longer item out unless they mean it, and no list of words can tell: staff do.
        self.list_items(*SCREENS, listed("shelf", "Shelf", "nos", 30), listed("lit", "Shelf with LED downlight", "nos", 95, object_families=["lit_shelf"]))
        name, lit = SCREENS[1]["description"], "Shelf with LED downlight"
        lines = {"on": (f"[ {name} ] - LED TV on stand", "tv-stand", 1, "nos"), "short": (f"[ {name} ] - LED TV w/o stand", "tv-stand", 2, "nos"),
                 "client": (f"[ {name} ] - LED TV, stand supplied by client", "tv-stand", 3, "nos"), "instead": (f"[ {name} ] - LED TV on wall instead of stand", "tv-stand", 4, "nos"),
                 "cancelled": (f"[ {name} ] - LED TV, stand cancelled", "tv-stand", 5, "nos"), "only": (f"[ {name} ] - LED TV only, stand by client", "tv-stand", 6, "nos"),
                 "shelf": (f"[ {lit} ] - Shelf w/o downlight", "lit", 7, "nos")}
        drafted = self.staff_draft(lines)
        self.assertEqual({line_id: (item, offers[:1]) for line_id, (item, _words, _unit, offers) in self.as_drafted(drafted).items()},
                         {line_id: ("", [item]) for line_id, (_words, item, _quantity, _unit) in lines.items()})
        self.assertFalse([row for row in drafted["line_items"] if row.get("effective_unit_price")])
        self.assertEqual({line_id: said[0] for line_id, said in self.as_drafted(self.api_draft(lines)).items()}, dict.fromkeys(lines, ""))
        self.assertIn((name, "1 nos", "320.0"), self.excel(drafted, {line_id: line[1] for line_id, line in lines.items()}))

    def test_the_shorter_item_and_the_ais_own_are_offered_beside_the_longer_one(self):
        # Row 77: with the short labels an import gives the items, and with their whole names as labels.
        table = "Buffet table with skirting and sneeze guard"
        for labels in (["buffet_table"], ["buffet_set"]), (["buffet table"], [table.lower()]):
            with self.subTest(labels=labels):
                self.setUp()
                self.list_items(*(SCREENS if labels[1] == ["buffet_set"] else SCREENS_BY_NAME),
                                listed("table", "Buffet table", "nos", 45, object_families=labels[0]), listed("set", table, "nos", 88, object_families=labels[1]))
                drafted = self.staff_draft({"screen": (f"[ {SCREENS[1]['description']} ] - LED TV w/o stand", "tv-stand", 2, "nos"),
                                            "table": (f"[ {table} ] - Buffet table, skirting from venue", "set", 3, "nos"),
                                            **({"own": ("Buffet table, skirting to follow", "table", 4, "nos")} if labels[1] == ["buffet_set"] else {})})
                said = self.as_drafted(drafted)
                self.assertEqual({line_id: (item, offers) for line_id, (item, _words, _unit, offers) in said.items()},
                                 {"screen": ("", ["tv-stand", "tv"]), "table": ("", ["set", "table"]), **({"own": ("", ["table", "set"])} if "own" in said else {})})
                self.assertEqual(sorted(self.excel(drafted, {"screen": "tv", **dict.fromkeys(said.keys() - {"screen"}, "table")})), sorted(
                    [("LED TV", "2 nos", "400.0"), ("Buffet table", "3 nos", "135.0"), *([("Buffet table", "4 nos", "180.0")] if "own" in said else [])]))

    def test_a_longer_item_is_offered_where_the_shorter_name_holds_a_relation_word_itself(self):
        self.list_items(listed("plain", "Counter with storage", "nos", 300, object_families=["storage_counter"]),
                        listed("led", "Counter with storage and LED strip", "nos", 420, object_families=["lit_counter"]))
        drafted = self.assert_drafted({"line": ("Counter with storage, LED strip in front", "plain", 2, "nos")},
                                      {"line": ("", "Counter with storage, LED strip in front", "nos", ["plain", "led"])})
        self.assertEqual(self.excel(drafted, {"line": "led"}), [("Counter with storage and LED strip", "2 nos", "840.0")])

    def test_two_items_of_one_name_and_a_longer_one_are_all_offered(self):
        self.list_items(*SCREENS, listed("tv-dear", "LED TV", "nos", 260, object_families=["led_tv"]))
        self.assertEqual(self.as_drafted(self.staff_draft({"line": ("LED TV on stand", "tv", 2, "nos")}))["line"][3], ["tv", "tv-dear", "tv-stand"])

    def test_a_longer_item_that_is_about_another_thing_opens_no_line(self):
        self.list_items(listed("spot", "Spotlight", "nos", 15, object_families=["spotlight"]),
                        listed("shelf", "Display shelf with spotlight", "nos", 90, object_families=["display_shelf"]))
        self.assertEqual(self.as_drafted(self.staff_draft({"line": ("Spotlight over display shelf", "spot", 2, "nos")}))["line"][0], "spot")

    # Row 66: another item's name, in its own script

    def test_a_line_that_names_another_item_in_its_script_is_offered_both(self):
        for name, unit in (("the area", "sqm "), ("the count", "nos "), ("no unit in front", "")):
            with self.subTest(name):
                self.setUp()
                counted = unit.strip() or "sqm"
                self.list_items(listed("glass", unit + GLASS, counted, 11), listed("wood", unit + WOOD, counted, 25))
                drafted = self.staff_draft({"line": (GLASS, "wood", 20, counted), "right": (WOOD, "wood", 3, counted)})
                said = self.as_drafted(drafted)
                self.assertEqual((said["line"][0], said["right"][0]), ("", "wood"))
                if unit:  # Without a unit in front the words rule the wood out, as before, and staff type the price.
                    self.assertEqual(said["line"][3], ["wood", "glass"])
                    self.assertEqual(sorted(self.excel(drafted, {"line": "glass"})), sorted([(unit + GLASS, f"20 {counted}", "220.0"), (unit + WOOD, f"3 {counted}", "75.0")]))

    # What the rules above must not do

    def drafted_before_these_rules(self):
        """A quote of an earlier release, with the lines it priced and those whose words ruled their item out."""
        self.list_items(TILE, *SCREENS, *TABLES, listed("gaz", "Gazebo", "nos", 10), listed("gaz-caps", "GAZEBO", "nos", 24),
                        listed("glass", f"sqm {GLASS}", "sqm", 11), listed("wood", f"sqm {WOOD}", "sqm", 25),
                        listed("curtain", "Curtain", "nos", 12, object_families=["curtain"]), listed("made", "Made to measure curtain", "nos", 30, object_families=["tailored_drape"]))
        priced = {"work": ("Removal of synthetic carpet tile, night", "tile", 40, "sqm"), "supply": ("Supply of synthetic carpet tile", "tile", 41, "sqm"),
                  "longer": ("LED TV on stand", "tv", 1, "nos"), "caps": ("Gazebo, grey", "gaz-caps", 32, "nos"), "script": (GLASS, "wood", 20, "sqm"),
                  "bare": ("Supply of round table", "round", 17, "nos"), "without": ("Round table not included", "round", 18, "nos"),
                  "cover": ("White outside cover beneath round table", "round", 19, "nos"), "made": ("Curtain, made to measure", "curtain", 21, "nos")}
        refused = {"part": ("[ LED TV on mobile floor stand ] - LED TV on stand", "tv-stand", 3, "nos"), "words": ("[ Round table ] - Round meeting table", "round", 5, "nos"),
                   "again": ("[ Round table ] - Supply of round table", "round", 7, "nos"), "denied": ("[ LED TV on mobile floor stand ] - LED TV w/o stand", "tv-stand", 8, "nos")}
        with as_before_these_rules():
            drafted = self.staff_draft({**priced, **refused})
        self.assertEqual({line_id: said[0] for line_id, said in self.as_drafted(drafted).items()},
                         {**{line_id: line[1] for line_id, line in priced.items()}, **dict.fromkeys(refused, "")})
        return drafted

    def assert_priced_as_drafted(self, printed):
        self.assertEqual(sorted((size, amount) for _words, size, amount in printed), sorted(
            [("40 sqm", "560.0"), ("41 sqm", "574.0"), ("1 nos", "200.0"), ("32 nos", "768.0"), ("20 sqm", "500.0"), ("17 nos", "935.0"), ("18 nos", "990.0"), ("19 nos", "1045.0"), ("21 nos", "252.0"),
             ("3 nos", LATER), ("5 nos", LATER), ("7 nos", LATER), ("8 nos", LATER)]))

    def test_a_quote_confirmed_before_these_rules_is_made_again_as_it_was(self):
        drafted = self.drafted_before_these_rules()
        with as_before_these_rules():
            before = self.excel(drafted)
        self.assert_priced_as_drafted(before)
        self.assertEqual(self.made_again(), before)

    def test_a_quote_drafted_before_these_rules_is_confirmed_as_it_was(self):
        self.assert_priced_as_drafted(self.excel(self.drafted_before_these_rules()))

    def test_a_line_left_open_is_not_tied_by_its_words_alone(self):
        self.list_items(TILE, *SCREENS)
        payload, auth = self.path.fixture.payload, self.path.fixture.auth
        lookup = s.pricing_catalog_runtime_lookup_for_payload(payload, payload["profile_id"], auth_session=auth)
        for words, unit in (("LED TV on stand", "nos"), ("Removal of synthetic carpet tile", "sqm"), ("Skirting for synthetic carpet tile", "sqm")):
            with self.subTest(words):
                row = {"source_basis_line_id": "line-1", "section": "Graphics", "description": words, "quantity": 5, "unit": unit}
                sections = [{"id": "graphics", "title": "Graphics", "lines": [{"id": "line-1", "tag": "Confirm", "text": words, "quantity": 5, "unit": unit}]}]
                [section] = s.quote_basis_sections_with_catalog_exact_lines(sections, [row], list(lookup.values()))
                [read] = s.normalize_line_items({**payload, "quote_session": {}, "line_items": [row]}, auth_session=auth)
                self.assertEqual([entry.get("pricing_keyword") or "" for entry in (*section["lines"], read)], ["", ""])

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


class LeftOpenTest(unittest.TestCase):
    """The rule itself, on every pair of a made-up list."""

    ITEMS = (TILE, *SCREENS, *TABLES, *LIGHTS, listed("wall", "Partition wall", "sqm", 30), listed("high", "Partition wall over 3m high", "sqm", 55),
             listed("stool", "Bar stool with backrest", "nos", 35, object_families=["bar_stool"]), listed("counter-2m", "Curved counter, 2m", "nos", 450, object_families=["curved_counter"]))
    ALONE = ("Removal of {x}", "{head}", "{tail}", "Not a {x}", "No {x}", "{x} by others", "Not a {tail}", "No {head}", "Without {tail}", "{head} by others",
             "{tail} not included", "This isn't a {tail}", "{head} w/o {tail}", "{head}, {tail} by client", "{head}, {tail} cancelled")
    PAIRED = ("{x} with {y}", "{x} and {y}", "{y} for {x}", "{x}, {y}", "{y}", "{y}, 8m x 9m {x}", "{head} with {y}", "{tail} for {y}", "{y} ({x})",
              "{y} without {x}")

    def lines(self):
        """Every line, as (words, its item's id)."""
        names = {item["id"]: item["description"] for item in self.ITEMS}
        for item_id, x in names.items():
            words = x.split()
            parts = {"x": x, "head": " ".join(words[:-1]) or x, "tail": " ".join(words[1:]) or x}
            wordings = [form.format(**parts) for form in self.ALONE]
            wordings += [form.format(**parts, y=y) for form in self.PAIRED for other, y in names.items() if other != item_id]
            for wording in wordings:
                yield wording, item_id
                yield f"[ {x} ] - {wording}", item_id

    def answers(self):
        """Per line, whether its words rule its item out, and which items staff choose from."""
        lookup = s.pricing_catalog_runtime_lookup({"items": list(self.ITEMS)})
        evidence = quote_engine.CatalogEvidence(list(lookup.values()))
        return {line: (quote_engine.catalog_line_contradicts_item(line[0], lookup[line[1]], catalog_items=evidence),
                       quote_engine.items_a_line_may_mean(line[0], lookup[line[1]], evidence)) for line in self.lines()}

    def test_no_refused_line_gets_a_price_without_staff(self):
        with as_before_these_rules():
            before = self.answers()
        after = self.answers()
        self.assertFalse([line for line, (refused, _open) in after.items() if refused and not before[line][0]], "Nothing is refused that was not.")
        freed = {line: items for line, (refused, items) in after.items() if before[line][0] and not refused}
        for words, item_id in (("[ LED TV on mobile floor stand ] - LED TV on mobile floor", "tv-stand"), ("[ Round table ] - Removal of Round table", "round"),
                               ("[ LED TV on mobile floor stand ] - LED TV on mobile floor w/o TV on mobile floor stand", "tv-stand")):
            self.assertIn((words, item_id), freed)
        for (words, item_id), items in freed.items():
            with self.subTest(words):
                self.assertTrue(words.startswith("["))
                self.assertEqual(items[:1], [item_id])  # Staff have to pick it.

    def test_which_refused_lines_staff_can_pick_the_named_item_for(self):
        lookup = s.pricing_catalog_runtime_lookup({"items": [
            *self.ITEMS, *LONGER[:2], listed("banner", "Roll up banner", "nos"), listed("plain-stool", "Bar stool", "nos", object_families=["stool"]),
            listed("laminate", "Laminate finish to partition wall", "sqm")]})
        evidence = quote_engine.CatalogEvidence(list(lookup.values()))
        for words, item_id, picked in (
                ("[ Direct print on 5mm board ] - Direct print on 5mm foam", "on-board", True),
                ("[ Bar stool with backrest ] - Bar stool, high backrest", "stool", True),
                ("[ Round table ] - Cloth for round table", "round", True),
                # The same line, for the shorter item.
                ("[ Bar stool ] - Bar stool, high backrest", "plain-stool", True),
                ("[ Bar stool ] - Bar stool with backrest - Bar stool w/o backrest", "plain-stool", True),
                ("[ Bar stool ] - Bar stool, high backrest, and roll up banner", "plain-stool", False),
                ("[ Bar stool ] - Bar stool, no backrest", "plain-stool", False),
                ("[ Bar stool ] - Bar stool with lock", "plain-stool", False),
                ("[ Bar stool ] - Bar with backrest", "plain-stool", False),
                # It is another listed item, whose name ends in this one's (row 81).
                ("[ Partition wall ] - Laminate finish to partition wall", "wall", False),
                # It names one more listed item.
                ("[ Direct print on 5mm board ] - Direct print on 5mm foam and roll up banner", "on-board", False),
                # It says nothing that the longer name has more, or is about another thing.
                ("[ Bar stool with backrest ] - Bar stool with lock", "stool", False),
                ("[ Table ] - Cloth for round table", "table", False),
                # It is another listed item, whose name is as long as this one's.
                ("[ Round table ] - Bar stool for round table", "round", False),
                # It denies some of the item, or its item's whole name once more is for nothing else.
                ("[ Direct print on 5mm board ] - Direct print, no 5mm board", "on-board", False),
                ("[ Round table ] - Round table by others", "round", False)):
            with self.subTest(words):
                self.assertNotEqual(quote_engine.catalog_line_contradicts_item(words, lookup[item_id], catalog_items=evidence), picked)
                if picked:
                    self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup[item_id], evidence)[:1], [item_id])
                self.assertTrue(quote_engine.catalog_line_contradicts_item(words, lookup[item_id], catalog_items=evidence.for_a_search_by_words))

    def test_the_longest_shorter_name_is_offered_and_none_for_work_on_the_longer_item(self):
        lookup = s.pricing_catalog_runtime_lookup({"items": [listed("any-tv", "TV", "nos"), *SCREENS, *TABLES]})
        evidence = quote_engine.CatalogEvidence(list(lookup.values()))
        for words, item_id, offered in (("[ LED TV on mobile floor stand ] - LED TV w/o stand", "tv-stand", ["tv-stand", "tv"]),
                                        ("[ Round table ] - Cloth for round table", "round", ["round"])):
            with self.subTest(words):
                self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup[item_id], evidence), offered)

    def test_what_else_a_line_may_mean_costs_the_same_on_a_larger_price_list(self):
        def cost(count, words):
            items = [listed(f"item-{number}", f"sqm {chr(0x4e00 + number)}{chr(0x5e00 + number)} panel {number}", "sqm") for number in range(count)]
            lookup = s.pricing_catalog_runtime_lookup({"items": [listed("plain", f"sqm {WOOD}", "sqm"), listed("tv", "LED TV", "nos"), SCREENS[1], *items]})
            evidence = quote_engine.CatalogEvidence(list(lookup.values()))
            item = lookup["tv" if words.isascii() else "plain"]
            quote_engine.items_a_line_may_mean(f"{words} 1", item, evidence)  # The price list is read once, for the first line.
            found = []
            return calls_made(lambda: found.extend(quote_engine.items_a_line_may_mean(words, item, evidence))), found

        for words, found in ((f"{chr(0x4e07)}{chr(0x5e07)}", ["plain", "item-7"]), ("LED TV on stand", ["tv", "tv-stand"])):
            with self.subTest(words):
                (small, first), (large, second) = cost(30, words), cost(300, words)
                self.assertEqual((first, second), (found, found))
                self.assertLess(large, small + 30)

    def test_what_a_wording_is_about(self):
        lookup = s.pricing_catalog_runtime_lookup({"items": [
            *self.ITEMS, listed("finish", "Laminate finish", "sqm"), listed("raft-9", "Raft 8m x 9m", "nos"), listed("raft-12", "Raft 8m x 12m", "nos"), listed("raft", "Raft", "nos"),
            listed("glass", f"sqm {GLASS}", "sqm"), listed("wood", f"sqm {WOOD}", "sqm"), CHINESE[0], *(item for item in PARTITIONS if item["id"] != "wall"),
            listed("show-labour", "Labour during show days", "nos"), listed("wall-light", "LED outside wall light", "nos"),
            listed("store", "Lockable store room door", "nos"), listed("cladding", "Acrylic cladding to counter", "sqm")]})
        evidence = quote_engine.CatalogEvidence(list(lookup.values()))
        for words, item_id, items in (
                ("Removal of synthetic carpet tile", "tile", ["tile"]), ("Cover for LED TV", "tv", ["tv"]), ("[ Table ] - Cloth for table", "table", ["table"]),
                # A colour, material or shape is no thing the two share.
                ("Round cloth for round table", "round", ["round"]),
                # Some of the item's own words in front, or no more than a colour and a material.
                ("Door to store room", "store", []), ("White acrylic on counter", "cladding", []),
                # Nor is one in front of a rarer relation word, where the next part says what the line is about (row 83) or is the item itself.
                ("Black within reach tray underneath table", "table", ["table"]), ("White outside round table", "round", []), ("White table outside entrance", "table", []),
                # Row 82 stays as it is: words cannot tell another name for the item from another thing, so both wait.
                ("Security during show days", "show-labour", ["show-labour"]), ("Manpower during show days", "show-labour", ["show-labour"]),
                ("Cover outside wall light", "wall-light", ["wall-light"]),
                # A hyphenated word holds no relation word.
                ("Built-in synthetic carpet tile", "tile", []),
                # Nor is "off" one: it is part of what a thing is called.
                ("Peel off carpet tile", "tile", []), ("Snap off table", "table", []), ("One off cladding to counter", "cladding", []),
                # A quantity in front, the item itself in front, and an item that only a material names.
                ("36 sqm of synthetic carpet tile", "tile", []), ("Carpet tile for table", "tile", []), ("Laminate finish to partition wall", "finish", []),
                # What stands behind the relation word has to be the item.
                ("Cloth for the lounge", "table", []),
                # A size is one word, and counts only where all of the sizes are said.
                ("Raft 8m x 9m", "raft", ["raft", "raft-9"]), ("Raft 8m wide", "raft", []), ("Partition wall, 2.4m", "wall", []),
                ("Partition wall 3m high", "wall", ["wall", "high"]),
                # Only the longer names that the line says most of.
                ("Partition wall, white, with door", "wall", ["wall", "z-white"]),
                # Another script counts only where the line does not say the item's own name.
                (f"LED and {GLASS}", "box", []),
                (GLASS, "wood", ["wood", "glass"]), (f"{WOOD}, {GLASS}", "wood", []), ("White", "wood", [])):
            with self.subTest(words=words, item=item_id):
                self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup[item_id], evidence), items)

    def test_which_lines_call_their_item_by_a_longer_name_with_a_word_of_relation_in_front(self):
        for item, longer, waits, kept in (
                # The longer name describes the item: the line says so as the name does, in one phrase, and does not deny it.
                ("Curtain", "Made to measure curtain", ("Curtain made to measure", "Curtain for stage, made-to-measure", "Curtain\uff08made to measure\uff09", "[ Curtain ] - In grey, made to measure",
                                                         "Curtain made to measure without lining"),
                 ("Curtain, not made to measure", "Curtain, to measure, made in one piece", "Curtain isn't made to measure")),
                ("Banner", "Ready to hang banner", ("Banner for entrance, ready to hang",), ("Banner, ready for use, to hang at 3m",)),
                ("Banner on stand", "Ready to hang banner on stand", ("Banner on stand, ready to hang",), ()),
                # It is a thing for the item: the line names that only right behind the item.
                ("Bar stool", "Cushion for bar stool", ("Bar stool cushion", "White bar stool cushion grey 40cm", "Bar stool cushions for lounge", "[ Bar stool ] - Bar stool cushion", "Bar stool cushion\uff0cgrey"),
                 ("Bar stool, no cushion", "Bar stool\uff0cno cushion", "Bar stool, cushion included", "Bar stool, white cushion", "[ Bar stool ] - White cushion", "Bar stool c/w cushion", "Bar stool w/ cushion",
                  "Bar stool including cushion", "Bar stool excluding cushion", "White cushion bar stool", "Bar stool, cushion to one side", "Bar stool cushion mounted")),
                ("Bar stool", "Cushion for high bar stool", ("High bar stool cushion",), ("High bar stool, no cushion",)),
                ("Bar stool", "Cushion with zip for bar stool", (), ("Bar stool, cushion with zip", "Bar stool, no cushion with zip")),
                ("Bar stool", "Cushion for bar stool and table", (), ("Bar stool and table, no cushion",)),
                ("Bar stool on base", "Cap for bar stool on base", ("Bar stool on base cap",), ("Bar stool on base, no cap",)),
                ("Counter, curved, 2m", "Skirting to counter, curved, 2m", ("Counter, curved, 2m skirting",), ("Counter, curved, 2m, skirting by others",)),
                ("Counter", "Laminate finish to counter top", (), ("Counter, no laminate to top", "Counter, white laminate to top")),
                ("Partition wall", "Laminate finish to partition wall", ("Partition wall laminate finish",), ("White laminate partition wall",))):
            lookup = s.pricing_catalog_runtime_lookup({"items": [listed("item", item, "nos", object_families=["own_label"]), listed("longer", longer, "nos", object_families=["another_label"]),
                                                                 listed("third", f"Zip for {longer.lower()}", "nos", object_families=["third_label"])]})
            evidence = quote_engine.CatalogEvidence(list(lookup.values()))
            for words, offered in (*((words, ["item", "longer"]) for words in waits), *((words, []) for words in kept)):
                with self.subTest(longer=longer, words=words):
                    self.assertFalse(quote_engine.catalog_line_contradicts_item(words, lookup["item"], catalog_items=evidence))
                    self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup["item"], evidence), offered)

    def test_where_the_name_of_a_thing_for_the_item_ends(self):
        """Rows 87 and 88, one rule: a line means the listed thing where the thing's words end what stands behind the item's name. A
        word that says what the item has or lacks ends that name before the thing, right behind the item or what the item is like; a
        size, a count or "only" behind the whole thing only says how the thing is."""
        for item, longer, waits, kept in (
                ("Platform", "Ramp to platform",
                 ("Platform ramp", "Platform ramp 1m wide", "White platform white ramp 1m wide, grey", "[ Platform ] - Platform ramp 1m wide", "Platform 1m wide ramp", "Platform has platform ramp 1m wide",
                  "Acme Inc platform ramp",
                  # What has the ramp is another thing, or may be.
                  "Platform handrail + ramp", "Platform step inc ramp", "Platform step has handrail + ramp", "Platform ramp + handrail", "Platform ramp / platform + ramp", "Includes ramp for platform", "+ ramp, platform", "Platform ramp has handrail", "Platform laminate + ramp",
                  "Platform which has ramp", "Platform wide + ramp", "Platform will have ramp", "Platform and has ramp"),
                 ("Platform excl ramp", "Platform inc ramp", "Platform includes ramp", "Platform has ramp", "White platform has white ramp 1m wide", "Platform excludes ramp", "Platforms have ramp", "Platforms include ramp", "Platforms exclude ramp", "Platform white, round has ramp", "Platform white 3m x 2m + ramp",
                  "Platform 2 nos excl ramp", "Platform 1m wide has ramp 2 nos", "Platform 2m wide x 40 cm high + ramp", "Platform 3m tall x 1m deep x 4m long x 5cm thick + ramp",
                  "Platform + handrail + ramp", "Platform has ramp + handrail", "Platform 1m wide",
                  "Platform, ramp 1m wide", "Platform with ramp 1m wide", "Platform for ramp 1m wide", "Platform no ramp 1m wide", "Platform only, no ramp", "Platform ramp access 1m wide")),
                ("LED screen", "Stand for LED screen", ("LED screen stand 2m high",), ("LED screen 2m high, no stand",)),
                # Any other word in front of the thing tells what thing it is.
                ("Fridge", "Lock for fridge", ("Fridge lock x 2", "Fridge lock x2", "Fridge lock only", "Fridge lock 2 keys", "Fridge's lock", "Fridge extra lock", "Fridge digital lock only", "Fridge lock spare 2 nos lock", "Fridge shelf + lock", "Fridge cover has lock"), ("Fridge only, lock by others",)),
                # A sign that joins two things; "and" stays open, as the two may share what follows.
                ("TV monitor", "Wall bracket for TV monitor", ("TV monitor wall bracket 40cm deep", "TV monitor and wall bracket"),
                 ("TV monitor + wall bracket", "TV monitor + wall bracket 40cm deep", "TV monitor wall 3m high, no bracket")),
                # A name that describes the item may be said in two phrases. No rule of words tells the last line of each from the one before it.
                ("Curtain", "Made to measure curtain", ("Curtain made to measure 3m wide", "Curtain has been made to measure", "Curtain made to order, measure on site", "Curtain made in one piece, measure on site"), ("Curtain in one piece, measure on site",)),
                ("Badge", "Printed on site badge", ("Badge printed on site 90mm wide", "Badge printed in colour, done on site", "Badge printed in colour, given out on site"), ("Badge in colour, given out on site",)),
                ("Logo", "Cut to shape logo", ("Logo cut in acrylic, shape as per artwork",), ("Logo in acrylic, shape as per artwork",)),
                ("Bar stool", "Cushion for high bar stool", ("High bar stool cushion in velvet", "Bar stool cushion, high", "High bar stool cushion 40cm wide", "Bar stool cushion in velvet, high",
                                                             "Bar stool cushion in velvet, high back", "Bar stool cushion in velvet, no high back", "Bar stool cushion in velvet, high at back"), ("High bar stool has cushion",))):
            lookup = s.pricing_catalog_runtime_lookup({"items": [listed("item", item, "nos", object_families=["own_label"]), listed("longer", longer, "nos", object_families=["another_label"])]})
            evidence = quote_engine.CatalogEvidence(list(lookup.values()))
            for words, offered in (*((words, ["item", "longer"]) for words in waits), *((words, []) for words in kept)):
                with self.subTest(longer=longer, words=words):
                    self.assertFalse(quote_engine.catalog_line_contradicts_item(words, lookup["item"], catalog_items=evidence))
                    self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup["item"], evidence), offered)

    def test_which_lines_say_their_own_item_is_not_there(self):
        lookup = s.pricing_catalog_runtime_lookup({"items": [
            listed("gazebo", "nos gazebo", "nos"), listed("sign", "No smoking sign", "nos"), listed("counter", "Curved counter, 2m", "nos", object_families=["curved_counter"]),
            listed("stool", "Bar stool with backrest", "nos", object_families=["stool"]), listed("wall", "Partition wall", "sqm"), listed("carpet", f"sqm {CARPET}", "sqm"),
            listed("plain", f"{NO}{CARPET}", "sqm", object_families=["bare_floor"])]})
        evidence = quote_engine.CatalogEvidence(list(lookup.values()))
        for item_id, denied, kept in (
                ("gazebo", ("No gazebo", "Not a gazebo", "[ nos gazebo ] - Without any gazebos", "[ nos gazebo ] - This isn't a gazebo", "White, no gazebo for stage", "No gazebo required",
                            "[ nos gazebo ] - Not included", "Gazebos (not required)", "White gazebo by others", "Gazebo excluded from scope",
                            # Where the phrase ends, and only the phrase that names the item counts.
                            "Gazebo by others - see plan", "Gazebo not included. White.", "Lights over stage, gazebo not included", "For stage: gazebo by others", "For stage - gazebo not included", "No gazebo: open corner", "Gazebo excluded:",
                            # The marks of a Chinese keyboard.
                            "Gazebo\uff08by others\uff09", "Gazebo\uff0cby others", "Gazebo\uff1aby others", "No gazebo\uff0cwhite", "Gazebo not included\u3002White", "\u3010Gazebo\u3011not required",
                            # Other words for the same, and somebody else's (row 85).
                            "No gazebo needed", "No gazebo provided for stage", "Gazebo not provided", "Gazebo is not needed", "Gazebo not supplied", "Gazebo supplied by others", "Gazebos are provided by others",
                            "Gazebo to be supplied by others", "Gazebo will be provided by others", "Gazebo, white, to be by others", "Gazebo is white, by others", "Gazebo - will be supplied by others", "Gazebo - is by others",
                            # Between the name and the denial stands only what the item is like.
                            "Gazebo, white, by others", "Gazebo, 3m by others", "Gazebo, 3m wide by others", "Gazebo, white, round, 3m x 3m, 2 nos, not included", "Gazebo white by others", "Gazebo 3.5m not required", "Gazebo, 3m wide, by others",
                            # Why it is not there, behind a mark (row 89).
                            "Gazebo not included: client brings own", "Gazebo is not included\uff1aclient brings own", "Gazebo excluded: hall has one", "Gazebo not required\u2014see plan", "Gazebo by others\u2014see plan", "Gazebo, by others: see plan",
                            "No gazebo\u2014open corner"),
                 # Something else is denied, or "no" counts.
                 ("Gazebo, no gazebo weights", "Gazebo, not in white", "Gazebo, not only a gazebo", "Gazebo, sides not included", "Gazebo with sides by others", "Gazebo, excluded sides",
                  "Gazebo (excluded: transport)", "[ nos gazebo ] - Excluded: delivery", "Gazebo - not included: sides", "Gazebo\uff08not required\uff1alighting\uff09",  # Behind the colon stands what is left out.
                  "Gazebo, cover for gazebo not included", "Gazebo weights not included", "Gazebo printed by others", "2 no gazebo", "No. gazebo",
                  "Gazebo, no sides needed", "Gazebo, sides not provided", "Gazebo, white sides by others", "Gazebo, installation by others", "Gazebo supplied with sides", "Gazebo needed by Friday",
                  "Gazebo not supplied with sides", "Gazebo, not provided with sides", "Gazebo, sides to be supplied by others", "Gazebo, white to be supplied by others",
                  "Gazebo, not provided by hall", "Gazebo not supplied by others", "No gazebo provided by hall",  # So it is for the quote.
                  "Gazebo, white by others", "Gazebo, white 3m by others",  # The phrase names what is by others.
                  "Gazebo, is not included: sides", "Gazebo, white, not included: sides")),
                # A material may be work of its own, which others do.
                ("wall", ("Partition wall, curved, by others",), ("Partition wall, laminate, by others", "Partition wall, white by others")),
                # The common Chinese words for "no", with or without a mark; not where more stands behind them, or within a name.
                ("carpet", (f"{NO}{CARPET}", f"\u4e0d\u8981{CARPET}", f"\u4e0d\u9700\u8981{CARPET}\uff0c\u767d", f"\u6ca1\u6709{CARPET}", f"{CARPET}\u4e0d\u9700\u8981", f"{CARPET}\uff08\u4e0d\u5305\u62ec\uff09", f"{CARPET}\uff0c\u4e0d\u542b",
                            f"\u6c92\u6709{CARPET}", f"{CARPET}\uff08\u6c92\u6709\uff09", f"\u7121{CARPET}", f"{CARPET}\uff1a\u7121",  # In traditional writing.
                            f"\u4e0d\u8981\u80f6 no {CARPET}"),  # The same in two languages.
                 (CARPET, f"{CARPET}\u4e0d\u5305\u62ec\u5b89\u88c5", f"{CARPET}\uff0c{NO}\u80f6", f"{CARPET}\uff0c{NO}{CARPET}\u80f6")),
                ("plain", (f"{NO}{CARPET}\uff0c\u4e0d\u542b",), (f"{NO}{CARPET}",)),
                # A "no" or a comma in the item's own name says nothing.
                ("sign", ("No smoking sign not included", "[ No smoking sign ] - Not a no smoking sign"), ("No smoking sign", "No smoking sign needed", "[ No smoking sign ] - No smoking sign, A4", '[ No smoking sign ] - "No smoking" in red')),
                ("counter", ("[ Curved counter, 2m ] - Not a counter, 2m", "Curved counter, 2m, by others"), ("[ Curved counter, 2m ] - No counter top", "[ Curved counter, 2m ] - Not 2m")),
                ("stool", ("[ Bar stool with backrest ] - Not a bar stool",), ("Bar stool with backrest, no backrest",))):
            for words, waits in (*((words, True) for words in denied), *((words, False) for words in kept)):
                with self.subTest(words):
                    self.assertFalse(quote_engine.catalog_line_contradicts_item(words, lookup[item_id], catalog_items=evidence))
                    self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup[item_id], evidence), [item_id] if waits else [])

    def test_which_lines_say_that_another_side_brings_their_item(self):
        """Rows 90 and 93."""
        lookup = s.pricing_catalog_runtime_lookup({"items": [
            listed("platform", "Platform", "sqm", object_families=["floor_base"]), listed("stool", "Bar stool", "nos", object_families=["seat"]), listed("cushion", "Cushion for bar stool", "nos", object_families=["soft"]),
            listed("carpet", f"sqm {CARPET}", "sqm", object_families=["cover"]), listed("sign", "Hall sign", "nos", object_families=["hall_sign"])]})
        evidence = quote_engine.CatalogEvidence(list(lookup.values()))
        for item_id, denied, kept in (
                ("platform",
                 ("Platform by client", "Platform, by the client", "Platform (by clients)", "Platform by organiser", "Platform by the organizers", "Platform by exhibitor", "Platform to be provided by customer",
                  "Platform must be supplied by the venue", "Platform, by client: see plan", "[ Platform ] - By client", "Client's own platform", "Clients\u2019 own white platform", "Platform, client's own", "Platform is the client's own",
                  "Platform (their own)", "Platform not provided by us", "Platform not by us", "Platform is not to be supplied by us", "Platform shall be supplied by others", "Platform will not be needed", "Platform no longer needed",
                  "Platform will no longer be required", "Platform \u3014by others\u3015", "Platform \u300cby others\u300d", "Platform {by others}", "Platform \u300aby client\u300b", "Platform x2 by others", "Platform \u00d72 by others",
                  # The mark behind a name in brackets is the app's own, and a line that waits has it without them.
                  "[ Platform ] - x2 by others", "[ Platform ] - 2 nos by others", "[ Platform ] - 3 metres wide by others", "[ Platform ] - 3m x 3m by client", "Platform - 3m x 3m by client", "Platform - x2 by others",
                  # A phrase of its own that is nothing but a size or a count names no part, so it is the item's (row 96).
                  "Platform (3m x 3m by client)", "Platform, 3m x 3m by client", "Platform, 2 nos by client", "Platform (x2 by client)", "Platform; 2 by client", "Platform: 600x900mm by client", "Platform, 3 metres wide by the hall",
                  'Platform (55" by client)', "Platform, white, 3m x 3m by client", "[ Platform ] - white, 2 nos by client", "[ Platform ] - (3m x 3m by client)", "Platform (3m x 3m, by client)", "Platform\uff083m x 3m \u5ba2\u6237\u81ea\u5907\uff09", "Platform, 3m x 3m client's own",
                  # What the item is like or how many there are, behind the words.
                  "Platform by client 3m x 3m", "Platform by others 2 nos", "Platform by others x2", "Platform by client 2 nos", "Platform by client x2", "Platform by client white", "Platform by hall 3m wide", "[ Platform ] - by others 2 nos", "Platform by client 3m x 3m, white",
                  "Platform client's own 3m x 3m", "Platform not needed 3m x 3m", "Platform, ramp by others white, platform by client",
                  "Platform 3 metres wide by others", "Platform 6' by others", 'Platform 55" by client', "Platform A4 by others", "\u4e0d\u8981 platform", "\u4e0d\u8981 platform + ramp", "Platform \u5ba2\u6237\u81ea\u5907"),
                 ("Platform, design by client", "Platform design by client", "Platform with logo by client", "Platform, ramp by client", "Platform, white by client", "Platform, white fabric by client", "Platform (white 3m x 3m by client)", "Platform (A4 by client)", "Platform, USB3 by client", "Platform, ramp, 3m by client", "Platform, 3m ramp by client",
                  "Platform with ramp (3m x 3m by client)", "Platform, 2 nos by hall 5", "Platform, 3m x 3m by hall entrance", "Platform, 3m x 3m not by client", "Platform as requested by client", "Platform by client's request", "Platform approved by organiser",
                  "Platform by hall 5", "Platform by the hall 5", "Platform by hall 5A", "Platform by hall 5, white", "Platform by hall E2 3m wide", "Platform by venue 2", "[ Platform ] - by hall 5", "Platform, white and round by client",
                  "[ Platform ] - ramp by others", "Platform - ramp by others", "Platform - white, round by others", "[ Platform ] - white, round by others", "Platform by client logo", "Platform by others 2 nos ramp", "Platform not included 3m ramp", "[ Platform ] - not included 3m x 3m: ramp",
                  "Platform by the hallway", "Platform by hall entrance", "Platform not provided by client", "No platform provided by hall", "Platform, not by client", "Platform provided by us", "Platform, ramp not provided by us", "Platform not by usual route",
                  "Platform no longer than 3m", "Platform will not be needed after the show", "Koncept's own platform", "Our own platform", "Client's own design platform", "Platform for client's own use", "Platform, client's own colours",
                  "Platform \u300aramp by others\u300b", "Platform \u4e0d\u8981 ramp")),
                # An item that has the word in its own name.
                ("sign", ("Hall sign by hall", "Hall's own hall sign"), ("Hall sign", "Hall sign at the hall")),
                ("carpet", (f"\u4e0d\u8981 {CARPET}", f"\u4e0d\u8981\u3000{CARPET}", f"\u65e0 {CARPET}", f"{CARPET} \u4e0d\u5305\u542b", f"{CARPET} \u4e0d\u518d\u9700\u8981", f"{CARPET} \u5ba2\u6237\u81ea\u5907", f"{CARPET} \u5ba2\u6237\u81ea\u5907\u7684",
                            f"{CARPET}\uff08\u7531\u5ba2\u6237\u63d0\u4f9b\u7684\uff09", f"{CARPET}\u7531\u4ed6\u4eba\u63d0\u4f9b", f"\u5ba2\u6237\u81ea\u5907{CARPET}", f"\u5ba2\u6236\u81ea\u5099{CARPET}", f"\u5ba2\u6237\u81ea\u5df1\u7684{CARPET}", f"{CARPET}\uff08\u5ba2\u6237\u81ea\u5df1\u7684\uff09"),
                 (f"\u4e3a\u5ba2\u6237\u63d0\u4f9b{CARPET}", f"\u7ed9\u5ba2\u6237\u63d0\u4f9b {CARPET}", f"\u7531\u6211\u53f8\u4e3a\u5ba2\u6237\u63d0\u4f9b{CARPET}", f"{CARPET} \u7531\u6211\u53f8\u63d0\u4f9b", f"{CARPET}\u4e0d\u7531\u5ba2\u6237\u63d0\u4f9b",
                  f"{CARPET} \u5ba2\u6237\u63d0\u4f9b\u8bbe\u8ba1", f"{CARPET}\uff0c\u56fe\u6848\u7531\u5ba2\u6237\u63d0\u4f9b", f"{CARPET} \u4e0d\u5305\u542b\u5b89\u88c5"))):
            for words, waits in (*((words, True) for words in denied), *((words, False) for words in kept)):
                with self.subTest(words):
                    self.assertFalse(quote_engine.catalog_line_contradicts_item(words, lookup[item_id], catalog_items=evidence))
                    self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup[item_id], evidence), [item_id] if waits else [])
        # Brackets of another kind may hold a part that is meant: such a line waits for both, as it did.
        for words in ("Bar stool \u300ccushion\u300d", "Bar stool {cushion}", "\u00abBar stool\u00bb cushion"):
            with self.subTest(words):
                self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup["stool"], evidence), ["stool", "cushion"])

    def test_a_size_or_a_count_that_another_side_brings_waits_behind_any_mark(self):
        """Row 96: round brackets and a comma end as the dash does, also with a decimal, in feet or with a full stop."""
        lookup = s.pricing_catalog_runtime_lookup({"items": [listed("platform", "Platform", "nos", object_families=["floor_base"]), listed("ramp", "Ramp to platform", "nos", object_families=["access_slope"])]})
        evidence = quote_engine.CatalogEvidence(list(lookup.values()))
        for measure in (
                "3m", "2.5m", "3m x 3m", "3m x 2.5m", "2.5m x 3m", "1.2m x 0.6m", "1.2 x 2.4m", "1.2m x 2.4m", "0.6m x 0.6m", "6m x 4.5m", "1200 x 600", "1200mm x 600mm", "600 x 600 x 900mm", "1m x 1m x 1m", "1m x 0.5m x 1m",
                "10 ft", "10 ft x 8 ft", "10ft x 8ft", "8 ft x 4 ft", '55"', "55 inch", "1.5m high", "2.4m wide", "1 no.", "2 nos.", "2 nos", "3 pcs.", "3 pcs", "12 sqm", "12 sqm.", "9 m2", "3mx3m", "2.5mx1.2m",
                "2.44m x 1.22m", "0.9m x 0.9m x 2.1m", "4.5m wide x 2.5m high", "3.6 m x 2.4 m", "12.5 sqm", "60cm x 40.5cm", "10 feet x 10 feet", "6 ft high", "2.5 ft x 5 ft", "10' x 8'", "2 units.", "4 sets.", "1 lot.", "2 nos. 3m x 3m", "3m x 2.4m, 2 nos.",
                "x2", "2x", "2 nos 1.2m x 0.6m", "2.4m long", "1 pc. 1.5m wide"):
            for words in (f"Platform - {measure} by client", f"Platform ({measure} by client)", f"Platform, {measure} by client"):
                with self.subTest(words):
                    self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup["platform"], evidence), ["platform"])
        for look in ("white", "White", "round", "USB3", "A4", "P2.5", "2 A4", "white 1.2m x 0.6m", "2 nos. white"):  # It may be that of a part.
            for words in (f"Platform ({look} by client)", f"Platform, {look} by client"):
                with self.subTest(words):
                    self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup["platform"], evidence), [])

    def test_a_size_in_any_unit_or_a_code_says_only_what_the_item_is_like(self):
        """Row 91."""
        lookup = s.pricing_catalog_runtime_lookup({"items": [
            listed("tv", "TV monitor", "nos", object_families=["screen_unit"]), listed("bracket", "Wall bracket for TV monitor", "nos", object_families=["fixing_kit"]), listed("led", "LED screen", "nos", object_families=["led_face"]),
            listed("stand", "Stand for LED screen", "nos", object_families=["holder"]), listed("counter", "Counter", "nos", object_families=["counter_unit"]), listed("hub", "USB3 hub for counter", "nos", object_families=["port_box"]),
            listed("truss", "Truss", "nos", object_families=["frame_bar"]), listed("corner", "F-34 corner for truss", "nos", object_families=["joint_piece"])]})
        evidence = quote_engine.CatalogEvidence(list(lookup.values()))
        for item_id, words, may_mean in (
                *(("tv", f"TV monitor {size} + wall bracket 40cm deep", []) for size in ('55"', "55\u201d", "55''", "55 inch", "55-inch", "140 cm", "5 ft wide", "1.4 metres wide", "x2", "\u00d72", "2m high")),
                ("led", "LED screen P2.5 + stand 2m high", []), ("led", "LED screen P3 has stand", []), ("counter", "Counter + USB3 hub", []),
                # A code that is the other item's own, and a part with no sign in front of it.
                *(("counter", words, ["counter", "hub"]) for words in ("Counter USB3 + hub", "Counter USB3 has hub", "Counter USB3 inc hub")), ("truss", "Truss F-34 + corner", ["truss", "corner"]),
                # Another code, or half of one.
                *(("truss", words, []) for words in ("Truss F-44 + corner", "Truss P-34 + corner", "Truss 34 + corner", "Truss 34cm + corner")), ("tv", 'TV monitor 55" wall bracket', ["tv", "bracket"])):
            with self.subTest(words):
                self.assertEqual(quote_engine.items_a_line_may_mean(words, lookup[item_id], evidence), may_mean)

    def test_a_line_waits_wherever_a_word_of_relation_stands_in_a_name_or_a_line(self):
        words = "toward towards within outside upon atop underneath beneath alongside opposite beyond via throughout before during after".split()
        names = ("{0} hall wall light", "LED {0} hall wall light", "LED {0} wall light", "Wall light {0} hall", "Wall light, {0} hall", "Wall light ({0} hall)", "Wall light {0}-hall")
        lines = ("Wall light {0} hall", "Wall light, {0} entrance", "[ Wall light ] - {0} hall", "Wall light ({0} entrance)", "Wall light, white, {0} hall")
        beside = ("White {0} cover for wall light", "Cover {0} wall light", "Cover for {0} hall wall light", "[ Wall light ] - White {0} cover for wall light")
        for word in words:
            for name in (*names, None):  # Without a longer item, the lines are about something else than the light.
                items = [listed("light", "Wall light", "nos", 40, object_families=["wall_light"])]
                if name:
                    items.append(listed("longer", name.format(word), "nos", 95, object_families=["other_light"]))
                lookup = s.pricing_catalog_runtime_lookup({"items": items})
                evidence = quote_engine.CatalogEvidence(list(lookup.values()))
                for line in lines if name else beside:
                    with self.subTest(name=name and name.format(word), line=line.format(word)):
                        self.assertEqual(quote_engine.items_a_line_may_mean(line.format(word), lookup["light"], evidence), [item["id"] for item in items])


if __name__ == "__main__":
    unittest.main()
