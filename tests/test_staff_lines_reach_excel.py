"""Every real item the AI writes reaches a staff quote's page, Output and Excel; what is no item does not (#446).

A canned AI reply goes through the real staff analysis and draft (`tests/quote_steps_support.py`), the page's own code
(`tests/standard_service_rows_harness.cjs`), the real price step and the real workbook generator. Only the network call
is replaced. All data is made up.
"""
import copy
import dataclasses
import io
import json
import subprocess
import unittest

from tests import quote_steps_support as sup
from tests import test_webapp as existing
from tests.gateway_test_support import FixtureHttpResponse, responses_envelope
from tests.test_libreoffice_workbook_values import workbook_cells
from tests.test_standard_service_rows import run_steps
from webapp import quote_steps

s = sup.s
STANDARD_ROWS = ("standard-project-management-fee", "standard-waste-disposal")
PLATFORM = ("Synthetic raised platform", 36, "sqm")


class StaffLinesReachExcelTest(unittest.TestCase):
    def setUp(self):
        self.world = self.enterContext(sup.composed_world())
        self.workbook = None
        self.world.fixture.generator.side_effect = self.generator

    def generator(self, command, **kwargs):
        done = sup.real_generator(command, **kwargs)
        [path] = sup.Path(command[command.index("--out") + 1]).glob("*.xlsx")
        self.workbook = path.read_bytes()
        return done

    def answered(self, lines, request, tag="Confirm", rows=()):
        """The request after a canned AI reply of these lines (id: words, quantity, unit), each with a row that says the
        same, or the words `rows` has for its id."""
        lines, rows = {**lines, "platform": PLATFORM}, dict(rows)
        body = {
            "project": {"booth_width": 6, "booth_depth": 6}, "analysis_findings": [],
            "quote_basis_sections": [{"id": "graphics", "title": "Graphics", "lines": [
                {"id": line_id, "tag": tag, "text": text, "confidence_pct": 90, "quantity": quantity, "unit": unit,
                 "pricing_keyword": None} for line_id, (text, quantity, unit) in lines.items()]}],
            "line_items": [
                {"source_basis_line_id": line_id, "section": "Graphics", "description": rows.get(line_id, text), "quantity": quantity,
                 "unit": unit, "pricing_keyword": "", "price_mode": "Priced", "display_price": None}
                for line_id, (text, quantity, unit) in lines.items()],
        }

        def answer(request):
            return FixtureHttpResponse(responses_envelope(json.loads(request.data)["model"], json.dumps(body)))
        with sup.real_provider_path(self.world, answer):
            quote = self.world.create(request).request_id
            self.world.runner.run_once()
        return self.world.request(quote)

    def estimate(self, lines, **reply):
        """The rows of an API estimate of these lines, by id."""
        record = self.answered(lines, self.world.straight(), **reply)
        return {row["source_basis_line_id"]: row for row in record.json("priced_json")["line_items"]}

    def draft(self, lines, **reply):
        """The staff draft of these lines, as the server hands it to the page."""
        record = self.answered(lines, self.world.staff(), **reply)
        self.assertEqual(record.state, "awaiting_confirmation")
        basis = record.json("basis_json")
        payload = {**self.world.steps._payload(record), **quote_steps.confirmed_basis(basis),
                   "session_id": quote_steps.deferral_session_id(record)}
        auth = self.world.fixture.auth
        rows = s.project_deferred_pricing(copy.deepcopy(payload), copy.deepcopy(payload["line_items"]), auth, offer=True)
        identity = s.pricing_authority_reference_identity(s.exact_pricing_reference_authority(payload, auth_session=auth))
        reference = dict(zip(("source", "id", "digest", "currency"), identity, strict=True))
        return record, payload, {"quote_basis_sections": basis["quote_basis_sections"], "line_items": rows,
                                 "pricing_analysis_seal": {"reference": reference}}

    def page(self, draft, *steps):
        """The page's own code: this draft adopted as a new analysis, then these steps."""
        reference = draft["pricing_analysis_seal"]["reference"]
        value = {"steps": [{"adopt": draft}, *steps], "raw": True, "reference": {**reference, "digest_sha256": reference["digest"]}}
        # Popen: the fixture stands in for subprocess.run.
        process = subprocess.Popen([existing.require_node(self), "tests/standard_service_rows_harness.cjs"], cwd=existing.ROOT,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, error = process.communicate(json.dumps(value).encode(), timeout=60)
        self.assertEqual(process.returncode, 0, error.decode("utf-8", "replace")[-3000:])
        return json.loads(out)["steps"]

    def quote(self, lines, **reply):
        """These lines drafted, then ticked by staff as the page shows them, priced and exported: the ids the page shows,
        what it still asks for once each shown line is ticked, the priced rows by id and the Excel's lines."""
        record, payload, draft = self.draft(lines, **reply)
        shown = self.page(draft)[0]["shown"]
        ticked = self.page(draft, *({"tag": {"id": line_id, "tag": "Include"}} for line_id in shown))[-1]
        payload = {**payload, **ticked["raw"]}
        price_list = self.world.cores.price_list(payload, self.world.fixture.auth)
        pricing = self.world.cores.price(payload, self.world.fixture.auth)
        self.assertIsNone(pricing.blocked)
        priced = {"line_items": pricing.line_items, "quote_basis_sections": payload["quote_basis_sections"], "price_list": price_list}
        done = self.world.steps._export(dataclasses.replace(record, priced_json=json.dumps(priced)), ("xlsx",), None)
        self.assertIsNone(done.error_code)
        cells = {ref: text for ref, (text, _) in workbook_cells(self.workbook).items()}
        numbered = [ref[1:] for ref, text in cells.items() if ref[0] == "A" and cells.get("E" + ref[1:]) and text != "Pos."]
        printed = [tuple(cells.get(column + number) for column in "CBE") for number in numbered]
        return set(shown), ticked["undecided"], {row["source_basis_line_id"]: row for row in pricing.line_items}, printed

    def test_an_item_that_mentions_a_standard_service_reaches_the_excel(self):
        # Row 35: the page took each of these for its Project management or Waste disposal row and dropped it unsaid.
        lines = {"desk": ("Desk for the project management team, white", 3, "nos"),
                 "bin": ("[ Bin ] - waste disposal, steel", 2, "nos"),
                 "labour": ("Installation, dismantling and waste disposal", 1, "lot")}
        service = {"fee": ("[ Project management fee ] - lump sum", 1, "lot"), "waste": ("Disposal of waste at the venue", 1, "lot")}
        shown, undecided, rows, printed = self.quote({**lines, **service})
        self.assertEqual(shown, {*lines, "platform", *STANDARD_ROWS})
        self.assertEqual(undecided, [])
        self.assertEqual(set(rows), shown)
        self.assertEqual(printed, [
            ("Desk for the project management team, white", "3 nos", "Price to be discussed"),
            ("Bin - waste disposal, steel", "2 nos", "Price to be discussed"),
            ("Installation, dismantling and waste disposal", "1 lot", "Price to be discussed"),
            (PLATFORM[0], "36 sqm", "Price to be discussed"),
            ("Lump sum for project management", "1 nos", "Included"),
            ("Waste disposal / Recycling at production venue", "1 nos", "Included"),
        ])

    def test_a_floor_line_with_the_booth_s_size_in_it_reaches_the_excel(self):
        # Row 28: the page took these for the booth's size, showed them as text and never named them again.
        lines = {"carpet": ("Booth floor area 6m x 6m needle punch carpet", 36, "sqm"),
                 "raft": ("Floor area 36 sqm raised platform, grey laminate", 35, "sqm")}
        size = {"size": ("Booth floor area 6m x 6m", 1, "lot"), "stated": ("Booth size: 6m x 6m (36 sqm)", 1, "lot")}
        shown, undecided, rows, printed = self.quote({**lines, **size})
        self.assertEqual(shown, {*lines, "platform", *STANDARD_ROWS})
        self.assertEqual(undecided, [])
        self.assertEqual(set(rows), shown)
        self.assertEqual(printed[:2], [(text, f"{quantity} {unit}", "Price to be discussed") for text, quantity, unit in lines.values()])

    def test_a_small_item_with_a_size_or_an_image_of_the_floor_is_never_taken_for_the_booth(self):
        # #446 M1: "600mmW" was read as a size and a side on every line, and the 3 of "3D" as the booth's size.
        lines = {"exhibit": ("Exhibit stand, size 600mmW x 600mmD x 900mmH", 2, "nos"),
                 "side": ("Side stand 600mmW x 400mmD", 3, "nos"),
                 "small": ("Stand size 600mmW x 600mmD x 900mmH", 2, "nos"),
                 "renders": ("Floor area 3D render images", 2, "nos"),
                 "images": ("Floor area images, 2 sides", 2, "nos")}
        shown, undecided, rows, printed = self.quote(lines)
        self.assertEqual(shown, {*lines, "platform", *STANDARD_ROWS})
        self.assertEqual(undecided, [])
        self.assertEqual(set(rows), shown)
        self.assertEqual(printed[:5], [(text, f"{quantity} {unit}", "Price to be discussed") for text, quantity, unit in lines.values()])
        for tag in ("Custom", "Include", "Exclude"):
            with self.subTest(tag=tag):
                self.assertEqual(set(self.page(self.draft(lines, tag=tag)[2])[0]["shown"]), {*lines, "platform", *STANDARD_ROWS})
        with self.subTest("API estimate"):
            self.assertEqual({line_id: (row["quantity"], row["unit"]) for line_id, row in self.estimate(lines).items()},
                             {line_id: (quantity, unit) for line_id, (_, quantity, unit) in {**lines, "platform": PLATFORM}.items()})

    def test_an_item_only_its_row_names_is_not_taken_for_the_booth(self):
        # #446 L1: the line states the booth's size, and only the row the AI wrote for it says what is quoted.
        lines = {"floor": ("Floor area 36 sqm", 36, "sqm"), "size": ("Booth size 6m x 6m", 1, "lot")}
        reply = {"rows": {"floor": "Raised floor with vinyl", "size": "Booth size"}}
        with self.subTest("staff quote"):
            shown, undecided, rows, _ = self.quote(lines, **reply)
            self.assertEqual((shown, undecided), ({"floor", "platform", *STANDARD_ROWS}, []))
            self.assertEqual((rows["floor"]["quantity"], rows["floor"]["unit"]), (36, "sqm"))
        with self.subTest("API estimate"):
            self.assertEqual(set(self.estimate(lines, **reply)), {"floor", "platform"})

    def test_a_floor_line_with_no_quantity_does_not_stop_the_draft(self):
        # Row 28: the draft asked the AI for no size on such a line, then refused its whole reply.
        for words in ("Booth floor area 6m x 6m needle punch carpet", "Floor area 36 sqm cleaning before opening"):
            with self.subTest(words=words):
                _, _, draft = self.draft({"floor": (words, None, None)})
                [adopted] = self.page(draft)
                self.assertIn("floor", adopted["shown"])
                self.assertIn(f"Graphics: {words}", adopted["undecided"])

    def test_the_server_s_own_size_reminders_stay_booth_text_and_do_not_hold_back_confirm(self):
        # They carry no mark, no size and no id, so staff could not tick them.
        _, _, draft = self.draft({"sofa": ("Synthetic sofa", 2, "nos")})
        project = {"dimension_source": "default", "booth_size": "6m x 6m"}
        sections = s.quote_basis_sections_with_default_dimension_confirmation(draft["quote_basis_sections"], project)
        draft["quote_basis_sections"] = s.quote_basis_sections_with_dimension_notes(sections, [
            s.known_details_size_note("unclear", project),
            s.staff_booth_rescale_note({"staff_area_sqm": 93, "ai_area_sqm": 36, "resized_line_count": 1})])
        reminders = [line["text"] for section in draft["quote_basis_sections"] for line in section["lines"] if not line.get("id")]
        self.assertEqual(len(reminders), 3, reminders)
        shown = self.page(draft)[0]["shown"]
        self.assertEqual(set(shown), {"sofa", "platform", *STANDARD_ROWS})
        ticked = self.page(draft, *({"tag": {"id": line_id, "tag": "Include"}} for line_id in shown))[-1]
        self.assertEqual(ticked["undecided"], [])


class QuoteSavedBeforeTest(unittest.TestCase):
    def test_a_quote_confirmed_without_its_floor_line_opens_with_the_output_it_had(self):
        # Row 28: the page showed the carpet as the booth's size, so it went to no Output and Confirm did not ask for it.
        sofa = {"source_basis_line_id": "sofa", "section": "Scope", "description": "Synthetic sofa", "quantity": 2, "unit": "nos",
                "price_mode": "Priced", "unit_price_override": 10}
        carpet = "Booth floor area 6m x 6m needle punch carpet"
        size = {"id": "size", "tag": "Confirm", "text": "Booth size 6m x 6m"}
        saved = {
            "quoteBasisSections": [{"id": "scope", "title": "Scope", "lines": [
                {"id": "sofa", "tag": "Include", "text": "Synthetic sofa", "quantity": 2, "unit": "nos"}, size,
                {"id": "carpet", "tag": "Confirm", "text": carpet, "quantity": 36, "unit": "sqm"}]}],
            "lineItems": [sofa], "outputRows": [sofa], "originalOutputRows": [sofa], "basisConfirmed": True}
        opened, edited, decided = run_steps(self, [
            {"reopen": saved}, {"edit": {"id": "sofa", "field": "quantity", "value": "3"}}, {"tag": {"id": "carpet", "tag": "Include"}}])["steps"]
        for step in (opened, edited):
            self.assertEqual([row["source_basis_line_id"] for row in step["output_rows"]], ["sofa"])
        # The line is there for staff to decide, and only then does a new Confirm go through.
        self.assertEqual((opened["shown"], opened["undecided"]), (["sofa", "carpet"], [f"Scope: {carpet}"]))
        self.assertEqual(decided["undecided"], [])

    def test_a_saved_booth_size_with_a_quantity_waits_for_one_x(self):
        # Saved without the draft's mark: with a quantity it is a line like any other, so a new Confirm asks for it once.
        words = "Booth size 6m x 6m"
        saved = {"quoteBasisSections": [{"id": "scope", "title": "Scope", "lines": [
            {"id": "sofa", "tag": "Include", "text": "Synthetic sofa", "quantity": 2, "unit": "nos"},
            {"id": "size", "tag": "Confirm", "text": words, "quantity": 1, "unit": "lot"}]}], "lineItems": []}
        opened, excluded = run_steps(self, [{"reopen": saved}, {"tag": {"id": "size", "tag": "Exclude"}}])["steps"]
        self.assertEqual((opened["shown"], opened["undecided"]), (["sofa", "size"], [f"Scope: {words}"]))
        self.assertEqual(excluded["undecided"], [])


if __name__ == "__main__":
    unittest.main()
