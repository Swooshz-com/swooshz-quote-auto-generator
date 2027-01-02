"""The top section of the Excel holds every line staff typed, in columns that print.

Text cells, rich text and drawings are read back from the written workbook. All data is made up."""
import copy
import itertools
import tempfile
import unicodedata
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from scripts import quote_line_refusal
from tests.quote_template_support import standard_in_calibri_13
from tests.test_quote_template_render import (
    A, BUNDLED_LAYOUT, M, STANDARD_RAW, XDR, quote, qt, render, synthetic_brief, synthetic_lines, workbook_summary,
)

LONG_NAME = "Made Up International Exhibition Services and Event Management Consultancy (Branch Office) Private Limited END OF NAME"
LONG_TITLE = ("Proposal for the design, supply, build and dismantling of a 10 m x 10 m two-storey booth with meeting rooms "
              "at Sample Show 2027, Hall 5 Stand B12 END OF TITLE")


# A made-up name in capitals, and the true widths of its letters in bold: 2048ths of the text size, read from the font files.
CAPITAL_NAME = "GOOD MORNING DEMONSTRATION AND SHOWROOM MANAGEMENT ORGANISATION OF UNNAMED HARBOUR GROUND NORTH"
TRUE_BOLD_WIDTHS = {
    "Calibri": {" ": 463, "A": 1241, "B": 1148, "D": 1291, "E": 999, "F": 940, "G": 1305, "H": 1292, "I": 546, "M": 1790, "N": 1349,
                "O": 1385, "R": 1153, "S": 968, "T": 1014, "U": 1337, "W": 1856},
    "Arial": {" ": 569, "A": 1479, "B": 1479, "D": 1479, "E": 1366, "F": 1251, "G": 1593, "H": 1479, "I": 569, "M": 1706, "N": 1479,
              "O": 1593, "R": 1479, "S": 1366, "T": 1251, "U": 1479, "W": 1933},
}
# A made-up project title in Tamil, whose vowels o and oo (U+0BCA, U+0BCB) print as two signs.
TAMIL_TITLE = "\u0ba4\u0bca\u0bb2\u0bc8\u0b95\u0bcd\u0b95\u0bbe\u0b9f\u0bcd\u0b9a\u0bbf \u0ba4\u0bcb\u0bb0\u0ba3\u0bae\u0bcd \u0baa\u0bca\u0bb0\u0bc1\u0b9f\u0bcd\u0b95\u0bb3\u0bcd \u0b95\u0bcb\u0baa\u0bc1\u0bb0\u0bae\u0bcd \u0ba4\u0bca\u0b95\u0bc1\u0baa\u0bcd\u0baa\u0bc1 \u0baa\u0bcb\u0bb0\u0bcd\u0b9f\u0bc1 \u0b9a\u0bcb\u0baa\u0bbe \u0ba4\u0bcb\u0b9f\u0bcd\u0b9f\u0bae\u0bcd \u0b95\u0bca\u0b9f\u0bbf \u0ba4\u0bca\u0b9f\u0bcd\u0b9f\u0bbf \u0bae\u0bca\u0ba4\u0bcd\u0ba4\u0bae\u0bcd \u0b95\u0bcb\u0b9f\u0bc1 \u0ba4\u0bca\u0b99\u0bcd\u0b95\u0bc1\u0bae\u0bcd \u0baa\u0bca\u0ba4\u0bc1"
# Points between column A's left edge and the company details in the earlier Standard, less the cell's own margin, where its columns print narrowest.
CALIBRI_13_ROOM = 657
ARIAL_13_ROOM = 715
STANDARD_ROOM = 101.875 * 5.25 - 6  # The built-in Standard's columns A to F; its sheet font's digit is 7 pixels wide at 96 dpi.


def true_width(text, font, size):
    return sum(TRUE_BOLD_WIDTHS[font][letter] for letter in text) * size / 2048


def address(count):
    return [f"Address line {number}" for number in range(1, count + 1)]


class TopSection:
    """What one workbook's first sheet holds, by row."""

    def __init__(self, path):
        with zipfile.ZipFile(path) as archive:
            self.sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            self.drawing = ET.fromstring(archive.read("xl/drawings/drawing1.xml"))
        self.hidden = {
            number for column in self.sheet.iter(f"{M}col") if column.get("hidden") == "1"
            for number in range(int(column.get("min")), int(column.get("max")) + 1)
        }
        self.cells = {}
        for cell in self.sheet.iter(f"{M}c"):
            text = "".join(node.text or "" for node in cell.iter(f"{M}t"))
            if text:
                self.cells[quote.parse_cell_ref(cell.get("r"))] = text

    def rows_of(self, *texts):
        return [next((row for (row, _), text in sorted(self.cells.items()) if text == wanted), None) for wanted in texts]

    def printed(self):
        """Every text in a column that prints, from the top left to the bottom right."""
        return [text for (_, col), text in sorted(self.cells.items()) if col not in self.hidden]

    def starts(self):
        return {text: col for (_, col), text in self.cells.items()}


def top_section(brief, definition=STANDARD_RAW, items=2):
    folder, path = render(copy.deepcopy(definition), brief, synthetic_lines(items))
    with folder:
        return TopSection(path)


class AddressLinesTest(unittest.TestCase):
    def brief(self, count, **client):
        brief = synthetic_brief()
        brief["client"].update(address=address(count), **client)
        return brief

    def test_every_address_line_is_in_the_excel_and_what_is_below_moves_down(self):
        usual = top_section(self.brief(4))
        below = ("Attention:", "Sam Example", "Manager", "Synthetic Booth", "Service", "Total")
        for count in (5, 6, 10):
            with self.subTest(lines=count):
                found = top_section(self.brief(count))
                self.assertEqual(found.rows_of(*address(count)), list(range(7, 7 + count)))
                self.assertEqual(found.rows_of(*below), [row + count - 4 for row in usual.rows_of(*below)])

    def test_an_address_typed_with_formatting_keeps_every_line_too(self):
        brief = self.brief(6)
        brief["rich_text"] = {"clientAddress": "".join(f"<div><b>{line}</b></div>" for line in address(6))}
        self.assertEqual(top_section(brief).rows_of(*address(6)), list(range(7, 13)))

    def test_an_address_given_as_one_text_is_read_as_lines(self):
        """The app sends a list; a brief written by hand may hold one text, which printed one letter on each row (#167)."""
        for layout in (None, STANDARD_RAW):
            for text, lines in (("1 Example Road\nUnit 2\r\nExample City", ["1 Example Road", "Unit 2", "Example City"]),
                                ("1 Example Road", ["1 Example Road"]), ("", [""]), (None, [""])):
                with self.subTest(layout="bundled" if layout is None else "Standard", text=text), tempfile.TemporaryDirectory() as folder:
                    found = []
                    for value in (text, lines):
                        path = Path(folder) / "quotation.xlsx"
                        brief = synthetic_brief()
                        brief["client"]["address"] = value
                        if layout is None:
                            quote.write_quote_layout_xlsx(BUNDLED_LAYOUT, path, brief, synthetic_lines(2))
                        else:
                            quote.write_template_quote_xlsx(copy.deepcopy(layout), path, brief, synthetic_lines(2))
                        found.append(workbook_summary(path)["cells"])
                        found.append([row for row in quote.build_quote_rows(brief, synthetic_lines(2)) if any(row)])
                    self.assertEqual(found[:2], found[2:])

    def test_blank_lines_typed_after_the_address_move_nothing_down(self):
        brief = self.brief(4)
        brief["rich_text"] = {"clientAddress": "".join(f"<div>{line}</div>" for line in address(4)) + "<div><br></div>" * 5}
        self.assertEqual(top_section(brief).rows_of("Address line 4", "Attention:", "Synthetic Booth", "Service"), [10, 11, 18, 20])

    def test_a_short_address_leaves_the_layout_as_it_was(self):
        rows = {tuple(top_section(self.brief(count)).rows_of("Attention:", "Synthetic Booth", "Service")) for count in (0, 1, 3, 4)}
        self.assertEqual(rows, {(11, 18, 20)})

    def test_the_first_page_still_ends_where_the_template_says(self):
        pages = []
        for count in (4, 9):
            folder, path = render(copy.deepcopy(STANDARD_RAW), self.brief(count), synthetic_lines(45))
            with folder:
                pages.append(int(workbook_summary(path)["row_breaks"][0]))
        self.assertTrue(all(page <= STANDARD_RAW["page"]["first_page_rows"] for page in pages), pages)

    def test_the_bundled_workbook_keeps_the_lines_after_the_fourth_on_its_fourth(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "quotation.xlsx")
            quote.write_quote_layout_xlsx(BUNDLED_LAYOUT, path, self.brief(6), synthetic_lines(1))
            with zipfile.ZipFile(path) as archive:
                sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        texts = ["".join(node.text or "" for node in cell.iter(f"{M}t")) for cell in sheet.iter(f"{M}c")]
        self.assertIn("Address line 4, Address line 5, Address line 6", texts)

    def test_a_top_section_that_fills_the_first_page_is_refused(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(quote.QuoteLineRefusal) as caught:
            quote.write_template_quote_xlsx(copy.deepcopy(STANDARD_RAW), Path(folder, "quotation.xlsx"), self.brief(60), synthetic_lines(1))
        self.assertEqual((caught.exception.reason, caught.exception.row_id), (quote_line_refusal.TOP_SECTION_TOO_TALL, ""))


class LongLinesTest(unittest.TestCase):
    def test_a_long_name_and_title_go_on_in_the_next_row(self):
        brief = synthetic_brief(project={"title": LONG_TITLE})
        brief["client"]["name"] = LONG_NAME
        found = top_section(brief)
        printed = found.printed()
        for text in (LONG_NAME, LONG_TITLE):
            with self.subTest(text=text[:20]):
                self.assertNotIn(text, printed)
                self.assertIn(text, " ".join(" ".join(printed).split()))
        # No row is written over by the block below it.
        self.assertEqual(len(found.rows_of("Address line 1", "Unit 2", "Attention:", "Service")), 4)
        self.assertLess(found.rows_of("Attention:")[0], found.rows_of("Service")[0])

    def test_no_row_of_a_name_in_capitals_is_wider_than_the_room_beside_the_company_details(self):
        """Capitals, and bold ones all the more, are wider than small letters: a name in capitals ran 15 mm into the details."""
        for font, size, room in (("Calibri", 13, CALIBRI_13_ROOM), ("Arial", 13, ARIAL_13_ROOM)):
            definition = standard_in_calibri_13()
            definition["theme"].update(font=font, size_pt=size)
            if font == "Arial":
                definition["page"].update(first_page_rows=50, page_rows=50)  # its columns print wider, so a page holds fewer rows
            brief = synthetic_brief()
            brief["client"]["name"] = CAPITAL_NAME
            found = top_section(brief, definition)
            rows = [text for (row, col), text in sorted(found.cells.items()) if col == 1 and row < found.rows_of("1 Example Road")[0]]
            with self.subTest(font=font):
                self.assertGreater(true_width(CAPITAL_NAME, font, size), room)
                self.assertEqual("".join(rows), CAPITAL_NAME)
                for text in rows:
                    self.assertLessEqual(true_width(text.rstrip(), font, size), room, text)

    def test_no_row_of_a_tamil_title_runs_off_the_page(self):
        for name, definition in (("Standard", STANDARD_RAW), ("the earlier Standard", standard_in_calibri_13())):
            found = top_section(synthetic_brief(project={"title": TAMIL_TITLE}), definition)
            rows = [text for (row, col), text in sorted(found.cells.items()) if col == 1 and 18 <= row < found.rows_of("Pos.")[0]]
            columns = [column["width"] for column in definition["grid"]["columns"] if not column.get("hidden")]
            room = sum(columns) * qt.width_unit_points(definition["theme"]) - 6  # nothing stands beside the title
            with self.subTest(layout=name):
                self.assertEqual(" ".join(text.rstrip() for text in rows), TAMIL_TITLE)
                for text in rows:  # each sign on its own, as Excel prints them
                    signs = unicodedata.normalize("NFD", text.rstrip())
                    self.assertLessEqual(sum(qt.text_em(sign, "Calibri", True) for sign in signs) * 13, room, text)

    def test_a_name_that_just_fits_in_capitals_stays_on_one_row(self):
        for name, room, standard in ((CAPITAL_NAME[:88], CALIBRI_13_ROOM, standard_in_calibri_13()), (CAPITAL_NAME[:70], STANDARD_ROOM, STANDARD_RAW)):
            with self.subTest(letters=len(name)):
                self.assertGreater(true_width(name, "Calibri", 13), room * 0.97)
                self.assertLessEqual(true_width(name, "Calibri", 13), room)
                brief = synthetic_brief()
                brief["client"]["name"] = name
                self.assertEqual(top_section(brief, standard).rows_of(name, "1 Example Road"), [6, 7])

    def test_a_name_that_starts_above_the_company_details_ends_beside_them_too(self):
        """Its first row has the whole page, its next ones only the room up to the details: no row is wider than that."""
        definition = copy.deepcopy(STANDARD_RAW)
        blocks = {block["type"]: block for block in definition["blocks"]}
        blocks["logo"].update(col=9, row=1, rows=1)
        blocks["logo"]["logo"]["height_mm"] = 6
        blocks["client_details"]["row"] = 3
        brief = synthetic_brief()
        brief["client"]["name"] = CAPITAL_NAME + " " + CAPITAL_NAME
        found = top_section(brief, definition)
        rows = [text for (row, col), text in sorted(found.cells.items()) if col == 1 and row < found.rows_of("1 Example Road")[0]]
        self.assertGreaterEqual(len(rows), 3)
        for text in rows:
            self.assertLessEqual(true_width(text.rstrip(), "Calibri", 13), CALIBRI_13_ROOM, text)

    def test_a_long_line_of_formula_signs_stays_text(self):
        brief = synthetic_brief(project={"title": "=1+1 " * 60}, project_number="+65 1")
        brief["client"].update(name="-1 @SUM(A1) " * 20, address=["=1+1", "+1", "-1", "@A1", "=2+2"])
        found = top_section(brief)
        self.assertNotIn(None, found.rows_of("=1+1", "+1", "-1", "@A1", "=2+2"))
        formulas = [cell.findtext(f"{M}f") for cell in found.sheet.iter(f"{M}c") if cell.find(f"{M}f") is not None]
        self.assertEqual([formula.split("(")[0] for formula in formulas], ["SUM", "ROUND", "SUM"])

    def test_a_usual_name_and_title_stay_on_one_row(self):
        found = top_section(synthetic_brief(project={"title": "Sample booth at Sample Show 2027"}))
        self.assertEqual(found.rows_of("Synthetic Client", "Sample booth at Sample Show 2027"), [6, 18])


class ProjectNumberTest(unittest.TestCase):
    def runs(self, definition):
        brief = synthetic_brief(rich_text={"projectNumber": "<div><b>SYN-</b><i>001</i></div>"})
        found = top_section(brief, definition)
        drawn = [(run.findtext(f"{A}t"), run.find(f"{A}rPr").get("b") == "1", run.find(f"{A}rPr").get("i") == "1")
                 for run in found.drawing.iter(f"{A}r")]
        cells = [(run.findtext(f"{M}t"), *(run.find(f"{M}rPr/{M}{tag}") is not None and run.find(f"{M}rPr/{M}{tag}").get("val") != "0"
                                            for tag in ("b", "i"))) for run in found.sheet.iter(f"{M}r")]
        return drawn + cells

    def test_a_long_number_in_a_cell_goes_on_in_the_next_row(self):
        definition = copy.deepcopy(STANDARD_RAW)
        blocks = {block["type"]: block for block in definition["blocks"]}
        blocks["quote_details"]["fields"] = ["quote_date", "project_number", "project_title"]
        number = " ".join(f"SYN-{part:03}" for part in range(40))
        found = top_section(synthetic_brief(project_number=number), definition)
        self.assertNotIn(f"Project No: {number}", found.printed())
        self.assertIn(f"Project No: {number}", " ".join(" ".join(found.printed()).split()))
        self.assertGreater(found.rows_of("Synthetic Booth")[0], 18)

    def test_a_formatted_number_typed_on_two_lines_is_there_whole(self):
        brief = synthetic_brief(project_number="SYN- 001", rich_text={"projectNumber": "<div><b>SYN-</b></div><div><b>001</b></div>"})
        written = ["".join(node.text or "" for node in line.iter(f"{A}t")) for line in top_section(brief).drawing.iter(f"{A}p")]
        self.assertIn("Project No: SYN- 001", written)

    def test_the_number_keeps_its_bold_and_italic_beside_the_company_and_in_a_cell(self):
        in_a_cell = copy.deepcopy(STANDARD_RAW)
        blocks = {block["type"]: block for block in in_a_cell["blocks"]}
        blocks["company_details"]["fields"] = ["header_lines"]
        blocks["quote_details"]["fields"] = ["quote_date", "project_number", "project_title"]
        for name, definition in (("company details", STANDARD_RAW), ("quote details", in_a_cell)):
            with self.subTest(place=name):
                runs = self.runs(definition)
                self.assertIn(("SYN-", True, False), runs)
                self.assertIn(("001", False, True), runs)


class HiddenColumnTest(unittest.TestCase):
    def layout(self, *hidden):
        """Standard with its first columns hidden and an item table that starts after them, as the reader asks."""
        layout = copy.deepcopy(STANDARD_RAW)
        for number in hidden:
            layout["grid"]["columns"][number - 1]["hidden"] = True
        layout["grid"]["columns"][2]["width"] = 56  # the width the hidden ones had, so the page holds its rows
        table = next(block for block in layout["blocks"] if block["type"] == "item_table")
        table["columns"] = [column for column in table["columns"] if column["col"] not in hidden]
        return layout

    def test_everything_staff_typed_prints_when_the_first_column_is_hidden(self):
        brief = synthetic_brief()
        printed = top_section(brief, self.layout(1)).printed()
        for text in ("Synthetic Client", *brief["client"]["address"], "Attention:", "Sam Example", "Manager", "Synthetic Booth",
                     "50% deposit", "Prices valid for 30 days"):
            self.assertIn(text, printed)

    def test_the_attention_lines_keep_their_own_column_when_it_prints(self):
        usual = top_section(synthetic_brief()).starts()
        hidden = top_section(synthetic_brief(), self.layout(1)).starts()
        self.assertEqual((usual["Synthetic Client"], usual["Sam Example"]), (1, 2))
        self.assertEqual((hidden["Synthetic Client"], hidden["Sam Example"]), (2, 2))

    def text_block_layout(self, block, hidden):
        """A layout whose `block` starts at column A across `len(hidden)` columns; the item table stands on columns of its own."""
        layout = copy.deepcopy(STANDARD_RAW)
        layout["grid"]["columns"] = [{"width": 14, "hidden": bool(number <= len(hidden) and hidden[number - 1])} for number in (1, 2, 3)]
        layout["grid"]["columns"] += [{"width": width} for width in (10, 34, 12, 10)]
        layout["page"].update(first_page_rows=36, page_rows=36)
        layout["header"]["rows"] = 13
        logo = next(block for block in layout["blocks"] if block["type"] == "logo")
        logo.update(row=1, rows=2, col=5, span=1)
        layout["blocks"] = [
            logo,
            {"type": "item_table", "area": "body", "col": 4, "span": 4, "currency_row": False, "columns": [
                {"key": "description", "label": "Service", "col": 5, "span": 1, "align": "left"},
                {"key": "amount", "label": "Estimate", "col": 6, "span": 1, "align": "right"},
            ]},
            {"type": "totals", "area": "body", "col": 4, "span": 4, "label_col": 5, "currency_col": 7},
            {**block, "col": 1, "span": len(hidden)},
        ]
        return layout

    def test_every_text_starts_in_a_column_that_prints_whichever_columns_are_hidden(self):
        """With the columns of a block's text hidden, a quote with terms, notes or a free text could not be made at all, and the
        terms' numbers were lost, while the template editor said "Ready to save" (#167)."""
        free = {"type": "free_text", "heading": "Extras", "lines": ["Lights"]}
        client = {"type": "client_details", "area": "header", "row": 1, "rows": 9, "address_rows": 4,
                  "fields": ["client_name", "client_address", "attention", "client_title"]}
        blocks = {
            "free text at the top": ({**free, "area": "header", "row": 1, "rows": 2}, 1, ["Extras", "Lights"]),
            "free text": ({**free, "area": "body"}, 2, ["Extras", "Lights"]),
            "terms": ({"type": "terms", "area": "body"}, 2, ["Terms", "1.00", "Deposit", "2.00", "Balance"]),
            "notes": ({"type": "notes", "area": "body"}, 2, ["Notes", "1.00", "Valid"]),
            "signature": ({"type": "signature", "area": "body", "line_chars": 5}, 1, ["Maker", "Signer", "Boss"]),
            "acceptance": ({"type": "acceptance", "area": "body", "line_chars": 5}, 1, ["Agreed", "Person", "Stamp"]),
            "quote details": ({"type": "quote_details", "area": "header", "row": 1, "rows": 2,
                               "fields": ["project_title", "project_number"]}, 1, ["Synthetic Booth", "SYN-001"]),
            **{f"client details, indent {indent}": ({**client, "indent_cols": indent}, indent + 1,
                                                    ["Synthetic Client", "Unit 2", "Attention:", "Sam Example", "Manager"])
               for indent in range(3)},
        }
        brief = synthetic_brief(payment_terms=["Deposit", "Balance"], standard_notes=["Valid"])
        brief["company"]["name"] = brief["acceptance"]["company_name"] = "Maker"
        brief["signature"].update(company_signatory="Signer", company_title="Boss")
        brief["acceptance"]["text"] = "Agreed"
        for name, (block, fewest, texts) in blocks.items():
            for span in range(fewest, 4):
                for hidden in itertools.product((False, True), repeat=span):
                    if all(hidden):
                        continue  # refused: such a block would not print at all
                    with self.subTest(block=name, hidden=hidden):
                        section = top_section(brief, self.text_block_layout(block, hidden))
                        self.assertEqual({text for (_, col), text in section.cells.items() if col in section.hidden}, set())
                        printed = "\n".join(section.printed())
                        for text in texts:
                            self.assertIn(text, printed)


if __name__ == "__main__":
    unittest.main()
