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
from tests.test_webapp import delete_opened_pricing_reference
from webapp import api_projection
from webapp import quote_service as qs
from webapp import quote_steps
from webapp import service_price_grants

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

    def test_a_predicted_size_is_never_priced(self):
        # G2 PR 602 M1, owner INT-SQAG-202612180002 and -0003: a size the drawings did not state (the
        # AI's own estimate in its first reply, the size re-ask's prediction, or the booth-size rule's
        # 1 nos, 1 sqm or booth area) is unknown: no price, the line unresolved, and the quote stops for
        # a person. b2's stated 12 sqm is still priced, and a staff quote keeps the predicted size's price.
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

        def estimated_draft(dropped=(), **changes):
            draft = canned(b2, counter[:3] + (3, "nos"))
            draft["quote_basis_sections"][1]["lines"][1].update({"quantity_estimated": True, **changes})
            for key in dropped:
                draft["quote_basis_sections"][1]["lines"][1].pop(key, None)
                draft["line_items"][-1].pop(key, None)
            if "id" in dropped:  # A row would name a line the reply does not have.
                draft["line_items"].pop()
            return draft
        for name, draft, sizes, items, line_id, sends in (
                ("rule: a counter with no count, 1 nos", canned(b2, counter), None, (item(), COUNTER), "b4", 2),
                ("rule: graphics with no area, 1 sqm", canned(b2[:3] + (None, None)), None, (item(), COUNTER), "b2", 2),
                ("rule: a floor with no area, the booth's 36 sqm", floor_draft(), None, (item(), floor), "b1", 2),
                ("re-ask: the AI predicts 3 counters", canned(b2, counter), {"b4": (3, "nos")}, (item(), COUNTER),
                 "b4", 2),
                ("first reply: the AI estimates 3 counters", estimated_draft(), None, (item(), COUNTER), "b4", 1),
                ("first reply: its unit stands only in the words", estimated_draft(("unit",), text="3 nos Curved reception counter"),
                 None, (item(), COUNTER), "b4", 1),
                ("first reply: the line has no id, the server gives it one", estimated_draft(("id",)), None, (item(), COUNTER),
                 "line-1", 1)):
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
                self.assertEqual(world.sends(), sends)
                self.assertEqual((record.state, flow.error(), world.artifacts.files), ("needs_input", "NEEDS_INPUT", {}))
                self.assertEqual(status[line_id], "unresolved")
                self.assertNotIn("unit_price_override", rows[line_id])
                self.assertNotIn(line_id, priced["price_grants"])
                self.assertEqual(seal[line_id].get("size"), "predicted")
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
        # An id alone is no match: two references can use one id for different items. The line keeps its
        # own words, the item's name included.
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
                "Workspace printed graphics - With a fabric finish": TO_BE_DISCUSSED, "Curved reception counter": "200.0"})

    def test_a_list_with_the_lines_name_twice_or_a_contradicting_item_grants_nothing(self):
        # G2 PR 602 L1: the new list must hold the line's item at one price, and the line's own words
        # must not name another item in it, as a staff selection checks. b2 keeps its plain match.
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
                # A line that may mean something else than one of the two still does not get the price of the other.
                with mock.patch.object(service_price_grants, "items_a_line_may_mean", side_effect=lambda _text, row, _list: row["id"] == "workspace-row-2"):
                    self.assertEqual(flow.world.cores.grants.issue(payload, seal, auth)[1], {})
                flow.switch(item())
                self.assertEqual(set(flow.world.cores.grants.issue(*self.price_job_input(flow))[1]), {"b2", "b3"})

    def test_a_changed_list_that_leaves_a_line_open_stops_it_for_a_person_and_prices_the_rest(self):
        # The first list has one item each line can mean; the next one also has a shorter and a longer one, and no one is there to pick.
        stand, wall = "LED TV on mobile floor stand", "Partition wall"
        first = (item(320.0, id="stand", description=stand, unit_hint="nos", object_families=["mobile_tv_stand"]),
                 item(30.0, id="wall", description=wall, object_families=["partition"]), COUNTER)
        draft = canned(("b2", f"[ {stand} ] - LED TV w/o stand", "stand", 2, "nos"), ("b3", f"{wall}, white", "wall", 9, "sqm"),
                       ("b4", COUNTER["description"], "counter-row", 2, "nos"))

        def outcome(flow):
            priced = flow.price()
            result = flow.world.request(flow.rid).json("priced_json")["outcome"]
            self.assertEqual(sorted(priced), ["b1", "b2", "b3", "b4"])
            return ({row_id: row["unit_price_override"] for row_id, row in priced.items() if "unit_price_override" in row},
                    [line["line_id"] for line in result["review"]], result["totals"]["known_subtotal"], result["totals"]["unresolved_line_count"])

        with self.flow(draft, first) as flow:
            self.assertEqual(outcome(flow), ({"b2": 320.0, "b3": 30.0, "b4": 100.0}, [], 1110.0, 0))
            flow.switch(*first, item(200.0, id="tv", description="LED TV", unit_hint="nos", object_families=["led_tv"]),
                        item(70.0, id="white", description=f"{wall}, white, with door", object_families=["partition"]))
            self.assertEqual(outcome(flow), ({"b4": 100.0}, ["b2", "b3"], 200.0, 2))
            self.assertEqual(set(flow.grants()), {"b4"})
            flow.export()
            self.assertEqual((flow.state(), flow.error(), flow.charged), ("needs_input", "NEEDS_INPUT", ["price", "price", "export"]))
            self.assertEqual(flow.world.artifacts.files, {})

    def test_a_draft_of_an_earlier_release_keeps_its_prices_on_its_own_list(self):
        # #446 row 78: it was drafted before a line could be left open for staff, and its list is still the one it was analysed with.
        own = (item(14.0, id="tile", description="Synthetic carpet tile"), COUNTER)
        draft = canned(("b2", "Removal of synthetic carpet tile", "tile", 5, "sqm"), ("b3", "[ Synthetic carpet tile ] - Grey", "tile", 9, "sqm"))
        with mock.patch.object(s, "items_a_line_may_mean", return_value=[]), self.flow(draft, own) as flow:
            self.assertEqual({row_id: row.get("unit_price_override") for row_id, row in flow.price().items()}, {"b1": None, "b2": 14.0, "b3": 14.0})
            self.assertEqual(flow.world.request(flow.rid).json("priced_json")["outcome"]["review"], [])
            flow.export()
            self.assertEqual((flow.state(), flow.charged), ("completed", ["price", "export"]))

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

    def test_a_line_that_only_resembles_an_item_is_priced_later_beside_a_priced_one(self):
        # The reference holds a near match for b2: no one is there to pick or refuse it, and its price is never taken.
        draft = canned(("b2", "Curved lightbox tower", "", 12, "sqm"),
                       ("b4", "Curved reception counter", "counter-row", 2, "nos"))
        with self.flow(draft, (item(), {**COUNTER, "section": "Graphics"})) as flow:
            self.assertEqual((set(flow.price()), set(flow.grants())), ({"b1", "b2", "b4"}, {"b4"}))
            flow.export()
            self.assertEqual(flow.state(), "completed", flow.error())
            self.assertEqual(flow.printed()[0], {
                "Synthetic raised platform": TO_BE_DISCUSSED, "Curved lightbox tower": TO_BE_DISCUSSED,
                "Curved reception counter": "200.0"})

    def test_a_line_that_is_not_ours_is_priced_later(self):
        # Owner INT-SQAG-202612240011. Both lines match the catalogue's item: staff decide on the page, a service quote has
        # no one to, so it must not charge for the line. The item's own name saying so is no such line.
        b2, b4 = ("b2", "Workspace printed graphics", "workspace-row", 12, "sqm"), ("b4", "Curved reception counter", "counter-row", 2, "nos")
        excluded = canned(b2, b4)
        excluded["quote_basis_sections"][1]["lines"][0]["tag"] = "Exclude"
        no_id = copy.deepcopy(excluded)
        no_id["quote_basis_sections"][1]["lines"][0].pop("id")
        no_id["line_items"].pop(1)
        named = item(description="Workspace printed graphics by others")
        for name, draft, row, words, amount in (
                ("the AI excluded it", excluded, item(), "Workspace printed graphics", TO_BE_DISCUSSED),
                ("the AI excluded it and gave it no id", no_id, item(), "Workspace printed graphics", TO_BE_DISCUSSED),
                ("its words do", canned((b2[0], b2[1] + " by others", *b2[2:]), b4), item(),
                 "Workspace printed graphics by others", TO_BE_DISCUSSED),
                ("its words do of a part, so the draft keeps the item", canned((b2[0], b2[1] + ", frame by others", *b2[2:]), b4), item(),
                 "Workspace printed graphics - Frame by others", TO_BE_DISCUSSED),
                ("the item is named so", canned((b2[0], named["description"], *b2[2:]), b4), named, named["description"], "240.0")):
            with self.subTest(case=name), self.flow(draft, (row, COUNTER)) as flow:
                flow.price()
                self.assertEqual(set(flow.grants()), {"b4"} | ({"b2"} if amount == "240.0" else set()))
                flow.export()
                self.assertEqual(flow.state(), "completed", flow.error())
                self.assertEqual(flow.printed()[0], {
                    "Synthetic raised platform": TO_BE_DISCUSSED, words: amount, "Curved reception counter": "200.0"})

    def test_a_flagged_duplicate_is_priced_and_in_review_and_the_flag_gives_no_price(self):
        # Owner INT-SQAG-202612130005 Q5: a likely duplicate is flagged, never merged or dropped, so its price and its share of
        # the total stay. Every other rule still decides: a pair whose sizes the AI estimated gets no price.
        for name, estimated, state, status, granted in (
                ("stated sizes", False, "completed", "priced", {"view-a", "view-b"}), ("estimated sizes", True, "needs_input", "unresolved", set())):
            draft = canned(*((line_id, "Curved reception counter", "counter-row", 1, "nos") for line_id in ("view-a", "view-b")))
            for line in draft["quote_basis_sections"][1]["lines"]:
                line["quantity_estimated"] = estimated
            with self.subTest(case=name), self.analysed(draft) as world:
                flow = object.__new__(Flow)
                flow.test, flow.world, flow.charged = self, world, []
                flow.save_reference(world.authority.pricing_reference_id, item(), COUNTER)
                flow.rid = world.create(world.straight()).request_id
                self.assertTrue(world.runner.run_once())
                record = world.request(flow.rid)
                self.assertIn(["view-a", "view-b"], [finding.get("line_ids") for finding in record.json("basis_json")["analysis_findings"]])
                priced = record.json("priced_json")
                money = api_projection.estimate_money(priced["outcome"], priced["line_items"], currency="SGD", tax=None)
                lines = {row["source_basis_line_id"]: line for row, line in zip(priced["line_items"], money["lines"])}
                self.assertEqual((record.state, set(flow.grants())), (state, granted), flow.error())
                for line_id in ("view-a", "view-b"):
                    self.assertEqual((lines[line_id]["bucket"], lines[line_id]["price_status"], lines[line_id]["price"]["amount"]),
                                     ("review", status, "100.00" if granted else None))
                if granted:
                    self.assertEqual(flow.printed()[1], {"Total": 200.0, "GST 9%": 18.0, "Total including GST": 218.0})

    def test_items_with_one_name_give_the_price_of_the_one_staff_are_shown(self):
        # The price list holds the name twice. What tells the two apart is main's rule; the grant follows its answer.
        b2 = ("b2", "Workspace printed graphics", "workspace-row", 12, "sqm")
        piece = item(77.0, id="by-piece", unit_hint="nos")
        for name, line, items, granted in (
                ("another unit", b2, (item(), piece), "workspace-row"),
                ("another unit, and the AI names the wrong one", (*b2[:2], "by-piece", *b2[3:]), (item(), piece), "workspace-row"),
                ("other remarks", b2, (item(), item(23.0, id="row-2", remarks=["Backlit"])), "workspace-row"),
                ("only another price", b2, (item(), item(23.0, id="row-2")), None)):
            with self.subTest(case=name), self.flow(canned(line), items) as flow:
                rows = flow.price()
                self.assertEqual({row_id: grant["grant"]["catalog_item_id"] for row_id, grant in flow.grants().items()},
                                 {"b2": granted} if granted else {})
                self.assertEqual(rows["b2"].get("unit_price_override"), 20.0 if granted else None)

    def exported(self, items, edited, line=("b2", "Workspace printed graphics", "workspace-row", 12, "sqm")):
        """How a quote drafted on the first list ends when the price job runs on the edited one: its state, the line's item and
        price, and its amount in the stored workbook, None without one. A counter stays priced beside it, so that only this line
        can stop the quote: one with no priced line at all is never exported."""
        with self.flow(canned(line, ("b4", "Curved reception counter", "counter-row", 2, "nos")), (*items, COUNTER)) as flow:
            flow.save_reference(flow.world.authority.pricing_reference_id, *edited, COUNTER)
            row, grants = flow.price()["b2"], flow.grants()
            self.assertIn("b4", grants)
            flow.export()
            amounts = flow.printed()[0] if flow.world.artifacts.files else {}
            printed = {name.lower(): amount for name, amount in amounts.items()}.get(line[1].lower())
            return flow.state(), grants["b2"]["grant"]["catalog_item_id"] if "b2" in grants else None, row.get("unit_price_override"), printed

    def test_an_edited_list_never_gives_a_line_the_price_of_its_items_namesake(self):
        # #334 row 68: the list holds one name twice and the line's own item is gone from it, or sold in another unit. The line
        # took the namesake: 12 sqm at 23.00 were printed as 276.00 and the quote completed.
        backlit, plain = item(remarks=["Backlit"]), item(23.0, id="workspace-row-2")
        walls = item(23.0, id="workspace-row-2", section="Walls")
        trim = item(8.0, description="Aluminium edge trim", unit_hint="m run")
        by_metre = {**trim, "id": "by-metre", "unit_hint": "m", "sale_unit_price": 11.0, "internal_cost": 5.5}
        graphics, edging = ("b2", "Workspace printed graphics", "workspace-row", 12, "sqm"), ("b2", "Aluminium edge trim", "workspace-row", 12, "m")
        later, stopped = ("completed", None, None, TO_BE_DISCUSSED), ("needs_input", None, None, None)
        for name, items, edited, line, outcome in (
                ("deleted", (backlit, plain), (plain,), graphics, later),
                ("renamed", (backlit, plain), ({**backlit, "description": "Workspace printed graphics backlit"}, plain), graphics, later),
                ("told apart by section, deleted", (item(), walls), (walls,), graphics, later),
                ("its own remarks edited", (backlit,), (item(remarks=["Backlit, dimmable"]),), graphics, later),
                ("now per nos", (backlit, plain), ({**backlit, "unit_hint": "nos"}, plain), graphics, stopped),
                ("m run beside m, deleted", (trim, by_metre), (by_metre,), edging, stopped)):
            with self.subTest(item=name):
                self.assertEqual(self.exported(items, edited, line), outcome)

    def test_a_section_whose_capitals_alone_change_leaves_a_line_to_price_later(self):
        # #334 row 72: "GRAPHICS" was another section than the line's "Graphics", so the line got no price later and the quote stopped.
        wall = item(45.0, id="wall-row", description="Painted timber wall")
        unlisted, own = ("b2", "Hand painted mural", "", 12, "sqm"), ("b2", "Workspace printed graphics", "workspace-row", 12, "sqm")
        later, stopped = ("completed", None, None, TO_BE_DISCUSSED), ("needs_input", None, None, None)
        for name, line, items, section, outcome in (
                ("no item lists the line", unlisted, (wall,), "GRAPHICS", later),
                ("its own item is gone", own, (item(), wall), "GRAPHICS", later),
                ("a mark more", unlisted, (wall,), "GRAPHICS.", stopped),
                ("another name", unlisted, (wall,), "Signage", later)):  # No section of the list is the line's, which keeps its own.
            with self.subTest(case=name):
                self.assertEqual(self.exported(items, ({**wall, "section": section},), line), outcome)

    def test_an_edit_of_another_item_leaves_the_price_of_a_line_whose_name_is_held_twice(self):
        # #334 row 69: any edit of such a list left the line without a price, and the quote stopped.
        backlit, plain = item(remarks=["Backlit"]), item(23.0, id="workspace-row-2")
        twin, longer = item(id="workspace-row-2"), item(31.0, id="longer-row", description="Workspace printed graphics on fabric frame")
        wall, dearer = (item(price, id="wall-row", section="Walls", description="Painted timber wall") for price in (45.0, 48.0))
        for name, items, edited, granted, price, amount in (
                ("another item's price", (backlit, plain, wall), (backlit, plain, dearer), "workspace-row", 20.0, "240.0"),
                ("the namesake's price", (backlit, plain), (backlit, item(29.0, id="workspace-row-2")), "workspace-row", 20.0, "240.0"),
                ("the two change places", (backlit, plain), (plain, backlit), "workspace-row", 20.0, "240.0"),
                ("the two change ids", (backlit, plain), ({**plain, "id": "workspace-row"}, {**backlit, "id": "workspace-row-2"}),
                 "workspace-row-2", 20.0, "240.0"),
                ("a namesake with other remarks is added", (backlit,), (backlit, item(23.0, id="workspace-row-2", remarks=["Frontlit"])),
                 "workspace-row", 20.0, "240.0"),
                ("its own price", (backlit, plain), (item(26.0, remarks=["Backlit"]), plain), "workspace-row", 26.0, "312.0"),
                ("the capitals of its unit", (backlit, plain), ({**backlit, "unit_hint": "SQM"}, plain), "workspace-row", 20.0, "240.0"),
                ("two alike at one price", (twin, item(), wall), (twin, item(), dearer), "workspace-row", 20.0, "240.0"),
                ("two alike at one price, its own id gone", (item(),), (twin, item(id="workspace-row-3")),
                 "workspace-row-2", 20.0, "240.0"),
                ("beside a longer name", (backlit, plain, longer, wall), (backlit, plain, longer, dearer), "workspace-row", 20.0, "240.0")):
            with self.subTest(edited=name):
                self.assertEqual(self.exported(items, edited), ("completed", granted, price, amount))

    def test_an_item_that_differs_in_any_word_is_another_item(self):
        # #334 rows 68, 69: the draft's looser reading, by which staff are asked, was taken for proof that two items are the same.
        # It keeps two remarks, each cut at 180 characters, and drops a leading "No": the first two printed 276.00.
        own, hired = ["Supplier A", "Hire"], item(23.0, id="workspace-row-2", remarks=["Supplier A", "Hire", "Frontlit"])
        backlit, long = item(remarks=[*own, "Backlit"]), "Printed on stretch fabric " * 8
        entry, no_entry = (item(id=row_id, description=name, unit_hint="nos")
                           for row_id, name in (("workspace-row", "Entry sign"), ("workspace-row-2", "No entry sign")))
        graphics, sign = ("b2", "Workspace printed graphics", "workspace-row", 12, "sqm"), ("b2", "Entry sign", "workspace-row", 3, "nos")
        panel = ("b2", "Panel 1.5", "workspace-row", 12, "sqm")
        later, kept = ("completed", None, None, TO_BE_DISCUSSED), ("completed", "workspace-row", 20.0, "240.0")
        for name, items, edited, line, outcome in (
                ("its remarks edited, a third remark on the other", (item(remarks=own),), (item(remarks=["Supplier B", "Hire"]), hired),
                 graphics, later),
                ("its section edited, a third remark on the other", (item(remarks=own),), (item(remarks=own, section="Walls"), hired),
                 graphics, later),
                ("deleted, another third remark", (backlit,), (hired,), graphics, later),
                ("kept, another third remark added", (backlit,), (backlit, hired), graphics, kept),
                ("deleted, a leading No", (entry, no_entry), (no_entry,), sign, later),
                ("deleted, a remark that differs after 180 characters", (item(remarks=[long + "backlit"]),),
                 (item(23.0, id="workspace-row-2", remarks=[long + "frontlit"]),), graphics, later),
                ("deleted, a stop in the name", (item(description="Panel 1.5"),), (item(23.0, id="workspace-row-2", description="Panel 1 5"),),
                 panel, later),
                ("deleted, the remarks in the other order", (item(remarks=own),), (item(23.0, id="workspace-row-2", remarks=own[::-1]),), graphics, later),
                ("deleted, two remarks as one", (item(remarks=own),), (item(23.0, id="workspace-row-2", remarks=[" ".join(own)]),), graphics, later),
                ("deleted, a remark as the end of the name", (item(remarks=["Backlit"]),),
                 (item(23.0, id="workspace-row-2", description="Workspace printed graphics backlit"),), graphics, later),
                ("only capitals and spaces edited", (backlit,),
                 (item(section="GRAPHICS", description="Workspace  Printed graphics", remarks=["SUPPLIER A", "Hire", "backlit"]),), graphics, kept)):
            with self.subTest(edited=name):
                self.assertEqual(self.exported(items, edited, line), outcome)

    def test_a_seal_made_before_it_told_its_item_from_a_namesake(self):
        # Such a seal prices as before on its own list. On another one nothing says which item it was: no price, and a person decides.
        issue = s.issue_pricing_analysis_seal

        def older(payload, line_items, auth_session=None, **details):
            seal = issue(payload, line_items, auth_session=auth_session, **details)
            body = {key: value for key, value in seal.items() if key != "mac"}
            body["rows"] = [{key: value for key, value in row.items() if row["id"] != "b2" or key != "catalog_item_wording"} for row in body["rows"]]
            return {**body, "mac": s.pricing_analysis_seal_mac(
                s.pricing_analysis_seal_key(), s.pricing_ledger_scope_for_auth_session(auth_session), body)}

        with mock.patch.object(s, "issue_pricing_analysis_seal", side_effect=older):
            self.assertEqual(self.exported((item(),), (item(),)), ("completed", "workspace-row", 20.0, "240.0"))
            self.assertEqual(self.exported((item(), item(45.0, id="wall-row", description="Painted timber wall")), (item(),)), ("needs_input", None, None, None))

    def test_the_seal_tells_its_item_from_a_namesake_without_its_remarks_and_staff_get_the_same_grants(self):
        with self.flow(items=(item(remarks=["Backlit"]), item(23.0, id="workspace-row-2"))) as flow:
            record = flow.world.request(flow.rid)
            basis, scope = record.json("basis_json"), s.pricing_ledger_scope_for_auth_session(flow.world.fixture.auth)
            seal = basis["pricing_analysis_seal"]
            [sealed] = [row for row in seal["rows"] if row["id"] == "b2"]
            self.assertRegex(sealed["catalog_item_wording"], r"\A[0-9a-f]{16}\Z")
            self.assertNotIn("backlit", json.dumps(seal).casefold())  # Remarks are internal, and the seal goes to the page.
            body = {key: value for key, value in copy.deepcopy(seal).items() if key != "mac"}
            for row in body["rows"]:
                row.pop("catalog_item_wording", None)
            older = {**body, "mac": s.pricing_analysis_seal_mac(s.pricing_analysis_seal_key(), scope, body)}
            answers = []
            for each in (seal, older):
                verified = s.verified_pricing_analysis_seal(each, scope=scope, session_id="")
                status, answer = self.normalize(flow.world, {
                    **flow.world.steps._payload(record), **quote_steps.confirmed_basis(basis),
                    "session_id": quote_steps.deferral_session_id(record), "pricing_analysis_seal": each})
                answers.append((s.pricing_ledger_seal_grants(verified, s.empty_pricing_ledger("new")), status, json.loads(answer)["line_items"]))
            self.assertEqual(answers[0], answers[1])
            self.assertEqual((answers[0][0]["b2"]["grant"]["catalog_item_id"], answers[0][1]), ("workspace-row", 200))

    def test_another_list_gives_a_name_in_another_script_only_its_own_price(self):
        # The two names differ only in the words of the other script, which the English name alone does not say.
        plain, woven = "Carpet \u5e73\u7eb9", "Carpet \u7f16\u7ec7"
        with self.flow(canned(("b2", plain, "workspace-row", 12, "sqm")), (item(description=plain),)) as flow:
            self.assertEqual(flow.price()["b2"]["unit_price_override"], 20.0)
            for name, rows, price in (("both", (item(31.0, id="a", description=woven), item(32.0, id="b", description=plain)), 32.0),
                                      ("only the other", (item(31.0, id="a", description=woven),), None)):
                with self.subTest(list=name):
                    flow.switch(*rows)
                    self.assertEqual(flow.price()["b2"].get("unit_price_override"), price)

    def test_a_line_refused_its_item_is_counted_in_the_ais_unit_and_gets_no_price(self):
        # The AI measured 12 sqm and named an item sold by the piece: main takes the item off and counts the line in sqm.
        # An item of that name sold by the sqm in the next list is not one the analysis matched.
        with self.flow(canned(("b2", "Workspace printed graphics", "workspace-row", 12, "sqm")), (item(77.0, unit_hint="nos"),)) as flow:
            rows = flow.world.request(flow.rid).json("basis_json")["pricing_analysis_seal"]["rows"]
            self.assertEqual([row for row in rows if row["id"] == "b2"], [{"id": "b2", "quantity": 12.0, "unit": "sqm"}])
            for name, change in (("the same list", lambda: None), ("a list that has it by the sqm", lambda: flow.switch(item()))):
                with self.subTest(list=name):
                    change()
                    row = flow.price()["b2"]
                    self.assertEqual((row["quantity"], row["unit"], row.get("unit_price_override"), flow.grants()), (12, "sqm", None, {}))

    def test_a_quote_in_another_currency_needs_an_exchange_rate(self):
        # 14.40 x 1.3499 prints 19.44, and 5 of it are 97.20; converted whole it would be 97.19. Without a rate the
        # list's 72.00 was printed as USD 72.00.
        draft = canned(("b2", "Workspace printed graphics", "workspace-row", 5, "sqm"))
        for currency, rate, state, amount in (("USD", 1.3499, "completed", "97.2"), ("USD", None, "needs_input", None),
                                              ("SGD", None, "completed", "72.0")):
            with self.subTest(currency=currency, rate=rate), self.analysed(draft) as world:
                world.details.pop("quote_exchange_rate", None)
                world.details.update(quote_currency=currency, **({"quote_exchange_rate": rate} if rate else {}))
                flow = object.__new__(Flow)
                flow.test, flow.world, flow.charged = self, world, []
                flow.save_reference(world.authority.pricing_reference_id, item(14.4))
                flow.rid = world.create(world.straight()).request_id
                self.assertTrue(world.runner.run_once())
                self.assertEqual(flow.state(), state, flow.error())
                self.assertEqual(set(flow.grants()), {"b2"} if amount else set())
                if amount:
                    self.assertEqual(flow.printed()[0]["Workspace printed graphics"], amount)
                else:
                    self.assertEqual(world.artifacts.files, {})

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
            # A line moved to another real item since the analysis: the seal names the item it matched, on the
            # list of the analysis and on an edited one.
            flow.save_reference(flow.world.authority.pricing_reference_id, item(), {**wall, "sale_unit_price": 998.0, "internal_cost": 499.0})
            for name, moved in (("the analysis's list", copy.deepcopy(payload)), ("an edited list", self.price_job_input(flow)[0])):
                with self.subTest(moved_on=name):
                    line = next(line for section in moved["quote_basis_sections"] for line in section["lines"] if line["id"] == "b2")
                    line.update(pricing_keyword="wall-row", text="[ Painted timber wall ]", catalog_description="Painted timber wall",
                                pricing_reference_description="Painted timber wall")
                    row = next(row for row in moved["line_items"] if row["source_basis_line_id"] == "b2")
                    row.update(pricing_keyword="wall-row", description="Painted timber wall")
                    self.assertEqual(grants.issue(moved, seal, auth)[1], {})

    def test_a_price_job_whose_reference_is_gone_is_refused(self):
        with self.flow() as flow:
            flow.world.service.price(flow.context, idempotency_key=flow.world.key(), quote_request_id=flow.rid, **REVISIONS)
            self.assertTrue(delete_opened_pricing_reference(flow.world.fixture.storage, flow.world.authority.pricing_reference_id))
            self.assertTrue(flow.world.runner.run_once())
            self.assertEqual((flow.state(), flow.error(), flow.rows()),
                             ("needs_input", "PRICING_REFERENCE_UNAVAILABLE", None))


if __name__ == "__main__":
    unittest.main()
