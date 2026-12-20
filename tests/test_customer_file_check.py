"""The end-to-end quote check reads everything a customer can find in a quote's Excel and PDF (#390).

The app's own generator makes a right file from a made-up quote; each wrong file is the right one with a single planted fault.
All go through the check's real code: `checkFile` and `checkSaved` (`scripts/lib/quote-flow-steps.mjs`) and its reader
(`scripts/read_quote_files.py`). The PDF is printed by LibreOffice, which hosted CI must have. No server, browser or AI.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

from tests import test_webapp as fixtures

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import generate_quote as quote  # noqa: E402
import quote_template  # noqa: E402
import quote_template_preview as preview  # noqa: E402
import read_quote_files as reader  # noqa: E402

SHEET, DRAWING, WORKBOOK = "xl/worksheets/sheet1.xml", "xl/drawings/drawing1.xml", "xl/workbook.xml"
COST = "Supplier ABC cost 12.00"
FLOORS, STRUCTURES = "Synthetic Floors", "Synthetic Structures"
OUT_OF_PLACE = " file does not hold the exclusions, notes and names in their places"
NO_LOGO = " file does not show the logo where the quote template puts it, on every page"
NEEDS_LIBREOFFICE = unittest.skipUnless(
    quote.libreoffice_candidates() or os.environ.get("CI", "").lower() in {"1", "true", "yes"},
    "LibreOffice is unavailable locally; hosted CI must print this quote.",
)

# Reads files, and answers a server could give for a saved quote, with the check's own code: "passes", or why not.
CHECK = r"""
import fs from "node:fs";
import { QuoteFlow } from "./scripts/lib/quote-flow-steps.mjs";
const { folder, logo, files, saved } = JSON.parse(fs.readFileSync(0, "utf8"));
const flow = new QuoteFlow({ runRoot: folder, logo, server: { baseUrl: "" } }, null);
const said = {};
const note = async (name, check) => { try { await check(); said[name] = "passes"; } catch (error) { said[name] = error.message; } };
for (const { name, kind, file, expected } of files) {
  await note(name, async () => flow.checkFile(kind, await flow.readFile(kind, fs.readFileSync(file)), expected));
}
for (const { name, quote, expected } of saved) {
  flow.page = { evaluate: async () => "quote", request: { get: async () => ({ json: async () => ({ quote_session: quote }) }) } };
  await note(name, () => flow.checkSaved(expected, "xlsx", ""));
}
console.log(JSON.stringify(said));
"""


def line(section, quantity, unit, description, price=None, mode="Priced"):
    return quote.QuoteLine(
        section=section, quantity=quantity, unit=unit, description=description, pricing_keyword="", display_price="", matched_price=None,
        amount=None if price is None else quote.round_commercial_cents(quantity, price), match_status="manual-price",
        match_candidates=[], price_mode=mode, unit_price_override=price,
    )


def expected(words, project_number, term, *more_notes):
    """A quote as the check wants it: three lines, one of them Included."""
    return {
        "rows": [[FLOORS, "Synthetic carpet tile", "40.5 sqm", "14.40", "583.20"], [FLOORS, "Synthetic vinyl floor", "8 sqm", "Included", "Included"],
                 [STRUCTURES, words, "2 nos", "450.00", "900.00"]],
        "subtotal": "1,483.20", "tax": "133.49", "total": "1,616.69", "pages": 2,
        "details": {"customer": "Synthetic Customer", "project": "Synthetic Project", "projectNumber": project_number, "printedDate": "02 March 2026",
                    "terms": [term, "Balance before handover"], "notes": ["Prices hold for 30 days", *more_notes]},
    }


SHORT = expected("Reception counter", "SQ-E2E-1", "50% synthetic deposit on confirmation")
# Each runs over more than one line: the words of a quote line, broken at a hyphen and inside a word, the project number, a payment
# term and a note of one long word.
LONG = expected("Reception counter with a synthetic timber top that is well-finished and " + "x" * 70, "SQ-E2E-2026-LONG-PROJECT-NUMBER-0001",
                "Synthetic deposit of fifty percent is payable on written confirmation of this quotation and before any production or "
                "booking of venue services starts on site by the appointed contractor", "y" * 110)


def write_quote(path, wanted, template=None):
    """The quote as the app's own generator writes it."""
    details = wanted["details"]
    brief = preview.sample_brief() | {
        "quote_date": "2026-03-02", "project_number": details["projectNumber"], "project": {"title": details["project"]},
        "client": {"name": details["customer"], "attention": "Synthetic Reviewer", "title": "Synthetic Lead", "address": ["Synthetic address"]},
        "company": {"name": "Synthetic Quote Company", "header_lines": ["Synthetic Quote Company | Singapore"],
                    "logo_data_url": preview.placeholder_logo_data_url()},
        "acceptance": {"company_name": "Synthetic Quote Company", "text": "We accept the quotation amount and the terms",
                       "person_label": "Person in charge", "stamp_label": "Company name & stamp", "date_label": "Date:"},
        "signature": {"company_signatory": "Synthetic Signatory", "company_title": "Synthetic Title", "company_date_label": "Date:"},
        "terms_heading": "Terms & Conditions:", "payment_terms": details["terms"], "notes_heading": "Note:", "standard_notes": details["notes"],
    }
    lines = [line(FLOORS, 40.5, "sqm", "Synthetic carpet tile", 14.4), line(FLOORS, 8.0, "sqm", "Synthetic vinyl floor", mode="Included"),
             line(STRUCTURES, 2.0, "nos", wanted["rows"][2][1], 450.0)]
    quote.write_template_quote_xlsx(template or quote_template.load_standard_quote_template(), path, brief, lines)


def put(part, before, new, count=1):
    """Plant words in a part of the workbook, right before others it already has."""
    def plant(parts):
        text = parts[part].decode("utf-8")
        assert before in text, f"{part} has no {before}"
        parts[part] = text.replace(before, new + before, count).encode("utf-8")
    return plant


def put_in_cell(place, new):
    def plant(parts):
        text, count = re.subn(rf'<c r="{place}"[^>]*>', lambda cell: cell[0] + new, parts[SHEET].decode("utf-8"))
        assert count == 1, place
        parts[SHEET] = text.encode("utf-8")
    return plant


def take_style(place, other):
    """Give a cell the style of another."""
    def plant(parts):
        text = parts[SHEET].decode("utf-8")
        style = re.search(rf'<c r="{other}"[^>]* s="(\d+)"', text)[1]
        text, count = re.subn(rf'(<c r="{place}"[^>]* s=")\d+', rf"\g<1>{style}", text)
        assert count == 1, place
        parts[SHEET] = text.encode("utf-8")
    return plant


def change(part, pattern, new):
    def plant(parts):
        text, count = re.subn(pattern, new, parts[part].decode("utf-8"), flags=re.S)
        assert count, f"{part} has no {pattern}"
        parts[part] = text.encode("utf-8")
    return plant


def add_part(name):
    return lambda parts: parts.update({name: COST.encode("utf-8")})


def swap(first, second):
    def plant(parts):
        text, count = re.subn(f">({first}|{second})<", lambda found: f">{second if found[1] == first else first}<", parts[SHEET].decode("utf-8"))
        assert count == 2, (first, second)
        parts[SHEET] = text.encode("utf-8")
    return plant


# One planted fault each, in a place the app leaves empty, and what the check must say of it.
WORKBOOK_FAULTS = {
    "a line amount's formula": (put_in_cell("E24", "<f>ROUND(12*1.2*40.5,2)</f>"), "a formula in E24: ROUND(12*1.2*40.5,2)"),
    "the words' formula": (put_in_cell("C24", "<f>IF(12&gt;0,1)</f>"), "a formula in C24: IF(12>0,1)"),
    "an empty cell's formula": (put(SHEET, "<c ", '<c r="I6"><f>N(12)</f></c>'), "a formula in I6: N(12)"),
    "a second value in a cell": (put_in_cell("C24", "<v>12.00</v>"), "C24 holds v and is"),
    "the sheet's name": (put(WORKBOOK, "Quotation", COST), "sheets/sheet name=" + COST),
    "a hidden sheet's name": (put(WORKBOOK, "</sheets>", f'<sheet name="{COST}" sheetId="2" state="hidden"/>'), "sheets/sheet name=" + COST),
    "a defined name": (put(WORKBOOK, "</definedNames>", '<definedName name="carpet_cost">12</definedName>'), "definedNames/definedName name=carpet_cost"),
    "the page header": (put(SHEET, "</worksheet>", f"<headerFooter><oddHeader>{COST}</oddHeader></headerFooter>"), "worksheet/headerFooter " + COST),
    "the page footer": (put(SHEET, "</worksheet>", f"<headerFooter><oddFooter>{COST}</oddFooter></headerFooter>"), "worksheet/headerFooter " + COST),
    "a cell's input message": (put(SHEET, "</worksheet>", f'<dataValidations><dataValidation prompt="{COST}" sqref="E24"/></dataValidations>'),
                               "worksheet/dataValidations"),
    "the logo's description": (put(DRAWING, 'name="Header Logo"', f'descr="{COST}" '), "nvPicPr/cNvPr descr=" + COST),
    "a number format": (put("xl/styles.xml", "dd\\ mmmm", "&quot;cost 12.00&quot;"), 'numFmts/numFmt formatCode="cost 12.00"dd'),
    "a comment": (add_part("xl/comments1.xml"), "xl/comments1.xml: not a part of a quote"),
    "an attached file": (add_part("xl/embeddings/costs.bin"), "xl/embeddings/costs.bin: not a part of a quote"),
    "a document property": (put("docProps/core.xml", "</cp:coreProperties>", f"<cp:keywords>{COST}</cp:keywords>"), "coreProperties/keywords " + COST),
    "another picture": (add_part("xl/media/header_logo.jpeg"), "does not hold the company's logo alone"),
    "a note in the file's code": (put(SHEET, "<sheetData>", f"<!-- {COST} -->"), "a hidden note in the file's code"),
    "a hidden line": (put(SHEET, 'r="24"', 'hidden="1" '), "A24 is hidden"),
    "attention and project title in each other's place": (swap("Synthetic Reviewer", "Synthetic Project"), "customer, date and project in their places"),
    "another number format in a cell": (take_style("E24", "C24"), "E24 has another number format"),
    "the same cell twice": (put(SHEET, '<c r="E24"', f'<c r="E24" t="inlineStr"><is><t>{COST}</t></is></c>'), "a second E24"),
    "an exclusion and a note in each other's place": (swap("Organiser Admin Fees", "Prices hold for 30 days"), "Excel" + OUT_OF_PLACE),
    "the signature names in each other's place": (swap("Synthetic Signatory", "Person in charge"), "Excel" + OUT_OF_PLACE),
    "a logo of no size": (change(DRAWING, 'cx="[0-9]+" cy="[0-9]+"', 'cx="1" cy="1"'), "Excel" + NO_LOGO),
    "a logo of another size than its own": (change(DRAWING, '(<a:ext cx=")[0-9]+', r"\g<1>1"), "a logo of [1, "),
    "a logo that no page shows": (change(DRAWING, "<xdr:oneCellAnchor>.*</xdr:oneCellAnchor>", ""), "Excel" + NO_LOGO),
    "the logo over the price table": (change(DRAWING, "<xdr:row>1</xdr:row>", "<xdr:row>24</xdr:row>"), "Excel" + NO_LOGO),
    "every page's logo on page 1": (change(DRAWING, "(<xdr:oneCellAnchor>.*?<xdr:row>)[0-9]+", r"\g<1>1"), "Excel" + NO_LOGO),
    "larger paper": (change(SHEET, 'paperSize="9"', 'paperSize="8"'), "Excel file is not on A4 paper"),
}
# The same, planted in the file that holds the parts: what to do to it, and what the check must say.
ARCHIVE_FAULTS = {
    "a part twice": (lambda archive, parts: archive.writestr(WORKBOOK, parts[WORKBOOK]), WORKBOOK + " twice"),
    "a note on the file": (lambda archive, parts: setattr(archive, "comment", COST.encode()), "a note on the file: " + COST),
    "a note on a part": (lambda archive, parts: setattr(archive.infolist()[0], "comment", COST.encode()), "a note on the file: " + COST),
}
# Faults that also show in the PDF printed from the workbook.
PRINTED_FAULTS = {
    "the signature names in each other's place": "PDF" + OUT_OF_PLACE,
    "the logo over the price table": "PDF" + NO_LOGO,
    "every page's logo on page 1": "PDF" + NO_LOGO,
    "larger paper": "PDF file is not on A4 paper",
}


def small_pdf(properties="", outline="", page=""):
    """A PDF of one blank page, with what a test adds outside the printed words."""
    objects = [f"<</Type/Catalog/Pages 2 0 R{outline}>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
               f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 99 99]{page}>>", f"<<{properties}>>",
               "<</First 6 0 R/Last 6 0 R/Count 1>>", f"<</Title({COST})/Parent 5 0 R/Dest[3 0 R/Fit]>>"]
    content, places = "%PDF-1.7\n", []
    for number, value in enumerate(objects, 1):
        places.append(len(content))
        content += f"{number} 0 obj{value}endobj\n"
    table = "".join(f"{place:010d} 00000 n \n" for place in places)
    return f"{content}xref\n0 7\n0000000000 65535 f \n{table}trailer<</Size 7/Root 1 0 R/Info 4 0 R>>\nstartxref\n{len(content)}\n%%EOF".encode("latin-1")


class CustomerFileCheckTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="sqag-customer-file-")
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        cls.right, cls.long = cls.folder / "right.xlsx", cls.folder / "long.xlsx"
        write_quote(cls.right, SHORT)
        write_quote(cls.long, LONG)
        with zipfile.ZipFile(cls.right) as archive:
            cls.parts = {name: archive.read(name) for name in archive.namelist()}
        logo = cls.parts["xl/media/header_logo.png"]
        width, height = quote.image_dimensions(logo, "image/png")
        cls.logo = {"sha256": hashlib.sha256(logo).hexdigest(), "width": width, "height": height}

    def check(self, files=(), saved=()):
        cases = {"folder": str(self.folder), "logo": self.logo, "saved": list(saved),
                 "files": [{"name": name, "kind": kind, "file": str(path), "expected": wanted} for name, kind, path, wanted in files]}
        result = subprocess.run([fixtures.require_node(self), "--input-type=module", "-e", CHECK], cwd=ROOT, input=json.dumps(cases),
                                capture_output=True, text=True, encoding="utf-8", timeout=240, env={**os.environ, "PYTHON": sys.executable})
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        return json.loads(result.stdout)

    def faulty(self, name):
        """The right workbook with this one planted fault."""
        parts, path = dict(self.parts), self.folder / (re.sub(r"\W+", "-", name) + ".xlsx")
        if name in WORKBOOK_FAULTS:
            WORKBOOK_FAULTS[name][0](parts)
        with warnings.catch_warnings(), zipfile.ZipFile(path, "w") as archive:
            warnings.simplefilter("ignore")  # the part written twice
            for part, content in parts.items():
                archive.writestr(part, content)
            if name in ARCHIVE_FAULTS:
                ARCHIVE_FAULTS[name][0](archive, parts)
        return path

    def test_a_right_workbook_passes_and_one_planted_fault_does_not(self):
        faults = WORKBOOK_FAULTS | ARCHIVE_FAULTS
        said = self.check([("right", "xlsx", self.right, SHORT)] + [(name, "xlsx", self.faulty(name), SHORT) for name in faults])
        self.assertEqual(said["right"], "passes")
        for name, (_plant, reason) in faults.items():
            with self.subTest(fault=name):
                self.assertIn(reason, said[name].replace('\\"', '"'))

    def test_a_right_workbook_with_wrapped_words_passes(self):
        self.assertEqual(self.check([("long", "xlsx", self.long, LONG)]), {"long": "passes"})

    @NEEDS_LIBREOFFICE
    def test_a_right_pdf_with_wrapped_words_passes(self):
        printed = self.folder / "long.pdf"
        self.assertEqual(quote.export_layout_pdf(self.long, printed), "libreoffice_exported")
        self.assertEqual(self.check([("long", "pdf", printed, LONG)]), {"long": "passes"})

    @NEEDS_LIBREOFFICE
    def test_a_fault_that_shows_in_print_is_seen_in_the_pdf(self):
        files = []
        for name in PRINTED_FAULTS:
            printed = (workbook := self.faulty(name)).with_suffix(".pdf")
            self.assertEqual(quote.export_layout_pdf(workbook, printed), "libreoffice_exported")
            files.append((name, "pdf", printed, SHORT))
        said = self.check(files)
        for name, reason in PRINTED_FAULTS.items():
            with self.subTest(fault=name):
                self.assertIn(reason, said[name])

    @NEEDS_LIBREOFFICE
    def test_a_logo_in_a_templates_first_row_leaves_nothing_on_the_page_before(self):
        # A logo right at the top of page 2 prints its first line of dots at the foot of page 1, in LibreOffice and in Excel.
        import pypdfium2
        from PIL import ImageChops

        pages = {}
        for repeat in (True, False):
            template = quote_template.load_standard_quote_template()
            [block] = [block for block in template["blocks"] if block["type"] == "logo"]
            block["row"], block["logo"]["repeat"] = 1, repeat
            write_quote(workbook := self.folder / f"first-row-{repeat}.xlsx", SHORT, template)
            self.assertEqual(quote.export_layout_pdf(workbook, printed := workbook.with_suffix(".pdf")), "libreoffice_exported")
            document = pypdfium2.PdfDocument(printed)
            self.addCleanup(document.close)
            pages[repeat] = [page.render(scale=4).to_pil().convert("RGB") for page in document]
        marks = [ImageChops.difference(*both).getbbox() for both in zip(pages[True], pages[False], strict=True)]
        self.assertIsNone(marks[0], f"page 2's logo left a mark on page 1, which is {pages[True][0].size}")
        self.assertIsNotNone(marks[1], "page 2 does not show the logo")

    def test_a_pdf_holds_nothing_outside_its_printed_words(self):
        import pypdfium2

        printer = "/Creator(Calc)/Producer(LibreOffice 24.2)/Author(Swooshz Quote Generator)/CreationDate(D:20260302101500+08'00')"
        for fault, content, extras in (
            ("none", small_pdf(printer), []),
            ("property", small_pdf(f"/Title({COST})"), ["property Title: " + COST]),
            ("bookmark", small_pdf(outline="/Outlines 5 0 R"), ["bookmark: " + COST]),
            ("note", small_pdf(page=f"/Annots[<</Type/Annot/Subtype/Text/Rect[1 1 9 9]/Contents({COST})>>]"), ["a note or link on a page"]),
        ):
            with self.subTest(fault=fault):
                document = pypdfium2.PdfDocument(content)
                self.addCleanup(document.close)
                self.assertEqual(reader.pdf_extras(document), extras)
        with self.subTest(fault="attached file"):
            document = pypdfium2.PdfDocument(small_pdf())
            self.addCleanup(document.close)
            document.new_attachment("costs.txt").set_data(COST.encode())
            self.assertEqual(reader.pdf_extras(document), ["attached file: costs.txt"])

    def test_a_saved_included_line_holds_no_price(self):
        def saved(**more):
            return {
                "draft_state": {"outputRows": [
                    {"section": FLOORS, "description": "Synthetic carpet tile", "quantity": 40.5, "unit": "sqm", "price_mode": "Priced",
                     "effective_unit_price": 14.4, "amount": 583.2},
                    {"section": FLOORS, "description": "Synthetic vinyl floor", "quantity": "8", "unit": "sqm", "price_mode": "Included", "amount": 0} | more]},
                "commercials": {"subtotal": 583.2, "tax_amount": 52.49, "grand_total": 635.69},
                "exports": {"xlsx": {"sha256": hashlib.sha256(b"").hexdigest(), "stale": False}},
            }
        wanted = {"rows": SHORT["rows"][:2], "subtotal": "583.20", "tax": "52.49", "total": "635.69"}
        answers = {"right": saved(), "amount": saved(amount=83.2), "unit price": saved(effective_unit_price=10.4)}
        said = self.check(saved=[{"name": name, "quote": answer, "expected": wanted} for name, answer in answers.items()])
        self.assertEqual(said.pop("right"), "passes")
        for name, answer in said.items():
            with self.subTest(fault=name):
                self.assertIn("the saved quote does not hold the expected rows and prices", answer)


if __name__ == "__main__":
    unittest.main()
