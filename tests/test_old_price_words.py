"""Why an old price was not put back: the words of a line that do not fit its price list item, found by asking the check that
refused the line again and never from a list, and the message that names them. Made-up data, no paid AI."""
import json
import os
import subprocess
import time
import unittest

from tests.rendered_browser_support import owned_browser_evidence_directory
from tests import test_webapp as fixtures
from webapp import server as webapp
from webapp.quote_engine import CLASHING_WORDS_MAX_LINE_WORDS, CatalogEvidence, catalog_line_contradicts_item, words_that_contradict_item


def item(item_id, description, unit="nos", families=()):
    return {"id": item_id, "section": "Synthetic", "description": description, "unit_hint": unit, "sale_unit_price": 10, "object_families": list(families)}


PLATFORM = item("platform", "sqm 100mm raised platform with aluminum edging", "sqm")
STOOL = item("stool", "nos. bar stool, white")
WALL = item("wall", "Partition wall", "sqm", ["partition"])
ARCH = item("arch", "nos. entrance arch panel", families=["arch_panel"])
GLASS = item("glass", "sqm 玻璃", "sqm")
LISTED = [PLATFORM, GLASS, item("wood", "sqm 木板", "sqm"), item("wooden", "sqm 100mm raised platform with wooden edging", "sqm"), STOOL, WALL, ARCH,
          item("garden-arch", "nos. garden arch", families=["arch"]), item("screen", "nos. LED screen on stand", families=["mobile_stand"])]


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
        # Two items named only in another script: the check reads neither name, so it cannot tell them apart, whatever the detail.
        self.assertEqual(self.words("[ sqm 玻璃 ] - white", GLASS), [])
        # The brackets name another item: no word of the detail is at fault.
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
        self.assertEqual(webapp.refused_reinclusion_words(refusals, selections, draft, {entry["id"]: entry for entry in LISTED}), {
            "by-line": {"item": PLATFORM["description"], "words": ["wooden"]},
            "by-row": {"item": STOOL["description"], "words": ["black"]},
        })

    def test_rendered_message_names_the_words_of_each_line(self):
        with owned_browser_evidence_directory() as evidence_root:
            result = subprocess.run(
                [fixtures.require_node(self), "scripts/playwright-old-price-words.mjs"],
                env={**os.environ, "SQAG_OWNER_UAT_EVIDENCE_ROOT": evidence_root},
                text=True, capture_output=True, cwd=fixtures.ROOT, timeout=300,
            )
        self.assertEqual(result.returncode, 0, (result.stderr or result.stdout)[-4000:])
        self.assertEqual(json.loads(result.stdout[result.stdout.index("{"):])["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
