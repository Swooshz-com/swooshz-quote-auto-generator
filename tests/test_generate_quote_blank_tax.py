"""Blank tax means no tax line (quotation API v1, #306 slice D).

The quote service passes the tenant's captured tax to the exporter; when it is blank the brief
says `"tax": {"blank": true}` and every render path (summary rows, PDF cell map, profile
layout workbook, quote template workbook) shows the Total with no tax or "Total including"
row. A brief without that marker keeps today's tax lines. Synthetic data only.
"""
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import generate_quote as quote  # noqa: E402
import quote_template as qt  # noqa: E402

M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
LAYOUT = ROOT / "templates" / "quote-layout" / "quotation-layout.xlsx"
TAX_WORDS = ("GST", "VAT", "Total including")


def brief(**updates):
    data = {
        "quote_date": "2026-06-06", "project_number": "SYN-001", "currency": "SGD",
        "client": {"name": "Synthetic Client", "attention": "Sam Example", "address": ["1 Example Road"]},
        "project": {"title": "Synthetic Booth"},
        "company": {"name": "Example Quotes Co", "header_lines": ["Example Quotes Co"]},
        "line_items": [], "payment_terms": [],
    }
    data.update(updates)
    return data


def lines():
    price = quote.PriceRow(1, "Graphics", "Panel", "sqm", 120, 1, 1, "")
    return [quote.QuoteLine(section="Graphics", quantity=2, unit="sqm", description="Printed panel",
                            pricing_keyword="Panel", display_price="", matched_price=price, amount=240.0,
                            match_status="matched", match_candidates=[])]


def sheet_texts_and_formulas(path):
    with zipfile.ZipFile(path) as workbook:
        sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        shared = []
        if "xl/sharedStrings.xml" in workbook.namelist():
            root = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.iter(M + "t")) for si in root.iter(M + "si")]
    texts, formulas = [], []
    for cell in sheet.iter(M + "c"):
        if cell.get("t") == "s":
            texts.append(shared[int(cell.find(M + "v").text)])
        else:
            texts.extend(t.text or "" for t in cell.iter(M + "t"))
        formula = cell.find(M + "f")
        if formula is not None:
            formulas.append(formula.text or "")
    return texts, formulas


class BlankTaxTest(unittest.TestCase):
    def assert_no_tax_words(self, texts):
        self.assertFalse([text for text in texts if any(word in str(text) for word in TAX_WORDS)])

    def test_only_an_explicit_blank_marker_drops_the_tax_line(self):
        self.assertTrue(quote.quote_tax_blank(brief(tax={"blank": True})))
        for tax in (None, {}, {"rate": None}, {"blank": "true"}, {"blank": 1}, {"label": "GST", "rate": 0}):
            self.assertFalse(quote.quote_tax_blank(brief(tax=tax)), tax)

    def test_summary_rows_show_total_without_tax_rows(self):
        rows = quote.build_quote_rows(brief(tax={"blank": True}), lines())
        self.assertIn(["", "", "Total", "240.00", "SGD"], rows)
        self.assert_no_tax_words(str(cell) for row in rows for cell in row)
        control = quote.build_quote_rows(brief(), lines())
        self.assertIn(["", "", "Total including GST", "261.60", "SGD"], control)

    def test_pdf_cell_map_has_no_tax_cells(self):
        cells = quote.build_pdf_cell_map(brief(tax={"blank": True}), lines())
        self.assertEqual(cells[(92, 5)], 240)
        for key in ((93, 4), (93, 5), (93, 6), (94, 4), (94, 5), (94, 6)):
            self.assertNotIn(key, cells)
        self.assertEqual(quote.build_pdf_cell_map(brief(), lines())[(94, 4)], "Total including GST")

    def test_layout_workbook_has_one_total_formula_and_no_tax_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "quotation.xlsx"
            quote.write_quote_layout_xlsx(LAYOUT, path, brief(tax={"blank": True}), lines())
            texts, formulas = sheet_texts_and_formulas(path)
            control = Path(temporary) / "control.xlsx"
            quote.write_quote_layout_xlsx(LAYOUT, control, brief(), lines())
            control_texts, control_formulas = sheet_texts_and_formulas(control)
        self.assertIn("Total", texts)
        self.assert_no_tax_words(texts)
        self.assertEqual([f for f in formulas if f.startswith("SUM(E22")], [formulas[0]])
        self.assertEqual(len(formulas), 1)
        self.assertIn("Total including GST", control_texts)
        self.assertEqual(len(control_formulas), 3)

    def test_template_workbook_has_one_total_formula_and_no_tax_rows(self):
        template = qt.load_standard_quote_template()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "quotation.xlsx"
            quote.write_template_quote_xlsx(template, path, brief(tax={"blank": True}), lines())
            texts, formulas = sheet_texts_and_formulas(path)
            control = Path(temporary) / "control.xlsx"
            quote.write_template_quote_xlsx(template, control, brief(), lines())
            control_texts, control_formulas = sheet_texts_and_formulas(control)
        self.assert_no_tax_words(texts)
        self.assertEqual(len(formulas), 1)
        self.assertTrue(formulas[0].startswith("SUM("))
        self.assertIn("Total including GST", control_texts)
        self.assertEqual(len(control_formulas), 3)


if __name__ == "__main__":
    unittest.main()
