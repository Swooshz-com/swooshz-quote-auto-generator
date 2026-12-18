"""A quote service's price job grants catalogue prices for the reference it runs on (#334).

One canned AI reply goes through the real analysis, pricing cores, generator and workbook; only the
provider's HTTPS answer is made up. Every expected amount is a fixed figure: 12 sqm at 20.00 is
240.00, and 9 % tax makes the printed total 261.60. The grants hold no database-specific code, so
these run on SQLite; `test_quote_api_composition` walks one priced quote on PostgreSQL too. All data
is synthetic.
"""
from __future__ import annotations

import contextlib
import copy
import dataclasses
import io
import json
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest import mock

from tests import quote_steps_support as sup
from tests.gateway_test_support import FixtureHttpResponse, responses_envelope
from tests.publication_storage_support import s
from tests.test_generate_quote import cell_value
from tests.test_quote_steps import StepsCases, deferral_draft
from webapp import api_projection
from webapp import quote_service as qs
from webapp import quote_steps

REVISIONS = {"basis_revision": 1, "confirmed_basis_revision": 1}
TO_BE_DISCUSSED = "Price to be discussed"
REASK = "Quantity prediction for an exhibition booth quote."


def item(price=20.0, **changes):
    """One saved row of a company reference; the generator prices from its cost and markup."""
    return {"id": "workspace-row", "section": "Graphics", "description": "Workspace printed graphics",
            "unit_hint": "sqm", "sale_unit_price": price, "internal_cost": price / 2, "markup_multiplier": 2.0,
            **changes}


COUNTER = item(100.0, id="counter-row", section="Furniture", description="Curved reception counter", unit_hint="nos")


def canned(*graphics):
    """The analysis: b1, which no reference row matches, and these graphics lines, or b2 for the catalogue's row.

    A line is (id, wording, the catalogue id the AI names, quantity, unit)."""
    draft = {**deferral_draft(), "analysis_findings": []}
    if graphics:
        draft["line_items"][1:] = [
            {**draft["line_items"][1], "description": text, "pricing_keyword": keyword, "source_basis_line_id": line_id,
             "quantity": quantity, "unit": unit} for line_id, text, keyword, quantity, unit in graphics]
        draft["quote_basis_sections"][1]["lines"] = [
            {**draft["quote_basis_sections"][1]["lines"][0], "id": line_id, "text": text, "pricing_keyword": keyword,
             "quantity": quantity, "unit": unit} for line_id, text, keyword, quantity, unit in graphics]
    return draft


class Flow:
    """One confirm-first service caller's drafted request; `printed` reads the stored workbook."""

    def __init__(self, test, world, items=()):
        self.test, self.world, self.charged = test, world, []
        if items:
            self.save_reference(world.authority.pricing_reference_id, *items)
        self.context = dataclasses.replace(world.straight(), caller_policy="confirm_first")
        self.rid = world.create(self.context).request_id
        test.assertTrue(world.runner.run_once())
        test.assertEqual(self.state(), "awaiting_confirmation")

    def charge(self, connection, context, operation, *, check_only=False):
        self.charged.append(operation)

    def state(self):
        return self.world.request(self.rid).state

    def error(self):
        with self.world.connections() as connection:
            rows = connection.execute("select error_code from sqag_quote_jobs where request_id=? "
                                      "order by created_at desc, job_id desc", (self.rid,)).fetchall()
        return rows[0]["error_code"]

    def price(self):
        self.world.service.price(self.context, idempotency_key=self.world.key(), quote_request_id=self.rid, **REVISIONS)
        self.test.assertTrue(self.world.runner.run_once())
        return self.rows()

    def rows(self):
        data = self.world.request(self.rid).json("priced_json")
        return None if data is None else {row["source_basis_line_id"]: row for row in data["line_items"]}

    def grants(self):
        return self.world.request(self.rid).json("priced_json")["price_grants"]

    def export(self):
        self.world.service.export(self.context, self.rid, idempotency_key=self.world.key(), formats=["xlsx"],
                                  **REVISIONS)
        self.test.assertTrue(self.world.runner.run_once())

    def printed(self):
        """{description: amount cell} of the stored workbook's lines, with its three totals."""
        content, _digest = self.world.artifacts.files[(self.rid, "xlsx")]
        with zipfile.ZipFile(io.BytesIO(content)) as book:
            sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
        cells = {row: [cell_value(sheet, f"{column}{row}") for column in "BCDE"] for row in range(22, 60)}
        lines = {service: amount for quantity, service, _total, amount in cells.values() if quantity and service}
        totals = {label: float(amount) for _quantity, _service, label, amount in cells.values()
                  if label and amount}
        return lines, totals

    def save_reference(self, reference_id, *items):
        """Save a company reference in the caller's workspace with these rows."""
        storage = self.world.fixture.storage
        base = storage.pricing_reference_detail(self.world.authority.pricing_reference_id, source="company")
        storage.save_pricing_reference({**base, "id": reference_id, "label": reference_id, "items": list(items)})

    def switch(self, *items):
        """Make another saved reference, holding these rows, the workspace's active one."""
        self.save_reference("switched-reference", *items)
        self.world.authority.pricing_reference_id = "switched-reference"


class ServicePriceGrantsTest(unittest.TestCase):
    normalize = StepsCases.normalize

    @contextlib.contextmanager
    def analysed(self, draft=None, sizes=None):
        """A world whose AI gives this canned reply and whose workbooks the real generator makes.

        `sizes` is the AI's answer to the size re-ask ({line id: (quantity, unit)}); without it the
        re-ask gets the draft again, which holds no sizes, so the booth-size rule sizes the line."""
        def reply(request):
            body = json.loads(request.data)
            answer = draft or canned()
            if sizes is not None and REASK in json.dumps(body["input"]):
                answer = {"quantities": [{"id": line_id, "quantity": quantity, "unit": unit}
                                         for line_id, (quantity, unit) in sizes.items()]}
            return FixtureHttpResponse(responses_envelope(body["model"], json.dumps(answer)))
        with sup.composed_world() as world, sup.real_provider_path(world, reply) as provider:
            world.fixture.generator.side_effect = sup.real_generator
            world.sends = lambda: provider.sends
            yield world

    @contextlib.contextmanager
    def flow(self, draft=None, items=()):
        with self.analysed(draft) as world:
            flow = Flow(self, world, items)
            with mock.patch.object(world.authority, "charge", side_effect=flow.charge):
                yield flow
            self.assertEqual(world.sends(), 1, "a second paid call was made")

    def test_a_straight_through_quote_prices_its_matched_line_and_stores_the_workbook(self):
        with self.analysed() as world:
            staff_rows = world.staff_rows()
            rid = world.create(world.straight()).request_id
            self.assertTrue(world.runner.run_once())
            record = world.request(rid)
            self.assertEqual(record.state, "completed")
            flow = object.__new__(Flow)
            flow.world, flow.rid = world, rid
            self.assertEqual(flow.printed(), (
                {"Workspace printed graphics": "240.0", "Synthetic raised platform": TO_BE_DISCUSSED},
                {"Total": 240.0, "GST 9%": 21.6, "Total including GST": 261.6}))
            totals = record.json("priced_json")["outcome"]["totals"]
            self.assertEqual((totals["known_subtotal"], totals["priced_line_count"], totals["deferred_line_count"],
                              totals["unresolved_line_count"]), (240.0, 1, 1, 0))
            self.assertEqual((world.sends(), world.staff_rows()), (1, staff_rows))

    def test_a_size_the_server_guessed_is_never_priced(self):
        # G2 PR 602 M1, owner INT-SQAG-202612180002: a size neither the drawings nor the AI's own reply
        # gave (the booth-size rule's 1 nos, 1 sqm or booth area, or the size re-ask's prediction) is
        # unknown: no price, the line unresolved, and the quote stops for a person. b2's stated 12 sqm
        # is still priced; so is a size the AI estimated in its first reply (outside the decision), and
        # a staff quote keeps the guessed size's price.
        floor = item(45.0, id="floor-row", section="Floor Design", description="Raised timber flooring")
        b2 = ("b2", "Workspace printed graphics", "workspace-row", 12, "sqm")
        counter = ("b4", "Curved reception counter", "counter-row", None, None)

        def floor_draft():
            draft = canned(b2)
            draft["quote_basis_sections"][0]["lines"][0].update(
                text="Raised timber flooring", pricing_keyword="floor-row", quantity=None, unit=None)
            draft["line_items"][0].update(description="Raised timber flooring", pricing_keyword="floor-row",
                                          quantity=None, unit=None)
            return draft

        def estimated_draft():
            draft = canned(b2, counter[:3] + (3, "nos"))
            draft["quote_basis_sections"][1]["lines"][1]["quantity_estimated"] = True
            return draft
        for name, draft, sizes, items, line_id, guessed in (
                ("rule: a counter with no count, 1 nos", canned(b2, counter), None, (item(), COUNTER), "b4", True),
                ("rule: graphics with no area, 1 sqm", canned(b2[:3] + (None, None)), None, (item(), COUNTER), "b2",
                 True),
                ("rule: a floor with no area, the booth's 36 sqm", floor_draft(), None, (item(), floor), "b1", True),
                ("re-ask: the AI predicts 3 counters", canned(b2, counter), {"b4": (3, "nos")}, (item(), COUNTER),
                 "b4", True),
                ("first reply: the AI estimates 3 counters", estimated_draft(), None, (item(), COUNTER), "b4", False)):
            with self.subTest(case=name), self.analysed(draft, sizes) as world:
                flow = object.__new__(Flow)
                flow.test, flow.world, flow.charged = self, world, []
                flow.save_reference(world.authority.pricing_reference_id, *items)
                flow.rid = world.create(world.straight()).request_id
                self.assertTrue(world.runner.run_once())
                record = world.request(flow.rid)
                seal = {row["id"]: row for row in record.json("basis_json")["pricing_analysis_seal"]["rows"]}
                priced = record.json("priced_json")
                rows = {row["source_basis_line_id"]: row for row in priced["line_items"]}
                money = api_projection.estimate_money(priced["outcome"], priced["line_items"], currency="SGD", tax=None)
                status = {row["source_basis_line_id"]: line["price_status"]
                          for row, line in zip(priced["line_items"], money["lines"])}
                # Staff keep the analysis's match for the same seal (the "check them" finding shows the guess).
                staff = s.pricing_ledger_seal_grants(record.json("basis_json")["pricing_analysis_seal"],
                                                     s.empty_pricing_ledger("new"))
                self.assertIsNotNone(staff[line_id]["grant"])
                self.assertEqual(world.sends(), 1 + (sizes is not None or guessed))
                if guessed:
                    self.assertEqual((record.state, flow.error(), world.artifacts.files),
                                     ("needs_input", "NEEDS_INPUT", {}))
                    self.assertEqual(status[line_id], "unresolved")
                    self.assertNotIn("unit_price_override", rows[line_id])
                    self.assertNotIn(line_id, priced["price_grants"])
                    self.assertEqual(seal[line_id].get("size"), "predicted")
                else:
                    self.assertNotIn("size", seal[line_id])
                    self.assertEqual((record.state, status[line_id]), ("completed", "priced"))
                    self.assertEqual(flow.printed()[0]["Curved reception counter"], "300.0")
                if line_id != "b2":
                    # A size the AI gave stays priced beside the guess.
                    self.assertNotIn("size", seal["b2"])
                    self.assertEqual((rows["b2"]["unit_price_override"], status["b2"]), (20.0, "priced"))

    def test_the_rows_are_the_ones_staff_get_for_the_same_analysis(self):
        with self.flow() as flow:
            flow.price()
            record = flow.world.request(flow.rid)
            basis, priced = record.json("basis_json"), record.json("priced_json")
            receipts = {row_id: row["deferred_pricing"] for row_id, row in flow.rows().items() if "deferred_pricing" in row}
            body = {**flow.world.steps._payload(record), **quote_steps.confirmed_basis(basis),
                    "session_id": quote_steps.deferral_session_id(record),
                    "quote_basis_sections": priced["quote_basis_sections"]}
            body["line_items"] = [{**row, "deferred_pricing": receipts[row["source_basis_line_id"]]}
                                  if row["source_basis_line_id"] in receipts else row for row in body["line_items"]]
            sealed = {**body, "pricing_analysis_seal": basis["pricing_analysis_seal"]}
            status, response = self.normalize(flow.world, sealed)
            self.assertEqual((status, json.loads(response)["line_items"]), (200, priced["line_items"]))
            # A browser cannot hand the server a grant of its own.
            for forged in (flow.grants(), {"ledger": {}, "seal_grants": flow.grants()}):
                status, response = self.normalize(flow.world, {**body, "_service_price_grants": forged})
                rows = {row["source_basis_line_id"]: row for row in json.loads(response)["line_items"]}
                self.assertEqual((status, rows["b2"]["status"]), (200, "unmatched"))
                self.assertNotIn("unit_price_override", rows["b2"])

    def test_pricing_again_uses_only_the_reference_the_price_job_runs_on(self):
        # PR 561 G2 L1: with grants fixed at the draft, pricing again left the line unmatched and the
        # export ended NEEDS_INPUT. 12 sqm at 41.00 is 492.00; with 9 % tax 536.28.
        with self.flow() as flow:
            own = flow.world.authority.pricing_reference_id
            self.assertEqual(flow.price()["b2"]["unit_price_override"], 20.0)
            for name, reference_id, row, change in (
                    ("its price was edited", own, item(33.5), lambda row: flow.save_reference(own, row)),
                    ("another reference, same id", "switched-reference", item(37.0), flow.switch),
                    ("another reference, other id", "switched-reference", item(41.0, id="renumbered-7"), flow.switch)):
                with self.subTest(reference=name):
                    change(row)
                    charged = list(flow.charged)
                    with self.assertRaises(qs.ServiceError) as refused:
                        flow.export()
                    self.assertEqual((refused.exception.code, flow.charged), ("BASIS_STALE", charged))
                    self.assertEqual(flow.price()["b2"]["unit_price_override"], row["sale_unit_price"])
                    grant = flow.grants()["b2"]["grant"]
                    self.assertEqual((grant["reference_id"], grant["catalog_item_id"]), (reference_id, row["id"]))
            flow.export()
            self.assertEqual(flow.state(), "completed", flow.error())
            lines, totals = flow.printed()
            self.assertEqual((lines["Workspace printed graphics"], totals["Total"], totals["Total including GST"]),
                             ("492.0", 492.0, 536.28))

    def test_a_line_whose_item_the_reference_no_longer_has_is_priced_later(self):
        # An id alone is no match: two references can use one id for different items. The line goes back
        # to the wording it was measured in.
        draft = canned(("b2", "Workspace printed graphics", "workspace-row", 12, "sqm"),
                       ("b3", "Workspace printed graphics with a fabric finish", "workspace-row", 5, "sqm"),
                       ("b4", "Curved reception counter", "counter-row", 2, "nos"))
        truss = dict(price=977.0, description="Hanging steel truss", section="Rigging", unit_hint="nos")
        with self.flow(draft, (item(), COUNTER)) as flow:
            self.assertEqual(set(flow.price()), {"b1", "b2", "b3", "b4"})
            self.assertEqual(set(flow.grants()), {"b2", "b3", "b4"})
            for name, row in (("the item is gone", item(**truss, id="truss-row")),
                              ("another item has its id", item(**truss))):
                with self.subTest(case=name):
                    flow.switch(row, COUNTER)
                    rows = flow.price()
                    self.assertEqual(set(flow.grants()), {"b4"})
                    self.assertFalse({"unit_price_override", "catalog_unit_price"} & (rows["b2"].keys() | rows["b3"].keys()))
            flow.export()
            self.assertEqual(flow.state(), "completed", flow.error())
            self.assertEqual(flow.printed()[0], {
                "Synthetic raised platform": TO_BE_DISCUSSED, "Workspace printed graphics": TO_BE_DISCUSSED,
                "With a fabric finish": TO_BE_DISCUSSED, "Curved reception counter": "200.0"})

    def test_a_list_with_the_lines_name_twice_or_a_contradicting_item_grants_nothing(self):
        # G2 PR 602 L1: the new list must hold exactly one item with the line's name, and the line's own
        # words must not name another item in it, as a staff selection checks. b2 keeps its plain match.
        draft = canned(("b2", "Workspace printed graphics", "workspace-row", 12, "sqm"),
                       ("b3", "Workspace printed graphics with a fabric finish", "workspace-row", 5, "sqm"))
        fabric = item(15.0, id="fabric-row", section="Finishes", description="Fabric finish")
        with self.flow(draft, (item(),)) as flow:
            self.assertEqual(set(flow.price()) - {"b1"}, {"b2", "b3"})
            self.assertEqual(set(flow.grants()), {"b2", "b3"})
            for name, rows, granted in (
                    ("two items with its name", (item(), item(23.0, id="workspace-row-2")), set()),
                    ("its words name another item", (item(), fabric), {"b2"})):
                with self.subTest(case=name):
                    flow.switch(*rows)
                    priced = flow.price()
                    self.assertEqual(set(flow.grants()), granted)
                    self.assertEqual({row_id for row_id in ("b2", "b3") if "unit_price_override" in priced.get(row_id, {})},
                                     granted)
            # Two items with one name also fail the staff contradiction check today; the count is checked
            # on its own too, so a later change to that check cannot let the first of the two through.
            flow.switch(item(), item(23.0, id="workspace-row-2"))
            payload, seal, auth = self.price_job_input(flow)
            with mock.patch.object(s, "pricing_selection_compatibility_refusal", return_value=""):
                self.assertEqual(flow.world.cores.grants.issue(payload, seal, auth)[1], {})
                flow.switch(item())
                self.assertEqual(set(flow.world.cores.grants.issue(*self.price_job_input(flow))[1]), {"b2", "b3"})

    @staticmethod
    def price_job_input(flow):
        """What a price job hands `ServicePriceGrants.issue`: the confirmed basis on the live list, the seal, the caller."""
        record = flow.world.request(flow.rid)
        basis, auth = record.json("basis_json"), flow.world.fixture.auth
        payload = {**flow.world.steps._payload(record), **quote_steps.confirmed_basis(basis)}
        return s.payload_pinned_to_price_list(payload, s.service_price_list(payload, auth)), basis["pricing_analysis_seal"], auth

    def test_a_line_whose_item_is_gone_keeps_the_unit_it_was_measured_in(self):
        # G2 PR 602 L1: the AI measured 12 m; the matched item counted "m run", the same thing. With the
        # item gone the line is back in the AI's unit, not the gone item's.
        trim = item(8.0, id="trim-row", section="Graphics", description="Aluminium edge trim", unit_hint="m run")
        draft = canned(("b2", "Aluminium edge trim", "trim-row", 12, "m"))
        with self.flow(draft, (trim,)) as flow:
            self.assertEqual((flow.price()["b2"]["unit"], set(flow.grants())), ("m run", {"b2"}))
            flow.switch(item())
            row = flow.price()["b2"]
            self.assertEqual((row["unit"], row["status"], flow.grants()), ("m", "unmatched", {}))
            line = next(line for section in flow.world.request(flow.rid).json("priced_json")["quote_basis_sections"]
                        for line in section["lines"] if line["id"] == "b2")
            self.assertEqual((line["unit"], line["tag"]), ("m", "Custom"))

    def test_only_an_included_line_is_granted(self):
        # G2 PR 602 L1: an excluded line, or one still to confirm, is never priced by a price job.
        with self.flow() as flow:
            payload, seal, auth = self.price_job_input(flow)
            grants = flow.world.cores.grants
            self.assertEqual(set(grants.issue(payload, seal, auth)[1]), {"b2"})
            for tag in ("Exclude", "Confirm", "Custom"):
                with self.subTest(tag=tag):
                    tagged = copy.deepcopy(payload)
                    for section in tagged["quote_basis_sections"]:
                        for line in section["lines"]:
                            if line["id"] == "b2":
                                line["tag"] = tag
                    self.assertEqual(grants.issue(tagged, seal, auth)[1], {})

    def test_the_ai_reply_never_decides_a_price(self):
        # Another client's item id and an invented one give no price; nor does a price the AI wrote.
        draft = canned(("b2", "Illuminated tower", "another-client-row", 12, "sqm"),
                       ("b3", "Hanging light ring", "invented-row", 3, "nos"),
                       ("b4", "Curved reception counter", "counter-row", 2, "nos"))
        for row in draft["line_items"][1:]:
            row.update(display_price="1.00", price_mode="Priced")
        with self.analysed(draft) as world:
            storage = world.fixture.storage
            foreign = copy.copy(storage)
            foreign.workspace_id = "ws-another-client"
            base = storage.pricing_reference_detail(world.authority.pricing_reference_id, source="company")
            foreign.save_pricing_reference({**base, "id": "another-client-reference", "items": [
                item(5.0, id="another-client-row", description="Illuminated tower")]})
            flow = Flow(self, world, (item(), COUNTER))
            flow.price()
            self.assertEqual(set(flow.grants()), {"b4"})
            flow.export()
            self.assertEqual(flow.state(), "completed", flow.error())
            self.assertEqual(flow.printed()[0], {
                "Synthetic raised platform": TO_BE_DISCUSSED, "Illuminated tower": TO_BE_DISCUSSED,
                "Hanging light ring": TO_BE_DISCUSSED, "Curved reception counter": "200.0"})

    def test_a_line_measured_in_another_unit_is_left_for_a_person(self):
        # The item kept its name but is now sold by the piece: 12 sqm is not 12 pieces at 977.00.
        with self.flow() as flow:
            flow.save_reference(flow.world.authority.pricing_reference_id, item(977.0, unit_hint="nos"))
            self.assertNotIn("unit_price_override", flow.price()["b2"])
            self.assertEqual(flow.grants(), {})
            flow.export()
            self.assertEqual((flow.state(), flow.error(), flow.world.artifacts.files), ("needs_input", "NEEDS_INPUT", {}))

    def test_a_line_the_price_job_returns_no_row_for_stops_the_quote(self):
        # The reference holds a near match for b2, so the server offers no "price later" for it and prices no
        # row. b4 is priced, so without the check this quote would be stored with b2 silently missing.
        draft = canned(("b2", "Curved lightbox tower", "", 12, "sqm"),
                       ("b4", "Curved reception counter", "counter-row", 2, "nos"))
        with self.flow(draft, (item(), {**COUNTER, "section": "Graphics"})) as flow:
            rows = flow.price()
            self.assertEqual((set(rows), rows["b4"]["unit_price_override"]), ({"b1", "b4"}, 100.0))
            flow.export()
            self.assertEqual((flow.state(), flow.error(), flow.world.artifacts.files), ("needs_input", "NEEDS_INPUT", {}))

    def test_a_changed_price_or_grant_in_the_stored_rows_prints_nothing(self):
        def price(data):
            for row in data["line_items"]:
                if row["source_basis_line_id"] == "b2":
                    row.update(unit_price_override=1.0, effective_unit_price=1.0, catalog_unit_price=1.0)
                    row["pricing_authority"]["price"] = 1.0

        def grant(**changes):
            return lambda data: data["price_grants"]["b2"]["grant"].update(changes)
        with self.flow() as flow:
            flow.price()
            record = flow.world.request(flow.rid)
            for name, change, state in (
                    ("nothing", lambda data: None, "ok"), ("the price", price, "needs_input"),
                    ("no grants", lambda data: data.pop("price_grants"), "needs_input"),
                    ("another reference's grant", grant(catalog_digest="sha256:" + "0" * 64), "needs_input"),
                    ("another item's grant", grant(catalog_item_id="another-row"), "needs_input"),
                    ("a grant that was withdrawn", grant(state="superseded"), "needs_input"),
                    ("a damaged grant", grant(catalog_unit=None), "needs_input")):
                with self.subTest(changed=name):
                    data = record.json("priced_json")
                    change(data)
                    flow.world.artifacts.files.clear()
                    outcome = flow.world.steps.export(
                        dataclasses.replace(record, priced_json=json.dumps(data)), ("xlsx",), record.tax_rate)
                    self.assertEqual((outcome.status, len(flow.world.artifacts.files)), (state, int(state == "ok")))

    def test_only_this_workspaces_unchanged_seal_grants_a_price(self):
        wall = item(999.0, id="wall-row", section="Walls", description="Painted timber wall")
        with self.flow(items=(item(), wall)) as flow:
            record = flow.world.request(flow.rid)
            basis, auth = record.json("basis_json"), flow.world.fixture.auth
            payload = {**flow.world.steps._payload(record), **quote_steps.confirmed_basis(basis)}
            payload = s.payload_pinned_to_price_list(payload, s.service_price_list(payload, auth))
            seal, grants = basis["pricing_analysis_seal"], flow.world.cores.grants
            self.assertEqual(set(grants.issue(payload, seal, auth)[1]), {"b2"})
            changed = copy.deepcopy(seal)
            changed["rows"][0]["quantity"] = 99
            body = {key: value for key, value in seal.items() if key != "mac"}
            foreign = {**body, "mac": s.pricing_analysis_seal_mac(
                s.pricing_analysis_seal_key(), json.dumps(["database", "ws-another-client", ""]), body)}
            for name, other in (("changed", changed), ("another workspace's", foreign), ("missing", None)):
                with self.subTest(seal=name):
                    self.assertEqual(grants.issue(payload, other, auth), (payload, {}))
            # A line moved to another real item since the analysis: the seal names the item it matched.
            moved = copy.deepcopy(payload)
            line = next(line for section in moved["quote_basis_sections"] for line in section["lines"] if line["id"] == "b2")
            line.update(pricing_keyword="wall-row", text="[ Painted timber wall ]", catalog_description="Painted timber wall",
                        pricing_reference_description="Painted timber wall")
            row = next(row for row in moved["line_items"] if row["source_basis_line_id"] == "b2")
            row.update(pricing_keyword="wall-row", description="Painted timber wall")
            self.assertEqual(grants.issue(moved, seal, auth)[1], {})

    def test_a_price_job_whose_reference_is_gone_is_refused(self):
        with self.flow() as flow:
            flow.world.service.price(flow.context, idempotency_key=flow.world.key(), quote_request_id=flow.rid, **REVISIONS)
            self.assertTrue(flow.world.fixture.storage.delete_pricing_reference(flow.world.authority.pricing_reference_id))
            self.assertTrue(flow.world.runner.run_once())
            self.assertEqual((flow.state(), flow.error(), flow.rows()),
                             ("needs_input", "PRICING_REFERENCE_UNAVAILABLE", None))


if __name__ == "__main__":
    unittest.main()
