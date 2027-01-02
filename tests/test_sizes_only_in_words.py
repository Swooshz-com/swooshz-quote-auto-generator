"""A line that the AI gives no quantity, whose words hold one (#446 row 53): a plain count is read, and staff are asked about another number
that the words start with. A count of a part stays what it is, and the line is 1 as before. Made-up data, no paid AI."""
import copy
import unittest
from unittest import mock

from tests import test_known_details as known
from tests import test_lines_keep_their_listed_item as own

webapp = own.s
LISTED = (own.listed("reed", "Reed arch", "nos", 40, object_families=["entry_arch"]), own.listed("cork", "Cork arch", "nos", 30, object_families=["cork_unit"]),
          own.listed("tile", "Carpet tile", "sqm", 14, object_families=["floor_cover"]), own.listed("edge", "Edging strip", "m", 3, object_families=["edge_trim"]),
          own.listed("desk", "Info counter", "nos", 100, object_families=["desk_unit"]), own.listed("sofa", "Sofa", "nos", 300, object_families=["seat_unit"]), own.listed("set", "5pcs cutlery set", "nos", 9, object_families=["cutlery"]))
# id: the words, the item, and then the words, the quantity and the unit of the drafted line.
READ = {"whole": ("[ Reed arch ] - 28 nos", "reed", "[ Reed arch ]", 28, "nos"), "joined": ("28nos cork arch", "cork", "[ Cork arch ]", 28, "nos"),
        "pieces": ("[ Reed arch ] - 3 pc, white", "reed", "[ Reed arch ] - White", 3, "nos"), "behind": ("[ Reed arch ] - white, 4 units", "reed", "[ Reed arch ] - White", 4, "nos"),
        "area": ("[ Carpet tile ] - grey, 60 sqm", "tile", "[ Carpet tile ] - Grey", 60, "sqm"), "run": ("[ Edging strip ] - 12 m run", "edge", "[ Edging strip ]", 12, "m"),
        "unlisted": ("6nos pine arch", "", "pine arch", 6, "nos")}
ASKED = {"length": ("28 m lit arch", "", "nos"), "two": ("[ Reed arch ] - 2 nos + 3 nos", "reed", "nos"), "each": ("[ Reed arch ] - 3 nos per wall", "reed", "nos"), "other": ("[ Carpet tile ] - 28 nos", "tile", "sqm")}
ONE = {"shelves": ("[ Info counter ] - With 2 nos shelves", "desk", "nos"), "doors": ("[ Info counter ] - White, with 2 sets of doors", "desk", "nos"), "spots": ("[ Info counter ] - C/w 3 pcs spotlights", "desk", "nos"),
       "keys": ("Cabinet with 2 sets of keys", "", "nos"), "speakers": ("LED TV 55 inch with 2 units speakers", "", "nos"), "high": ("[ Reed arch ] - 3m high", "reed", "nos"), "size": ("3m x 3m gazebo", "", "nos"), "sides": ("3 x 3m gazebo", "", "nos"), "round": ("Round 3m pine arch", "", "nos"),
       "tall": ("3m high arch", "", "nos"), "half": ("1.8m counter", "", "nos"), "tier": ("2-tier shelf", "", "nos"), "named": ("5pcs cutlery set", "set", "nos"),
       # A number in a unit that the listed item is not counted in is the size of something else.
       "garland": ("[ Reed arch ] - 12 m of garland", "reed", "nos"), "cover": ("[ Edging strip ] - 20 sqm of cover", "edge", "m")}
# A range, or a count with the count of a part or a code in front of it: nobody can tell the quantity, so staff are asked and an API quote has none.
OPEN = {"dash": ("[ Info counter ] - 4 - 6 nos", "desk", "nos"), "area": ("[ Carpet tile ] - 50 - 60 sqm", "tile", "sqm"), "run": ("[ Edging strip ] - 10 - 12 m run", "edge", "m"),
        "white": ("[ Reed arch ] - White, 2 - 3 nos", "reed", "nos"), "part": ("[ Reed arch ] - 2 white, 3 nos", "reed", "nos"), "code": ("[ Info counter ] - USB3, 4 nos", "desk", "nos"),
        "tight": ("[ Reed arch ] - 4-6 nos", "reed", "nos"), "long": ("[ Reed arch ] - 4 \u2013 6 nos", "reed", "nos"), "to": ("[ Reed arch ] - 4 to 6 nos", "reed", "nos"), "slash": ("[ Reed arch ] - 4/6 nos", "reed", "nos"),
        "tilde": ("[ Reed arch ] - 4~6 nos", "reed", "nos"), "or": ("[ Reed arch ] - 4 or 6 nos", "reed", "nos"), "about": ("[ Reed arch ] - Approx 4 - 6 nos", "reed", "nos"), "sets": ("[ Reed arch ] - 1-2 sets", "reed", "nos"),
        "clock": ("[ Reed arch ] - 10:30, 4 nos", "reed", "nos"), "date": ("[ Reed arch ] - 12/1, 4 nos", "reed", "nos"), "phone": ("[ Reed arch ] - 6555 1234, 4 nos", "reed", "nos"),
        "twice": ("[ Edging strip ] - 10 m - 12 m run", "edge", "m"), "behind": ("[ Carpet tile ] - 50 sqm - 60 sqm", "tile", "sqm"), "more": ("[ Reed arch ] - 4 nos - 6", "reed", "nos"), "half": ("[ Carpet tile ] - 0.5 - 1.5 sqm", "tile", "sqm"), "comma": ("[ Reed arch ] - 5,5 nos", "reed", "nos"),
        "bare": ("4 - 6 nos pine arch", "", "nos"), "bare_to": ("4 to 6 nos pine arch", "", "nos")}
# The same without brackets, where the first number has a space before its unit (row 98), and the pieces that belong to a set's name (row 95).
OPEN_IN_FRONT = {"to": ("4 nos to 6 reed arches", "reed", "nos"), "dash": ("50 sqm - 60 sqm carpet tile", "tile", "sqm"), "run": ("10 m run - 12 m run edging strip", "edge", "m"), "unlisted": ("4 nos to 6 pine arches", "", "nos"),
                 "set": ("3 pcs sofa set", "sofa", "nos"), "joined_set": ("3pcs sofa set", "sofa", "nos"), "bracketed_set": ("[ Sofa ] - 3pcs set", "sofa", "nos"), "spaced_name": ("5 pcs cutlery set", "set", "nos")}
# No range and no set: the count in front is the quantity, as it was.
STILL_READ = {"size": ("4 nos 6m pine arches", "", "6m pine arches", 4, "nos"), "sides": ("2 nos 3 x 3m pine booth", "", "3 x 3m pine booth", 2, "nos"), "each": ("4 nos, 6 spotlights each", "", "6 spotlights each", 4, "nos"),
              "sets": ("3 nos pine sofa set", "", "pine sofa set", 3, "nos")}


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

    def test_a_range_or_the_count_of_a_part_is_no_quantity(self):
        self.list_items(*LISTED)
        lines = {line_id: (line[0], line[1], None, "") for line_id, line in OPEN.items()}
        staff, api = self.staff_draft(lines), self.api_draft(lines)
        for draft, asks in ((staff, True), (api, False)):
            sizes = self.drafted_sizes(draft)
            for line_id, (words, _item, unit) in OPEN.items():
                with self.subTest(line_id, asks=asks):
                    self.assertEqual(sizes[line_id][1:], (1, unit, asks))
                    self.assertTrue(sizes[line_id][0].endswith(words.split(" ] - ")[-1]), sizes[line_id])
        self.assertEqual({finding["asked_line_id"] for finding in staff["analysis_findings"] if finding.get("asked_line_id")}, set(OPEN))
        self.assertIsNone(self.excel(staff))

    def test_a_range_without_brackets_or_the_pieces_of_a_set_is_no_quantity(self):
        """Rows 95 and 98, from the AI's answer to the Excel, and on a quote that the Quotation API makes alone."""
        self.list_items(*LISTED)
        open_lines = {line_id: (line[0], line[1], None, "") for line_id, line in OPEN_IN_FRONT.items()}
        lines = {**open_lines, **{line_id: (line[0], line[1], None, "") for line_id, line in STILL_READ.items()}}
        staff, api = self.staff_draft(lines), self.api_draft(lines)
        for draft, asks in ((staff, True), (api, False)):
            sizes = self.drafted_sizes(draft)
            for line_id, (words, item, unit) in OPEN_IN_FRONT.items():
                with self.subTest(line_id, asks=asks):
                    self.assertEqual(sizes[line_id][1:], (1, unit, asks))
                    if not item:
                        self.assertEqual(sizes[line_id][0], words)
            for line_id, (_given, _item, words, quantity, unit) in STILL_READ.items():
                with self.subTest(line_id, asks=asks):
                    self.assertEqual(sizes[line_id], (words, quantity, unit, False))
        self.assertEqual({finding["asked_line_id"] for finding in staff["analysis_findings"] if finding.get("asked_line_id")}, set(OPEN_IN_FRONT))
        self.assertIsNone(self.excel(staff))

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
                ("[ Arch ] - 500 x 500, 2 nos", (2, "nos", "[ Arch ] - 500 x 500")), ("[ Arch ] - 3m x 1m, 2 nos", (2, "nos", "[ Arch ] - 3m x 1m")), ("[ Arch ] - 5 ft wide, 2 nos", (2, "nos", "[ Arch ] - 5 ft wide")),
                ("[ Arch ] - 600 x 900mm, 2 nos", (2, "nos", "[ Arch ] - 600 x 900mm")), ("[ Arch ] - 55 in wide, 2 nos", (2, "nos", "[ Arch ] - 55 in wide")), ("[ Arch ] - 2 nos, 500 x 500", (2, "nos", "[ Arch ] - 500 x 500")), ("[ Arch ] - 2 nos, P2.5", (2, "nos", "[ Arch ] - P2.5")),
                ("[ Arch ] - 12 m run, 2.4m high", (12, "m length", "[ Arch ] - 2.4m high")), ("[ Arch ] - 12 m run, 3m x 2m", (12, "m length", "[ Arch ] - 3m x 2m")), ("[ Arch ] - 100mm, 12 m run", (12, "m length", "[ Arch ] - 100mm")), ("28nos 2 seater sofa, 13A", (28, "nos", "2 seater sofa, 13A")),
                ("[ Arch ] - 60 sqm, hall 5", (60, "sqm", "[ Arch ] - hall 5")),
                ("28nos of cork arch", (28, "nos", "cork arch")), ("28m2 carpet", (28, "sqm", "carpet")), ("3no. gazebo", (3, "nos", "gazebo")),
                # A part's count, a second count, or a number that is no count at all.
                ("[ Arch ] - 28 nos white", None), ("[ Arch ] - spotlights, 4 nos", None), ("[ Arch ] - laminate, 4 nos", None), ("[ Arch ] - 2 nos white, 3 nos", None), ("[ Arch ] - 2 nos, with 4 nos shelves", None),
                ("[ Arch ] - 2 nos (per side)", None), ("[ Arch ] - 2 nos, 1 each side", None), ("[ Arch ] - 5,5 sqm", None), ("[ Arch ] - 0 nos", None), ("[ Arch ] - 200000 nos", None),
                # Two numbers of which either, or neither, may be the quantity.
                ("[ Arch ] - 10 x 600mm, 3 nos", (3, "nos", "[ Arch ] - 10 x 600mm")), ("[ Arch ] - 10x 600mm, 3 nos", None), ("[ Arch ] - 10am, 4 nos", None), ("[ Arch ] - White 1,200 sqm", None), ("[ Arch ] - A4, 4 nos", None),
                ("[ Arch ] - 4 nos, 2 white", None), ("[ Arch ] - 4 nos, or 6", None), ("[ Arch ] - 4 nos, for 6", None), ("[ Arch ] - 4 nos, white 6", None), ("[ Arch ] - 4 nos, 6 max", None), ("[ Arch ] - 2 in white, 3 nos", None), ("[ Arch ] - 4 nos (6)", None), ("[ Arch ] - 4 nos, x6", None), ("[ Arch ] - 12 m run - 14 m run", None), ("[ Arch ] - 4 nos, 10:30", None),
                ("28nos pine arch, 30", None), ("28nos or 30 pine arch", None), ("28nos or thirty pine arch", None), ("28nos up to 30 pine arch", None), ("28nos - 30 pine arches", None), ("28nos 30 white arch", None), ("60 sqm to 70 sqm carpet", None),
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

    def carpet_line(self, reply):
        draft = webapp.normalize_ai_draft(reply, self.drafts.payload(""), require_confidence=True)
        [line] = [line for line in webapp.basis_lines_of(draft) if line["id"] == "carpet"]
        return line["text"], line["quantity"], line.get("quantity_estimate")

    def test_the_ais_second_look_comes_first(self):
        size, asked, reply = self.sized("28 m lit arch", repair=(3, "nos"), pricing_keyword="")
        self.assertEqual((size, len(asked), reply["_asked_sizes"]), ((3, "nos", False), 1, {}))
        size, asked, reply = self.sized("28 m lit arch", pricing_keyword="")
        self.assertEqual((size, len(asked), list(reply["_asked_sizes"]), reply[webapp.PREDICTED_SIZE_LINE_IDS_KEY]), ((1, "nos", True), 1, ["carpet"], []))

    def test_a_range_or_a_set_without_brackets_goes_the_same_way(self):
        """Rows 95 and 98. The size found for such a line is not checked against the count in its words, which is none."""
        for words in ("4 nos to 6 arches", "3 pcs sofa set", "1 nos to 3 arches"):
            with self.subTest(words):
                size, asked, reply = self.sized(words, repair=(5, "nos"), pricing_keyword="")
                self.assertEqual((size, len(asked), reply["_asked_sizes"]), ((5, "nos", False), 1, {}))
                self.assertEqual(self.carpet_line(reply)[:2], (words, "5"))
                size, asked, reply = self.sized(words, pricing_keyword="")
                self.assertEqual((size, len(asked), list(reply["_asked_sizes"])), ((1, "nos", True), 1, ["carpet"]))

    def test_an_ai_reply_cannot_say_itself_that_its_sizes_are_not_checked(self):
        reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6})
        reply["quote_basis_sections"][0]["lines"][0].update(text="4 nos arches", quantity=5, unit="nos", pricing_keyword="")
        reply["line_items"][0].update(description="4 nos arches", quantity=5, unit="nos", pricing_keyword="")
        reply[webapp.PREDICTED_SIZE_LINE_IDS_KEY] = ["carpet"]
        with mock.patch.object(webapp, "ask_staff_about_two_sizes", return_value=[]), self.assertRaises(webapp.AIModelOutputError):  # As on an API quote.
            webapp.complete_predicted_quantities(reply, self.drafts.payload(""), None, precheck=lambda value: webapp.admit_provider_quote_draft(copy.deepcopy(value), require_confidence=True))

    def test_a_quantity_the_ai_gives_stays_beside_such_words(self):
        for words, left in (("4 nos to 6 arches", "to 6 arches"), ("3pcs sofa set", "sofa set"), ("3 pcs sofa set", "sofa set")):
            with self.subTest(words):
                reply = self.drafts.fake_ai({"booth_width": 6, "booth_depth": 6})
                number = int(words[0])
                reply["quote_basis_sections"][0]["lines"][0].update(text=words, quantity=number, unit="nos", pricing_keyword="")
                reply["line_items"][0].update(description=words, quantity=number, unit="nos", pricing_keyword="")
                webapp.complete_predicted_quantities(reply, self.drafts.payload(""), None)
                self.assertEqual(self.carpet_line(reply), (left, str(number), None))

    def test_which_words_leave_their_count_open(self):
        listed = {"cutlery": {"name": "5 pcs cutlery set"}, "pack": {"name": "2 nos to 4 nos pack"}}
        for words, is_open in (
                # Row 98: from a number to a higher one of the same things.
                *((words, True) for words in (
                    "4 nos to 6 arches", "4 nos up to 6 arches", "4 nos till 6 arches", "4 nos until 6 arches", "4 nos or 6 arches", "4 nos to six arches", "4nos to 6 arches", "4 nos to 6 nos arches", "4 nos to 6 arches per wall", "1 no. to 3 arches",
                    "4 nos - 6 nos arches", "4 nos \u2013 6 nos arches", "4 nos-6 nos arches", "4 pcs ~ 6 pcs arches", "50 sqm - 60 sqm carpet", "50 sqm to 60 carpet", "10 m run - 12 m run strip", "1 set - 2 sets chairs", "1,000 sqm - 1,200 sqm carpet")),
                *((words, False) for words in (
                    "4 nos 6m arches", "2 nos 3 x 3m booth", "4 nos, 6 spotlights each", "4 nos arches", "4 nos arches to 6 walls", "4 nos arches - 6 nos spotlights",
                    # The second number is a size, a code, less, of another thing or of a part.
                    "4 nos to 6m height arch", "4 nos to 6 m height arch", "2 nos - 3m arches", "2 nos to 3 x 3m booth", "2 nos - 4-tier shelves", "2 nos to 4-tier shelves", "2 nos to 13A socket point", "4 nos to 2 walls", "10 nos - 2 nos white", "2 nos - 6 arches",
                    "2 nos to 40 sqm carpet", "2 sets - 6 pcs chairs", "2 nos - 4 nos spotlights each", "2 nos - 4 pcs spotlights", "2 nos to 5th floor", "2 nos to hall 5", "2 nos to 3m high wall", "10 m run to 12mm strip",
                    "2 nos to 4 nos pack of bolts", "[ Arch ] - 4 nos to 6")),
                # Row 95: a count of pieces in front of what is called a set.
                *((words, True) for words in ("3pcs sofa set", "3 pcs sofa set", "3 pieces sofa set", "3 pcs set", "3 pcs. sofa set, grey", "3 pcs sofa set grey", "3 pcs sofa set (grey)", "3 pcs set of chairs", "3 pcs dining set for lounge", "3 pcs sofa set with cushions", "5pcs cutlery set")),
                *((words, False) for words in (
                    "3 nos sofa set", "3 sets sofa", "3 pcs sofa", "1 pc sofa set", "3 pcs of sofa set", "3 pcs sofa sets", "3 pcs set-top box", "3 pcs set up table", "3 pcs headset", "3 pcs chairs for dining set", "3 pcs chair, dining set",
                    "3 pcs chairs + table set", "5 pcs cutlery set", "3-piece sofa set", "sofa set", ""))):
            with self.subTest(words):
                self.assertIs(webapp.leaves_its_count_open(words, listed), is_open)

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
