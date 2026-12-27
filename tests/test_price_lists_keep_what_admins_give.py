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

    # A sheet the AI reads. The stand-in answers with each row's item and remarks as (description, remarks, row); some rows
    # name no position, as the AI may.
    def ai_reads(self, rows, answers, filename="synthetic.xlsx", mime=XLSX, raw=None):
        result, ai = preview_file(filename, mime, raw or workbook(rows), [
            {"section": "Works", "description": description, "unit_hint": "nos", "internal_cost": 20, "markup_multiplier": 2,
             "remarks": remarks, "source_row_index": at} for description, remarks, at in answers])
        ai.assert_called_once()
        return [words(item) for item in result["items"]]

    def test_a_remark_in_a_sheet_the_ai_reads_stays_a_remark(self):
        rebate, service = "Our price excluding the supplier rebate", "Our price excluding delivery service of supplier A"
        priced = [["Carpet", "sqm", "20", "2", rebate], ["Cable service", "m", "20", "2", service]]
        both = [("Carpet", [rebate]), ("Cable service", [service])]
        for column in ("Remarks", "Supplier details", "Item cost info", "Comments"):
            rows = [["Item", "Unit", "Cost", "Markup", column], *priced]
            with self.subTest(column=column):
                self.assertEqual(self.ai_reads(rows, [(*both[0], 2), (*both[1], 3)]), both)
            with self.subTest(column=column, by="csv"):
                raw = "\n".join(",".join(row) for row in rows).encode("utf-8")
                self.assertEqual(self.ai_reads([], [(*both[0], 1), (*both[1], 2)], "synthetic.csv", "text/csv", raw), both)
        with self.subTest("no header row"):
            self.assertEqual(self.ai_reads(priced, [(*both[0], 1), (*both[1], 2)]), both)
        for at in (2, None):
            with self.subTest("the item's own cell says the same", at=at):
                self.assertEqual(self.ai_reads([["Item", "Cost", "Comments"], [f"Rigging point. {CONDITION}", "20", CONDITION]],
                                               [("Rigging point", [CONDITION], at)]), [("Rigging point", [CONDITION])])
            with self.subTest("the remark names the item", at=at):
                self.assertEqual(self.ai_reads([["Comments", "Item", "Cost"], [f"Carpet; {rebate}", "Carpet", "20"]],
                                               [("Carpet", [rebate], at)]), [("Carpet", [rebate])])
        # The AI may name the wrong row: here the first of two items with the same name, whose own cell says those words.
        with self.subTest("another row of the same item says it in its own cell"):
            rows = [["Item", "Cost", "Comments"], [f"Rigging point. {CONDITION}", "20", ""], ["Rigging point", "30", CONDITION]]
            self.assertEqual(self.ai_reads(rows, [("Rigging point", ["Black"], 2), ("Rigging point", [CONDITION], 2)])[1], ("Rigging point", [CONDITION]))

    def test_a_condition_in_the_items_own_cell_is_given_back_to_it(self):
        whole = f"Rigging point; {CONDITION}"
        for heading in ("Description", "Works"):
            for title in ([], [["Synthetic price list", "2027"]]):
                for at in (2 + len(title), None):
                    with self.subTest(heading=heading, title=bool(title), at=at):
                        rows = [*title, [heading, "Unit", "Cost", "Remarks"], [f"Rigging point. {CONDITION}", "m", "20", "Black"], ["Truss", "m", "20", "Grey"]]
                        self.assertEqual(self.ai_reads(rows, [("Rigging point", ["Black", CONDITION], at), ("Truss", ["Grey"], None)]),
                                         [(whole, ["Black"]), ("Truss", ["Grey"])])
        # What a column of its own holds is not guessed: there the words stay where the AI put them, inside.
        with self.subTest("in a column of its own"):
            self.assertEqual(self.ai_reads([["Item", "Details", "Cost"], ["Rigging point", CONDITION, "20"]],
                                           [("Rigging point", [CONDITION], 2)]), [("Rigging point", [CONDITION])])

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
            self.assertEqual(self.ai_reads([], [("Arm light", [MARGIN], None)], "synthetic.md", "text/markdown", raw), [("Arm light", [MARGIN])])
        for filename, mime in (("synthetic.pdf", "application/pdf"), ("synthetic.png", "image/png")):
            with self.subTest(filename):
                result, ai = preview_file(filename, mime, b"synthetic")
                ai.assert_not_called()
                self.assertEqual((result["items"], result["errors"]), ([], ["Upload a .xlsx, .csv, or .md pricing reference file."]))


if __name__ == "__main__":
    unittest.main()
