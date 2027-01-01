"""No description or section title prints under what stands beside it in the Excel, and saved templates keep their workbooks (#167).

A description is broken at 58 letters by count. In capitals, or in larger type, its first line can be wider than its column, and
the amount beside it hides the end. All data is made up; cells are read back from the written workbook."""
import copy
import hashlib
import json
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
        for definition in (STANDARD_RAW, standard_in_calibri_13()):
            printed = Printed(self, definition, lines_of(CAPITALS, status="deferred-pricing"))
            lines = printed.words()
            room = printed.units("CDE") - printed.width(TO_DISCUSS) - 3 - 6  # those words end at their column's right edge
            with self.subTest(room=round(room)):
                self.assertEqual(printed.rows[min(lines) + 2]["E"], TO_DISCUSS)
                self.assertGreater(printed.width(TO_DISCUSS) + 6, printed.units("E"), "they stay inside their own column")
                self.assert_broken_to_fit(printed, list(lines.values())[1:], CAPITALS, room)

    def test_a_description_whose_first_line_fits_keeps_its_lines(self):
        """Only its first row has an amount beside it: a later line, wider than the column, prints whole over the empty cell."""
        for definition in (STANDARD_RAW, standard_in_calibri_13(), in_type(16)):
            printed = Printed(self, definition, lines_of(WIDE_LATER_LINE))
            lines = list(printed.words().values())[1:]
            with self.subTest(style=printed.style, theme=definition["theme"]["size_pt"]):
                self.assertEqual(lines, quote.wrapped_description(WIDE_LATER_LINE))
                self.assertGreater(max(map(printed.width, lines)), printed.units("CD"), "no later line is wide here")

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
        """Wherever the page ends, a title is never the last thing on it."""
        for above in range(10, 16):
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


def contents_digest(definition):
    """One digest of every cell, its format, type, place and alignment, the row heights, breaks, pictures and the text box."""
    held = {}
    for name, (brief, lines) in EQUIVALENCE_CASES.items():
        folder, path = render(copy.deepcopy(definition), copy.deepcopy(brief), lines)
        with folder:
            held[name] = {**full_summary(path, 12), **layout_details(path)}
    return hashlib.sha256(json.dumps(held, sort_keys=True).encode()).hexdigest()


if __name__ == "__main__":
    unittest.main()
