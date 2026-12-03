"""Feature-sourced caller shapes, default-deny (#306 slice C). Names state the failure each test prevents.

Synthetic data only: the draft reply, design model bytes and caller values are made here.
"""
import copy
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest import mock

# A module, not its classes: importing a TestCase class would run its tests twice.
from tests import test_model_intake as intake_fixtures
from webapp import api_catalogue, api_projection, api_schema, model_intake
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
                owned = NOTES if component == "BasisLine" else {"needs_confirmation": [], "price": UNRESOLVED}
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
                                                        "price"))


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
                line, {"needs_confirmation": [], "price": price})))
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
            output = VIEWS["EstimateLine"].project({**line, key: None}, {"needs_confirmation": [], "price": UNRESOLVED})
            with self.subTest(key=key):
                self.assertIsNone(output[key])
                self.check("EstimateLine", output)
        missing = {key: value for key, value in line.items() if key not in ("quantity", "unit")}
        output = VIEWS["EstimateLine"].project(missing, {"needs_confirmation": [], "price": UNRESOLVED})
        self.assertEqual((output["quantity"], output["unit"]), (None, None))
        self.check("EstimateLine", output)
        # Null stays refused where the spec does not publish it.
        with self.assertRaisesRegex(ValueError, "does not match"):
            VIEWS["EstimateLine"].project({**line, "description": None}, {"needs_confirmation": [], "price": UNRESOLVED})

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
            output = VIEWS["EstimateLine"].project(line, {"needs_confirmation": [],
                                                          "price": UNRESOLVED | {"display": display}})
            with self.subTest(display=display), self.assertRaises(api_schema.SchemaViolation):
                self.check("EstimateLine", output)
        for price in ({"status": "unresolved", "unit_price": "0.00", "amount": "0.00", "display": "price to be discussed"},
                      {"status": "priced", "unit_price": "10.00", "amount": None}):
            output = VIEWS["EstimateLine"].project(line, {"needs_confirmation": [], "price": price})
            with self.subTest(price=price), self.assertRaises(api_schema.SchemaViolation):
                self.check("EstimateLine", output)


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
