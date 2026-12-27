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

    def test_a_workbook_the_ai_reads_keeps_each_note_in_its_column(self):
        # The AI gets a workbook's cells by column letter; what a column holds is in the sheet's own header row.
        for header, cells, expected in (
            (["Item", "Cost", "Remarks"], ["Arm light", "20", MARGIN], ("Arm light", [MARGIN])),
            (["Item", "Cost", "Comments"], ["Arm light", "20", MARGIN], ("Arm light", [MARGIN])),
            (["Cost", "Item", "Supplier notes"], ["20", "Arm light", MARGIN], ("Arm light", [MARGIN])),
            (["Cost", "Description", "Remarks"], ["20", f"Arm light. {MARGIN}", "Warm white"], (f"Arm light; {MARGIN}", [])),
        ):
            for title in ([], [["Synthetic price list", "2027"]]):
                with self.subTest(header=header, title=bool(title)):
                    raw = workbook([*title, header, cells])
                    result, ai = preview_file("synthetic.xlsx", XLSX, raw, [{"section": "Lighting", "description": "Arm light", "unit_hint": "nos",
                        "internal_cost": 20, "markup_multiplier": 2, "remarks": [MARGIN], "source_row_index": 2 + len(title)}])
                    ai.assert_called_once()
                    self.assertEqual(words(result["items"][0]), expected)


if __name__ == "__main__":
    unittest.main()
