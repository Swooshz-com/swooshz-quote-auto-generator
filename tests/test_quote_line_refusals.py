"""A quote row the Excel cannot hold is a refusal staff can correct, naming the row; never a failed Excel (#250).

The real generator lays out the real Standard template. Synthetic rows, no paid AI."""
import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_webapp as fixtures
from tests.test_quote_template_render import STANDARD_RAW, qt, quote, render, synthetic_brief, synthetic_lines
from scripts import quote_line_refusal
from webapp import server
from webapp.error_codes import coded_answer

CARPET = "sqm synthetic carpet tile"
TALL = " ".join(["synthetic wording"] * 900)
REFERENCE = r"ERR-[0-9A-F]{8}"


def carpet_payload(*rows):
    payload = fixtures.valid_payload()
    payload["line_items"] = [{"section": "Synthetic Floors", "quantity": 1, "unit": "sqm", "description": CARPET,
                              "pricing_keyword": "synthetic-floors-synthetic-carpet-tile",
                              "source_basis_line_id": f"carpet-{number}", **row} for number, row in enumerate(rows)]
    return fixtures.with_server_analysis_seal(payload)


class RefusedRowTest(unittest.TestCase):
    def setUp(self):
        workspace = fixtures.WebappServerTest(methodName="runTest")
        workspace.setUp()
        self.addCleanup(workspace.doCleanups)
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.logged = []
        self.enterContext(mock.patch.object(server, "write_local_log",
                                            side_effect=lambda event, details=None, *a, **k: self.logged.append((event, details))))

    def run_job(self, payload):
        return server.run_quote_job(payload, output_root=self.folder / "out", tmp_root=self.folder / "tmp")

    def assert_refused(self, answer, words):
        self.assertEqual(answer["status"], "blocked", answer)
        self.assertRegex(answer["error_reference"], rf"^{REFERENCE}$")
        self.assertEqual(answer["errors"], [f"{words} Reference: {answer['error_reference']}."])
        self.assertEqual(coded_answer(answer)["error_code"], "NEEDS_INPUT")
        self.assertFalse(answer.get("files"))
        event, details = next(entry for entry in self.logged if (entry[1] or {}).get("error_reference") == answer["error_reference"])
        self.assertEqual((event, details["failure_kind"]), ("generate_failed", "quote_line_does_not_fit"))
        self.assertNotIn("synthetic", json.dumps(details).lower())  # The log never holds the row's own words.

    def test_a_quantity_with_too_many_decimals_names_the_row_and_the_way_out(self):
        self.assert_refused(self.run_job(carpet_payload({}, {"quantity": 1234.567})),
            f'Row 2 ("{CARPET}"): the quantity 1234.567 is too long for the Excel\'s quantity column. '
            "Shorten it, for example to 1234.57, then try again.")

    def test_the_row_has_the_number_it_is_shown_at(self):
        payload = carpet_payload({}, {"quantity": 1234.567}, {})
        for places, number in (([3, 1, 2], 1), ([1, 3, 2], 3), (None, 2), ([1, 3], 2), (["1", "3", "2"], 2), ([True, 3, 2], 2)):
            with self.subTest(places=places):
                self.assert_refused(self.run_job({**payload, "line_item_places": places}),
                    f'Row {number} ("{CARPET}"): the quantity 1234.567 is too long for the Excel\'s quantity column. '
                    "Shorten it, for example to 1234.57, then try again.")

    def test_a_whole_quantity_that_is_too_long_offers_no_rounding(self):
        self.assert_refused(self.run_job(carpet_payload({"quantity": 123456789})),
            f'Row 1 ("{CARPET}"): the quantity 123456789 is too long for the Excel\'s quantity column. '
            "Use a larger unit with a smaller quantity, type the price again if it was cleared, then try again.")

    def test_a_row_too_tall_for_a_page_names_the_row(self):
        # The row is the first of its section, whose heading must stay with it.
        words = "the description or unit is too long to fit on one page of the Excel. Shorten it, type the price again if it was cleared, then try again."
        answer = self.run_job(carpet_payload({}, {"description": TALL, "section": "Synthetic Tall Section"}))
        self.assertRegex(answer["errors"][0], r'^Row 2 \("synthetic wording .{0,60}\.\.\."\): ')
        self.assert_refused(answer, answer["errors"][0].split("): ")[0] + f"): {words}")

    def test_client_lines_that_fill_the_first_page_say_what_to_shorten(self):
        """It used to make an Excel with the first four address lines only."""
        payload = carpet_payload({})
        lines = [f"Address line {number}" for number in range(60)]
        payload["client"]["address"] = "\n".join(lines)
        payload["rich_text"]["clientAddress"] = "".join(f"<div>{line}</div>" for line in lines)  # the page sends both
        self.assert_refused(self.run_job(payload),
            "The client's name, address and attention lines and the Quotation Title fill the first page of the Excel. "
            "Shorten them on Customer, then try again.")

    def test_rows_that_share_an_id_are_named_by_their_words_only(self):
        payload = carpet_payload({"quantity": 1234.567})
        rows = [{"diagnostic_row_id": "row-0", "source_basis_line_id": "", "quantity": 1234.567, "description": CARPET}]
        quote_line_refusal.QuoteLineRefusal("", reason="quantity_too_long", row_id="row-0", decimals=2).write(self.folder)
        self.assertTrue(server.refused_quote_line_message(self.folder, payload, rows).startswith(f'Row "{CARPET}": the quantity 1234.567 '))

    def test_the_longest_quantity_that_fits_still_makes_the_excel(self):
        answer = self.run_job(carpet_payload({"quantity": 1234.56}))
        self.assertEqual(answer["status"], "completed", answer)

    def test_the_run_record_says_the_generator_ran_and_what_it_was_handed(self):
        with mock.patch.object(server, "begin_generation_forensics", return_value=""), \
             mock.patch.object(server, "finish_generation_forensics", side_effect=lambda run, result, *a, **k: result) as finish:
            answer = self.run_job(carpet_payload({"quantity": 1234.567}))
        self.assertEqual(answer["status"], "blocked", answer)
        self.assertEqual(finish.call_args.kwargs["error_category"], "quote_line_does_not_fit")
        manifest = finish.call_args.kwargs["canonical_manifest"]
        self.assertEqual((manifest["generator_executed"], manifest["return_code"], manifest["terminal_status"], manifest["lifecycle_stage"]),
                         (True, quote_line_refusal.EXIT_CODE, "blocked", "generator_output"))
        self.assertEqual(set(manifest["input_binding"]) >= {"profile", "pricing_reference", "quote_template"}, True)
        self.assertNotIn("synthetic carpet", json.dumps(manifest))

    def test_a_refusal_the_server_cannot_trust_stays_a_general_failure(self):
        good = {"reason": "quantity_too_long", "row": "row-0", "decimals": 2}
        for name, text in {
            "no file": None, "not JSON": "{", "not an object": "[]", "an unknown reason": json.dumps({**good, "reason": CARPET}),
            "a row the quote does not have": json.dumps({**good, "row": "row-7"}), "a row that is not text": json.dumps({**good, "row": ["row-0"]}),
            "a reason that is not text": json.dumps({**good, "reason": {}}),
        }.items():
            def generator(command, **_kwargs):
                if text is not None:
                    Path(command[command.index("--out") + 1], quote_line_refusal.FILENAME).write_text(text, encoding="utf-8")
                return subprocess.CompletedProcess(command, quote_line_refusal.EXIT_CODE, "", "synthetic detail")
            with self.subTest(name), mock.patch.object(server.subprocess, "run", side_effect=generator):
                answer = self.run_job(carpet_payload({"quantity": 1234.567}))
                self.assertEqual((answer["status"], answer["errors"]),
                                 ("failed", server.generic_referenced_errors(answer["error_reference"])))

    def test_the_quote_service_still_sees_a_failed_render(self):
        payload = carpet_payload({"quantity": 1234.567})
        for name in ("tmp", "out"):
            (self.folder / name).mkdir()
        rendered = server.render_quote_files(payload, job_id="job-synthetic-service", job_tmp=self.folder / "tmp",
                                             output_dir=self.folder / "out", private_result=True)
        self.assertEqual(rendered.result, {"status": "failed"})


class RendererRefusalTest(unittest.TestCase):
    def test_the_template_preview_keeps_its_own_words_for_a_tall_row(self):
        lines = synthetic_lines(1, description=TALL)
        with self.assertRaises(qt.QuoteTemplateError) as caught:
            render(copy.deepcopy(STANDARD_RAW), synthetic_brief(), lines)
        self.assertEqual(str(caught.exception), "page.page_rows: a line item is taller than a later page at these settings; "
                         "shorten its description or raise page_rows")

    def test_the_example_quantity_is_one_the_column_holds(self):
        for quantity, decimals in ((1234.567, 2), (0.123456789, 2), (123456.75, 0), (123456789.5, None)):
            lines = synthetic_lines(1)
            lines[0].quantity, lines[0].diagnostic_row_id = quantity, "row-0"
            with self.subTest(quantity), self.assertRaises(quote.QuoteLineRefusal) as caught:
                render(copy.deepcopy(STANDARD_RAW), synthetic_brief(), lines)
            self.assertEqual((caught.exception.reason, caught.exception.row_id, caught.exception.decimals),
                             ("quantity_too_long", "row-0", decimals))
            if decimals is not None:
                lines[0].quantity = round(quantity, decimals)
                render(copy.deepcopy(STANDARD_RAW), synthetic_brief(), lines)[0].cleanup()


if __name__ == "__main__":
    unittest.main()
