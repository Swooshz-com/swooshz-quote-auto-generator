"""What a quote, its page and its files say (#445 rows 55 and 56, #446 row 57, #167 rows 15 and 16, #334 row 44).

The page's rules run in Node on the production functions; words and files run through the server and the generator.
Synthetic data only.
"""
import dataclasses
import json
import random
import re
import subprocess
import unittest
import zipfile

from tests import test_generate_quote as files
from tests import test_quote_template_render as templates
from tests.quote_template_support import standard_in_calibri_13
from tests.test_webapp import ROOT, require_node, webapp


class PageSaysWhatHoldsTest(unittest.TestCase):
    def run_case(self, name):
        done = subprocess.run([require_node(self), "tests/quote_truth_harness.cjs", name], cwd=ROOT, text=True, encoding="utf-8",
                              capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])

    def test_a_profile_that_lacks_a_part_keeps_nothing_of_the_former_company(self):
        self.run_case("company")

    def test_a_newer_version_of_the_profile_that_lacks_a_part_keeps_nothing_of_the_older_one(self):
        self.run_case("newest")

    def test_a_profile_file_of_blank_parts_is_no_company_profile(self):
        self.run_case("import")

    def test_an_undecided_line_reads_confirm_whatever_price_it_kept(self):
        self.run_case("pill")

    def test_output_stands_in_the_order_the_files_print(self):
        self.run_case("order")

    def test_output_has_every_section_where_the_excel_has_it(self):
        """The page's order is the Excel's, for rows in any section staff can type: a listed one in other letters, one that no
        list has, and one with no letter the lists know (#445 row 60)."""
        titles = ["Floors", "Walls & Graphics", "walls & graphics", "Walls / Graphics", "Furniture", "\u5730\u677f"]
        items = [{"id": f"item-{number}", "section": title, "description": f"Item {number}", "unit_hint": "nos", "internal_cost": 0 if title == "Furniture" and number == 4 else 10,
                  "markup_multiplier": 1.2, "category_order": 10 * (number + 1), "item_order": number + 1} for number, title in enumerate([*titles, "Furniture"])]
        reference = webapp.public_company_pricing_reference({"id": "sections", "label": "Sections", "currency": "SGD", "items": items})
        payload = {"pricing_reference_id": "sections", "pricing_reference_source": "local", "pricing_reference": {"id": "sections", "source": "local", "items": items}}
        shuffled = random.Random(445)
        typed = [*titles, "FLOORS", "floors ", "Furniture - Quote basis to confirm", "Meeting corner", "Walls", "", "\u7535\u5668"]
        rows = [{"section": title, "description": f"{title} {number}", **({"category_order": 10 * shuffled.randint(1, 7), "item_order": shuffled.randint(1, 9)} if number == 2 else {})}
                for title in typed for number in range(3)]
        for turn in range(5):
            shuffled.shuffle(rows)
            with self.subTest(turn=turn):
                printed = webapp.sort_line_items_by_pricing_reference_order(payload, rows)
                self.assertEqual(self.shown([{"reference": reference, "rows": rows}]), [[row["description"] for row in printed]])
                self.assertNotEqual(printed, rows)

    def shown(self, quotes):
        """The words of each quote's rows as Output has them."""
        done = subprocess.run([require_node(self), "tests/quote_truth_harness.cjs", "sections"], cwd=ROOT, text=True, encoding="utf-8", capture_output=True, timeout=60,
                              input=json.dumps(quotes))
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        return json.loads(done.stdout)

    @staticmethod
    def price_list(sections, step=1):
        """A price list with these sections, two items in each, numbered from step in steps of step."""
        items = [{"id": f"{title}-{number}", "section": title, "description": f"{title} item {number}", "unit_hint": "nos", "internal_cost": 10, "markup_multiplier": 1.2,
                  "category_order": step * place, "item_order": number} for place, title in enumerate(sections, start=1) for number in (1, 2)]
        reference = webapp.public_company_pricing_reference({"id": "sections", "label": "Sections", "currency": "SGD", "items": items})
        return reference, {"pricing_reference_id": "sections", "pricing_reference_source": "local", "pricing_reference": {"id": "sections", "source": "local", "items": items}}

    @staticmethod
    def printed(payload, rows, confirmed):
        """The rows as the Excel has them, from the quote the page sends with them."""
        payload = {**payload, "line_items": rows, "quote_session": {"draft_state": {"originalOutputRows": confirmed}}}
        return webapp.sort_line_items_by_pricing_reference_order(payload, rows, None, webapp.lines_given_another_section(payload))

    @staticmethod
    def headings(rows):
        return [row["section"] for index, row in enumerate(rows) if not index or rows[index - 1]["section"] != row["section"]]

    def test_a_line_given_another_section_stands_with_it_in_output_and_the_excel(self):
        """A listed line and staff's own, to a section the list has and to one it has not: each heading once, on the page as in
        the Excel, and the line is back in its place with its section (#445 row 60)."""
        def row(name, section, item=None, place=None):
            return {"source_basis_line_id": name, "description": name, "section": section, **({"category_order": place, "item_order": item} if item else {})}
        rows = [row("carpet", "Floors", 1, 10), row("vinyl", "Floors", 2, 10), row("chair", "Rentals", 1, 30), row("rug", "Rentals"), row("mural", "Artist"), row("door", "Bespoke")]
        for number, line in enumerate(rows, start=1):
            line["basis_order"] = number
        before = [line["description"] for line in rows]
        cases = (
            ("listed, to a listed one", {"carpet": "Rentals"}, ["vinyl", "chair", "carpet", "rug", "mural", "door"]),
            ("listed, to one the list has not", {"vinyl": "Artist"}, ["carpet", "chair", "rug", "vinyl", "mural", "door"]),
            ("own, to a listed one", {"door": "Floors"}, ["carpet", "vinyl", "door", "chair", "rug", "mural"]),
            ("own, to one the list has not", {"door": "Artist"}, ["carpet", "vinyl", "chair", "rug", "mural", "door"]),
            ("to a listed one the quote has no line of", {"chair": "Lighting"}, ["carpet", "vinyl", "chair", "rug", "mural", "door"]),
            ("to a new one", {"carpet": "Stage"}, ["vinyl", "chair", "rug", "mural", "door", "carpet"]),
            ("two to a new one", {"carpet": "Stage", "rug": "Stage"}, ["vinyl", "chair", "mural", "door", "carpet", "rug"]),
            ("one of each way", {"carpet": "Rentals", "chair": "Floors"}, ["vinyl", "chair", "carpet", "rug", "mural", "door"]),
            ("nothing", {}, before),
        )
        for step in (1, 10):  # A list may number its sections as it likes. Then a line of staff's own in a listed section stands before them all, as ever.
            reference, payload = self.price_list(["Floors", "Lighting", "Rentals"], step)
            confirmed = [{**line, **({"category_order": line["category_order"] // 10 * step} if "item_order" in line else {})} for line in rows if step == 1 or line["description"] != "rug"]
            moved = [[{**line, "section": sections.get(line["description"], line["section"])} for line in confirmed] for _name, sections, _order in cases]
            shown_now, shown_older = (self.shown([{"reference": reference, "rows": now, "confirmed": confirmed, "older": older} for now in moved]) for older in (False, True))
            self.assertEqual(shown_older, shown_now)
            for (name, _sections, order), now, shown in zip(cases, moved, shown_now):
                with self.subTest(name, step=step):
                    order = [name for name in order if name in {line["description"] for line in now}]
                    printed = self.printed(payload, sorted(now, key=lambda line: shown.index(line["description"])), confirmed)
                    self.assertEqual((shown, [line["description"] for line in printed]), (order, order))
                    self.assertEqual([line["description"] for line in self.printed(payload, now, confirmed)], order, "sent as Quote Basis has them")
                    self.assertEqual(sorted(self.headings(printed)), sorted({line["section"] for line in now}))

    def test_lines_moved_later_one_first_stand_as_quote_basis_has_them(self):
        """Staff move two listed lines to a section further up, the later one first: both stand there in Quote Basis order at
        once, and keep it when the next Confirm builds the rows from Quote Basis again (#445 row 88)."""
        def row(name, section, place, category):
            return {"source_basis_line_id": name, "description": name, "section": section, "basis_order": place, "category_order": category, "item_order": 1}
        def names(rows):
            return [line["description"] for line in rows]
        reference, payload = self.price_list(["Floors", "Rentals", "Graphics"])
        confirmed = [row("poster", "Graphics", 1, 3), row("chair", "Rentals", 2, 2), row("carpet", "Floors", 3, 1)]
        def shown(rows):
            order, = self.shown([{"reference": reference, "rows": rows, "confirmed": confirmed}])
            return sorted(rows, key=lambda line: order.index(line["description"]))
        rows, steps = shown(confirmed), []
        for name in ("chair", "poster"):
            rows = shown([{**line, "section": "Floors"} if line["description"] == name else line for line in rows])
            steps.append(names(rows))
        self.assertEqual(steps, [["carpet", "chair", "poster"], ["carpet", "poster", "chair"]], "on the page")
        self.assertEqual(names(shown([{**line, "section": "Floors"} for line in confirmed])), ["carpet", "poster", "chair"], "after the next Confirm")
        self.assertEqual(names(self.printed(payload, rows, confirmed)), ["carpet", "poster", "chair"], "in the Excel")

    def test_lines_that_share_an_id_are_not_taken_for_moved(self):
        """Which of the two staff changed cannot be told, so both stand as the list has them."""
        def row(name, line_id, section, item=None):
            return {"source_basis_line_id": line_id, "description": name, "section": section, **({"category_order": 1, "item_order": item} if item else {})}
        reference, payload = self.price_list(["Floors", "Rentals"])
        confirmed = [row("carpet", "twin", "Floors", 1), row("vinyl", "vinyl", "Floors", 2), row("door", "twin", "Rentals")]
        now = [*confirmed[:2], {**confirmed[2], "section": "Artist"}]
        shown, = self.shown([{"reference": reference, "rows": now, "confirmed": confirmed}])
        self.assertEqual((shown, [line["description"] for line in self.printed(payload, now, confirmed)]), (["carpet", "vinyl", "door"],) * 2)

    def test_only_a_line_given_another_section_leaves_its_place(self):
        """Quotes at random, also with titles the list has not, or has for other items, and with a list that numbers its sections
        otherwise: with no line moved the order is the price list's as before, a moved one moves no other, and the Excel is Output."""
        rng = random.Random(60)
        listed, own = ["Floors", "Walls & Graphics", "AV / Lighting", "Furniture", "Rigging (overhead)"], ["Meeting corner", "Bespoke", "FLOORS", "General", "\u5730\u677f"]
        quotes = []
        for _turn in range(150):
            reference, payload = self.price_list(rng.sample(listed, rng.randint(1, 5)), rng.choice([1, 10]))
            items = payload["pricing_reference"]["items"]
            confirmed = []
            for section in rng.sample(listed + own, rng.randint(2, 6)):
                for _line in range(rng.randint(1, 3)):
                    # The analysis' title is not always the item's own; an item may have left the list since.
                    item = rng.choice([entry for entry in items if entry["section"] == section] or items) if rng.random() < .6 else None
                    confirmed.append({"source_basis_line_id": f"line-{len(confirmed)}", "description": f"row {len(confirmed)}", "section": section, "basis_order": len(confirmed) + 1,
                                      **({"pricing_keyword": item["id"], "category_order": item["category_order"], "item_order": item["item_order"]} if item else {})})
            moved = {line["description"]: rng.choice([title for title in listed + own if title != line["section"]]) for line in confirmed if rng.random() < .25}
            now = [{**line, "section": moved.get(line["description"], line["section"])} for line in confirmed]
            quotes += [(reference, payload, confirmed, confirmed, {}), (reference, payload, confirmed, now, moved)]
        for turn, ((reference, payload, confirmed, now, moved), shown) in enumerate(zip(quotes, self.shown(
                [{"reference": reference, "rows": now, "confirmed": confirmed} for reference, _payload, confirmed, now, _moved in quotes]))):
            with self.subTest(turn=turn):
                printed = self.printed(payload, sorted(now, key=lambda line: shown.index(line["description"])), confirmed)
                self.assertEqual([line["description"] for line in printed], shown)
                left = [line for line in confirmed if line["description"] not in moved]
                as_before = webapp.sort_line_items_by_pricing_reference_order(payload, left)
                self.assertEqual([line for line in printed if line["description"] not in moved], as_before)
                before, headings = self.headings(as_before), self.headings(printed)
                for title in {*before, *moved.values()}:
                    self.assertLessEqual(headings.count(title), max(1, before.count(title)), title)

    def test_an_output_emptied_by_a_quote_basis_change_says_so(self):
        self.run_case("emptied")

    def test_a_line_with_two_sizes_holds_confirm_until_staff_type_one(self):
        self.run_case("asked")

    def test_a_quote_with_an_undecided_line_opens_at_quote_basis(self):
        self.run_case("opens")

    def test_the_answer_takes_every_unit_and_never_a_number_alone(self):
        self.run_case("answer")

    def test_the_box_knows_the_number_words_that_re_knows(self):
        # app.js and webapp/server.py each hold their list: a word added to one is missing in the other until this passes again.
        source = (ROOT / "webapp/static/app.js").read_text(encoding="utf-8")
        counts, parts = (set(re.sub(r'"\s*\+\s*"', "", words).split())
                         for words in re.findall(r'^  const (?:counts|parts) = \("([^;]*)"\)\.replaceAll\(" ", "\|"\);$', source, re.M))
        multipliers = {"hundred", "thousand"}
        self.assertEqual(counts, {*webapp.REVISE_NUMBER_WORDS} - multipliers)
        self.assertLessEqual({f"{word}s?" for word in multipliers}, parts)

    def test_the_quantity_box_takes_enter_on_the_size_shown_and_a_corrected_unit(self):
        self.run_case("box")

    def test_the_note_about_lines_that_read_alike_reads_every_script(self):
        self.run_case("duplicates")


class WordsOfAnotherScriptTest(unittest.TestCase):
    """A listed item's line keeps the words the AI wrote for it in every script, not only in a-z."""

    NAME = "standard reception counter"

    def test_words_in_any_script_stay_beside_the_listed_name(self):
        for words in ("\u767d\u8272\u524d\u53f0", "\u0421\u0442\u043e\u0439\u043a\u0430 \u0440\u0435\u0441\u0435\u043f\u0448\u043d", "\u0e40\u0e04\u0e32\u0e19\u0e4c\u0e40\u0e15\u0e2d\u0e23\u0e4c", "\uc811\uc218 \ub370\uc2a4\ud06c",
                      "\u767d\u8272 counter \u5e26\u706f", "\u524d\u53f0 2 \u7c73"):
            with self.subTest(words=words):
                self.assertEqual(webapp.display_description_from_catalog_reference(self.NAME, words), f"[ {self.NAME} ] - {words[:1].upper() + words[1:]}")
        self.assertEqual(webapp.display_description_from_catalog_reference(self.NAME, f"{self.NAME} \u5e26\u706f"), f"[ {self.NAME} ] - \u5e26\u706f")

    def test_a_name_said_again_is_still_said_once(self):
        for name, words in ((self.NAME, "Counter"), (self.NAME, self.NAME.upper()), ("\u524d\u53f0", "\u524d\u53f0"), ("Caf\u00e9 table", "Caf\u00e9 table"), ("sqm carpet", "m\u00b2")):
            with self.subTest(name=name, words=words):
                self.assertEqual(webapp.display_description_from_catalog_reference(name, words), f"[ {name} ]")


class UnitWordsStayWholeTest(unittest.TestCase):
    """A unit is never broken in the middle of a word in the customer's file."""

    UNITS = ("cartons", "bottles", "man-days", "persons", "workstations", "installations", "kilowatt-hours", "representatives", "administrators", "demonstrations", "square-metres", "\u5de5\u4f5c\u7ad9\u53f0", "\u043e\u0431\u0441\u043b\u0443\u0436\u0438\u0432\u0430\u043d\u0438\u0435", "\u0e2a\u0e16\u0e32\u0e19\u0e35\u0e07\u0e32\u0e19")

    def quantity_cells(self, path, column="B"):
        """A column's cells, the quantity's unless named: {words: whether the cell shrinks to fit}."""
        with zipfile.ZipFile(path) as archive:
            sheet, styles = (files.ET.fromstring(archive.read(f"xl/{name}.xml")) for name in ("worksheets/sheet1", "styles"))
        cells = {}
        for cell in sheet.iter(f"{files.NS_MAIN}c"):
            ref = cell.get("r", "")
            if ref.startswith(column) and (value := files.cell_value(sheet, ref)):
                alignment = files.alignment_for_style(styles, files.cell_style(sheet, ref))
                cells[value] = alignment is not None and alignment.get("shrinkToFit") == "1" and alignment.get("wrapText") != "1"
        return cells

    def files_of(self, lines, template=None):
        layout = files.QuantityLayoutTest("test_unrepresentable_numeric_quantity_token_is_rejected")
        self.addCleanup(layout.doCleanups)
        lines = [layout.line(f"Item {index}", quantity, unit, 10.0) for index, (quantity, unit) in enumerate(lines)]
        yield "bundled layout", layout.workbook(lines)[0]
        tmp, path = templates.render(template or templates.qt.load_standard_quote_template(), templates.synthetic_brief(), lines)
        with tmp:
            yield "quote template", path

    def test_every_unit_word_is_one_cell_that_shrinks_to_its_column(self):
        for how, path in self.files_of([(index + 101, unit) for index, unit in enumerate(self.UNITS)]):
            cells = self.quantity_cells(path)
            with self.subTest(how):
                self.assertEqual({unit: cells.get(unit) for unit in self.UNITS}, dict.fromkeys(self.UNITS, True))
                self.assertTrue(all(cells[str(index + 101)] is False for index in range(len(self.UNITS))))

    def test_short_units_stand_beside_their_number_as_before(self):
        for how, path in self.files_of([(41, "nos"), (42, "sqm"), (43, "lot")]):
            cells = self.quantity_cells(path)
            with self.subTest(how):
                self.assertEqual([cells.get(words) for words in ("41 nos", "42 sqm", "43 lot")], [False, False, False])

    def test_the_column_counts_for_what_it_prints_at(self):
        # A copy of the earlier Standard prints its columns in its own Calibri 13, wider than the bundled layout's and Standard's:
        # the word is 7 points there, under 6 here.
        lines = [(41, "telecommunications")]
        self.assertEqual([self.quantity_cells(path).get("telecommunications") for _, path in self.files_of(lines)], [None, None])
        cells = {how: self.quantity_cells(path) for how, path in self.files_of(lines, standard_in_calibri_13())}
        self.assertEqual({how: column.get("telecommunications") for how, column in cells.items()}, {"bundled layout": None, "quote template": True})

    def test_the_table_s_own_font_counts(self):
        # This template's table is Calibri, not bold: the unit prints at 6.1 points there. In Arial it would be 5.7, in bold 5.95.
        files_of = self.files_of([(41, "telecommunications-kits")], standard_in_calibri_13())
        [cells] = [self.quantity_cells(path) for how, path in files_of if how == "quote template"]
        self.assertIs(cells.get("telecommunications-kits"), True)

    def test_a_word_too_long_to_be_read_in_smaller_type_is_cut_as_before(self):
        # 13 of the widest letters would print at 5 points; so would a unit of 25 ordinary ones.
        for unit in ("mmmmmmmmmmmmm", "interconnections-per-hall"):
            for how, path in self.files_of([(41, unit)]):
                with self.subTest(how, unit=unit):
                    cells = self.quantity_cells(path)
                    self.assertNotIn(unit, cells)
                    self.assertNotIn(True, cells.values())

    def test_a_unit_column_of_its_own_has_the_same_smallest_type(self):
        # Column C of this template is 36 points wide in Arial 10: "workstations" prints at 6.5 points there, the fourth would at 3.
        units = ("nos", "man days", "workstations", "interconnections-per-hall", "sets")
        lines = [dataclasses.replace(line, unit=unit) for line, unit in zip(templates.synthetic_lines(len(units)), units, strict=True)]
        tmp, path = templates.render(templates.custom_template(), templates.synthetic_brief(), lines)
        with tmp:
            cells = self.quantity_cells(path, "C")
        self.assertEqual([cells.get(unit) for unit in units], [False, True, True, None, False])
        # The fourth is broken over lines, as in the quantity column. None of its letters is lost, and the next item stands below it.
        words = list(cells)
        self.assertEqual("".join(words[words.index("workstations") + 1:words.index("sets")]), "interconnections-per-hall")
        self.assertEqual(sum(cells.values()), 2)

    def test_a_unit_that_excel_prints_whole_in_its_own_column_is_one_cell(self):
        # Excel prints the first five at 6.15 to 6.5 points in this column, and the sixth at 5.9 (#445).
        units = ("kilowatt-hours", "administrators", "square-metres", "square metres", "roll-up banners", "representatives")
        lines = [dataclasses.replace(line, unit=unit) for line, unit in zip(templates.synthetic_lines(len(units)), units, strict=True)]
        tmp, path = templates.render(templates.custom_template(), templates.synthetic_brief(), lines)
        with tmp:
            cells = self.quantity_cells(path, "C")
        self.assertEqual([cells.get(unit) for unit in units], [True] * 5 + [None])

    def test_a_narrow_unit_column_keeps_most_of_a_digit_free(self):
        # A tenth of a column this narrow is too little: with that alone the second unit of each was let in, and Excel printed such
        # units at 5.56 points in the column 5 wide (#445).
        for width, units in ((5, ("banners", "drawings")), (6, ("drawings", "showcases"))):
            definition = templates.custom_template()
            definition["grid"]["columns"][2]["width"] = width
            lines = [dataclasses.replace(line, unit=unit) for line, unit in zip(templates.synthetic_lines(len(units)), units, strict=True)]
            tmp, path = templates.render(definition, templates.synthetic_brief(), lines)
            with tmp, self.subTest(width=width):
                cells = self.quantity_cells(path, "C")
                self.assertEqual([cells.get(unit) for unit in units], [True, None])

    def test_a_wider_unit_column_keeps_more_free_and_none_breaks_what_was_whole(self):
        # A tenth of the column stays free. With 0.8 of a digit, as at 8 wide, this unit was let in at 10 and Excel printed it at 5.84 points.
        unit = "metre-banner-trip-ii"
        for width, whole in ((10, None), (11, True)):
            definition = templates.custom_template()
            definition["grid"]["columns"][2]["width"] = width
            tmp, path = templates.render(definition, templates.synthetic_brief(), [dataclasses.replace(templates.synthetic_lines(1)[0], unit=unit)])
            with tmp, self.subTest(width=width):
                self.assertIs(self.quantity_cells(path, "C").get(unit), whole)
        for font, size in (("Arial", 10), ("Arial", 16), ("Calibri", 13)):
            printed = files.quote.PrintedText.of(font, False, font, size)
            for width in (30, 60, 120):
                with self.subTest(font=font, size=size, width=width):
                    self.assertGreaterEqual(printed.size_that_fits(unit, width, unit_column=True), printed.size_that_fits(unit, width))


if __name__ == "__main__":
    unittest.main()
