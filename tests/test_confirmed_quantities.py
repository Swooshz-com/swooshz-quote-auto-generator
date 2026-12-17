"""Confirmed quantities: what staff set on a line is what the quote bills (tests/fixtures/confirmed-quantity-cases.json).

The browser walk of the shared cases is tests/test_confirmed_quantities_browser.py. Here the server's and the page's
own row readers give the same answer for each reading, and the same rows reach the final brief and a real workbook at
that size. Synthetic data only, no network and no paid calls."""
import copy
import csv
import json
import tempfile
import unittest
from pathlib import Path

from tests import test_generate_quote_blank_tax as workbook_reader
from tests import test_webapp as existing
from tests.test_billable_row_size import run_harness

webapp = existing.webapp
TABLE = json.loads((existing.ROOT / "tests/fixtures/confirmed-quantity-cases.json").read_text(encoding="utf-8"))


def size_of(row):
    quantity = webapp.parse_float_or_none(row["quantity"])
    return {"description": row["description"], "quantity": quantity, "unit": row["unit"]}


class ConfirmedQuantityReadersTest(unittest.TestCase):
    def setUp(self):
        helper = existing.WebappServerTest("test_local_mutable_storage_defaults_stay_inside_repo")
        helper.setUp()
        self.addCleanup(helper.doCleanups)

    def test_the_page_and_the_server_read_every_row_the_same_way(self):
        rows = [reading["row"] for reading in TABLE["readings"]]
        page = run_harness(self, {"output_rows": [], "lines": [], "summaries": [], "row_readings": rows})["row_readings"]
        for reading, from_page in zip(TABLE["readings"], page, strict=True):
            with self.subTest(reader="page", case=reading["why"]):
                self.assertEqual(size_of(from_page), reading["reads"])
            with self.subTest(reader="server", case=reading["why"]):
                self.assertEqual(size_of(webapp.normalize_owned_line_item(copy.deepcopy(reading["row"]))), reading["reads"])

    def test_a_quote_basis_line_is_read_the_same_way_on_both_sides(self):
        lines = [{"id": "l1", "tag": "Include", "text": reading["row"]["description"], "quantity": reading["row"]["quantity"],
                  "unit": reading["row"]["unit"]} for reading in TABLE["readings"] if set(reading["row"]) == {"description", "quantity", "unit"}]
        wanted = [reading["reads"] for reading in TABLE["readings"] if set(reading["row"]) == {"description", "quantity", "unit"}]
        page = run_harness(self, {"output_rows": [], "lines": [], "summaries": [], "read_lines": lines})["read_lines"]
        for line, reads, from_page in zip(lines, wanted, page, strict=True):
            [from_server] = webapp.normalize_basis_lines(copy.deepcopy(line))
            for reader, read in (("page", from_page), ("server", from_server)):
                with self.subTest(reader=reader, line=line):
                    self.assertEqual((read["text"], webapp.parse_float_or_none(read["quantity"]), read.get("unit") or ""),
                                     (reads["description"], reads["quantity"], reads["unit"]))

    def test_the_workbook_bills_the_size_staff_set(self):
        # As the page sends them: its Output rows with their unit locked and a price staff typed.
        rows = [({**reading["row"], "section": "Synthetic Rentals", "pricing_keyword": "", "price_mode": "Priced",
                  "unit_price_override": "10", "output_unit_locked": True, "source_basis_line_id": f"cq-{index}"}, reading["reads"])
                for index, reading in enumerate(TABLE["readings"])
                if set(reading["row"]) == {"description", "quantity", "unit"} and reading["reads"]["unit"]]
        payload = existing.valid_payload()
        payload["line_items"] = [row for row, _reads in rows]
        with tempfile.TemporaryDirectory() as folder:
            result = webapp.run_quote_job(payload, output_root=Path(folder) / "out", tmp_root=Path(folder) / "tmp")
            self.assertEqual(result["status"], "completed", result)
            output = Path(result["output_dir"])
            with (output / "pricing_matches.csv").open(encoding="utf-8-sig", newline="") as matches:
                billed = {row["source_basis_line_id"]: row for row in csv.DictReader(matches)}
            texts, _formulas = workbook_reader.sheet_texts_and_formulas(output / "quotation.xlsx")
        for row, reads in rows:
            with self.subTest(row=row["description"], quantity=row["quantity"], unit=row["unit"]):
                found = billed[row["source_basis_line_id"]]
                shown = f"{reads['quantity']:g} {reads['unit']}"
                self.assertEqual((found["description"], found["quantity"], float(found["amount"])),
                                 (reads["description"], shown, reads["quantity"] * 10))
                self.assertIn(reads["description"], texts)
                self.assertIn(shown, texts)


if __name__ == "__main__":
    unittest.main()
