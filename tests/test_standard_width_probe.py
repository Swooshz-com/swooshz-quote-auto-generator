"""Temporary: how large the hosted converter prints Standard at a few column widths (#167). Removed in the next commits."""
import base64
import copy
import json
import os
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

from tests import test_quote_pdf_pages as pages
from tests.test_quote_pdf_pages import made_up_brief, made_up_lines, qt, quote


@unittest.skipUnless(quote.libreoffice_candidates() or os.environ.get("CI"), "needs the converter")
class WidthProbe(unittest.TestCase):
    def test_measure(self):
        printer = pages.QuotePdfPagesTest("test_standard_template_quotes_keep_their_rows_and_size")
        self.addCleanup(printer.doCleanups)
        subprocess.run([quote.libreoffice_candidates()[0], "--version"], check=False)
        for trim in (0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75):
            definition = copy.deepcopy(qt.load_standard_quote_template())
            definition["grid"]["columns"][3]["width"] -= trim
            try:
                seen = [printer.print_quote(definition, made_up_brief(), made_up_lines(rows, 10)) for rows in (33, 130)]
            except AssertionError as error:
                seen = str(error)[:300]
            print("PROBE", 130 - trim, seen, flush=True)
        old = json.loads(json.dumps(qt.load_standard_quote_template()))
        old["theme"]["size_pt"] = 13
        old["page"].update(first_page_rows=55, page_rows=61)
        old["grid"]["columns"][5]["width"], old["grid"]["columns"][8]["width"] = 7.625, 26.875
        next(block for block in old["blocks"] if block["type"] == "company_details")["box"]["right_mm"] = 3.22
        for name, definition in (("old", old), ("new", qt.load_standard_quote_template())):
            with tempfile.TemporaryDirectory() as folder:
                xlsx, pdf = Path(folder) / "quotation.xlsx", Path(folder) / "quotation.pdf"
                quote.write_template_quote_xlsx(definition, xlsx, made_up_brief(), made_up_lines(20, 4))
                quote.export_layout_pdf(xlsx, pdf)
                text = base64.b64encode(zlib.compress(pdf.read_bytes(), 9)).decode()
            for at in range(0, len(text), 3000):
                print(f"PDF-{name}", at // 3000, text[at:at + 3000], flush=True)
        self.fail("measured")
