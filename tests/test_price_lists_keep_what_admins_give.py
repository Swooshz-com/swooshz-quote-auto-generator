"""A price list keeps what the admin gave, on import and on Save Changes (#443): a remark stays a remark, whatever it says,
and never joins the customer's wording; a condition in the description column stays there. Synthetic data only; the AI
answer is a fake."""
import io
import unittest
import zipfile

from tests import test_webapp as fixtures
from tests.test_pricing_import_rows import preview, preview_file

webapp = fixtures.webapp
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
COLUMNS = "section,description,unit_hint,internal_cost,markup_multiplier,remarks\n"
CONDITION = "Prices are not inclusive of truss"
MARGIN = "Prices exclude our 20% margin"
REMARKS = ["Our price excluding ABC supplier 15% rebate", MARGIN, "price not inclusive of supplier XYZ delivery SGD 12", CONDITION, "Supplier ABC only"]


def words(item):
    return item["description"], item["remarks"]


def saved(**row):
    """The row as Save Changes stores it."""
    item = {"id": "row-1", "section": "Lighting", "description": "Arm light", "unit_hint": "nos", "internal_cost": 20, "markup_multiplier": 2, **row}
    return webapp.normalize_pricing_reference_payload({"id": "synthetic", "label": "Synthetic", "items": [item]})["items"][0]


def workbook(rows):
    """An .xlsx with one sheet of these rows: the app's own template with its first sheet replaced and the others left out."""
    made = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(webapp.generated_pricing_reference_template_xlsx_bytes())) as template, zipfile.ZipFile(made, "w") as zf:
        for name in template.namelist():
            if name == "xl/worksheets/sheet1.xml":
                zf.writestr(name, webapp.pricing_reference_template_sheet_xml(rows))
            elif not name.startswith("xl/worksheets/"):
                zf.writestr(name, template.read(name))
    return made.getvalue()


class RemarksStayInternalTest(unittest.TestCase):
    def test_a_remark_stays_a_remark_on_import_and_on_save(self):
        for remark in REMARKS:
            with self.subTest(remark=remark, by="import"):
                result, ai = preview(COLUMNS + f"Lighting,Arm light,nos,20,2,{remark}\n")
                ai.assert_not_called()
                self.assertEqual(words(result["items"][0]), ("Arm light", [remark]))
            for given in (remark, [remark], f"Warm white; {remark}"):
                with self.subTest(remark=given, by="save"):
                    self.assertEqual(words(saved(remarks=given)), ("Arm light", ["Warm white", remark] if "Warm" in given else [remark]))

    def test_a_remark_on_a_row_of_its_own_stays_a_remark(self):
        result, _ = preview(COLUMNS + f"Lighting,Arm light,nos,20,2,Warm white\n,,,,,{MARGIN}\n")
        self.assertEqual(words(result["items"][0]), ("Arm light", ["Warm white", MARGIN]))

    def test_a_condition_in_the_description_stays_there(self):
        whole = f"Rigging point; {CONDITION}"
        self.assertEqual(words(saved(description=whole, remarks="RIGGING POINT")), (whole, ["RIGGING POINT"]))
        for name, rows in {"in the item's own cell": f"Rigging,{whole},nos,300,1.5,RIGGING POINT\n",
                           "in a row of its own": f"Rigging,Rigging point,nos,300,1.5,RIGGING POINT\n,{CONDITION},,,,\n"}.items():
            with self.subTest(name):
                result, _ = preview(COLUMNS + rows)
                self.assertEqual(words(result["items"][0]), (whole, ["RIGGING POINT"]))

    def test_a_section_numbered_workbook_keeps_each_note_in_its_column(self):
        def row(description="", remark="", section="", cost="", markup=""):
            cells = [""] * 13
            cells[webapp.SECTIONED_WORKBOOK_COL_SECTION_NO], cells[webapp.SECTIONED_WORKBOOK_COL_DESCRIPTION] = section, description
            cells[webapp.SECTIONED_WORKBOOK_COL_COST], cells[webapp.SECTIONED_WORKBOOK_COL_MARKUP] = cost, markup
            cells[webapp.SECTIONED_WORKBOOK_COL_REMARKS] = remark
            return cells
        raw = workbook([row("Rigging", section="1"),
                        row("nos. rigging point", "RIGGING POINT", cost="300", markup="1.5"), row(f"\u2022 {CONDITION}"),
                        row("nos. arm light", REMARKS[0], cost="20", markup="2"), row("\u2022 Ask for the long arm", MARGIN)])
        point, light = webapp.sectioned_pricing_reference_rows_from_xlsx_bytes(raw)
        self.assertEqual(words(point), (f"nos. rigging point; {CONDITION}", ["RIGGING POINT"]))
        self.assertEqual(words(light), ("nos. arm light", [REMARKS[0], "\u2022 Ask for the long arm", MARGIN]))

    # A file the AI reads. The stand-in answers with each item as (description, remarks, row); some name no row, as the AI may.
    def ai_reads(self, raw, answers, filename="synthetic.xlsx", mime=XLSX):
        result, ai = preview_file(filename, mime, raw, [
            {"section": "Works", "description": description, "unit_hint": "nos", "internal_cost": 20, "markup_multiplier": 2,
             "remarks": remarks, "source_row_index": at} for description, remarks, at in answers])
        ai.assert_called_once()
        return [words(item) for item in result["items"]]

    def test_what_the_ai_answers_as_a_remark_stays_a_remark(self):
        rebate, service, margin = "Our price excluding the supplier rebate", "Our price excluding delivery service of supplier A", "Item price excluding our 20% margin"
        named, own = f"Carpet from supplier A. {rebate}", f"Rigging point. {CONDITION}"
        head = ["Item", "Unit", "Cost", "Markup"]
        carpet, cable = ["Carpet", "sqm", "20", "2"], ["Cable service", "m", "20", "2"]
        sheets = {
            # The item's row shows its name; the remark stands in a column of its own, whatever that is called.
            "headed Remarks": ([[*head, "Remarks"], [*carpet, rebate]], [("Carpet", [rebate], 2)]),
            "headed Supplier details": ([[*head, "Supplier details"], [*carpet, rebate]], [("Carpet", [rebate], 2)]),
            "headed Item cost info": ([[*head, "Item cost info"], [*carpet, rebate]], [("Carpet", [rebate], 2)]),
            "headed Comments": ([[*head, "Comments"], ["Skirting", "m", "20", "2", service]], [("Skirting", [service], 2)]),
            "headed Comments, another unit": ([[*head, "Comments"], ["Skirting", "m run", "20", "2", service]], [("Skirting", [service], 2)]),
            "item and remark share a word": ([[*head, "Comments"], ["Cleaning service", "day", "20", "2", service]], [("Cleaning service", [service], 2)]),
            "item and remark share a heading's word": ([[*head, "Remarks"], ["Display item stand", "m", "20", "2", margin]], [("Display item stand", [margin], 2)]),
            "two items": ([[*head, "Remarks"], [*carpet, rebate], [*cable, service]], [("Carpet", [rebate], 2), ("Cable service", [service], 3)]),
            "no header row": ([[*carpet, rebate]], [("Carpet", [rebate], 1)]),
            "no header row, two items": ([[*carpet, service], [*cable, service]], [("Carpet", [service], 1), ("Cable service", [service], 2)]),
            "remarks first": ([["Remarks", "Item", "Cost"], [rebate, "Carpet", "20"]], [("Carpet", [rebate], 2)]),
            "two header rows": ([["Item", "", "Price", "", "Remarks"], ["", "Unit", "Cost", "Markup", ""], [*carpet, rebate]], [("Carpet", [rebate], 3)]),
            "two header rows share the headings": ([["Item", "Price", "Price", ""], ["", "Cost", "Markup", "Remarks"], ["Carpet", "20", "2", rebate]], [("Carpet", [rebate], 3)]),
            "a title over the list": ([["Item price list, remarks and notes"], ["Item", "Cost", "Remarks"], ["Carpet", "20", rebate]], [("Carpet", [rebate], 3)]),
            "the remark names the item": ([["Remarks", "Item", "Cost"], [f"Carpet; {rebate}", "Carpet", "20"]], [("Carpet", [rebate], None)]),
            "the item is named in the remark only": ([[f"Carpet price; {rebate}", "Needle punch, grey", "20"]], [("Carpet", [rebate], 1)]),
            # The item's row does not show the name the AI gives, and the remark does.
            "item cell merged over two rows": ([[*head, "Remarks"], [*carpet, ""], ["", "nos", "30", "2", named]],
                                               [("Carpet", [], 2), ("Carpet", ["Carpet from supplier A", rebate], 3)]),
            "remark goes on in the next row": ([[*head, "Remarks"], [*carpet, "Needle punch"], ["", "", "", "", named]],
                                               [("Carpet", ["Needle punch", "Carpet from supplier A", rebate], 2)]),
            "name made of two columns": ([["Item", "Colour", "Cost", "Remarks"], ["Carpet", "Blue", "20", f"Carpet Blue: supplier A. {rebate}"]],
                                         [("Carpet Blue", ["Supplier A", rebate], 2)]),
            "name the AI corrected": ([[*head, "Remarks"], ["Carpt", "sqm", "20", "2", f"Carpet; {rebate}"]], [("Carpet", [rebate], 2)]),
            # The item's own condition: only the admin can tell it from a remark, and moves it in Review Rows.
            "own condition answered as a remark": ([["Item", "Cost", "Remarks"], [own, "20", "Black"]], [("Rigging point", ["Black", CONDITION], 2)]),
            "own condition, heading not known": ([["Works", "Cost", "Remarks"], [own, "20", "Black"]], [("Rigging point", ["Black", CONDITION], 2)]),
            "own condition, no remarks column": ([["Works", "Unit", "Cost"], [own, "m", "20"]], [("Rigging point", [CONDITION], None)]),
            "own condition left in the description": ([["Item", "Cost", "Remarks"], [own, "20", "Black"]], [(f"Rigging point; {CONDITION}", ["Black"], 2)]),
        }
        files = {name: (workbook(rows), answers) for name, (rows, answers) in sheets.items()}
        files["a second sheet of notes"] = (fixtures.xlsx_with_sheet_rows([[head, carpet], [["Internal notes"], [f"Carpet: {rebate}"]]]), [("Carpet", [rebate], 2)])
        for name, (raw, answers) in files.items():
            with self.subTest(name):
                self.assertEqual(self.ai_reads(raw, answers), [(description, remarks) for description, remarks, _ in answers])
        for name in ("two items", "remark goes on in the next row"):
            rows, answers = sheets[name]
            with self.subTest(name, by="csv"):
                raw = "\n".join(",".join(row) for row in rows).encode("utf-8")
                self.assertEqual(self.ai_reads(raw, answers, "synthetic.csv", "text/csv"), [(description, remarks) for description, remarks, _ in answers])

    def test_the_other_ways_in_keep_a_remark(self):
        row = {"section": "Lighting", "description": "Arm light", "unit_hint": "nos", "internal_cost": 20, "markup_multiplier": 2, "remarks": REMARKS}
        with self.subTest("the app's own workbook"):
            columns = list(webapp.PRICING_REFERENCE_TEMPLATE_COLUMNS)
            result, ai = preview_file("synthetic.xlsx", XLSX, workbook([columns, [str({**row, "remarks": "; ".join(REMARKS)}.get(name, "")) for name in columns]]))
            ai.assert_not_called()
            self.assertEqual(words(result["items"][0]), ("Arm light", REMARKS))
        with self.subTest("an export imported again"):
            result, ai = preview_file("synthetic.xlsx", XLSX, workbook(webapp.pricing_reference_export_rows([saved(remarks=REMARKS)])))
            ai.assert_not_called()
            self.assertEqual(words(result["items"][0]), ("Arm light", REMARKS))
        with self.subTest("Markdown the AI reads"):
            raw = f"| Item | Cost | Comments |\n| Arm light | 20 | {MARGIN} |".encode("utf-8")
            self.assertEqual(self.ai_reads(raw, [("Arm light", [MARGIN], None)], "synthetic.md", "text/markdown"), [("Arm light", [MARGIN])])
        for filename, mime in (("synthetic.pdf", "application/pdf"), ("synthetic.png", "image/png")):
            with self.subTest(filename):
                result, ai = preview_file(filename, mime, b"synthetic")
                ai.assert_not_called()
                self.assertEqual((result["items"], result["errors"]), ([], ["Upload a .xlsx, .csv, or .md pricing reference file."]))


if __name__ == "__main__":
    unittest.main()
