"""Why an old price was not put back: the words of a line that do not fit its price list item, found by asking the check that
refused the line again and never from a list, and the message that names them. Made-up data, no paid AI."""
import json
import os
import random
import re
import subprocess
import time
import unittest
from unittest import mock

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures
from webapp import server as webapp
from webapp.quote_engine import (
    CLASHING_WORDS_MAX_LINE_WORDS, CatalogEvidence, catalog_inference_tokens, catalog_line_contradicts_item, words_that_contradict_item,
)


def item(item_id, description, unit="nos", families=()):
    return {"id": item_id, "section": "Synthetic", "description": description, "unit_hint": unit, "sale_unit_price": 10, "object_families": list(families)}


PLATFORM = item("platform", "sqm 100mm raised platform with aluminum edging", "sqm")
STOOL = item("stool", "nos. bar stool, white")
WALL = item("wall", "Partition wall", "sqm", ["partition"])
ARCH = item("arch", "nos. entrance arch panel", families=["arch_panel"])
GLASS = item("glass", "sqm 玻璃", "sqm")
LISTED = [PLATFORM, GLASS, item("wood", "sqm 木板", "sqm"), item("wooden", "sqm 100mm raised platform with wooden edging", "sqm"), STOOL, WALL, ARCH,
          item("garden-arch", "nos. garden arch", families=["arch"]), item("screen", "nos. LED screen on stand", families=["mobile_stand"])]


# The app's search stops after a second, on purpose. A test that expects the words is not about that, so it gives the search
# more than any computer needs; test_the_time_is_one_limit_for_all_lines_and_no_word_is_guessed_after_it keeps the second.
ENOUGH_SECONDS = 600


def search_time(seconds):
    return mock.patch.object(webapp, "CLASHING_WORDS_MAX_SECONDS", seconds)


class OldPriceWordsTest(unittest.TestCase):
    def words(self, text, selected):
        evidence = CatalogEvidence(LISTED)

        def contradicts(wording):
            return catalog_line_contradicts_item(wording, selected, catalog_items=evidence)

        self.assertTrue(contradicts(text), f"not refused: {text}")
        return words_that_contradict_item(text, selected, contradicts)

    def test_the_words_that_do_not_fit_are_named(self):
        for text, selected, expected in (
            ("[ sqm 100mm raised platform with aluminum edging ] - Full floor coverage beneath carpet and turf finishes with wooden edging", PLATFORM, ["wooden"]),
            ("[ sqm 100mm raised platform with aluminum edging ] - 100mm raised platform, (wooden) edging.", PLATFORM, ["wooden"]),
            # Two that clash each by itself, apart or side by side: leaving out either one alone does not end the refusal.
            ("[ nos. bar stool, white ] - Black seat with red legs", STOOL, ["Black", "red"]),
            ("[ nos. bar stool, white ] - Seat in black red", STOOL, ["black", "red"]),
            ("[ nos. bar stool, white ] - Red seat, red legs", STOOL, ["Red"]),
            # Words that only another item's whole name makes clash: the last of them does.
            ("[ Partition wall ] - On a mobile stand", WALL, ["stand"]),
            # Beside words in another script, which the check does not read.
            ("[ nos. bar stool, white ] - 黑色 black 高脚椅", STOOL, ["black"]),
            # A line that says the item's name in its own words, without the brackets.
            ("Partition wall with mobile stand, 3m wide", WALL, ["stand"]),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.words(text, selected), expected)

    def test_a_word_of_the_items_own_name_is_never_named(self):
        # "arch" is refused here because it stands for another item, although this one is an arch too.
        self.assertEqual(self.words("[ nos. entrance arch panel ] - Arch over main entrance", ARCH), [])
        # The brackets name another item, in another script here: whatever the detail, no word of it is at fault.
        self.assertEqual(self.words("[ sqm 木板 ] - white", GLASS), [])
        self.assertEqual(self.words("[ nos. garden arch ] - White", STOOL), [])

    def test_a_very_long_line_is_not_searched(self):
        filler = " ".join(f"detail{number}" for number in range(CLASHING_WORDS_MAX_LINE_WORDS - 1))
        started = time.perf_counter()
        self.assertEqual(self.words(f"[ {STOOL['description']} ] - {filler} black", STOOL), ["black"])
        self.assertLess(time.perf_counter() - started, 5)
        self.assertEqual(self.words(f"[ {STOOL['description']} ] - {filler} more black", STOOL), [])

    def test_each_refused_line_gets_its_own_item_and_words(self):
        lines = {
            "by-line": (PLATFORM, f"[ {PLATFORM['description']} ] - wooden edging", PLATFORM["description"]),
            "by-row": (STOOL, f"[ {STOOL['description']} ]", "Stool in black"),
            "no-words": (ARCH, f"[ {ARCH['description']} ] - Arch over main entrance", ARCH["description"]),
            "other-reason": (STOOL, f"[ {STOOL['description']} ] - red", STOOL["description"]),
        }
        draft = {"lineItems": [{"source_basis_line_id": row_id, "description": description} for row_id, (_item, _text, description) in lines.items()],
                 "quoteBasisSections": [{"id": "synthetic", "lines": [{"id": row_id, "text": text} for row_id, (_item, text, _description) in lines.items()]}]}
        refusals = [{"source_basis_line_id": row_id, "status": "refused", "reason": "unit_review_required" if row_id == "other-reason" else "contradiction"}
                    for row_id in lines]
        selections = [{"source_basis_line_id": row_id, "catalog_item_id": selected["id"]} for row_id, (selected, _text, _description) in lines.items()]
        with search_time(ENOUGH_SECONDS):
            named = webapp.refused_reinclusion_words(refusals, selections, draft, {entry["id"]: entry for entry in LISTED})
        self.assertEqual(named, {
            "by-line": {"item": PLATFORM["description"], "words": ["wooden"]},
            "by-row": {"item": STOOL["description"], "words": ["black"]},
        })

    def test_the_time_is_one_limit_for_all_lines_and_no_word_is_guessed_after_it(self):
        lines = {f"line-{number}": f"[ {STOOL['description']} ] - Black seat with red legs, number {number}" for number in range(200)}
        clock = [0.0]

        def tick():
            clock[0] += 0.01
            return clock[0]

        with mock.patch.object(webapp.time, "monotonic", tick):
            named = refused_words({row_id: (STOOL, text) for row_id, text in lines.items()}, LISTED, seconds=webapp.CLASHING_WORDS_MAX_SECONDS)
        self.assertEqual(list(named), list(lines)[:len(named)])
        self.assertGreater(len(named), 0)
        self.assertLess(len(named), 100)
        self.assertEqual([entry["words"] for entry in named.values()], [["Black", "red"]] * len(named))
        # Each line went through the clock at least once a question, so the limit held for all of them together.
        self.assertLess(clock[0], 1.1)

    def test_a_long_message_names_at_most_five_lines_and_counts_the_rest(self):
        """Named and counted lines of each sentence are the lines refused (the owner, 30 Dec 2026: "and 4 more")."""
        def clash(name="deck panel"):
            return {"text": "[ deck panel ] - wooden", "clash": {"item": name, "words": ["wooden"]}}

        plain, long_name = {"text": "arch"}, "x" * 200
        wood, arch = '"wooden" does not fit "deck panel"', '"arch"'
        many = ", so their old prices were not put back. Change the lines with Re, exclude them, or confirm again and enter their prices in Output."
        one = ", so its old price was not put back. Change the line with Re, exclude it, or confirm again and enter its price in Output."
        could = "The old price could not be restored for {}. Exclude the line, or confirm again and enter its price in Output."
        named = lambda name, count, more=0: ", ".join([name] * count) + (f" and {more} more" if more else "")
        out = {**plain, "out": True}
        cases = (
            ("none", [], ""),
            ("one word", [clash()], wood + one),
            ("two words", [clash()] * 2, f"{wood}, and {wood}{many}"),
            ("five words", [clash()] * 5, f"{named(wood, 4)}, and {wood}{many}"),
            ("six words", [clash()] * 6, named(wood, 5, 1) + many),
            ("30 words", [clash()] * 30, named(wood, 5, 25) + many),
            ("five without", [plain] * 5, could.format(named(arch, 5))),
            ("six without", [plain] * 6, could.format(named(arch, 5, 1))),
            ("30 without", [plain] * 30, could.format(named(arch, 5, 25))),
            ("four and one", [plain, *[clash()] * 4], f"{named(wood, 3)}, and {wood}{many} {could.format(arch)}"),
            ("a place kept for the second sentence", [*[clash()] * 9, plain], f"{named(wood, 4, 5)}{many} {could.format(arch)}"),
            ("the places the first leaves", [clash(), *[plain] * 9], f"{wood}{one} {could.format(named(arch, 4, 5))}"),
            ("long names", [{"text": long_name}] * 9, could.format(named(f'"{long_name}"', 1, 8))),
            ("two long names that just fit", [{"text": "x" * 178}] * 9, could.format(named('"' + "x" * 178 + '"', 2, 7))),
            ("one that just fits", [{"text": "y" * 358}] * 3, could.format(named('"' + "y" * 358 + '"', 1, 2))),
            ("one that does not", [{"text": "y" * 359}] * 3, could.format(named('"' + "y" * 355 + '..."', 1, 2))),
            ("one of each, both long", [*[clash("y" * 400)] * 3, *[{"text": "z" * 400}] * 3],
             f"""{named('"wooden" does not fit "' + "y" * 153 + '..."', 1, 2)}{many} {could.format(named('"' + "z" * 175 + '..."', 1, 2))}"""),
            ("one of each, the second long", [clash(), {"text": "z" * 400}], f"""{wood}{one} {could.format('"' + "z" * 321 + '..."')}"""),
            # An emoji of one sign or of several is given whole or left out, never in part; the last one just has room.
            *((f"cut at {name}", [{"text": "x" * before + sign + "y" * 200}], could.format('"' + "x" * before + kept + '..."')) for name, before, sign, kept in (
                ("a thumb", 354, "\U0001F44D", ""), ("a thumb with a skin tone", 353, "\U0001F44D\U0001F3FD", ""), ("a flag", 352, "\U0001F1F8\U0001F1EC", ""),
                ("a family", 350, "\U0001F468\u200D\U0001F469\u200D\U0001F467", ""),
                ("a family with room", 347, "\U0001F468\u200D\U0001F469\u200D\U0001F467", "\U0001F468\u200D\U0001F469\u200D\U0001F467"))),
            ("two X'd since", [*[plain] * 6, out, out], could.format(named(arch, 5, 1))),
            ("down to five", [*[plain] * 5, out], could.format(named(arch, 5))),
            ("all X'd", [out] * 9, ""),
        )
        for old_browser in (False, True):  # one of before 2024 has no Intl.Segmenter
            for (name, _refused, text), said in zip(cases, self.said([{"refused": refused} for _name, refused, _text in cases], old_browser), strict=True):
                with self.subTest(name, old_browser=old_browser):
                    self.assertEqual(said, [text])

    def said(self, steps, old_browser=False):
        done = subprocess.run([fixtures.require_node(self), "tests/standard_service_rows_harness.cjs"], cwd=fixtures.ROOT, capture_output=True, text=True, encoding="utf-8",
                              input=json.dumps({"old_browser": old_browser, "steps": steps}), timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        return [step["said"] for step in json.loads(done.stdout)["steps"]]

    def test_every_shortened_text_gives_a_character_whole_or_not_at_all(self):
        signs = {"a thumb with a skin tone": "\U0001F44D\U0001F3FD", "a flag": "\U0001F1F8\U0001F1EC", "a family": "\U0001F468\u200D\U0001F469\u200D\U0001F467",
                 "a heart": "\u2764\uFE0F", "a letter with marks": "x\u0323\u0307", "the flag of Wales": "\U0001F3F4" + "".join(chr(0xE0000 + ord(letter)) for letter in "gbwls") + "\U000E007F"}
        cases = [(name, sign, "a" * before + sign * 90) for name, sign in signs.items() for before in range(20)]
        for old_browser in (False, True):
            for (name, sign, text), said in zip(cases, self.said([{"shortened": text} for _name, _sign, text in cases], old_browser), strict=True):
                with self.subTest(name, old_browser=old_browser, before=text.index(sign)):
                    # The note of two equal lines, the words that do not fit, and the quotes that were not deleted.
                    self.assertEqual(len(said), 3)
                    for message in said:
                        self.assertIn("...", message)
                        left = message.replace(sign, "")
                        self.assertEqual([hex(ord(part)) for part in left if part in sign[1:] or not part.isascii()], [], "a part of a character is shown")

    def test_rendered_message_names_the_words_of_each_line(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), "scripts/playwright-old-price-words.mjs"],
                env={**os.environ, "SQAG_OWNER_UAT_EVIDENCE_ROOT": evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=300,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-4000:])
        self.assertEqual(json.loads(result.stdout[result.stdout.index("{"):])["status"], "PASS")


# The price list as the app reads it: the server's own lookup gives each item the object families of its name.
NAMES = {"platform": "sqm 100mm raised platform with aluminum edging", "wooden": "sqm 100mm raised platform with wooden edging",
         "stool": "nos. bar stool, white", "black": "nos. bar stool, black", "backrest": "nos. bar stool with backrest, white", "high": "nos. high stool",
         "counter": "nos. reception counter, white laminate", "carpet": "sqm carpet tile, grey", "red": "sqm carpet tile, red",
         "edging": "m run carpet edging, grey", "sofa": "nos. sofa, grey fabric"}
# Names whose own link words the check reads as it reads any other word.
LINKING = {"storage": "nos. storage under counter", "front": "nos. front counter panel", "open": "nos. counter without storage", "deck": "nos. platform 100 x 200",
           "stand": "nos. mobile stand", "speaker": "nos. speaker", "over": "nos. over counter light"}
LINKS = ("at", "near", "around", "behind", "beside", "next to", "in front of", "under", "with", "and", "for", "without")


def read_by_the_server(names):
    return webapp.pricing_catalog_runtime_lookup({"items": [item(key, name, webapp.normalize_pricing_unit(webapp.infer_unit_prefix(name))) for key, name in names.items()]})


def refused_words(lines, items, seconds=ENOUGH_SECONDS):
    """What the refused Confirm answers for these lines, by id, each with its item and text."""
    draft = {"lineItems": [{"source_basis_line_id": row_id, "description": selected["description"]} for row_id, (selected, _text) in lines.items()],
             "quoteBasisSections": [{"id": "synthetic", "lines": [{"id": row_id, "text": text} for row_id, (_item, text) in lines.items()]}]}
    with search_time(seconds):
        return webapp.refused_reinclusion_words(
            [{"source_basis_line_id": row_id, "status": "refused", "reason": "contradiction"} for row_id in lines],
            [{"source_basis_line_id": row_id, "catalog_item_id": selected["id"]} for row_id, (selected, _text) in lines.items()],
            draft, {entry["id"]: entry for entry in items})


class SlowComputerTest(unittest.TestCase):
    """The words are the same on a computer that takes a second for each question the search asks."""

    def setUp(self):
        clock = iter(range(1_000_000))
        patched = mock.patch.object(webapp.time, "monotonic", lambda: float(next(clock)))
        patched.start()
        self.addCleanup(patched.stop)

    def test_the_words_of_each_line_are_found(self):
        OldPriceWordsTest("test_each_refused_line_gets_its_own_item_and_words").debug()

    def test_exactly_the_words_at_fault_are_found(self):
        for name in ("test_the_answer_names_exactly_the_words_at_fault", "test_the_word_is_named_where_the_lines_own_words_clash_too",
                     "test_a_link_word_in_another_items_name_is_not_named", "test_the_lists_own_reading_of_its_names"):
            with self.subTest(name):
                WordsAtFaultTest(name).debug()


class WordsAtFaultTest(unittest.TestCase):
    """A named word is one that staff must change: never one that only joins others, never the item's own in another form."""

    LOOKUP = read_by_the_server(NAMES)
    LINKING_LOOKUP = read_by_the_server({**NAMES, **LINKING})

    def named(self, key, detail):
        selected, evidence = self.LOOKUP[key], CatalogEvidence(list(self.LOOKUP.values()))

        def contradicts(text):
            return catalog_line_contradicts_item(text, selected, catalog_items=evidence)

        text = f"[ {selected['description']} ] - {detail}"
        self.assertTrue(contradicts(text), "not refused: " + text)
        return words_that_contradict_item(text, selected, contradicts)

    def answered(self, key, detail, lookup=None):
        lookup = lookup or self.LOOKUP
        text = detail if detail.startswith(lookup[key]["description"]) else f"[ {lookup[key]['description']} ] - {detail}"
        self.assertTrue(catalog_line_contradicts_item(text, lookup[key], catalog_items=list(lookup.values())), "not refused: " + text)
        return refused_words({"line": (lookup[key], text)}, lookup.values()).get("line", {}).get("words", [])

    def test_a_link_word_is_not_named_for_the_word_before_it(self):
        for key, detail, word in (
            ("platform", "Wooden edging next to aluminum kerb", "Wooden"), ("platform", "Wooden edging around aluminum frame", "Wooden"),
            ("platform", "Glass panel in front of aluminum frame", "Glass"), ("counter", "Black top at white wall", "Black"),
            ("platform", "Acrylic top beside aluminum frame", "Acrylic"),
        ):
            with self.subTest(detail):
                self.assertIn(word, self.named(key, detail))
            with self.subTest(detail, only=True):
                self.assertFalse({"to", "at", "of", "beside", "around"} & set(self.named(key, detail)))

    def test_the_items_own_word_in_another_form_is_not_named(self):
        for key, detail, own in (("stool", "Black stools for guests", "stools"), ("carpet", "Red border, gray tile", "gray")):
            with self.subTest(detail):
                self.assertNotIn(own, self.named(key, detail))

    def test_the_answer_names_exactly_the_words_at_fault(self):
        for key, detail, expected in (
            ("platform", "100mm raised platform with wooden edging", ["wooden"]),
            ("platform", "Timber edging, aluminium trims", ["Timber"]),
            # Beside the item's own colour another one fits, so it is not at fault, also where the own one clashes when it is alone.
            ("counter", "Black and white top on carpet tile", ["tile"]),
            ("carpet", "White trim and grey base", []),
            ("carpet", "White trim beside grey base", ["White"]),
            # Nor are words after a spatial description that only end it.
            ("stool", "Bar stool beside reception counter for guests, white", ["reception", "counter"]),
            # A line without brackets that starts with the item's name: the name's own "grey" does not make "red" fit.
            ("carpet", "sqm carpet tile, grey red border", ["red"]),
            ("sofa", "nos. sofa, grey fabric leather seat", ["leather"]),
        ):
            with self.subTest(detail):
                self.assertEqual(self.answered(key, detail), expected)

    def test_the_word_is_named_where_the_lines_own_words_clash_too(self):
        # The own words of the line name the plain platform, also listed, in full.
        lookup = read_by_the_server({**NAMES, "plain": "sqm 100mm raised platform"})
        self.assertEqual(self.answered("platform", "100mm raised platform with wooden edging", lookup), ["wooden"])
        self.assertEqual(self.answered("platform", "100mm raised platform", lookup), [])

    def test_a_link_word_in_another_items_name_is_not_named(self):
        for key, detail, expected in (
            ("counter", "Shelf under the top", []),
            ("counter", "Black shelf in front of wall", ["Black"]),
            ("counter", "Black top without drawers", ["Black"]),
            ("counter", "Black shelf over the top", ["Black"]),
            # A size written apart is the name's own.
            ("platform", "100 mm high, wooden edging", ["wooden"]),
            # Words of those names that say a thing are.
            ("counter", "Storage at the back", ["Storage"]),
            ("stool", "On a mobile stand", ["stand"]),
            ("stool", "With speaker", ["speaker"]),
            # Without brackets too, what stands beside the item is not at fault.
            ("stand", "nos. mobile stand speaker beside reception counter", ["speaker"]),
        ):
            with self.subTest(detail):
                self.assertEqual(self.answered(key, detail, self.LINKING_LOOKUP), expected)

    def test_a_link_word_is_not_named_and_a_thing_is_whatever_the_names_listed_hold(self):
        """#446 row 72: a name listed with "under" first or "door" in its middle changes nothing."""
        for extra in ("nos. under counter fridge", "nos. storage under counter"):
            with self.subTest(extra):
                self.assertEqual(self.answered("counter", "Shelf under the top", read_by_the_server({**NAMES, "extra": extra, "fridge": "nos. bar fridge"})), [])
        for word in ("beneath", "underneath", "within", "toward", "outside", "atop", "during", "plus", "like", "than", "off", "out"):
            lookup = read_by_the_server({**NAMES, "first": f"nos. {word} counter fridge", "middle": f"nos. counter {word} fridge"})
            with self.subTest(word):
                self.assertNotIn(word, self.answered("counter", f"Black shelf {word} the top", lookup))
        for extra in ("nos. glass door fridge", "nos. sliding glass door cabinet"):
            lookup = read_by_the_server({**NAMES, "case": "nos. Tall glass showcase", "extra": extra})
            with self.subTest(extra):
                self.assertEqual(self.answered("case", "Laminated showcase with door", lookup), ["Laminated", "door"])
        # Its own words in another order are no clash at all.
        table = read_by_the_server({**NAMES, "table": "nos. round table, 60cm, glass top"})
        self.assertFalse(catalog_line_contradicts_item(f"[ {table['table']['description']} ] - curved, top round large white 60cm", table["table"], catalog_items=list(table.values())))

    def test_the_lists_own_reading_of_its_names(self):
        # "frosted" after the size a name starts with and "film" before "with" are words of their own, not links.
        for names, detail, expected in (
            ({"line": "nos. glass panel, clear", "other": "nos. 10mm frosted glass panel"}, "Frosted finish", ["Frosted"]),
            ({"line": NAMES["carpet"], "other": "nos. tile cover film with lights"}, "Film finish", ["Film"]),
        ):
            with self.subTest(detail):
                self.assertEqual(self.answered("line", detail, read_by_the_server(names)), expected)
        # A family the user typed with a "for", which a name starts with too: it is still not the word at fault.
        hire = webapp.pricing_catalog_runtime_lookup({"items": [item("stool", NAMES["stool"]), item("hire", "nos. For hire: trolley", families=["stand_for_hire"])]})
        self.assertEqual(self.answered("stool", "Hire of a stand, for guests", hire), ["stand"])

    def test_no_made_up_line_has_a_word_named_that_is_not_at_fault(self):
        pick = random.Random(430)
        words = ("black", "white", "grey", "gray", "red", "wooden", "timber", "aluminium", "glass", "100mm", "large")
        things = ("seat", "stools", "tiles", "edging", "counter", "platforms", "trim", "stand", "sofa", "storage")
        evidence = CatalogEvidence(list(self.LINKING_LOOKUP.values()))
        joins = {part for link in LINKS for part in link.split()}
        lines, details = {}, {}
        for number in range(1500):
            selected = self.LINKING_LOOKUP[pick.choice(list(NAMES))]
            phrases = [f"{pick.choice(words)} {pick.choice(things)}" for _ in range(pick.choice((1, 2, 3)))]
            detail = phrases[0] + "".join(f"{pick.choice((',', ' ' + pick.choice(LINKS), ' ' + pick.choice(LINKS)))} {phrase}" for phrase in phrases[1:])
            text = f"[ {selected['description']} ] - {detail}"
            if catalog_line_contradicts_item(text, selected, catalog_items=evidence):
                lines[f"line-{number}"], details[f"line-{number}"] = (selected, text), detail
        named = refused_words(lines, self.LINKING_LOOKUP.values())
        for row_id, found in ((row_id, entry["words"]) for row_id, entry in named.items()):
            selected, text = lines[row_id]
            own = evidence.row(selected).inference_tokens
            with self.subTest(text, found=found):
                self.assertFalse(joins & set(found))
                self.assertFalse([word for word in found if catalog_inference_tokens(word) <= own])
                # Each is needed: with the others gone and it back, the check refuses the line still.
                for word in found:
                    others = {other for other in found if other != word}
                    said = " ".join(part for part in details[row_id].split() if re.sub(r"\W", "", part) not in others)
                    self.assertTrue(catalog_line_contradicts_item(f"[ {selected['description']} ] - {said}", selected, catalog_items=evidence))
        self.assertGreater(len(lines), 700)
        self.assertGreater(len(named), len(lines) * 0.7)


if __name__ == "__main__":
    unittest.main()
