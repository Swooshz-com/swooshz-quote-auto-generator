"""A line that the AI gives no quantity, whose words hold one (#446 row 53): a plain count is read, and staff are asked about another number
that the words start with. A count of a part stays what it is, and the line is 1 as before. Made-up data, no paid AI."""
import copy
import unittest

from tests import test_known_details as known
from tests import test_lines_keep_their_listed_item as own

webapp = own.s
LISTED = (own.listed("reed", "Reed arch", "nos", 40, object_families=["entry_arch"]), own.listed("cork", "Cork arch", "nos", 30, object_families=["cork_unit"]),
          own.listed("tile", "Carpet tile", "sqm", 14, object_families=["floor_cover"]), own.listed("edge", "Edging strip", "m", 3, object_families=["edge_trim"]),
          own.listed("desk", "Info counter", "nos", 100, object_families=["desk_unit"]), own.listed("set", "5pcs cutlery set", "nos", 9, object_families=["cutlery"]))
# id: the words, the item, and then the words, the quantity and the unit of the drafted line.
READ = {"whole": ("[ Reed arch ] - 28 nos", "reed", "[ Reed arch ]", 28, "nos"), "joined": ("28nos cork arch", "cork", "[ Cork arch ]", 28, "nos"),
        "pieces": ("[ Reed arch ] - 3 pc, white", "reed", "[ Reed arch ] - White", 3, "nos"), "behind": ("[ Reed arch ] - white, 4 units", "reed", "[ Reed arch ] - White", 4, "nos"),
        "area": ("[ Carpet tile ] - grey, 60 sqm", "tile", "[ Carpet tile ] - Grey", 60, "sqm"), "run": ("[ Edging strip ] - 12 m run", "edge", "[ Edging strip ]", 12, "m"),
        "unlisted": ("6nos pine arch", "", "pine arch", 6, "nos")}
ASKED = {"length": ("28 m lit arch", "", "nos"), "two": ("[ Reed arch ] - 2 nos + 3 nos", "reed", "nos"), "each": ("[ Reed arch ] - 3 nos per wall", "reed", "nos"), "other": ("[ Carpet tile ] - 28 nos", "tile", "sqm")}
ONE = {"shelves": ("[ Info counter ] - With 2 nos shelves", "desk", "nos"), "doors": ("[ Info counter ] - White, with 2 sets of doors", "desk", "nos"), "spots": ("[ Info counter ] - C/w 3 pcs spotlights", "desk", "nos"),
       "keys": ("Cabinet with 2 sets of keys", "", "nos"), "speakers": ("LED TV 55 inch with 2 units speakers", "", "nos"), "high": ("[ Reed arch ] - 3m high", "reed", "nos"), "size": ("3m x 3m gazebo", "", "nos"),
       "tall": ("3m high arch", "", "nos"), "half": ("1.8m counter", "", "nos"), "tier": ("2-tier shelf", "", "nos"), "named": ("5pcs cutlery set", "set", "nos"),
       # A number in a unit that the listed item is not counted in is the size of something else.
       "garland": ("[ Reed arch ] - 12 m of garland", "reed", "nos"), "cover": ("[ Edging strip ] - 20 sqm of cover", "edge", "m")}


class SizesOnlyInWordsTest(own.ListedLines):
    def drafted_sizes(self, draft):
        return {line["id"]: (line["text"], float(line["quantity"]), line["unit"], bool((line.get("quantity_estimate") or {}).get("asked")))
                for section in draft["quote_basis_sections"] for line in section["lines"]}

    def test_a_count_in_the_words_is_read_and_another_number_in_front_is_asked_about(self):
        self.list_items(*LISTED)
        lines = {line_id: (line[0], line[1], None, "") for line_id, line in {**READ, **ASKED, **ONE}.items()}
        staff, api = self.staff_draft(lines), self.api_draft(lines)
        for draft, asks in ((staff, True), (api, False)):
            sizes = self.drafted_sizes(draft)
            for line_id, (_given, _item, words, quantity, unit) in READ.items():
                with self.subTest(line_id, asks=asks):
                    self.assertEqual(sizes[line_id], (words, quantity, unit, False))
            for line_id, (words, _item, unit) in {**ASKED, **ONE}.items():
                with self.subTest(line_id, asks=asks):
                    self.assertEqual(sizes[line_id][1:], (1, unit, asks and line_id in ASKED))
                    self.assertTrue(sizes[line_id][0].endswith(words.split(" ] - ")[-1]) or line_id == "named", sizes[line_id])
        self.assertEqual({finding["asked_line_id"]: finding["text"] for finding in staff["analysis_findings"] if finding.get("asked_line_id")}, {
            line_id: f'The AI gave no clear size for "{words}": check the files. If its words name another size, correct them with Re. Click its quantity and type the right one with its unit.'
            for line_id, (words, _item, _unit) in ASKED.items()})
        self.assertNotIn("asked_line_id", str(api.get("analysis_findings")))

    def test_the_quantity_read_reaches_the_excel(self):
        self.list_items(*LISTED)
        drafted = self.staff_draft({line_id: (line[0], line[1], None, "") for line_id, line in READ.items() if line[1]})
        self.assertEqual(sorted((size, amount) for _words, size, amount in self.excel(drafted)), sorted(
            [("28 nos", "1120.0"), ("28 nos", "840.0"), ("3 nos", "120.0"), ("4 nos", "160.0"), ("60 sqm", "840.0"), ("12 m", "36.0")]))

    def test_a_joined_count_that_says_the_lines_own_quantity_again_leaves_the_words_whole(self):
        lines = {"same": ("28nos pine arch", "", 28, "nos"), "area": ("12sqm storage room", "", 12, "sqm"), "other": ("28nos pine arch", "", 5, "nos")}
        for draft in (self.staff_draft(lines), self.api_draft(lines)):
            self.assertEqual({line_id: size[:3] for line_id, size in self.drafted_sizes(draft).items()},
                             {"same": ("pine arch", 28, "nos"), "area": ("storage room", 12, "sqm"), "other": ("28nos pine arch", 5, "nos")})

    def test_what_the_words_state_as_the_size(self):
        for words, stated in (
                ("[ Arch ] - 1,200 sqm", (1200, "sqm", "[ Arch ]")), ("[ Arch ] - 12.5 sqm.", (12.5, "sqm", "[ Arch ]")), ("[ Arch ] - 2 set", (2, "set", "[ Arch ]")), ("[ Arch ] - 1 piece", (1, "nos", "[ Arch ]")),
                ("[ Arch ] - 2 nos, 3m high", (2, "nos", "[ Arch ] - 3m high")), ("[ Arch ] - 28 nos - white, round", (28, "nos", "[ Arch ] - white, round")), ("[ Arch ] - 55 inch, 2 nos", (2, "nos", "[ Arch ] - 55 inch")),
                ("28nos of cork arch", (28, "nos", "cork arch")), ("28m2 carpet", (28, "sqm", "carpet")), ("3no. gazebo", (3, "nos", "gazebo")),
                # A part's count, a second count, or a number that is no count at all.
                ("[ Arch ] - 28 nos white", None), ("[ Arch ] - spotlights, 4 nos", None), ("[ Arch ] - laminate, 4 nos", None), ("[ Arch ] - 2 nos white, 3 nos", None), ("[ Arch ] - 2 nos, with 4 nos shelves", None),
                ("[ Arch ] - 2 nos (per side)", None), ("[ Arch ] - 2 nos, 1 each side", None), ("[ Arch ] - 5,5 sqm", None), ("[ Arch ] - 0 nos", None), ("[ Arch ] - 200000 nos", None),
                ("28nos", None), ("2pc-set table", None), ("28 m lit arch", None), ("Arch, 28 nos", None)):
            with self.subTest(words):
                found = webapp.SizeInWords.of(words)
                self.assertEqual(found and (found.quantity, found.unit, found.words), stated)


class TheStepsBeforeTest(unittest.TestCase):
    """What sized a line before still does: staff are asked only where nothing but the last resort, 1, is left."""

    def setUp(self):
        self.drafts = known.KnownDetailsDraftTest("run_draft")
        self.drafts.setUp()
        self.addCleanup(self.drafts.doCleanups)

    def sized(self, words, repair=None, **line):
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6})
        reply["quote_basis_sections"][0]["lines"][0].update(text=words, quantity=None, unit="", **line)
        reply["line_items"][0].update(description=words, quantity=None, unit="", **line)
        asked = []

        def second_look(text, admit):
            asked.append(text)
            return repair and {"carpet": repair}

        webapp.complete_predicted_quantities(reply, self.drafts.payload(""), None, second_look)
        line = reply["quote_basis_sections"][0]["lines"][0]
        return (line["quantity"], line["unit"], bool((line.get("quantity_estimate") or {}).get("asked"))), asked, reply

    def test_the_ais_second_look_comes_first(self):
        size, asked, reply = self.sized("28 m lit arch", repair=(3, "nos"), pricing_keyword="")
        self.assertEqual((size, len(asked), reply["_asked_sizes"]), ((3, "nos", False), 1, {}))
        size, asked, reply = self.sized("28 m lit arch", pricing_keyword="")
        self.assertEqual((size, len(asked), list(reply["_asked_sizes"]), reply[webapp.PREDICTED_SIZE_LINE_IDS_KEY]), ((1, "nos", True), 1, ["carpet"], []))

    def test_the_booth_floor_still_takes_the_booth_size(self):
        for words in ("28 m of it, laid flat", "28nos of it, laid flat"):
            with self.subTest(words):
                size, _asked, reply = self.sized(words)
                self.assertEqual((size, reply["_asked_sizes"]), ((36, "sqm", False), {}))

    def test_a_count_that_is_read_needs_no_second_look_and_is_no_estimate(self):
        size, asked, reply = self.sized("28nos cork arch", pricing_keyword="")
        line = reply["quote_basis_sections"][0]["lines"][0]
        self.assertEqual((size, asked, line["text"], reply["line_items"][0]["description"]), ((28, "nos", False), [], "cork arch", "cork arch"))
        self.assertNotIn("quantity_estimate", line)
        self.assertEqual(reply[webapp.PREDICTED_SIZE_LINE_IDS_KEY], [])

    def test_a_line_without_a_row_gets_one_with_the_size_read(self):
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6})
        reply["quote_basis_sections"][0]["lines"].append({"id": "alone", "tag": "Confirm", "text": "6nos pine arch", "quantity": None, "unit": "", "confidence_pct": 90, "pricing_keyword": ""})
        webapp.complete_predicted_quantities(reply, copy.deepcopy(self.drafts.payload("")), None)
        [row] = [row for row in reply["line_items"] if row["source_basis_line_id"] == "alone"]
        self.assertEqual((row["description"], row["quantity"], row["unit"]), ("pine arch", 6, "nos"))


if __name__ == "__main__":
    unittest.main()
