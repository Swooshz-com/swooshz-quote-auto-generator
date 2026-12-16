"""Feature-sourced caller shapes, default-deny (#306 slice C). Names state the failure each test prevents.

Synthetic data only: the draft reply, design model bytes and caller values are made here.
"""
import copy
from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
import unittest
from unittest import mock

# A module, not its classes: importing a TestCase class would run its tests twice.
from tests import test_model_intake as intake_fixtures
from tests import test_quote_api_contract
from webapp import api_catalogue, api_projection, api_schema, model_intake, quote_outcome
from webapp.ai_response_contracts import CUSTOMER, DRAFT_SYNTHESIS, Field, ResponseContract
from webapp.api_catalogue import CATALOGUE, FORBIDDEN_FIELDS, ApiCatalogue
from webapp.api_compat import compatibility_breaks
from webapp.api_projection import VIEWS, View, views
from webapp.api_spec import SPEC_PATH, build_spec

ROOT = Path(__file__).resolve().parents[1]
BASELINE = json.loads((ROOT / "docs/api/quotation-api-v1-baseline.json").read_text(encoding="utf-8"))
COMMITTED = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
# Values only the staff view may hold; none may reach a caller object.
CANARIES = ("canary-keyword-7f3a", "canary-finding-7f3a", "canary-section-7f3a")
NOTES = {"measurements": ["12 sqm"], "materials": [], "inclusions": [], "needs_confirmation": []}
UNRESOLVED = {"status": "unresolved", "unit_price": None, "amount": None, "display": "price to be discussed"}
# The API-owned fields of an estimate line; the #334 bucket and price status come from the quote outcome.
ESTIMATE_OWNED = {"needs_confirmation": [], "price": UNRESOLVED, "bucket": "review", "price_status": "unresolved"}


def draft_reply(**line_extra):
    """A synthetic draft reply carrying every internal field the AI sends."""
    return {
        "project": {"booth_width": 6, "booth_depth": 3},
        "quote_basis_sections": [{"id": "s1", "title": "Flooring", "lines": [
            {"id": "b1", "tag": "Include", "text": "Synthetic raised floor", "confidence_pct": 87, "quantity": 18,
             "unit": "sqm", "quantity_estimated": False, "booth_profile": False,
             "pricing_keyword": CANARIES[0], "model_part_ids": ["floor-1"], **line_extra},
            {"id": "b2", "tag": "Confirm", "text": "Synthetic lighting allowance", "confidence_pct": 40,
             "quantity": None, "unit": None, "quantity_estimated": None, "pricing_keyword": None, **line_extra},
        ]}],
        "line_items": [{"section": CANARIES[2], "quantity": 18, "unit": "sqm", "description": "Synthetic raised floor",
                        "pricing_keyword": CANARIES[0], "source_basis_line_id": "b1", "price_mode": "Priced",
                        "display_price": None}],
        "analysis_findings": [{"text": CANARIES[1], "id": None, "confidence_pct": 60}],
    }


def with_line_field(contract, path, key, field):
    """A copy of the contract with one more field on the object reached by path."""
    def rebuilt(node, rest):
        if not rest:
            return replace(node, fields=(*node.fields, (key, field)))
        children = []
        for name, child in node.fields:
            if name == rest[0]:
                child = (replace(child, item=rebuilt(child.item, rest[1:])) if child.kind == "array"
                         else rebuilt(child, rest[1:]))
            children.append((name, child))
        return replace(node, fields=tuple(children))
    return ResponseContract(contract.name, rebuilt(contract.root, path), contract.exact_decimals,
                            contract.measurement_rule)


def with_marker(contract, path, key, audiences):
    """A copy of the contract whose existing field at path/key carries the given marker."""
    def rebuilt(node, rest):
        children = []
        for name, child in node.fields:
            if not rest and name == key:
                child = replace(child, audiences=audiences)
            elif rest and name == rest[0]:
                child = (replace(child, item=rebuilt(child.item, rest[1:])) if child.kind == "array"
                         else rebuilt(child, rest[1:]))
            children.append((name, child))
        return replace(node, fields=tuple(children))
    return ResponseContract(contract.name, rebuilt(contract.root, path), contract.exact_decimals,
                            contract.measurement_rule)


BASIS_PATH = ("quote_basis_sections", "lines")
ITEM_PATH = ("line_items",)


def lines(admitted):
    return [line for section in admitted["quote_basis_sections"] for line in section["lines"]]


def keys_at_any_depth(value):
    if isinstance(value, dict):
        yield from value
        for child in value.values():
            yield from keys_at_any_depth(child)
    elif isinstance(value, list):
        for child in value:
            yield from keys_at_any_depth(child)


def differences(old, new, path=""):
    if isinstance(old, dict) and isinstance(new, dict):
        return [item for key in sorted(old.keys() | new.keys())
                for item in (differences(old[key], new[key], f"{path}/{key}") if key in old and key in new
                             else [f"{path}/{key}"])]
    return [] if old == new else [path]


class DefaultDenyTest(unittest.TestCase):
    def test_an_unmarked_new_feature_field_reaches_the_staff_view_only(self):
        note = Field("string", nullable=True, optional=True)
        for path, component in ((BASIS_PATH, "BasisLine"), (ITEM_PATH, "EstimateLine")):
            with self.subTest(component=component):
                contract = with_line_field(DRAFT_SYNTHESIS, path, "finish_note", note)
                reply = draft_reply()
                for line in (lines(reply) if path == BASIS_PATH else reply["line_items"]):
                    line["finish_note"] = "Synthetic staff-only finish"
                staff = contract.admit(reply)
                staff_lines = lines(staff) if path == BASIS_PATH else staff["line_items"]
                self.assertEqual(staff_lines[0]["finish_note"], "Synthetic staff-only finish")
                # The customer spec does not change at all, and the caller object leaves the field out.
                self.assertEqual(build_spec(views=views(contract)), build_spec())
                view = views(contract)[component]
                owned = NOTES if component == "BasisLine" else {**ESTIMATE_OWNED, "price": UNRESOLVED}
                self.assertNotIn("finish_note", view.project(staff_lines[0], owned))

    def test_a_marked_field_appears_as_an_optional_field_and_stays_compatible(self):
        note = Field("string", nullable=True, optional=True, audiences=CUSTOMER)
        for path, component in ((BASIS_PATH, "BasisLine"), (ITEM_PATH, "EstimateLine")):
            with self.subTest(component=component):
                contract = with_line_field(DRAFT_SYNTHESIS, path, "finish_note", note)
                spec = build_spec(views=views(contract))
                schema = spec["components"]["schemas"][component]
                self.assertEqual(schema["properties"]["finish_note"],
                                 {"anyOf": [{"type": "string"}, {"type": "null"}]})
                self.assertNotIn("finish_note", schema["required"])
                self.assertEqual(differences(build_spec(), spec),
                                 [f"/components/schemas/{component}/properties/finish_note"])
                self.assertEqual(compatibility_breaks(BASELINE, spec), [])
                self.assertEqual(compatibility_breaks(COMMITTED, spec), [])

    def test_internal_names_can_never_be_marked_for_a_caller(self):
        for key in ("confidence_pct", "pricing_keyword"):
            for path in (BASIS_PATH, ITEM_PATH, ("analysis_findings",)):
                if key not in dict(api_projection._entry(DRAFT_SYNTHESIS.root, *path).fields):
                    continue
                with self.subTest(key=key, path=path), self.assertRaisesRegex(ValueError, "must stay internal"):
                    views(with_marker(DRAFT_SYNTHESIS, path, key, CUSTOMER))
        names = {*FORBIDDEN_FIELDS, "Supplier_Notes", "gst_amount", "markup_pct", "unit_cost_internal",
                 "ai_confidence", "review_choices_v2",
                 # Plural, camelCase and other-separator forms of internal words and names (G2 F2).
                 "pricing_keywords", "unit_costs", "costs", "markups", "suppliers", "confidences", "unitCost",
                 "gstAmount", "GSTAmount", "supplierNotes", "internal-note", "match_score", "ai_suggestion",
                 "pricingKeyword",
                 # The pricing reference's own matching data and margin (G2 L5).
                 "match_terms", "object_families", "objectFamily", "margin", "margin_pct",
                 # A capital inside an internal word, odd capitals and run-together forms (slice C round 2
                 # M1, L6): the plain lower-case letters are checked as well as the camelCase split.
                 "markUp", "MarkUp", "markUp_pct", "unit_markUp", "workSpace_id", "COSTs", "unitcost",
                 "unitcosts", "supplierNotes2", "SUPPLIERNOTES", "aiSpend", "rawSource", "gstamount",
                 # Not a plain identifier: refused rather than guessed at.
                 "unit label", "unit.cost", "", "_"}
        for name in sorted(names):
            for path in (BASIS_PATH, ITEM_PATH):
                with self.subTest(name=name, path=path), self.assertRaisesRegex(ValueError, "must stay internal"):
                    views(with_line_field(DRAFT_SYNTHESIS, path, name, Field("string", optional=True,
                                                                             audiences=CUSTOMER)))
        # Nested: an unsafe name inside a marked or an unmarked object is still refused.
        for outer in (CUSTOMER, frozenset()):
            nested = Field("object", optional=True, audiences=outer,
                           fields=(("supplier", Field("string", audiences=CUSTOMER)),))
            with self.subTest(outer=outer), self.assertRaisesRegex(ValueError, "must stay internal"):
                views(with_line_field(DRAFT_SYNTHESIS, BASIS_PATH, "detail", nested))
        # A safe name in any form stays markable: the guard is not a blanket refusal.
        for name in ("unit_label", "areaSqm", "line_id", "address", "status", "glass_panels"):
            with self.subTest(name=name):
                self.assertTrue(api_projection.caller_safe(name))
        with self.assertRaisesRegex(ValueError, "Unknown audience"):
            views(with_line_field(DRAFT_SYNTHESIS, BASIS_PATH, "detail",
                                  Field("string", optional=True, audiences=frozenset({"public"}))))

    def test_a_view_cannot_publish_an_internal_name_by_rename_or_api_owned_field(self):
        base = VIEWS["BasisLine"]
        for change in ({"renames": (("text", "supplier_notes"),)}, {"renames": (("confidence_pct", "score"),)},
                       {"owned": (("markup", base.owned[0][1]),)}, {"owned": (("description", base.owned[0][1]),)},
                       {"hints": (("pricing_keyword", {"maxLength": 1}),)}, {"audience": "staff"},
                       {"nullable": frozenset({"confidence_pct"})}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(base, **change)

    def test_the_committed_line_shapes_are_built_from_the_marked_features(self):
        schemas = COMMITTED["components"]["schemas"]
        for name, view in VIEWS.items():
            with self.subTest(component=name):
                self.assertEqual(schemas[name], view.schema())
        self.assertEqual(VIEWS["BasisLine"].keys(), ("description", "quantity", "unit", "measurements", "materials",
                                                     "inclusions", "needs_confirmation"))
        self.assertEqual(VIEWS["EstimateLine"].keys(), ("quantity", "unit", "description", "needs_confirmation",
                                                        "price", "bucket", "price_status"))


class ProjectionTest(unittest.TestCase):
    def check(self, name, value):
        api_schema.check(COMMITTED["components"]["schemas"][name], value, root=COMMITTED)

    def test_real_projected_outputs_hold_only_published_keys_and_match_the_spec(self):
        admitted = DRAFT_SYNTHESIS.admit(draft_reply())
        outputs = []
        for line in lines(admitted):
            outputs.append(("BasisLine", VIEWS["BasisLine"].project(line, NOTES)))
        priced = {"status": "priced", "unit_price": "10.00", "amount": "180.00"}
        for line, price in zip(admitted["line_items"] * 2, (priced, UNRESOLVED)):
            outputs.append(("EstimateLine", VIEWS["EstimateLine"].project(
                line, {**ESTIMATE_OWNED, "price": price})))
        self.assertEqual(outputs[0][1], {"description": "Synthetic raised floor", "quantity": 18, "unit": "sqm",
                                         **NOTES})
        # The second basis line's null quantity and unit are kept as null; admission dropped nothing caller-facing.
        self.assertEqual((outputs[1][1]["quantity"], outputs[1][1]["unit"]), (None, None))
        forbidden = set(FORBIDDEN_FIELDS) | api_projection.NEVER_CALLER
        for name, output in outputs:
            with self.subTest(component=name, output=output):
                self.check(name, output)
                self.assertEqual(tuple(output), VIEWS[name].keys())
                self.assertFalse(forbidden & {key.lower() for key in keys_at_any_depth(output)})
                text = json.dumps(output)
                for canary in CANARIES:
                    self.assertNotIn(canary, text)

    def test_a_projection_is_a_fresh_object_and_refuses_wrong_api_owned_values(self):
        line = DRAFT_SYNTHESIS.admit(draft_reply())["quote_basis_sections"][0]["lines"][0]
        owned = copy.deepcopy(NOTES)
        before = copy.deepcopy((line, owned))
        output = VIEWS["BasisLine"].project(line, owned)
        output["measurements"].append("changed")
        output["description"] = "changed"
        self.assertEqual((line, owned), before)
        view = VIEWS["BasisLine"]
        for bad in ({key: NOTES[key] for key in list(NOTES)[:-1]}, {**NOTES, "markup": "1.2"}):
            with self.subTest(owned=bad), self.assertRaises(ValueError):
                view.project(line, bad)
        with self.assertRaisesRegex(ValueError, "Missing 'text'"):
            view.project({key: value for key, value in line.items() if key != "text"}, NOTES)
        # A value of the wrong kind cannot carry unmarked detail through a marked field.
        for key, bad in (("text", {"text": "x", "supplier": "private.test"}), ("text", ["x"]),
                         ("quantity", "12"), ("quantity", True), ("unit", {"unit": "sqm"})):
            with self.subTest(key=key, value=bad), self.assertRaisesRegex(ValueError, "does not match"):
                view.project({**line, key: bad}, NOTES)

    def test_estimate_line_nulls_where_the_spec_publishes_null(self):
        # Slice C round 1 L1: the spec publishes EstimateLine quantity and unit as nullable, so the
        # projection accepts null for them (an unknown scope is an unresolved line) and the output passes.
        line = DRAFT_SYNTHESIS.admit(draft_reply())["line_items"][0]
        for key in ("quantity", "unit"):
            schema = COMMITTED["components"]["schemas"]["EstimateLine"]["properties"][key]
            self.assertIn({"type": "null"}, schema["anyOf"])
            output = VIEWS["EstimateLine"].project({**line, key: None}, {**ESTIMATE_OWNED, "price": UNRESOLVED})
            with self.subTest(key=key):
                self.assertIsNone(output[key])
                self.check("EstimateLine", output)
        missing = {key: value for key, value in line.items() if key not in ("quantity", "unit")}
        output = VIEWS["EstimateLine"].project(missing, {**ESTIMATE_OWNED, "price": UNRESOLVED})
        self.assertEqual((output["quantity"], output["unit"]), (None, None))
        self.check("EstimateLine", output)
        # Null stays refused where the spec does not publish it.
        with self.assertRaisesRegex(ValueError, "does not match"):
            VIEWS["EstimateLine"].project({**line, "description": None}, {**ESTIMATE_OWNED, "price": UNRESOLVED})

    def test_estimate_wording_and_price_to_be_discussed_stay_exact(self):
        schemas = COMMITTED["components"]["schemas"]
        self.assertEqual(schemas["UnresolvedPrice"]["properties"]["display"],
                         {"const": "price to be discussed", "type": "string"})
        self.assertEqual(schemas["CustomerEstimateView"]["properties"]["notice"]["const"],
                         "Estimate only. Subject to scope and price confirmation.")
        self.assertEqual(schemas["Totals"]["properties"]["label"]["const"],
                         "Known-priced subtotal; excludes unresolved items and tax")
        self.assertEqual(COMMITTED["x-money-policy"]["unresolved_display"], "price to be discussed")
        line = DRAFT_SYNTHESIS.admit(draft_reply())["line_items"][0]
        for display in ("Price to be discussed", "price to be discussed ", "TBD", "0.00"):
            output = VIEWS["EstimateLine"].project(line, {**ESTIMATE_OWNED,
                                                          "price": UNRESOLVED | {"display": display}})
            with self.subTest(display=display), self.assertRaises(api_schema.SchemaViolation):
                self.check("EstimateLine", output)
        for price in ({"status": "unresolved", "unit_price": "0.00", "amount": "0.00", "display": "price to be discussed"},
                      {"status": "priced", "unit_price": "10.00", "amount": None}):
            output = VIEWS["EstimateLine"].project(line, {**ESTIMATE_OWNED, "price": price})
            with self.subTest(price=price), self.assertRaises(api_schema.SchemaViolation):
                self.check("EstimateLine", output)


RECEIPT = "a" * 64  # a deferral receipt's shape; the outcome reads its form, never its key
INTERNAL_CANARY = "CANARY-PRICE-REF-7f3a"  # a price-ref id: internal, never in a caller object


def money_row(line_id, text, quantity, unit, authority, **extra):
    return {"section": "Flooring", "description": text, "quantity": quantity, "unit": unit,
            "source_basis_line_id": line_id, "pricing_authority": authority, **extra}


def money_draft(*, drop=(), rows_extra=()):
    """A synthetic priced draft: a catalogue price, a staff price, an Included line, a line priced
    later (deferred) and one with no price at all, each in its own Output row."""
    lines = [
        {"id": "p1", "tag": "Include", "text": "Synthetic raised floor", "quantity": 12, "unit": "sqm",
         "confidence_pct": 88},
        {"id": "p2", "tag": "Include", "text": "Synthetic counter", "quantity": 1, "unit": "nos"},
        {"id": "p3", "tag": "Include", "text": "Synthetic power point", "quantity": 2, "unit": "nos"},
        {"id": "p4", "tag": "Custom", "custom_pricing": True, "custom_confirmed": True,
         "text": "Synthetic feature wall", "quantity": 1, "unit": "set"},
        {"id": "p5", "tag": "Include", "text": "Synthetic lighting", "quantity": 3, "unit": "nos"},
    ]
    rows = [
        money_row("p1", "Synthetic raised floor", 12, "sqm", {
            "variant": "catalog", "catalog_item_id": INTERNAL_CANARY, "price": 10.5, "currency": "SGD"}),
        money_row("p2", "Synthetic counter", 1, "nos", {"variant": "manual", "price": "450.00", "currency": "SGD"}),
        money_row("p3", "Synthetic power point", 2, "nos", {"variant": "included"}),
        money_row("p4", "Synthetic feature wall", 1, "set", {"variant": "none"}, deferred_pricing=RECEIPT),
        money_row("p5", "Synthetic lighting", 3, "nos", {"variant": "none"}),
    ]
    keep = [index for index, line in enumerate(lines) if line["id"] not in drop]
    return {"project": {"booth_width": 6, "booth_depth": 3},
            "quote_basis_sections": [{"id": "s1", "title": "Flooring", "lines": [lines[i] for i in keep]}],
            "line_items": [rows[i] for i in keep] + list(rows_extra)}


GST = {"label": "GST", "rate": "0.09"}


class MoneyProjectionTest(unittest.TestCase):
    """#334 Gap A (E5 S7): an API caller's estimate money, built from the #334 quote outcome."""

    def money(self, draft, currency="SGD", tax=GST):
        from webapp import server
        outcome = server.draft_quote_outcome(draft)
        return outcome, api_projection.estimate_money(outcome, draft["line_items"], currency=currency, tax=tax)

    def check(self, name, value):
        api_schema.check(COMMITTED["components"]["schemas"][name], value, root=COMMITTED)

    def estimate_view(self, draft, money):
        """The whole CustomerEstimateView a caller would read: feature fields plus the money."""
        template = draft_reply()["line_items"][0]
        admitted = DRAFT_SYNTHESIS.admit({**draft_reply(), "line_items": [
            {**template, **{key: row[key] for key in ("section", "description", "quantity", "unit",
                                                     "source_basis_line_id")}} for row in draft["line_items"]]})
        lines = [VIEWS["EstimateLine"].project(row, {"needs_confirmation": [], **money_line})
                 for row, money_line in zip(admitted["line_items"], money["lines"], strict=True)]
        return {"quote_request_id": "qr-example", "status": "completed", "document_type": "estimate",
                "notice": "Estimate only. Subject to scope and price confirmation.",
                "currency": money["currency"], "currency_decimal_places": money["currency_decimal_places"],
                "lines": lines, "totals": money["totals"], "tax": money["tax"],
                "expires_at": "2026-12-06T00:00:00Z", "links": {}}

    def test_unresolved_lines_are_null_priced_to_be_discussed_and_left_out_of_every_total(self):
        # S7-1: priced lines, one deferred, one with no price, one Included.
        draft = money_draft()
        _, money = self.money(draft)
        self.assertEqual([line["price_status"] for line in money["lines"]],
                         ["priced", "priced", "included", "deferred", "unresolved"])
        prices = [line["price"] for line in money["lines"]]
        self.assertEqual(prices[0], {"status": "priced", "unit_price": "10.50", "amount": "126.00"})
        self.assertEqual(prices[1], {"status": "priced", "unit_price": "450.00", "amount": "450.00"})
        # Included is a verified price of nothing, never a placeholder for an unknown one.
        self.assertEqual(prices[2], {"status": "priced", "unit_price": "0.00", "amount": "0.00"})
        for price in prices[3:]:
            self.assertEqual(price, UNRESOLVED, "an unresolved line was priced, zeroed or dropped")
        self.assertEqual(money["totals"], {
            "status": "partial", "known_subtotal": "576.00", "subtotal": None, "total": None,
            "unresolved_line_count": 2, "label": "Known-priced subtotal; excludes unresolved items and tax"})
        self.assertEqual(money["tax"], {"label": "GST", "rate": "0.09", "amount": None})
        self.assertEqual((money["currency"], money["currency_decimal_places"]), ("SGD", 2))
        test_quote_api_contract.check_estimate(self.estimate_view(draft, money))

    def test_a_fully_priced_estimate_has_decimal_totals_and_tax(self):
        draft = money_draft(drop=("p4", "p5"))
        _, money = self.money(draft)
        self.assertEqual(money["totals"], {
            "status": "complete", "known_subtotal": "576.00", "subtotal": "576.00", "total": "627.84",
            "unresolved_line_count": 0, "label": "Known-priced subtotal; excludes unresolved items and tax"})
        self.assertEqual(money["tax"], {"label": "GST", "rate": "0.09", "amount": "51.84"})
        test_quote_api_contract.check_estimate(self.estimate_view(draft, money))
        # Blank tax: no tax object and the total is the subtotal.
        _, money = self.money(draft, tax=None)
        self.assertIsNone(money["tax"])
        self.assertEqual((money["totals"]["subtotal"], money["totals"]["total"]), ("576.00", "576.00"))
        test_quote_api_contract.check_estimate(self.estimate_view(draft, money))
        # Half-up on each line: 0.3 x 1.25 = 0.375 -> 0.38; tax 0.0342 -> 0.03.
        draft = money_draft(drop=("p2", "p3", "p4", "p5"))
        draft["line_items"][0]["pricing_authority"]["price"] = "1.25"
        draft["line_items"][0]["quantity"] = draft["quote_basis_sections"][0]["lines"][0]["quantity"] = 0.3
        _, money = self.money(draft, tax={"label": "GST", "rate": "0.09"})
        self.assertEqual(money["lines"][0]["price"], {"status": "priced", "unit_price": "1.25", "amount": "0.38"})
        self.assertEqual(money["tax"]["amount"], "0.03")
        self.assertEqual(money["totals"]["total"], "0.41")

    def test_a_line_in_another_currency_is_unresolved_and_never_summed(self):
        # S7-2.
        usd = money_row("p6", "Synthetic imported sign", 2, "nos", {
            "variant": "catalog", "catalog_item_id": "CAT-SIGN", "price": 99, "currency": "USD"})
        draft = money_draft(drop=("p4", "p5"), rows_extra=(usd,))
        draft["quote_basis_sections"][0]["lines"].append(
            {"id": "p6", "tag": "Include", "text": "Synthetic imported sign", "quantity": 2, "unit": "nos"})
        _, money = self.money(draft)
        self.assertEqual((money["lines"][-1]["price_status"], money["lines"][-1]["price"]), ("unresolved", UNRESOLVED))
        self.assertEqual((money["totals"]["known_subtotal"], money["totals"]["unresolved_line_count"],
                          money["totals"]["total"]), ("576.00", 1, None))
        # The quote's own currency differs from every priced line's: none of them is summed.
        _, money = self.money(money_draft(drop=("p3", "p4", "p5")), currency="USD")
        self.assertEqual([line["price"] for line in money["lines"]], [UNRESOLVED, UNRESOLVED])
        self.assertEqual((money["currency"], money["totals"]["known_subtotal"], money["totals"]["unresolved_line_count"]),
                         ("USD", None, 2))

    def test_a_row_the_outcome_cannot_tie_to_one_line_is_unresolved(self):
        # An Output row with no basis line, two rows for one line, and a row whose size differs from
        # its line's (the outcome prices the line's size, the document shows the row's): never priced.
        orphan = money_row("p9", "Synthetic stray row", 1, "nos", {"variant": "manual", "price": 5, "currency": "SGD"})
        twin = money_row("p2", "Synthetic counter", 1, "nos", {"variant": "manual", "price": "450.00", "currency": "SGD"})
        draft = money_draft(drop=("p4", "p5"), rows_extra=(orphan, twin))
        draft["line_items"][0]["quantity"] = 10
        _, money = self.money(draft)
        self.assertEqual([(line["bucket"], line["price_status"]) for line in money["lines"]], [
            ("matched", "unresolved"), ("review", "unresolved"), ("matched", "included"),
            ("review", "unresolved"), ("review", "unresolved")])
        self.assertEqual((money["totals"]["known_subtotal"], money["totals"]["unresolved_line_count"]), ("0.00", 4))
        self.assertEqual(money["lines"][0]["price"], UNRESOLVED)
        # Inputs that cannot make an estimate are refused, never answered with an empty one.
        for kwargs in ({"currency": "sgd"}, {"tax": {"label": "", "rate": "0.09"}}, {"tax": {"label": "GST", "rate": "9"}}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.money(money_draft(), **{"currency": "SGD", "tax": GST, **kwargs})
        with self.assertRaises(ValueError):
            self.money(money_draft(drop=("p1", "p2", "p3", "p4", "p5")))

    def test_a_caller_line_carries_its_bucket_and_price_status_and_nothing_internal(self):
        # S7-4 (owner #334 Q5 a): bucket and price status only; the quantity rule, evidence, confidence
        # and price-ref id stay internal.
        draft = money_draft()
        outcome, money = self.money(draft)
        internal = {"quantity_rule", "evidence_refs", "confidence", "price_ref_id", "line_id", "section_id",
                    "billable", "unit_price", "amount", "quantity", "unit"}
        for line in money["lines"]:
            self.assertEqual(set(line), {"bucket", "price_status", "price"})
        view = self.estimate_view(draft, money)
        self.check("CustomerEstimateView", view)
        for line in view["lines"]:
            self.assertEqual(tuple(line), VIEWS["EstimateLine"].keys())
            self.assertFalse(internal - {"quantity", "unit"} & set(line))
        self.assertNotIn(INTERNAL_CANARY, json.dumps(view))
        schema = COMMITTED["components"]["schemas"]["EstimateLine"]
        self.assertEqual(schema["properties"]["bucket"], {"type": "string", "enum": list(quote_outcome.BUCKETS)})
        self.assertEqual(schema["properties"]["price_status"],
                         {"type": "string", "enum": list(quote_outcome.PRICE_STATUSES)})
        self.assertEqual(VIEWS["EstimateLine"].keys()[-2:], quote_outcome.CALLER_LINE_FIELDS)
        self.assertEqual(compatibility_breaks(BASELINE, COMMITTED), [])

    def test_the_caller_money_agrees_with_the_staff_outcome(self):
        # S7-5 at the projection: for each synthetic draft the caller's buckets, statuses and totals
        # are the staff outcome's, in decimal money.
        usd = money_row("p6", "Synthetic imported sign", 2, "nos", {
            "variant": "catalog", "catalog_item_id": "CAT-SIGN", "price": 99, "currency": "USD"})
        with_usd = money_draft(rows_extra=(usd,))
        with_usd["quote_basis_sections"][0]["lines"].append(
            {"id": "p6", "tag": "Include", "text": "Synthetic imported sign", "quantity": 2, "unit": "nos"})
        # PR 542 G2 L1 (b): an Included line with no size is unresolved for the caller, as in the outcome
        # and the workbook, which refuses the row.
        included_no_size = money_draft(drop=("p4", "p5"))
        included_no_size["quote_basis_sections"][0]["lines"][2].update(quantity=None, unit="")
        included_no_size["line_items"][2].update(quantity=None, unit="")
        cases = {"all": money_draft(), "complete": money_draft(drop=("p4", "p5")),
                 "included only": money_draft(drop=("p1", "p2", "p4", "p5")),
                 "nothing priced": money_draft(drop=("p1", "p2", "p3")), "second currency": with_usd,
                 "included no size": included_no_size}
        for name, draft in cases.items():
            with self.subTest(case=name):
                outcome, money = self.money(draft)
                entries = {entry["line_id"]: entry for bucket in quote_outcome.BUCKETS for entry in outcome[bucket]}
                for row, line in zip(draft["line_items"], money["lines"], strict=True):
                    entry = entries[row["source_basis_line_id"]]
                    self.assertEqual({key: line[key] for key in quote_outcome.CALLER_LINE_FIELDS},
                                     quote_outcome.caller_line_view(entry))
                totals = outcome["totals"]
                known = money["totals"]["known_subtotal"]
                priced_or_included = totals["priced_line_count"] + totals["included_line_count"]
                self.assertEqual(None if known is None else Decimal(known),
                                 Decimal(str(totals["known_subtotal"] or 0)).quantize(Decimal("0.01"))
                                 if priced_or_included else None)
                self.assertEqual(money["totals"]["unresolved_line_count"],
                                 totals["unresolved_line_count"] + totals["deferred_line_count"])
                self.assertEqual(money["totals"]["status"] == "complete", totals["complete"])
        _, money = self.money(included_no_size)
        self.assertEqual((money["lines"][2]["price_status"], money["lines"][2]["price"]), ("unresolved", UNRESOLVED))
        self.assertEqual((money["totals"]["status"], money["totals"]["unresolved_line_count"]), ("partial", 1))


class IntakeFormatTest(unittest.TestCase):
    def test_the_create_input_takes_exactly_the_kinds_the_model_intake_reads(self):
        design_model = COMMITTED["components"]["schemas"]["DesignModel"]
        self.assertEqual(design_model["properties"]["media_type"]["enum"],
                         [media for media, _ in model_intake.DESIGN_FORMATS.values()])
        largest = max(model_intake.LIMITS[key] for _, key in model_intake.DESIGN_FORMATS.values())
        self.assertEqual(COMMITTED["x-limits"]["design_model_bytes"], largest)
        self.assertEqual(design_model["properties"]["data_base64"]["maxLength"], 4 * -(-largest // 3))
        self.assertEqual(COMMITTED["components"]["schemas"]["CreateQuoteRequest"]["properties"]["design_model"],
                         {"$ref": "#/components/schemas/DesignModel"})
        samples = {"glb": intake_fixtures.glb(intake_fixtures.booth_glb_document()),
                   "zip": intake_fixtures.full_package()}
        self.assertEqual(set(samples), set(model_intake.DESIGN_FORMATS))
        for kind, data in samples.items():
            with self.subTest(kind=kind):
                self.assertEqual(model_intake.sniff(data), kind)
                self.assertIsInstance(model_intake.read_design(data), model_intake.DesignEvidence)

    def test_adding_a_kind_to_the_intake_adds_it_to_the_spec_as_an_additive_change(self):
        widened = {**model_intake.DESIGN_FORMATS, "blend": ("application/x-blender", "glb_bytes")}
        with mock.patch.object(model_intake, "DESIGN_FORMATS", widened):
            catalogue = ApiCatalogue(replace(op, request=api_catalogue.create_request()) if op.name == "create"
                                     else op for op in CATALOGUE.operations)
        spec = build_spec(catalogue=catalogue)
        self.assertEqual(differences(build_spec(), spec),
                         ["/components/schemas/DesignModel/properties/media_type/enum"])
        self.assertEqual(spec["components"]["schemas"]["DesignModel"]["properties"]["media_type"]["enum"],
                         [*(media for media, _ in model_intake.DESIGN_FORMATS.values()), "application/x-blender"])
        self.assertEqual(compatibility_breaks(BASELINE, spec), [])
        self.assertEqual(compatibility_breaks(COMMITTED, spec), [])
        # Taking a kind away again would break callers who send it.
        self.assertEqual(compatibility_breaks(spec, COMMITTED),
                         ["POST /api/v1/quote-requests body.design_model.media_type: "
                          "enum values removed: application/x-blender"])

    def test_a_kind_listed_without_a_reader_is_refused_plainly(self):
        widened = {**model_intake.DESIGN_FORMATS, "blend": ("application/x-blender", "glb_bytes"),
                   "fbx": ("application/octet-stream", "glb_bytes")}
        with mock.patch.object(model_intake, "DESIGN_FORMATS", widened):
            for data in (b"BLENDER-v300" + bytes(64), b"Kaydara FBX Binary  \0" + bytes(64)):
                with self.subTest(data=data[:8]), self.assertRaises(model_intake.IntakeRefused):
                    model_intake.read_design(data)


if __name__ == "__main__":
    unittest.main()
