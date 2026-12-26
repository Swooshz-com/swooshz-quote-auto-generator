"""Every real item the AI writes reaches a staff quote's page, Output and Excel; what is no item does not (#446).

A canned AI reply goes through the real staff analysis and draft (`tests/quote_steps_support.py`), the page's own code
(`tests/standard_service_rows_harness.cjs`), the real price step and the real workbook generator. Only the network call
is replaced. All data is made up.
"""
import copy
import csv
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
        self.workbook, self.generated = None, {}
        self.world.fixture.generator.side_effect = self.generator

    def generator(self, command, **kwargs):
        done = sup.real_generator(command, **kwargs)
        folder = sup.Path(command[command.index("--out") + 1])
        with (folder / "pricing_matches.csv").open(encoding="utf-8", newline="") as stream:
            self.generated = {row["source_basis_line_id"]: row["quantity"] for row in csv.DictReader(stream)}
        for path in folder.glob("*.xlsx"):
            self.workbook = path.read_bytes()
        return done

    def answered(self, lines, request, tag="Confirm", rows=(), known=None, staff_size=None, items=(), no_row=()):
        """The request after a canned AI reply of these lines (id: words, quantity, unit), each with a row that says the
        same, or the words `rows` has for its id. `known` is Known details, and `staff_size` the size the AI read in it. `items`
        has a line's price list item, and the reply gives the ids in `no_row` a line and no row."""
        lines, rows, items = {**lines, "platform": PLATFORM}, dict(rows), dict(items)
        body = {
            "project": {"booth_width": 6, "booth_depth": 6, "staff_booth_size": staff_size}, "analysis_findings": [],
            "quote_basis_sections": [{"id": "graphics", "title": "Graphics", "lines": [
                {"id": line_id, "tag": tag, "text": text, "confidence_pct": 90, "quantity": quantity, "unit": unit,
                 "pricing_keyword": items.get(line_id)} for line_id, (text, quantity, unit) in lines.items()]}],
            "line_items": [
                {"source_basis_line_id": line_id, "section": "Graphics", "description": rows.get(line_id, text), "quantity": quantity,
                 "unit": unit, "pricing_keyword": items.get(line_id, ""), "price_mode": "Priced", "display_price": None}
                for line_id, (text, quantity, unit) in lines.items() if line_id not in no_row],
        }

        def answer(request):
            return FixtureHttpResponse(responses_envelope(json.loads(request.data)["model"], json.dumps(body)))
        with sup.real_provider_path(self.world, answer):
            quote = self.world.create(request, notes=known).request_id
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
        card = copy.deepcopy(basis.get("known_details_size_proposal"))
        if card:  # Its rows get their price-later offers as the shown ones do.
            applied = card["applied"]
            applied["line_items"] = s.project_deferred_pricing({**copy.deepcopy(payload), **applied}, applied["line_items"], auth, offer=True)
        return record, payload, {"quote_basis_sections": basis["quote_basis_sections"], "line_items": rows,
                                 "pricing_analysis_seal": {"reference": reference},
                                 **({"known_details_size_proposal": card} if card else {})}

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

    def quote(self, lines, first=(), **reply):
        """These lines drafted, then (after the steps in `first`) ticked by staff as the page shows them, priced and exported:
        the ids the page shows, what it still asks for once each shown line is ticked, the priced rows by id and the Excel's
        lines."""
        record, payload, draft = self.draft(lines, **reply)
        shown = self.page(draft)[0]["shown"]
        ticked = self.page(draft, *first, *({"tag": {"id": line_id, "tag": "Include"}} for line_id in shown))[-1]
        self.findings = ticked["findings"]
        payload = {**payload, **ticked["raw"]}
        price_list = self.world.cores.price_list(payload, self.world.fixture.auth)
        pricing = self.world.cores.price(payload, self.world.fixture.auth)
        self.assertIsNone(pricing.blocked)
        priced = {"line_items": pricing.line_items, "quote_basis_sections": payload["quote_basis_sections"], "price_list": price_list}
        done = self.world.steps._export(dataclasses.replace(record, priced_json=json.dumps(priced)), ("xlsx",), None)
        self.assertIsNone(done.error_code)
        return set(shown), ticked["undecided"], {row["source_basis_line_id"]: row for row in pricing.line_items}, self.printed()

    def printed(self):
        """The lines of the Excel made last: words, size and price."""
        cells = {ref: text for ref, (text, _) in workbook_cells(self.workbook).items()}
        numbered = [ref[1:] for ref, text in cells.items() if ref[0] == "A" and cells.get("E" + ref[1:]) and text != "Pos."]
        return [tuple(cells.get(column + number) for column in "CBE") for number in numbered]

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

    # UAT: Known details say 8 m x 9 m and the AI drew 6m x 6m. Two walls of 6 m, 3 m high, are 36 sqm as that floor is.
    BOOTH_LINES = {"walls": ("[ UAT painted back wall panel ] Two 6 m perimeter wall runs, each 3 m high", 36, "sqm"),
                   "carpet": ("Needle punch carpet 6m x 6m", 36, "sqm")}
    BOOTH_GIVEN = {"known": "Booth is 8 m x 9 m", "staff_size": {"booth_width": 8, "booth_depth": 9, "booth_area_sqm": None, "stated": "clear"}}

    def test_apply_on_the_booth_size_card_bills_the_walls_as_they_were_drafted(self):
        # Apply billed the walls at the new floor's 72 sqm.
        lines = self.BOOTH_LINES
        _, undecided, rows, printed = self.quote(lines, first=[{"decide_size": "apply"}], **self.BOOTH_GIVEN)
        self.assertEqual(undecided, [])
        self.assertEqual({line_id: rows[line_id]["quantity"] for line_id in (*lines, "platform")}, {"walls": 36, "carpet": 72, "platform": 36})
        self.assertEqual([size for _text, size, _price in printed[:3]], ["36 sqm", "72 sqm", "36 sqm"])
        # The platform says nothing of its size, so staff are told of it as they are of the walls.
        [left, resized] = self.findings
        self.assertIn("Two 6 m perimeter wall runs, each 3 m high", left)
        self.assertIn(f'"{PLATFORM[0]}"', left)
        self.assertTrue(resized.endswith('Check that it is the whole floor: "Needle punch carpet 8m x 9m" (Graphics)'), resized)

    def test_a_booth_size_in_an_api_quotes_notes_changes_no_quantity(self):
        # No one presses Apply on an API quote, so each line keeps the size the AI drew, in the estimate and in what the
        # workbook generator made of it (a quote with no price at all has no Excel to read).
        rows = self.estimate(self.BOOTH_LINES, **self.BOOTH_GIVEN)
        self.assertEqual({line_id: row["quantity"] for line_id, row in rows.items()}, dict.fromkeys((*self.BOOTH_LINES, "platform"), 36))
        self.assertEqual(self.generated, dict.fromkeys(rows, "36 sqm"))

    def test_an_api_quotes_draft_prices_a_listed_line_the_ai_gave_no_row(self):
        # #385 row 37 changed how the draft reads a line with no row: in an API quote it reads as the same line with one.
        for no_row in ((), ("floor",)):
            with self.subTest(no_row=no_row):
                record = self.answered({"floor": ("Workspace printed graphics", 72, "sqm")}, self.world.straight(),
                                       items={"floor": "workspace-row"}, no_row=no_row)
                [row] = [row for row in record.json("basis_json")["line_items"] if row["source_basis_line_id"] == "floor"]
                self.assertEqual((row["quantity"], row["unit"], row["status"], row["effective_unit_price"], row["pricing_basis_amount"]),
                                 (72, "sqm", "matched", 20, 1440))

    def test_an_api_quotes_draft_takes_off_an_item_for_another_size(self):
        # PR 731 second review, M2: "up to 6m x 6m" kept its price in an API draft of a 42 sqm booth.
        storage, reference = self.world.fixture.storage, self.world.authority.pricing_reference_id
        saved = storage.pricing_reference_detail(reference, source="company")
        name = "Truss package for booths up to 6m x 6m"
        storage.save_pricing_reference({**saved, "items": [*saved["items"], {**saved["items"][0], "id": "truss-row", "description": name, "unit_hint": "lot", "match_terms": []}]})
        self.world.details["project"].update(booth_width="7", booth_depth="6", booth_size="7m x 6m", booth_area_sqm="42", dimension_source="staff")
        record = self.answered({"truss": (name, 1, "lot")}, self.world.straight(), items={"truss": "truss-row"}, known="Booth is 7m x 6m",
                               staff_size={"booth_width": 7, "booth_depth": 6, "booth_area_sqm": None, "stated": "clear"})
        basis = record.json("basis_json")
        self.assertEqual(basis["project"]["booth_area_sqm"], 42)
        [row] = [row for row in basis["line_items"] if row["source_basis_line_id"] == "truss"]
        self.assertEqual((row["status"], row.get("catalog_unit_price")), ("unmatched", None))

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
