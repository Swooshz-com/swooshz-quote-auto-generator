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
        self.workbook, self.generated, self.sends = None, {}, 0
        self.world.fixture.generator.side_effect = self.generator

    def generator(self, command, **kwargs):
        done = sup.real_generator(command, **kwargs)
        folder = sup.Path(command[command.index("--out") + 1])
        with (folder / "pricing_matches.csv").open(encoding="utf-8", newline="") as stream:
            self.generated = {row["source_basis_line_id"]: row["quantity"] for row in csv.DictReader(stream)}
        for path in folder.glob("*.xlsx"):
            self.workbook = path.read_bytes()
        return done

    def list_items(self, *items):
        """These items (id, section, name, unit) put into the price list, each at 40."""
        storage = self.world.fixture.storage
        reference = storage.pricing_reference_detail(self.world.authority.pricing_reference_id, source="company")
        storage.save_pricing_reference({**reference, "items": [*reference["items"], *(existing.with_required_pricing_metadata({
            "id": item_id, "section": section, "description": name, "unit_hint": unit, "internal_cost": 20, "markup_multiplier": 2})
            for item_id, section, name, unit in items)]})

    def answered(self, lines, request, tag="Confirm", rows=(), known=None, staff_size=None, items=(), row_fields=(), no_row=(), project=None):
        """The request after a canned AI reply of these lines (id: words, quantity, unit), each with a row that says the
        same, or the words `rows` has for its id. `known` is Known details, and `staff_size` the size the AI read in it. `items`
        has a line's price list item, `row_fields` what its row says otherwise, and the reply gives the ids in `no_row` a line and no
        row. `project` is the booth size the AI gives, 6m x 6m if left out."""
        lines, rows, items = {**lines, "platform": PLATFORM}, dict(rows), dict(items)
        row_fields = dict(row_fields)
        body = {
            "project": {**({"booth_width": 6, "booth_depth": 6} if project is None else project), "staff_booth_size": staff_size}, "analysis_findings": [],
            "quote_basis_sections": [{"id": "graphics", "title": "Graphics", "lines": [
                {"id": line_id, "tag": tag, "text": text, "confidence_pct": 90, "quantity": quantity, "unit": unit,
                 "pricing_keyword": items.get(line_id)} for line_id, (text, quantity, unit) in lines.items()]}],
            "line_items": [
                {"source_basis_line_id": line_id, "section": "Graphics", "description": rows.get(line_id, text), "quantity": quantity,
                 "unit": unit, "pricing_keyword": items.get(line_id, ""), "price_mode": "Priced", "display_price": None, **row_fields.get(line_id, {})}
                for line_id, (text, quantity, unit) in lines.items() if line_id not in no_row],
        }

        def answer(request):
            return FixtureHttpResponse(responses_envelope(json.loads(request.data)["model"], json.dumps(body)))
        with sup.real_provider_path(self.world, answer) as opener:
            quote = self.world.create(request, notes=known).request_id
            self.world.runner.run_once()
        self.sends = opener.sends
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

    def page(self, draft, *steps, price_list=None):
        """The page's own code: this draft adopted as a new analysis, then these steps. `price_list` is the pricing reference in use,
        where a step reads its items."""
        reference = {**draft["pricing_analysis_seal"]["reference"], **(s.pricing_reference_proof_fields(price_list) if price_list else {})}
        value = {"steps": [{"adopt": draft}, *steps], "raw": True, "reference": {"digest_sha256": reference["digest"], **reference}}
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

    def test_an_item_in_booth_words_with_a_count_or_size_of_its_own_reaches_the_excel(self):
        # Rows 38 and 40: every word can be the booth's, so each was shown as booth text on the page, and neither the staff
        # Excel nor the API answer held it. There is one booth, and its size is known.
        lines = {"drawings": ("Booth layout drawings for organiser review", 1, "lot"), "stand": ("Stand, 1.2m height", 3, "nos"),
                 "small": ("Stand size 0.5mW x 0.5mD", 3, "nos"), "image": ("Floor area image 4m x 3m", 1, "nos"),
                 "store": ("Floor area 12 sqm", 12, "sqm"), "two": ("Booth size 6m x 6m", 2, "lot")}
        facts = {"size": ("Booth size 6m x 6m", 1, "lot"), "area": ("Floor area 36 sqm", 36, "sqm"),
                 "marked": ("36 sqm booth area, 2 open sides", 36, "sqm"), "sides": ("Booth layout: corner, 2 open sides", None, None),
                 "bare": ("Booth floor area", 36, None), "bare_capitals": ("Overall booth area", 36, "SQM"), "words": ("1 lot Booth size 6m x 6m", 1, "lot"),
                 "capitals": ("Booth size 6m x 6m = 36 sqm", 36, "SQM"), "said": ("Booth floor area 36 sqm", 1, "lot")}
        shown, undecided, rows, printed = self.quote({**lines, **facts})
        self.assertEqual((shown, undecided), ({*lines, "platform", *STANDARD_ROWS}, []))
        self.assertEqual(set(rows), shown)
        self.assertEqual(printed[:6], [(text, f"{quantity} {unit}", "Price to be discussed") for text, quantity, unit in lines.values()])
        with self.subTest("API quote"):
            self.assertEqual({line_id: (row["quantity"], row["unit"], bool(row.get("deferred_pricing")))
                              for line_id, row in self.estimate({**lines, **facts}).items()},
                             {line_id: (quantity, unit, True) for line_id, (_, quantity, unit) in {**lines, "platform": PLATFORM}.items()})

    def test_the_booth_s_size_stays_the_booth_s_where_the_ai_gives_the_booth_none(self):
        # With no booth size to compare with, a line that states one is the booth's, as it was.
        self.world.details["project"] = {key: value for key, value in self.world.details["project"].items() if not key.startswith("booth_")}
        for project, shown in (({}, set()),
                               ({"booth_width": 8, "booth_depth": 9}, set()), ({"booth_width": 3, "booth_depth": 3}, {"size"}),
                               ({"booth_width": 10, "booth_depth": 9, "booth_area_sqm": 72}, set())):  # An L-shaped booth.
            with self.subTest(project=project):
                _, _, draft = self.draft({"size": ("Booth size 8m x 9m", 1, "lot")}, project=project)
                self.assertEqual(set(self.page(draft)[0]["shown"]), {*shown, "platform", *STANDARD_ROWS})

    def test_an_excluded_line_with_no_size_never_stops_the_draft(self):
        # Row 39: the floor line's row was dropped as the booth's own size, and the server then refused the whole reply for the
        # missing row. Row 54: staff decide an excluded line as any other, so it gets a size and its "Est." as any other does.
        lines = {"floor": ("Booth floor area 6m x 6m needle punch carpet", None, None), "desk": ("Desk, white", None, None)}
        for row_fields in ({}, {"floor": {"pricing_keyword": "no-such-row"}}):
            with self.subTest(row_fields=row_fields):
                _, _, draft = self.draft(lines, tag="Exclude", row_fields=row_fields)
                [adopted] = self.page(draft)
                self.assertEqual(set(adopted["shown"]), {*lines, "platform", *STANDARD_ROWS})
                self.assertEqual(adopted["undecided"][:2], [f"Graphics: {text}" for text, _, _ in lines.values()])
                self.assertEqual({line["id"]: (line["quantity"], line["unit"], line["quantity_estimate"]) for line in draft["quote_basis_sections"][0]["lines"]
                                  if line["id"] in lines}, dict.fromkeys(lines, ("1", "nos", {"quantity": 1, "unit": "nos"})))
                # No one decides it in an API quote, so there it has no size and the quote stops (INT-SQAG-202612240011).
                rows = self.estimate(lines, tag="Exclude", row_fields=row_fields)
                self.assertEqual({line_id: (row["quantity"], bool(row.get("deferred_pricing"))) for line_id, row in rows.items()},
                                 {"floor": (None, False), "desk": (None, False), "platform": (36, True)})

    def test_a_count_only_the_words_hold_is_the_line_s_size(self):
        # Row 44: the server asked the AI for a size the words give, wrote another, and refused its own reply for the two.
        lines = {"tiles": ("48 sets Floor area, excluded", None, None), "arch": ("4 nos Lit arch", None, None)}
        for tag in ("Confirm", "Exclude"):
            with self.subTest(tag=tag):
                shown, _, rows, printed = self.quote({"arch": lines["arch"]}, tag=tag)
                self.assertEqual((shown, self.sends), ({"arch", "platform", *STANDARD_ROWS}, 1))
                self.assertEqual(printed[0], ("Lit arch", "4 nos", "Price to be discussed"))
        with self.subTest("API quote"):
            sizes = {line_id: (row["description"], row["quantity"], row["unit"], bool(row.get("deferred_pricing")))
                     for line_id, row in self.estimate(lines).items()}
            self.assertEqual((sizes, self.sends), ({"tiles": ("Floor area, excluded", 48, "sets", True), "arch": ("Lit arch", 4, "nos", True),
                                                    "platform": (*PLATFORM, True)}, 1))

    def test_the_booth_s_size_in_the_request_or_in_known_details_is_the_booth_s(self):
        # The AI drew 8m x 9m. A line that gives the size staff hold is the booth's all the same, also once they press Apply.
        drawn = {"booth_width": 8, "booth_depth": 9}
        request = {key: value for key, value in self.world.details["project"].items() if not key.startswith("booth_")}
        for project, reply in (({**request, "booth_width": "12", "booth_depth": "8"}, {}), (request, {"known": "Booth is 12m x 8m", "staff_size": {
                "booth_width": 12, "booth_depth": 8, "booth_area_sqm": None, "stated": "clear"}})):
            with self.subTest(reply=reply):
                self.world.details["project"] = project
                _, _, draft = self.draft({"lot": ("Booth size 12m x 8m", 1, "lot"), "area": ("Booth size 12m x 8m", 96, "sqm")}, project=drawn, **reply)
                for step in self.page(draft, *([{"decide_size": "apply"}] if reply else [])):
                    self.assertEqual(set(step["shown"]), {"platform", *STANDARD_ROWS})

    def test_a_size_given_on_one_side_only_counts(self):
        # Rows 43, 44, 46 and 49: only a row of the AI's that held the whole size got its "Price to be discussed". These are the
        # offers the draft itself makes; `draft` makes them again and does not compare what the AI measured.
        self.world.details["session_id"] = "quote-" + "a1" * 12
        lines = {"words": ("4 nos Fern arch", None, None), "unit": ("Cane arch", 5, "nos"), "none": ("Reed screen, woven", 6, "nos"),
                 "named": ("[ Birch arch ] - 28 nos", 28, None), "sets": ("2 sets Kinetic arch", None, None), "set": ("[ Set of chairs ]", 3, None),
                 "short": ("[ Cork wall ] - 9 nos, grey", 9, None), "row": ("Reed frame", 8, None), "bare": ("Glass shelf", 7, None)}
        reply = {"row_fields": {"unit": {"unit": None}, "short": {"description": "Cork wall"}, "row": {"description": "8 sets Reed frame"}}, "no_row": ("none",)}
        record = self.answered(lines, self.world.staff(), **reply)
        self.assertEqual({row["source_basis_line_id"]: (row["description"], row["quantity"], row.get("unit"), bool(row.get("unmatched_pricing_offer")))
                          for row in record.json("basis_json")["line_items"] if row["source_basis_line_id"] in lines}, {
            "words": ("Fern arch", 4, "nos", True), "unit": ("Cane arch", 5, "nos", True), "none": ("Reed screen, woven", 6, "nos", True),
            "named": ("Birch arch", 28, "nos", True), "sets": ("Kinetic arch", 2, "sets", True), "set": ("Set of chairs", 3, "sets", True),
            "short": ("Cork wall - grey", 9, "nos", True), "row": ("Reed frame", 8, "sets", True), "bare": ("Glass shelf", 7, "nos", True)})
        # "bare" has no unit on either side: it shows as 7 nos and staff are asked (#446). The offer is for that size alone, so
        # it counts once they say 7 nos is right, and not before.
        _, payload, draft = self.draft(lines, **reply)
        ticks = [{"tag": {"id": line_id, "tag": "Include"}} for line_id in lines]
        said = {"basis_quantity": {"id": "bare", "value": "7 nos"}}
        for case, steps, unproven in (("ticked only", ticks, {"bare"}), ("answered, then ticked", [said, *ticks], set()), ("ticked, then answered", [*ticks, said], set())):
            with self.subTest(case):
                pricing = self.world.cores.price({**payload, **self.page(draft, *steps)[-1]["raw"]}, self.world.fixture.auth)
                self.assertEqual({row["source_basis_line_id"] for row in pricing.line_items if row["source_basis_line_id"] in lines and not row.get("deferred_pricing")}, unproven)
        _, undecided, _, printed = self.quote(lines, first=[said], **reply)
        self.assertEqual(printed[8], ("Glass shelf", "7 nos", "Price to be discussed"))
        self.assertEqual((undecided, printed[:8]), ([], [(text, size, "Price to be discussed") for text, size in (
            ("Fern arch", "4 nos"), ("Cane arch", "5 nos"), ("Reed screen, woven", "6 nos"), ("Birch arch", "28 nos"), ("Kinetic arch", "2 sets"),
            ("Set of chairs", "3 sets"), ("Cork wall - grey", "9 nos"), ("Reed frame", "8 sets"))]))

    def test_a_row_whose_line_shows_an_item_to_pick_holds_no_offer(self):
        # Staff pick or refuse that item first (INT-SQAG-202612250007), also one the draft took off for another booth size, and
        # where only that makes it the match: the words of `size` alone resemble nothing listed.
        name = "Truss package for booths up to 6m x 6m"
        self.list_items(("truss-row", "Graphics", name, "lot"))
        self.world.details["session_id"] = "quote-" + "a1" * 12
        self.world.details["project"].update(booth_width="7", booth_depth="6", booth_size="7m x 6m", booth_area_sqm="42", dimension_source="staff")
        record = self.answered({"truss": (name, 1, "lot"), "size": ("Up to 6m x 6m", 1, "lot"), "near": ("Workspace printed graphics, matt", 5, "sqm"), "arch": ("Cane arch", 2, "nos")},
                               self.world.staff(), items={"truss": "truss-row", "size": "truss-row"}, known="Booth is 7m x 6m",
                               staff_size={"booth_width": 7, "booth_depth": 6, "booth_area_sqm": None, "stated": "clear"})
        basis = record.json("basis_json")
        shown = {line.get("id"): [match["pricing_keyword"] for match in line.get("possible_pricing_matches", [])] for section in basis["quote_basis_sections"] for line in section["lines"]}
        offers = {row["source_basis_line_id"]: bool(row.get("unmatched_pricing_offer")) for row in basis["line_items"]}
        self.assertEqual({line_id: (shown[line_id], offers[line_id]) for line_id in ("truss", "size", "near", "arch")},
                         {"truss": (["truss-row"], False), "size": (["truss-row"], False), "near": (["workspace-row"], False), "arch": ([], True)})

    def test_a_line_in_booth_words_stays_on_the_page_once_staff_clear_its_quantity(self):
        # The draft marked it as no booth fact (row 38). With no quantity the page read the booth in its words again and hid it.
        text = "Floor area carpet - 6m x 6m by others"
        _, _, draft = self.draft({"carpet": (text, 5, "nos")})
        [line] = [line for line in draft["quote_basis_sections"][0]["lines"] if line["id"] == "carpet"]
        for entry in (line, *(row for row in draft["line_items"] if row["source_basis_line_id"] == "carpet")):
            entry["quantity"] = ""
        [adopted, again] = self.page(draft, {"tag": {"id": "carpet", "tag": "Confirm"}})
        for step in (adopted, again):
            self.assertEqual(set(step["shown"]), {"carpet", "platform", *STANDARD_ROWS})
            self.assertIn(f"Graphics: {text}", step["undecided"])

    def test_two_listed_items_with_one_name_cost_a_line_no_word(self):
        # Row 52: the AI named one of two that are both counted otherwise, and the line read only "warm".
        self.list_items(("light-m", "Graphics", "LED light sheet", "m"), ("light-sqm", "Graphics", "LED light sheet", "sqm"))
        lines = {"warm": ("[ LED light sheet ] - warm", 6, "lot"), "count": ("[ LED light sheet ] - 7 nos", 7, "nos")}
        words = {"warm": "LED light sheet - warm", "count": "LED light sheet"}
        items = dict.fromkeys(lines, "light-m")
        _, _, rows, _ = self.quote(lines, items=items)
        for rows in (rows, self.estimate(lines, items=items)):
            self.assertEqual({line_id: (rows[line_id]["description"], rows[line_id].get("effective_unit_price")) for line_id in lines},
                             {line_id: (said, None) for line_id, said in words.items()})

    def test_a_line_the_server_finds_is_not_its_item_reaches_the_excel_under_its_whole_name(self):
        # Row 52: the first two read only "round" and "Curved acrylic counter". Row 55: the last read only "grey", for staff alone,
        # with nothing to press. The item stays off and so does its price: staff can pick the sign themselves.
        self.list_items(("sign", "Graphics", "Hanging sign, square", "nos"), ("wall", "Graphics", "Straight timber wall", "m"))
        lines = {"sign": ("[ Hanging sign, square ] - round", 5, "nos"), "wall": ("[ Straight timber wall ] - Curved acrylic counter", 4, "nos"),
                 "chairs": ("[ Set of chairs ] - grey", 6, None)}
        items = {"sign": "sign", "wall": "wall"}
        said = {"sign": ("Hanging sign, square - round", 5, "nos"), "wall": ("Straight timber wall - Curved acrylic counter", 4, "nos"),
                "chairs": ("Set of chairs - grey", 6, "sets")}
        _, _, draft = self.draft(lines, items=items)
        for entries, words in (([line for section in draft["quote_basis_sections"] for line in section["lines"]], "text"), (draft["line_items"], "description")):
            drafted = {entry.get("source_basis_line_id") or entry.get("id"): entry for entry in entries}
            self.assertEqual({line_id: (drafted[line_id][words], float(drafted[line_id]["quantity"]), drafted[line_id]["unit"], drafted[line_id].get("pricing_keyword") or "")
                              for line_id in lines}, {line_id: (*size, "") for line_id, size in said.items()})
        self.assertEqual({row["source_basis_line_id"]: bool(row.get("unmatched_pricing_offer")) for row in draft["line_items"] if row["source_basis_line_id"] in lines},
                         {"sign": False, "wall": True, "chairs": True})
        rows = self.estimate(lines, items=items)
        self.assertEqual({line_id: (rows[line_id]["description"], rows[line_id]["quantity"], rows[line_id]["unit"]) for line_id in lines}, said)
        self.assertEqual([rows[line_id].get("effective_unit_price") for line_id in lines], [None] * 3)
        lines.pop("sign")
        shown, undecided, _, printed = self.quote(lines, items=items)
        self.assertEqual((shown, undecided), ({*lines, "platform", *STANDARD_ROWS}, []))
        self.assertEqual(printed[:2], [(text, f"{quantity} {unit}", "Price to be discussed") for text, quantity, unit in (said["wall"], said["chairs"])])

    def test_a_line_like_an_item_of_another_section_or_unit_can_be_priced_later(self):
        # Row 46: the page shows no such item to pick, and "Price to be discussed" was refused because of it.
        self.list_items(("sofa", "Furniture", "Two seater sofa", "nos"), ("wall", "Graphics", "Straight timber wall", "m"),
                        ("mat", "Flooring", "Woven floor mat", "sqm"))
        lines = {"sofa": ("[ Two seater sofa ] - Two sided", 4, "nos"), "plain": ("Two seater sofa - three sided", 5, "nos"),
                 "wall": ("Straight timber wall - grey", 7, "sqm"), "arch": ("[ Straight timber wall ] - matt", 8, "sqm")}
        named = {"wall": "mat"}  # The AI names an item for this one that the server refuses.
        for tag in ("Confirm", "Custom"):
            with self.subTest(tag=tag):
                shown, undecided, _, printed = self.quote(lines, tag=tag, items=named)
                self.assertEqual((shown, undecided), ({*lines, "platform", *STANDARD_ROWS}, []))
                self.assertEqual(printed[:4], [("Two seater sofa - Two sided", "4 nos", "Price to be discussed"),
                                               ("Two seater sofa - three sided", "5 nos", "Price to be discussed"),
                                               ("Straight timber wall - grey", "7 sqm", "Price to be discussed"),
                                               ("Straight timber wall - matt", "8 sqm", "Price to be discussed")])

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
