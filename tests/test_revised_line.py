"""Which listed item a line is once staff have changed its words (#430 row 6), against made-up price lists of ten kinds.

`tests/fixtures/revised-lines.json`: the first eight lists were written before the rule was tried on them, the last four hold the
wordings three reviews found wrong, and more like them. Each list has its items as [id, name, unit, short
labels] and its lines as [the item before, the new words, what is right]: an item's id, "ask" where the words leave it open, or "" where
nothing listed is right and the old item must go. A wrong item costs money, and being asked costs a click: the counts below may
only move towards fewer wrong items, or fewer questions with no more wrong items."""
from collections import Counter
import json
from pathlib import Path
import unittest

from webapp.quote_engine import CatalogEvidence, catalog_reference_values, infer_unit_prefix
from webapp.revised_line import ALIKE, MOST_OFFERS, NONE, SAME, TAKEN, RevisedLine
from webapp.server import without_its_unit

LISTS = json.loads((Path(__file__).parent / "fixtures" / "revised-lines.json").read_text(encoding="utf-8"))
# Known and accepted: staff read the preview, which names the item and its price, before they apply.
KNOWN_WRONG = {
    ("logo", "3D acrylic logo, backlit"),
    ("logo", "3D acrylic logo with light behind"),
}
# Right, and asked all the same: the line gives a second length, which may be the item's own.
RIGHT_BUT_ASKED = {"Truss 3m, base plate 500mm"}


def row(identity, name, unit, labels=()):
    return {"id": identity, "description": name, "pricing_reference_description": name, "unit_hint": unit,
            "sale_unit_price": 10, "object_families": list(labels)}


def printed(item):
    """An item's name as its line prints it, without the unit in front."""
    return item["description"].removeprefix(infer_unit_prefix(item["description"]) or "").strip(" .")


class PriceList:
    def __init__(self, items):
        self.rows = {item[0]: row(*item) for item in items}
        self.evidence = CatalogEvidence(list(self.rows.values()))

    def after(self, own, words, before=None):
        item = self.rows.get(own)
        return RevisedLine(before or printed(item), words, self.evidence, lambda other: not item or other["unit_hint"] == item["unit_hint"],
                           lambda other: [without_its_unit(name, other["unit_hint"]) for name in catalog_reference_values(other)]).item_after(item)


class RevisedLineTests(unittest.TestCase):
    def setUp(self):
        self.lists = {kind: PriceList(entry["items"]) for kind, entry in LISTS.items()}
        self.alike = self.lists["alike items"]

    def test_a_written_change_gives_the_right_item_or_asks(self):
        counts, wrong = Counter(), set()
        for kind, entry in LISTS.items():
            for own, words, right in entry["lines"]:
                found = self.lists[kind].after(own, words)
                one = found.item_ids[0] if found.outcome in (SAME, TAKEN) else ""
                self.assertLessEqual(len(found.item_ids), MOST_OFFERS)
                if one == right or (right == "ask" and not one):
                    counts["right"] += 1
                elif not one:
                    counts["asked"] += 1
                else:
                    wrong.add((own, words))
        self.assertEqual(wrong, KNOWN_WRONG)
        self.assertEqual(dict(counts), {"right": 535, "asked": 87})

    def test_another_size_behind_a_name_or_an_item_only_mentioned_asks_and_offers_it(self):
        kind = "another size behind a name, and items only mentioned"
        for own, words, right in LISTS[kind]["lines"]:
            if right == "ask":
                with self.subTest(words):
                    found = self.lists[kind].after(own, words)
                    self.assertEqual((found.outcome, found.item_ids), (ALIKE, ["counter" if own == "graphic" else own]))

    def test_no_other_line_takes_an_item_whose_name_is_broken_carried_on_or_taken_away(self):
        entry = LISTS["names broken, carried on or taken away"]
        prices = PriceList([*entry["items"], ["other", "Projector", "nos"]])
        for own, words, right in entry["lines"]:
            # A line with another item, as Re reads it, and one with none, as Output's question does.
            for item in ("other", None):
                with self.subTest(words, item=item):
                    found = prices.after(item, words, before="Projector")
                    if right == own:
                        self.assertEqual((found.outcome, found.item_ids), (ALIKE if words in RIGHT_BUT_ASKED else TAKEN, [own]))
                    else:
                        self.assertNotIn(found.outcome, (SAME, TAKEN))

    def test_any_word_that_denies_removes_or_replaces_asks_whatever_it_belongs_to(self):
        prices = PriceList([["a1", "Poster A1", "nos"]])
        for words in ("no frame", "non slip", "frame: none", "frame nil", "zero frames", "less frame", "minus the frame", "frame-less", "frame-free", "free of frames", "frame taken out", "frame off",
                      "take the frame away", "frame was wanted", "frames were wanted", "formerly framed", "previously framed", "now a banner", "a banner instead", "a banner rather", "omit the frame", "delete frame",
                      "cancel frame", "frame cancelled", "drop the frame", "skip the frame", "scrap the frame", "discard frame", "ditch the frame", "strike the frame", "eliminate the frame", "frame unwanted",
                      "frame unneeded", "frame unnecessary", "changed from canvas", "replaces the canvas", "swapped for canvas", "switched to canvas", "becomes a banner", "remove the frame", "frame to be removed",
                      "isn't framed", "frame n/a", "frame by others", "frame not supplied", "frame no longer needed", "w/o frame", "framed or unframed"):
            with self.subTest(words):
                self.assertEqual(prices.after("a1", f"Poster A1, {words}").outcome, ALIKE)
        for words in ("off-white", "pull-out stand", "free-standing", "with a light switch", "2 no. frames", "No.3 on the plan"):
            with self.subTest(words):
                self.assertEqual(prices.after("a1", f"Poster A1, {words}").outcome, SAME)

    def test_a_line_that_says_two_items_is_neither(self):
        names = ("Bar stool", "Bar stool, white", "Round table", "Bench for wall")
        prices = PriceList([[name, name, "nos"] for name in names])
        for own, words in (("Bar stool", "Bar stool, round table"), ("Bar stool, white", "Bar stool, tall, white"), ("Bench for wall", "Bench for wall, round table"), ("Bar stool", "Bar stool, tall, white")):
            with self.subTest(words):
                self.assertNotIn(prices.after(own, words).outcome, (SAME, TAKEN))

    def test_an_item_named_in_full_is_taken_from_every_other_item_of_its_unit(self):
        counts = Counter()
        for prices in self.lists.values():
            for own, item in prices.rows.items():
                for other, named in prices.rows.items():
                    if own == other or item["unit_hint"] != named["unit_hint"]:
                        continue
                    found = prices.after(own, f"{printed(named)}, as drawn")
                    if found.outcome in (SAME, TAKEN):
                        self.assertEqual(found.item_ids, [other], (own, found))
                    counts[found.outcome in (SAME, TAKEN)] += 1
        self.assertEqual(dict(counts), {True: 3224, False: 50})

    def test_the_owners_own_case(self):
        found = self.alike.after("p100a", "100mm raised platform with wooden edging, full floor coverage beneath carpet and turf finishes")
        self.assertEqual((found.outcome, found.item_ids), (TAKEN, ["p100w"]))

    def test_the_new_word_beside_the_old_is_asked_never_priced_as_the_old_item(self):
        found = self.alike.after("p100a", "100mm raised platform with aluminum edging, wooden edging")
        self.assertNotIn(found.outcome, (SAME, TAKEN))
        # Each said in full: an analysis would take the first.
        for own, words in (("tv55", "43 inch LED TV, 55 inch LED TV"), ("tv43", "43 inch LED TV, 55 inch LED TV")):
            self.assertEqual(self.alike.after(own, words).outcome, ALIKE, own)

    def test_a_line_that_says_another_item_but_is_about_something_else_does_not_become_it(self):
        found = self.alike.after("st", "Cushion for bar stool, black")
        self.assertNotIn(found.outcome, (SAME, TAKEN))

    def test_a_line_that_only_says_its_items_name_again_keeps_it_beside_an_item_whose_name_is_part_of_it(self):
        prices = PriceList([["plain", "Counter", "nos"], ["storage", "Counter with storage", "nos"]])
        for words, outcome in (("Counter with storage", SAME), ("Storage counter with storage", ALIKE)):
            self.assertEqual((prices.after("storage", words).outcome, prices.after("storage", words).item_ids), (outcome, ["storage"]), words)

    def test_an_item_named_by_a_size_alone_is_taken_by_no_line_that_only_has_that_size(self):
        prices = PriceList([["g", "Gazebo", "nos"], ["size", "3m x 3m", "nos"]])
        self.assertEqual(prices.after("g", "Gazebo, 3m x 3m").item_ids, ["g"])
        self.assertNotIn(prices.after("g", "Canopy, 3m x 3m").outcome, (SAME, TAKEN))

    def test_an_item_counted_in_another_unit_is_never_taken_or_offered(self):
        found = self.alike.after("tr", "Box truss, 300mm, whole lot")
        self.assertNotIn("trl", found.item_ids)

    def test_words_an_analysis_leaves_waiting_are_asked_here_too(self):
        # PR 809's rule: the words of two items, so an analysis prices neither.
        found = self.alike.after("p100a", "100mm raised platform without edging")
        self.assertEqual(found.outcome, ALIKE)
        front_desk = self.lists["joinery and structures"].after("rec", "Reception counter in laminate, Front desk with counter top")
        self.assertEqual(front_desk.outcome, ALIKE)

    def test_what_is_offered_is_the_same_thing_at_least_half_said_and_the_old_item_only_where_nothing_took_its_place(self):
        prices = self.lists["sizes, codes, order and denials"]
        for own, words, offered in (("tw", "Bistro", ["tw"]), ("tw", "Bistro light", ["panel"]), ("cs", "Cushion for counter with storage", []),
                                    ("g33", "Gazebo 6m x 6m", ["g33"]), ("white", "Stanchion, black", []), ("wg", "Wooden shelf for wooden counter with glass top", [])):
            with self.subTest(words):
                found = prices.after(own, words)
                self.assertEqual((found.outcome in (SAME, TAKEN), found.item_ids), (False, offered))
        prices = PriceList([["stool", "Bar stool", "nos"], ["gazebo", "3m gazebo", "nos"], ["mirror", "Mirror with frame", "nos"], ["area", "Booth area", "nos"], ["lot", "Mirror and frame", "lot"], ["plinth", "100mm plinth", "nos"],
                            ["frames", "Framework oak", "nos"]])
        for words, offered in (("Cushion, bar stool", []), ("100mm truss", []), ("Framed mirror, oval", ["mirror"]), ("Area of booth", ["area"]), ("Frame, oak", [])):
            with self.subTest(words):
                self.assertEqual(prices.after("stool", words).item_ids, offered)

    def test_nothing_listed_or_no_list_gives_no_item(self):
        self.assertEqual(self.alike.after("gl", "Potted plant").outcome, NONE)
        self.assertEqual(PriceList([]).after(None, "Potted plant", before="Bar stool").outcome, NONE)


if __name__ == "__main__":
    unittest.main()
