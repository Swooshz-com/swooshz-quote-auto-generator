"""Every PDF page holds exactly the rows between two manual breaks of the workbook (#443).

The tests print real PDFs with the installed converter and read them back with PDFium. All data is synthetic.
"""
import base64
import copy
import os
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import generate_quote as quote  # noqa: E402
import quote_template as qt  # noqa: E402
import quote_template_preview as preview  # noqa: E402
from tests.quote_template_support import in_calibri_13, standard_in_calibri_13  # noqa: E402

M = quote.NS_MAIN
BUNDLED_LAYOUT = ROOT / "templates" / "quote-layout" / "quotation-layout.xlsx"
POSITION_TOLERANCE_POINTS = 1.5
LONG_CAPITAL_NAME = "GOOD MORNING DEMONSTRATION AND SHOWROOM MANAGEMENT ORGANISATION OF UNNAMED HARBOUR GROUND NORTH"


def made_up_lines(rows, sections, description="made-up panel", unit="sqm"):
    return [
        quote.QuoteLine(
            section=f"Section S{1 + index * sections // rows:03d}", quantity=float(index % 7 + 1), unit=unit,
            description=f"Item L{index + 1:03d} {description}", pricing_keyword="", display_price="",
            matched_price=None, amount=100.0 + index, match_status="manual-price", match_candidates=[],
            unit_price_override=10.0,
        )
        for index in range(rows)
    ]


def made_up_brief(terms=2, notes=1, words=3, **updates):
    brief = preview.sample_brief()
    brief.update(
        project_number="SYN-001",
        payment_terms=[f"T{index:03d} " + "made-up payment wording " * words for index in range(1, terms + 1)],
        standard_notes=[f"N{index:03d} " + "made-up note wording " * words for index in range(1, notes + 1)],
    )
    brief.update(updates)
    return brief


def admin_template(page=None, theme=None, widths=None, logo=None, columns=None):
    """The earlier Standard as an admin might have changed it, with as many rows a page as the reader accepts."""
    definition = qt.read_quote_template(standard_in_calibri_13())
    page = dict(page or {})
    definition["page"]["margins_mm"].update(page.pop("margins_mm", {}))
    definition["page"].update(page)
    definition["theme"].update(theme or {})
    for column, width in zip(definition["grid"]["columns"], widths or []):
        column["width"] = width
    blocks = {block["type"]: block for block in definition["blocks"]}
    blocks["logo"]["logo"].update(logo or {})
    if columns:
        blocks["item_table"]["columns"] = columns
    rows = min(150, qt.printable_rows_per_page(definition["page"], definition["grid"], definition["theme"]))
    definition["page"].update(first_page_rows=rows, page_rows=rows)
    return qt.read_quote_template(definition)


class PrintedWorkbook:
    """What the workbook says each printed page holds."""

    def __init__(self, path):
        with zipfile.ZipFile(path) as archive:
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            drawing = ET.fromstring(archive.read("xl/drawings/drawing1.xml"))
        area = next(name.text for name in workbook.iter(f"{M}definedName") if name.get("name") == "_xlnm.Print_Area")
        self.last_row = int(area.rsplit("$", 1)[1])
        breaks = [int(node.get("id")) for node in sheet.iter(f"{M}brk")]
        self.pages = list(zip([1] + [row + 1 for row in breaks], breaks + [self.last_row]))
        default = float(sheet.find(f"{M}sheetFormatPr").get("defaultRowHeight"))
        self.heights = dict.fromkeys(range(1, self.last_row + 1), default)
        self.texts = {}
        for row in sheet.iter(f"{M}row"):
            number = int(row.get("r"))
            if number > self.last_row:
                continue
            self.heights[number] = 0.0 if row.get("hidden") == "1" else float(row.get("ht") or default)
            texts = ["".join(node.text or "" for node in cell.iter(f"{M}t")) for cell in row.iter(f"{M}c")]
            self.texts[number] = [text for text in (squeeze(text) for text in texts) if text]
        self.logo_rows = [
            int(anchor.find(f"{quote.NS_DRAWING}from/{quote.NS_DRAWING}row").text) + 1
            for anchor in drawing if anchor.find(f"{quote.NS_DRAWING}pic") is not None
        ]
        self.top_margin = float(sheet.find(f"{M}pageMargins").get("top")) * 72

    def page_texts(self, page):
        first, last = page
        return [text for row in range(first, last + 1) if self.heights[row] for text in self.texts.get(row, [])]

    def offset(self, page, row):
        """Height of the page's rows above `row`, in unscaled points."""
        return sum(self.heights[number] for number in range(page[0], row))


def squeeze(text):
    return re.sub(r"\s+", "", text)


def markers(text):
    """The numbered words (sections, items, terms, notes) that tell every row apart."""
    return sorted(re.findall(r"(?<![A-Z])[SLTN]\d{3}", text))


@unittest.skipUnless(
    quote.libreoffice_candidates() or os.environ.get("CI", "").lower() in {"1", "true", "yes"},
    "LibreOffice is unavailable locally; hosted CI must print these quotes.",
)
class QuotePdfPagesTest(unittest.TestCase):
    def print_quote(self, layout, brief, lines):
        """Write and print one quote, check every page against the workbook and return its zoom and page count. Two items
        on page 1 give the zoom; with one it is None."""
        import pypdfium2 as pdfium

        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        xlsx, pdf = Path(work.name) / "quotation.xlsx", Path(work.name) / "quotation.pdf"
        if layout is None:
            quote.write_quote_layout_xlsx(BUNDLED_LAYOUT, xlsx, brief, lines)
        else:
            quote.write_template_quote_xlsx(layout, xlsx, brief, lines)
        master = xlsx.read_bytes()
        self.assertEqual(quote.export_layout_pdf(xlsx, pdf), "libreoffice_exported")
        self.assertEqual(xlsx.read_bytes(), master, "the PDF export changed quotation.xlsx")
        workbook = PrintedWorkbook(xlsx)
        header = next(text for text in workbook.page_texts(workbook.pages[0]) if text in {"Service", "Work"})

        positions = {}
        document = pdfium.PdfDocument(str(pdf))
        try:
            self.assertEqual(len(document), len(workbook.pages), "PDF pages against the workbook's manual pages")
            for number, page_rows in enumerate(workbook.pages):
                page = document[number]
                width, height = page.get_size()
                textpage = page.get_textpage()
                printed = squeeze(textpage.get_text_range())
                expected = workbook.page_texts(page_rows)
                self.assertEqual(markers(printed), markers(" ".join(expected)), f"rows on page {number + 1}")
                for text in expected:
                    self.assertIn(text, printed, f"page {number + 1}")
                if number and re.search(r"L\d{3}", printed):
                    self.assertIn(header, printed, f"table header on page {number + 1}")
                images = [item for item in page.get_objects() if item.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE]
                self.assertEqual(
                    len(images), sum(page_rows[0] <= row <= page_rows[1] for row in workbook.logo_rows),
                    f"logos on page {number + 1}",
                )
                pictures = [item.get_bounds() for item in images]
                if number == 0:
                    self.first_page_logo = pictures[0]
                    self.first_page_words = self.words_of(textpage)
                for index in range(textpage.count_chars()):
                    left, bottom, right, top = textpage.get_charbox(index)
                    if right > left:
                        self.assertTrue(left >= 0 and right <= width and bottom >= 0 and top <= height, "text off the paper")
                        self.assertFalse(
                            any(left < edge[2] and right > edge[0] and bottom < edge[3] and top > edge[1] for edge in pictures),
                            f"the logo covers text on page {number + 1}",
                        )
                for index in range(textpage.count_rects()):
                    left, bottom, right, top = textpage.get_rect(index)
                    found = re.match(r"Item(L\d{3})", squeeze(textpage.get_text_bounded(left, bottom, right, top)))
                    if found and (number, found[1]) not in positions:
                        row = next(row for row, texts in workbook.texts.items() if any(found[0] in text for text in texts))
                        positions[number, found[1]] = (
                            workbook.offset(page_rows, row + 1), height - bottom - workbook.top_margin,
                        )
                textpage.close()
                page.close()
        finally:
            document.close()

        # Every item sits where the workbook's row heights put it, at one zoom for the whole quote.
        first = [place for (number, _), place in positions.items() if number == 0]
        if len(first) < 2:
            return None, len(workbook.pages)
        zoom = (first[-1][1] - first[0][1]) / (first[-1][0] - first[0][0])
        base = first[0][1] - zoom * first[0][0]
        for (number, item), (offset, printed) in positions.items():
            self.assertAlmostEqual(printed, base + zoom * offset, delta=POSITION_TOLERANCE_POINTS, msg=f"{item} on page {number + 1}")
        return zoom, len(workbook.pages)

    @staticmethod
    def words_of(textpage):
        """Every word of a page with its left, bottom, right and top edge."""
        words, letters = [], []
        for index in range(textpage.count_chars() + 1):
            letter = textpage.get_text_range(index, 1) if index < textpage.count_chars() else ""
            if letter.strip():
                letters.append((letter, textpage.get_charbox(index)))
            elif letters:
                left, bottom, right, top = zip(*(box for _, box in letters))
                words.append(("".join(text for text, _ in letters), (min(left), min(bottom), max(right), max(top))))
                letters = []
        return words

    def first_page_place(self, word):
        places = [place for text, place in self.first_page_words if text.strip(",") == word]
        self.assertEqual(len(places), 1, word)
        return places[0]

    def test_the_owners_shape_keeps_each_section_on_its_own_page(self):
        """10 sections and 33 rows on the bundled workbook printed 4 pages for 3: page 2's rows are taller than A4."""
        zoom, pages = self.print_quote(None, made_up_brief(), made_up_lines(33, 10))
        self.assertEqual(pages, 3)
        # Fit to width alone printed this quote at 70 %; holding page 2 takes 67 %.
        self.assertGreaterEqual(zoom, 0.66)

    def test_every_page_of_a_long_quote_on_the_bundled_workbook_holds_its_rows(self):
        """Wrapped items in one long section printed 17 pages for 11: most pages spilled, not only page 2."""
        lines = made_up_lines(130, 1, "made-up panel " + "with long finish wording " * 4)
        zoom, pages = self.print_quote(None, made_up_brief(), lines)
        self.assertEqual(pages, 11)
        self.assertGreaterEqual(zoom, 0.64)

    def test_standard_template_quotes_keep_their_rows_and_size(self):
        seen = set()
        for rows, sections, terms in ((1, 1, 0), (12, 3, 2), (20, 5, 2), (33, 10, 2), (130, 10, 2)):
            with self.subTest(rows=rows, sections=sections):
                zoom, pages = self.print_quote(
                    qt.load_standard_quote_template(), made_up_brief(terms=terms, notes=min(terms, 1)), made_up_lines(rows, sections),
                )
                seen.add(pages)
                # Fit to width prints Standard at 70 %, as it does the bundled workbook; its pages hold their rows, so nothing shrinks it.
                if rows > 1:
                    self.assertAlmostEqual(zoom, 0.70, delta=0.005)
        self.assertTrue({1, 2, 3, 4} <= seen and max(seen) > 4, seen)

    def test_a_saved_copy_of_the_earlier_standard_keeps_its_size(self):
        zoom, _ = self.print_quote(standard_in_calibri_13(), made_up_brief(), made_up_lines(33, 10))
        self.assertAlmostEqual(zoom, 0.59, delta=0.005)

    def test_no_word_of_a_description_prints_under_its_amount(self):
        """A description in capitals, or in an item table with larger type of its own, lost its last letters beside the amount."""
        capitals = "SUPPLY AND INSTALLATION OF MAIN BACK WALL WITH WOODEN FRAME WORKS AND WHITE MATT LAMINATE FINISH"
        larger = in_calibri_13(lambda definition: next(
            block for block in definition["blocks"] if block["type"] == "item_table").update(style={"size_pt": 16}))
        for name, layout in (("standard", qt.load_standard_quote_template()), ("a saved template with larger type", larger)):
            lines = made_up_lines(4, 1, capitals)
            lines[3].amount, lines[3].display_price, lines[3].unit_price_override = None, "Price to be discussed", None
            with self.subTest(template=name):
                self.print_quote(layout, made_up_brief(), lines)  # every line of the workbook is in the PDF
                printed = [word for word, _ in self.first_page_words]
                for word in set(capitals.split()):
                    self.assertEqual(printed.count(word), capitals.split().count(word) * len(lines), word)
                for amount in ("100.00", "101.00", "102.00", "Price"):
                    left, bottom, _, top = self.first_page_place(amount)
                    beside = [place for _, place in self.first_page_words if place[1] < (bottom + top) / 2 < place[3] and place[0] < left]
                    self.assertGreater(len(beside), 4, amount)
                    self.assertLess(max(place[2] for place in beside), left, f"a word runs into {amount}")

    def test_other_letters_print_as_wide_as_they_count(self):
        """Lines in Russian and Greek were counted at twice their width, and broken though they print whole beside the amount."""
        for text in (
            "\u0421\u0442\u0435\u043d\u0430 \u0441 \u0434\u0435\u0440\u0435\u0432\u044f\u043d\u043d\u044b\u043c \u043a\u0430\u0440\u043a\u0430\u0441\u043e\u043c",
            "\u03a4\u03bf\u03af\u03c7\u03bf\u03c2 \u03bc\u03b5 \u03be\u03cd\u03bb\u03b9\u03bd\u03bf \u03c0\u03bb\u03b1\u03af\u03c3\u03b9\u03bf",
            "6m \u00d7 2.5m \u2018white\u2019 \u201clogo\u201d \u00bd of it",
        ):
            with self.subTest(text=text):
                zoom, _ = self.print_quote(qt.load_standard_quote_template(), made_up_brief(), made_up_lines(2, 1, text))
                left, bottom, _, top = self.first_page_place("L001")
                line = [(word, place) for word, place in self.first_page_words if place[0] > left and place[1] < (bottom + top) / 2 < place[3]]
                words = text.split()
                self.assertEqual([word for word, _ in line[:len(words)]], words, "the line was broken")
                printed = line[len(words) - 1][1][2] - line[0][1][0]
                self.assertAlmostEqual(printed / zoom / (13 * sum(qt.text_em(letter, "Calibri", False) for letter in text)), 1, delta=0.05)

    def test_a_square_logo_and_long_client_lines_stay_apart_on_paper(self):
        """The logo's 18.1 mm box ends 2.9 mm below the start of the first Header details line, and a square logo filled it; a
        name in capitals ran on into those details, and the address line with the postcode was missing (#443)."""
        for rows, sections in ((3, 1), (60, 12)):
            with self.subTest(rows=rows), mock.patch.object(preview, "PLACEHOLDER_LOGO_SIZE", (120, 120)):
                brief = made_up_brief()
                brief["client"].update(name=LONG_CAPITAL_NAME, address=["Level 5, Unit 05-01", "Unnamed Tower", "10 Quay Road", "Quay Park", "Singapore 000010"])
                self.print_quote(qt.load_standard_quote_template(), brief, made_up_lines(rows, sections))
                left, bottom, right, top = self.first_page_logo
                self.assertAlmostEqual((right - left) / (top - bottom), 1, delta=0.02)
                details = self.first_page_place("Street")  # a word of the Header details only
                name = [self.first_page_place(word) for word in LONG_CAPITAL_NAME.split()]
                self.assertGreater(len({round(place[1]) for place in name}), 1, "the name stands on one row")
                self.assertLess(max(place[2] for place in name), details[0], "the name runs into the Header details")

    def test_admin_templates_keep_their_rows_and_size(self):
        table = [
            {"key": "position", "label": "No.", "col": 1, "span": 1, "align": "left"},
            {"key": "description", "label": "Work", "col": 2, "span": 2, "align": "left"},
            {"key": "unit", "label": "Unit", "col": 4, "span": 1, "align": "center"},
            {"key": "amount", "label": "Rate", "col": 5, "span": 1, "align": "right"},
        ]
        templates = {
            "tall rows, Arial, wide margins, small logo": admin_template(
                page={"row_height_pt": 22, "margins_mm": {"left": 30, "right": 30, "top": 12, "bottom": 30}},
                theme={"font": "Arial", "size_pt": 14}, logo={"width_mm": 20, "height_mm": 8},
            ),
            "short rows, narrow margins, tall logo, other columns": admin_template(
                page={"row_height_pt": 13.5, "margins_mm": {"left": 5, "right": 5, "top": 8, "bottom": 8}},
                logo={"width_mm": 40, "height_mm": 40}, columns=table,
            ),
            "narrow grid at full size": admin_template(
                page={"row_height_pt": 15, "margins_mm": {"left": 8, "right": 8}},
                theme={"size_pt": 9}, widths=[4, 8, 45, 8, 12, 6, 15, 15, 12], logo={"width_mm": 12, "height_mm": 8},
            ),
            "landscape": admin_template(
                page={"row_height_pt": 12, "orientation": "landscape"},
                theme={"font": "Arial", "size_pt": 20}, logo={"width_mm": 40, "height_mm": 18},
            ),
        }
        for name, template in templates.items():
            with self.subTest(template=name):
                zoom, pages = self.print_quote(template, made_up_brief(), made_up_lines(90, 10))
                self.assertGreater(pages, 2)
                # The reader's print scale is the fit-to-width limit; the converter prints in whole percents.
                self.assertGreater(zoom, 0.91 * qt.print_scale(template["page"], template["grid"], template["theme"]))

    def test_long_and_rich_text_terms_notes_and_signature_cross_pages(self):
        rich_text = {
            "termsHeading": "<div><strong>Payment Terms</strong></div>",
            "paymentTerms": "".join(
                f"<div>T{index:03d} <strong>bold made-up wording</strong> " + "plain <em>italic</em> words " * 12 + "</div>"
                for index in range(1, 31)
            ),
        }
        brief = made_up_brief(terms=30, notes=20, words=20, rich_text=rich_text)
        lines = made_up_lines(40, 7, "made-up panel " + "with a long made-up finish description " * 6)
        for name, layout in (("bundled", None), ("standard", qt.load_standard_quote_template())):
            with self.subTest(layout=name):
                self.assertGreater(self.print_quote(layout, brief, lines)[1], 4)


def narrow_number_template():
    """Every number of the quote stands in a column 4 wide, the narrowest the reader takes, and its date in one 12 wide."""
    definition = standard_in_calibri_13()
    definition["grid"]["columns"] = [{"width": width} for width in (4, 40, 4, 4, 12, 40)]
    definition["page"].update(first_page_rows=45, page_rows=45)
    logo = next(block for block in definition["blocks"] if block["type"] == "logo")
    definition["header"]["rows"] = 4
    definition["blocks"] = [
        {**logo, "row": 1, "rows": 3, "col": 6, "span": 1},
        {"type": "quote_details", "area": "header", "row": 2, "rows": 1, "col": 5, "span": 1, "fields": ["quote_date"]},
        {"type": "item_table", "area": "body", "col": 1, "span": 5, "currency_row": False, "columns": [
            {"key": "position", "label": "#", "col": 1, "span": 1, "align": "left"},
            {"key": "description", "label": "Service", "col": 2, "span": 1, "align": "left"},
            {"key": "unit_price", "label": "R", "col": 3, "span": 1, "align": "right"},
            {"key": "amount", "label": "E", "col": 4, "span": 1, "align": "right"},
        ]},
        {"type": "totals", "area": "body", "col": 1, "span": 5, "label_col": 2, "currency_col": 5},
        {"type": "terms", "area": "body", "col": 1, "span": 2, "gap_before": 1},
    ]
    return qt.read_quote_template(definition)


@unittest.skipUnless(
    quote.libreoffice_candidates() or os.environ.get("CI", "").lower() in {"1", "true", "yes"},
    "LibreOffice is unavailable locally; hosted CI must print these quotes.",
)
class NarrowNumberColumnTest(unittest.TestCase):
    """A number wider than its column prints whole in smaller type (#167): an amount printed as ### and the tenth term's
    number lost its end."""

    def export(self, xlsx, pdf):
        self.assertEqual(quote.export_layout_pdf(xlsx, pdf), "libreoffice_exported")

    def test_numbers_in_columns_4_wide_print_whole(self):
        import pypdfium2 as pdfium

        lines = made_up_lines(11, 1)
        for line in lines:
            line.amount = line.quantity * line.unit_price_override
        brief = {**made_up_brief(terms=10, notes=0, words=1), "quote_date": "2026-09-26"}
        with tempfile.TemporaryDirectory() as tmp:
            xlsx, pdf = Path(tmp) / "quotation.xlsx", Path(tmp) / "quotation.pdf"
            quote.write_template_quote_xlsx(narrow_number_template(), xlsx, brief, lines)
            self.export(xlsx, pdf)
            document = pdfium.PdfDocument(str(pdf))
            try:
                textpage = document[0].get_textpage()
                words = [
                    (squeeze(textpage.get_text_bounded(*box)), box)
                    for box in (textpage.get_rect(index) for index in range(textpage.count_rects()))
                ]
                textpage.close()
            finally:
                document.close()
        printed = [text for text, _box in words]
        self.assertFalse([text for text in printed if "#" in text and text != "#"], "an amount printed as ###")
        total = sum(line.amount for line in lines)
        tax = quote.tax_cents(total, quote.quote_tax_rate(brief))
        for number in ("20.00", "70.00", f"{total:,.2f}", f"{tax:,.2f}", f"{total + tax:,.2f}", "1.11", "10.00", "26September2026"):
            self.assertIn(number, printed)

        def beside(number, text):
            """The box of `number` and of the text that starts with `text` in the same row."""
            text_box = next(box for word, box in words if word.startswith(text))
            middle = (text_box[1] + text_box[3]) / 2
            return next(box for word, box in words if word == number and box[1] < middle < box[3]), text_box

        for number, text in (("10.00", "T010"), ("1.11", "ItemL011")):
            number_box, text_box = beside(number, text)
            self.assertLessEqual(number_box[2], text_box[0], f"{number} runs into the text beside it, which cuts it")


class PdfConversionCopyTest(unittest.TestCase):
    """The copy the converter prints asks for one page per manual page; quotation.xlsx never changes."""

    def sheet_parts(self, change=lambda xml: xml):
        with tempfile.TemporaryDirectory() as folder:
            master, printed = Path(folder) / "quotation.xlsx", Path(folder) / "copy.xlsx"
            quote.write_template_quote_xlsx(
                qt.load_standard_quote_template(), master, made_up_brief(), made_up_lines(70, 10),
            )
            with zipfile.ZipFile(master) as archive:
                parts = {name: archive.read(name) for name in archive.namelist()}
            name = "xl/worksheets/sheet1.xml"
            parts[name] = change(parts[name])
            with zipfile.ZipFile(master, "w") as archive:
                for part, data in parts.items():
                    archive.writestr(part, data)
            before = master.read_bytes()
            quote.write_pdf_conversion_workbook(master, printed)
            self.assertEqual(master.read_bytes(), before)
            with zipfile.ZipFile(printed) as archive:
                copied = {part: archive.read(part) for part in archive.namelist()}
            self.assertEqual({part: data for part, data in copied.items() if part != name},
                             {part: data for part, data in parts.items() if part != name})
            return ET.fromstring(parts[name]), ET.fromstring(copied[name]), quote.excel_page_count(master)

    def test_only_the_page_count_changes(self):
        original, copied, excel_pages = self.sheet_parts()
        pages = len(original.findall(f"{M}rowBreaks/{M}brk")) + 1
        self.assertEqual(pages, 5)
        self.assertEqual(copied.find(f"{M}pageSetup").get("fitToHeight"), "5")
        self.assertEqual(excel_pages, 5)
        copied.find(f"{M}pageSetup").set("fitToHeight", "0")
        self.assertEqual(ET.tostring(copied), ET.tostring(original))

    def test_a_manual_column_break_never_shrinks_the_sheet(self):
        def add_break(xml):
            return xml.replace(b"</ns0:rowBreaks>", b"</ns0:rowBreaks><ns0:colBreaks><ns0:brk id='4' man='1'/></ns0:colBreaks>").replace(
                b"</rowBreaks>", b"</rowBreaks><colBreaks><brk id='4' man='1'/></colBreaks>")

        original, copied, excel_pages = self.sheet_parts(add_break)
        self.assertIsNotNone(original.find(f"{M}colBreaks"))
        self.assertIsNone(copied.find(f"{M}colBreaks"))
        self.assertEqual(excel_pages, 0)

    def test_a_sheet_with_its_own_zoom_is_left_alone(self):
        original, copied, excel_pages = self.sheet_parts(lambda xml: xml.replace(b'fitToPage="1"', b'fitToPage="0"'))
        self.assertEqual(ET.tostring(copied), ET.tostring(original))
        self.assertEqual(excel_pages, 0)


if __name__ == "__main__":
    unittest.main()
