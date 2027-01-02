"""No description or section title prints under what stands beside it in the Excel, and saved templates keep their workbooks (#167).

A description is broken at 58 letters by count. In capitals, or in larger type, its first line can be wider than its column, and
the amount beside it hides the end. All data is made up; cells are read back from the written workbook."""
import copy
import hashlib
import json
import unicodedata
import unittest

from tests.quote_template_support import in_calibri_13, standard_in_calibri_13
from tests.test_quote_template_render import (
    EQUIVALENCE_CASES, STANDARD_RAW, custom_template, full_summary, layout_details, quote, qt, render, split_ref,
    synthetic_brief, synthetic_lines, workbook_summary,
)

CAPITALS = "SUPPLY AND INSTALLATION OF MAIN BACK WALL WITH WOODEN FRAME WORKS AND WHITE MATT LAMINATE FINISH ON BOTH SIDES OF IT"
WIDE_LATER_LINE = "illicit little fillip " * 3 + "MAMMOTH MOMENTUM WWW MEMORANDUM WOMEN MMM WWW ROOM MEMBER WWW MAMMOTH"
TITLE = "Main entrance with welcome counter, hanging fabric banner and storage room"
TO_DISCUSS = "Price to be discussed"
# "Main wall with a wooden frame and a white matt finish" in letters that only a wider count than their own would break, and the
# same with Chinese words beside them.
OTHER_LETTERS = {
    "Russian": "\u0413\u043b\u0430\u0432\u043d\u0430\u044f \u0441\u0442\u0435\u043d\u0430 \u0441 \u0434\u0435\u0440\u0435\u0432\u044f\u043d\u043d\u044b\u043c \u043a\u0430\u0440\u043a\u0430\u0441\u043e\u043c \u0438 \u0431\u0435\u043b\u043e\u0439 \u043c\u0430\u0442\u043e\u0432\u043e\u0439 \u043e\u0442\u0434\u0435\u043b\u043a\u043e\u0439 \u0441 \u043f\u043e\u0434\u0441\u0432\u0435\u0442\u043a\u043e\u0439",
    "Greek": "\u039a\u03cd\u03c1\u03b9\u03bf\u03c2 \u03c4\u03bf\u03af\u03c7\u03bf\u03c2 \u03bc\u03b5 \u03be\u03cd\u03bb\u03b9\u03bd\u03bf \u03c0\u03bb\u03b1\u03af\u03c3\u03b9\u03bf \u03ba\u03b1\u03b9 \u03bb\u03b5\u03c5\u03ba\u03cc \u03bc\u03b1\u03c4 \u03c6\u03b9\u03bd\u03af\u03c1\u03b9\u03c3\u03bc\u03b1 \u03bc\u03b1\u03b6\u03af \u03bc\u03b5 \u03c6\u03c9\u03c4\u03b9\u03c3\u03bc\u03cc",
    "Thai": "\u0e1c\u0e19\u0e31\u0e07\u0e2b\u0e25\u0e31\u0e01\u0e1e\u0e23\u0e49\u0e2d\u0e21\u0e42\u0e04\u0e23\u0e07\u0e44\u0e21\u0e49 \u0e41\u0e25\u0e30\u0e41\u0e1c\u0e48\u0e19\u0e25\u0e32\u0e21\u0e34\u0e40\u0e19\u0e15\u0e2a\u0e35\u0e02\u0e32\u0e27\u0e14\u0e49\u0e32\u0e19 \u0e1e\u0e23\u0e49\u0e2d\u0e21\u0e15\u0e34\u0e14\u0e15\u0e31\u0e49\u0e07\u0e44\u0e1f\u0e2a\u0e48\u0e2d\u0e07",
    "Hindi": "\u092e\u0941\u0916\u094d\u092f \u0926\u0940\u0935\u093e\u0930 \u0932\u0915\u0921\u093c\u0940 \u0915\u093e \u0922\u093e\u0902\u091a\u093e \u0914\u0930 \u0938\u092b\u0947\u0926 \u092e\u0948\u091f \u092b\u093f\u0928\u093f\u0936",
    "English with signs": "Main wall 6m \u00d7 2.5m \u00d7 0.3m \u2013 matt \u2018white\u2019 \u2013 \u201clogo\u201d 1 m\u00b2 \u2013 2 nos. \u2026",
}
CHINESE = "\u4e3b\u80cc\u666f\u5899\u91c7\u7528\u6728\u7ed3\u6784\u6846\u67b6\u548c\u767d\u8272\u54d1\u5149\u9970\u9762"
OTHER_LETTERS |= {f"{name} with Chinese": f"{OTHER_LETTERS[name][:40]} {CHINESE[:5]}" for name in ("Russian", "Greek", "Thai")}
# "Television fitting and light garland, flag, garden, sofa" in Tamil, whose vowels o and oo (U+0BCA, U+0BCB) print as two signs.
TAMIL = "\u0ba4\u0bca\u0bb2\u0bc8\u0b95\u0bcd\u0b95\u0bbe\u0b9f\u0bcd\u0b9a\u0bbf \u0baa\u0bca\u0bb0\u0bc1\u0ba4\u0bcd\u0ba4\u0bc1\u0ba4\u0bb2\u0bcd \u0bae\u0bb1\u0bcd\u0bb1\u0bc1\u0bae\u0bcd \u0b92\u0bb3\u0bbf \u0ba4\u0bcb\u0bb0\u0ba3\u0bae\u0bcd \u0baa\u0bcb\u0b9f\u0bc1\u0ba4\u0bb2\u0bcd \u0b95\u0bca\u0b9f\u0bbf \u0ba4\u0bcb\u0b9f\u0bcd\u0b9f\u0bae\u0bcd \u0b9a\u0bcb\u0baa\u0bbe"
# Points a text of 13 pt took in Excel's own print (Calibri, and Tahoma or Nirmala UI where Calibri has no such letters).
EXCEL_PRINTED = {
    "\u0413\u043b\u0430\u0432\u043d\u0430\u044f \u0441\u0442\u0435\u043d\u0430 \u0441 \u043a\u0430\u0440\u043a\u0430\u0441\u043e\u043c": 141.6,
    "\u039a\u03cd\u03c1\u03b9\u03bf\u03c2 \u03c4\u03bf\u03af\u03c7\u03bf\u03c2 \u03bc\u03b5 \u03be\u03cd\u03bb\u03b9\u03bd\u03bf": 125.7,
    "\u0e1c\u0e19\u0e31\u0e07\u0e2b\u0e25\u0e31\u0e01\u0e1e\u0e23\u0e49\u0e2d\u0e21\u0e42\u0e04\u0e23\u0e07\u0e44\u0e21\u0e49\u0e41\u0e25\u0e30\u0e41\u0e1c\u0e48\u0e19": 163.2,
    "\u05e7\u05d9\u05e8 \u05e8\u05d0\u05e9\u05d9 \u05e2\u05dd \u05de\u05e1\u05d2\u05e8\u05ea \u05e2\u05e5": 111.8,
    "\u0bae\u0bc1\u0ba4\u0ba9\u0bcd\u0bae\u0bc8\u0b9a\u0bcd \u0b9a\u0bc1\u0bb5\u0bb0\u0bcd \u0bae\u0bb0\u0b9a\u0bcd\u0b9a\u0b9f\u0bcd\u0b9f\u0b95\u0bae\u0bcd": 210.5,
    "\u092e\u0941\u0916\u094d\u092f \u0926\u0940\u0935\u093e\u0930 \u0932\u0915\u0921\u093c\u0940 \u0915\u093e \u0922\u093e\u0902\u091a\u093e": 139.6,
    "\u4e3b\u80cc\u666f\u5899\u91c7\u7528\u6728\u7ed3\u6784\u6846\u67b6": 143.0,
}
# The same for lines with many such Tamil vowels. They count a little wide, never narrow.
EXCEL_PRINTED_TWO_PART_VOWELS = {
    "\u0b95\u0bca\u0ba3\u0bcd\u0b9f \u0baa\u0bca\u0bb0\u0bc1\u0b9f\u0bcd\u0b95\u0bb3\u0bcd \u0ba4\u0bca\u0b99\u0bcd\u0b95\u0bc1\u0bae\u0bcd \u0ba4\u0bca\u0b95\u0bc1\u0baa\u0bcd\u0baa\u0bc1 \u0b95\u0bcb\u0baa\u0bc1\u0bb0\u0bae\u0bcd \u0ba8\u0bcb\u0b95\u0bcd\u0b95\u0bbf": 421.3,
    "\u0ba4\u0bca\u0bb2\u0bc8\u0b95\u0bcd\u0b95\u0bbe\u0b9f\u0bcd\u0b9a\u0bbf \u0baa\u0bca\u0bb0\u0bc1\u0ba4\u0bcd\u0ba4\u0bc1\u0ba4\u0bb2\u0bcd \u0bae\u0bb1\u0bcd\u0bb1\u0bc1\u0bae\u0bcd \u0b92\u0bb3\u0bbf \u0ba4\u0bcb\u0bb0\u0ba3\u0bae\u0bcd \u0baa\u0bcb\u0b9f\u0bc1\u0ba4\u0bb2\u0bcd": 451.8,
}


def item_table(definition):
    return next(block for block in definition["blocks"] if block["type"] == "item_table")


def in_type(size, **style):
    """A saved template whose item table has type of its own."""
    return in_calibri_13(lambda definition: item_table(definition).update(style={"size_pt": size, **style}))


def unit_column_template():
    """A saved template with a narrow description and a unit column in place of the quantity."""
    def change(definition):
        definition["grid"]["columns"][2]["width"] = 32
        definition["page"].update(first_page_rows=48, page_rows=50)
        table = item_table(definition)
        table["columns"] = [column for column in table["columns"] if column["key"] != "quantity"]
        next(column for column in table["columns"] if column["key"] == "description")["span"] = 1
        table["columns"].append({"key": "unit", "label": "Unit", "col": 4, "span": 1, "align": "center"})
    return in_calibri_13(change)


def lines_of(*texts, section="Section 1", status="matched"):
    lines = synthetic_lines(len(texts), status=status)
    for line, text in zip(lines, texts):
        line.description, line.section = text, section
        if status == "deferred-pricing":
            line.amount, line.display_price = None, TO_DISCUSS
    return lines


class Printed:
    """The item table of one quote, and how wide its words are there."""

    def __init__(self, test, definition, lines, **brief):
        folder, path = render(copy.deepcopy(definition), synthetic_brief(**brief), lines)
        test.addCleanup(folder.cleanup)
        cells = {split_ref(ref): value for ref, ((_, value), _) in workbook_summary(path)["cells"].items()}
        first = next(row for (_, row), value in cells.items() if value == "Service") + 2
        last = next(row for (_, row), value in cells.items() if value == "Total")
        self.rows = {row: {column: value for (column, at), value in cells.items() if at == row} for row in range(first, last)}
        self.template = qt.read_quote_template(definition)
        self.style = item_table(self.template)["style"]

    def words(self):
        """The lines in the description column, by row: a title, then its items."""
        return {row: cells["C"] for row, cells in self.rows.items() if "C" in cells}

    def width(self, words, bold=False):
        font = self.style.get("font") or self.template["theme"]["font"]
        size = self.style.get("size_pt") or self.template["theme"]["size_pt"]
        return sum(qt.text_em(letter, font, bold or bool(self.style.get("bold"))) for letter in words) * size

    def units(self, letters):
        return sum(self.template["grid"]["columns"][ord(letter) - ord("A")]["width"] for letter in letters) * qt.width_unit_points(self.template["theme"])


class WordsBesideAmountsTest(unittest.TestCase):
    def assert_broken_to_fit(self, printed, lines, text, room, bold=False, letters=58):
        """Every word is there, no line is wider than the room, and each holds as many words as both limits allow."""
        self.assertEqual("".join(lines).replace(" ", ""), text.replace(" ", ""))
        for line, after in zip(lines, [*lines[1:], None]):
            self.assertLessEqual(printed.width(line, bold), room, line)
            self.assertLessEqual(len(line), letters, line)
            if after:
                longer = f"{line} {after.split()[0]}"
                self.assertTrue(printed.width(longer, bold) > room or len(longer) > letters, f"{line!r} had room for the next word")

    def test_a_wide_description_ends_before_its_amount(self):
        templates = {
            "the built-in Standard": STANDARD_RAW, "larger type": in_type(16), "bold": in_type(15, bold=True),
            "Arial": in_type(14, font="Arial"),
        }
        for name, definition in templates.items():
            for text in (CAPITALS, CAPITALS[:58].rsplit(" ", 1)[0], "W" * 150):
                with self.subTest(template=name, text=text[:20]):
                    printed = Printed(self, definition, lines_of(text))
                    room = printed.units("CD") - 6
                    self.assertGreater(printed.width(quote.wrapped_description(text)[0]), room, "nothing was cut here before")
                    self.assert_broken_to_fit(printed, list(printed.words().values())[1:], text, room)

    def test_a_description_ends_before_the_words_that_stand_for_its_amount(self):
        for definition, text in ((definition, text) for definition in (STANDARD_RAW, standard_in_calibri_13()) for text in (CAPITALS, "W" * 150)):
            printed = Printed(self, definition, lines_of(text, status="deferred-pricing"))
            lines = printed.words()
            room = printed.units("CDE") - printed.width(TO_DISCUSS) - 3 - 6  # those words end at their column's right edge
            with self.subTest(room=round(room), text=text[:5]):
                self.assertEqual(printed.rows[min(lines) + 2]["E"], TO_DISCUSS)
                self.assertGreater(printed.width(TO_DISCUSS) + 6, printed.units("E"), "they stay inside their own column")
                self.assert_broken_to_fit(printed, list(lines.values())[1:], text, room)

    def test_a_description_whose_first_line_fits_keeps_its_lines(self):
        """Only its first row has an amount beside it: a later line, wider than the column, prints whole over the empty cell."""
        for definition in (STANDARD_RAW, standard_in_calibri_13(), in_type(16)):
            printed = Printed(self, definition, lines_of(WIDE_LATER_LINE))
            lines = list(printed.words().values())[1:]
            with self.subTest(style=printed.style, theme=definition["theme"]["size_pt"]):
                self.assertEqual(lines, quote.wrapped_description(WIDE_LATER_LINE))
                self.assertGreater(max(map(printed.width, lines)), printed.units("CD"), "no later line is wide here")

    def test_a_line_in_other_letters_that_fits_keeps_its_rows(self):
        """Letters outside the basic Latin ones counted as twice their width, so lines that print whole were broken."""
        for definition in (STANDARD_RAW, standard_in_calibri_13()):
            for name, text in OTHER_LETTERS.items():
                printed = Printed(self, definition, lines_of(text))
                with self.subTest(text=name, theme=definition["theme"]["size_pt"]):
                    self.assertEqual(list(printed.words().values())[1:], quote.wrapped_description(text))
                    self.assertGreater(len(quote.wrapped_description(text)[0]) * 13, printed.units("CD") - 6, "counted wide, it fits too")

    def test_a_line_in_other_letters_that_is_cut_is_broken(self):
        for definition in (STANDARD_RAW, in_type(16, bold=True)):
            for name, text in {**{name: OTHER_LETTERS[name].upper() for name in ("Russian", "Greek")}, "Thai": OTHER_LETTERS["Thai"].replace(" ", "") * 2, "Chinese": CHINESE * 4,
                               "Chinese in Russian": f"{OTHER_LETTERS['Russian'][:20]} {CHINESE} {CHINESE}"}.items():
                printed = Printed(self, definition, lines_of(text))
                room, lines = printed.units("CD") - 6, list(printed.words().values())[1:]
                with self.subTest(text=name, style=printed.style):
                    self.assertGreater(printed.width(quote.wrapped_description(text)[0]), room, "nothing was cut here before")
                    self.assertEqual("".join(lines).replace(" ", ""), text.replace(" ", ""))
                    self.assertLessEqual(max(map(printed.width, lines)), room)

    def test_the_widths_of_other_letters_are_those_excel_prints(self):
        for text, printed in EXCEL_PRINTED.items():
            with self.subTest(text=text):
                self.assertAlmostEqual(sum(qt.text_em(letter, "Calibri", False) for letter in text) * 13 / printed, 1, delta=0.025)

    def test_a_tamil_line_ends_before_its_amount(self):
        """A vowel that prints as two signs counted as its first one, so the end of a word was lost beside the amount (#167)."""
        for definition in (STANDARD_RAW, standard_in_calibri_13()):
            printed = Printed(self, definition, lines_of(TAMIL))
            room, lines = printed.units("CD") - 6, list(printed.words().values())[1:]
            with self.subTest(theme=definition["theme"]["size_pt"]):
                self.assertEqual(" ".join(lines), TAMIL)
                for line in lines:
                    self.assertLessEqual(printed.width(unicodedata.normalize("NFD", line)), room, line)  # each sign on its own

    def test_a_vowel_of_two_signs_counts_at_least_as_wide_as_excel_prints_it(self):
        for text, printed in EXCEL_PRINTED_TWO_PART_VOWELS.items():
            with self.subTest(text=text):
                counted = sum(qt.text_em(letter, "Calibri", False) for letter in text) * 13 / printed
                self.assertGreater(counted, 0.995)
                self.assertLess(counted, 1.1)

    def test_a_client_name_in_other_letters_that_fits_stays_on_one_row(self):
        name = OTHER_LETTERS["Russian"][:50]
        for definition in (STANDARD_RAW, standard_in_calibri_13()):
            folder, path = render(copy.deepcopy(definition), synthetic_brief(client={"name": name}), lines_of("Panel"))
            self.addCleanup(folder.cleanup)
            self.assertIn(name, [value for (_, value), _ in workbook_summary(path)["cells"].values()])

    def test_breaking_a_long_text_measures_each_letter_about_once(self):
        """Shortening a line by a letter at a time and measuring it anew took 20 seconds for a long Chinese quote."""
        for text, characters in ((CHINESE * 30, 58), (CAPITALS * 5, 58), (CHINESE * 30, 540), ("W" * 540, 540)):
            measured = []
            lines = quote.lines_that_fit(text, characters, 327, lambda letter: measured.append(letter) or 13 * qt.text_em(letter, "Calibri", True))
            with self.subTest(text=text[:5], characters=characters):
                self.assertEqual("".join(lines).replace(" ", ""), text.replace(" ", ""))
                self.assertLess(len(measured), 1.5 * len(text))

    def test_a_description_without_an_amount_beside_it_keeps_its_lines(self):
        printed = Printed(self, STANDARD_RAW, lines_of(CAPITALS), section_pricing={"Section 1": "section_total"})
        self.assertEqual(list(printed.words().values())[1:], quote.wrapped_description(CAPITALS))

    def test_a_title_ends_before_its_groups_price_and_the_rows_below_make_room(self):
        printed = Printed(self, STANDARD_RAW, lines_of("Panel", "Carpet", section=TITLE), section_pricing={TITLE: "section_total"})
        lines = printed.words()
        rows = sorted(lines)
        self.assert_broken_to_fit(printed, [lines[row] for row in rows[:-2]], TITLE, printed.units("CD") - 6, bold=True, letters=len(TITLE))
        self.assertEqual([row - rows[0] for row in rows[:3]], [0, 1, 3])
        self.assertEqual(printed.rows[rows[0]]["A"], "1.0")
        self.assertIsInstance(printed.rows[rows[0]]["E"], float)
        self.assertEqual(printed.rows[rows[1]]["E"], "Covers line items 1.1 to 1.2")
        self.assertEqual(printed.rows[rows[2]]["A"], "1.1")

    def test_a_title_without_a_price_stays_on_one_row(self):
        printed = Printed(self, STANDARD_RAW, lines_of("Panel", section=TITLE))
        self.assertEqual(list(printed.words().values()), [TITLE, "Panel"])

    def test_a_title_of_two_rows_stays_on_the_page_of_its_first_item(self):
        """Wherever the page ends, a title is never the last thing on it. With 8 items above it, and with 25, the title starts
        three rows before the end of page 1 and of page 2: counted as one row, it was left behind there."""
        for above in range(6, 27):
            sections = lines_of(*["Panel"] * above) + lines_of("Carpet", section=TITLE)
            folder, path = render(copy.deepcopy(STANDARD_RAW), synthetic_brief(section_pricing={TITLE: "section_total"}), sections)
            self.addCleanup(folder.cleanup)
            summary = workbook_summary(path)
            row_of = {value: split_ref(ref)[1] for ref, ((_, value), _) in summary["cells"].items() if ref.startswith("C")}
            title = next(row for value, row in row_of.items() if str(value).startswith("Main entrance"))
            with self.subTest(above=above):
                self.assertFalse([row for row in map(int, summary["row_breaks"]) if title <= row < row_of["Carpet"]])


class SavedTemplatesKeepTheirWorkbooksTest(unittest.TestCase):
    """What the quotes of EQUIVALENCE_CASES hold on saved templates, recorded with main at f558802, before the built-in
    Standard changed: nothing main cut is in them. The earlier Standard is also compared with the bundled workbook."""
    RECORDED = {
        "a copy of the earlier Standard": "e391f219922e88a47d6f709726dedbf09547f2cf38a2e8672c9ea6fd4ce4c403",
        "columns of its own": "17de6926efbff16c364ab844257dbc7360d8a894a1fc3a6267f6dc742fae943c",
        "a unit column": "e94eaf0812849a44a42d4dca5675d8cc647d8f9b64eadda88b734ff6b780ac97",
    }

    def test_their_workbooks_hold_what_they_held(self):
        templates = {
            "a copy of the earlier Standard": standard_in_calibri_13(), "columns of its own": custom_template(), "a unit column": unit_column_template(),
        }
        self.assertEqual({name: contents_digest(definition) for name, definition in templates.items()}, self.RECORDED)

    # Recorded with main at bc2d49e, before its letter widths changed.
    OTHER_LETTERS_RECORDED = {
        "a copy of the earlier Standard": "ed7687a0ae11e6e8e67cbd5e257ba678d0a9f1267a37f7883ebaa7f24fb3324d",
        "columns of its own": "003d7cd8debb90f805394dbdce5ea048d71bea5ad427dbd431321197736ed028",
    }

    def test_their_workbooks_in_other_letters_hold_what_they_held(self):
        """Items, terms, notes, signature and acceptance in letters outside the basic Latin ones."""
        words = list(OTHER_LETTERS.values())
        brief = synthetic_brief(
            payment_terms=words, standard_notes=[f"{text} {text}" for text in words],
            signature={"company_signatory": words[0], "company_title": words[2], "company_date_label": "Date:"},
            acceptance={"company_name": words[1], "text": words[6], "person_label": words[1][:13], "stamp_label": words[2][:13], "date_label": "Date:"},
        )
        cases = {"other letters": (brief, lines_of(*words))}
        templates = {"a copy of the earlier Standard": standard_in_calibri_13(), "columns of its own": custom_template()}
        self.assertEqual({name: contents_digest(definition, cases) for name, definition in templates.items()}, self.OTHER_LETTERS_RECORDED)


def contents_digest(definition, cases=EQUIVALENCE_CASES):
    """One digest of every cell, its format, type, place and alignment, the row heights, breaks, pictures and the text box."""
    held = {}
    for name, (brief, lines) in cases.items():
        folder, path = render(copy.deepcopy(definition), copy.deepcopy(brief), lines)
        with folder:
            held[name] = {**full_summary(path, 12), **layout_details(path)}
    return hashlib.sha256(json.dumps(held, sort_keys=True).encode()).hexdigest()


if __name__ == "__main__":
    unittest.main()
