"""Compatibility checker controls (#306 slice B). Runs in the fast "Quotation API spec" CI job."""
import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace

from webapp import api_catalogue
from webapp.api_catalogue import CATALOGUE, ApiCatalogue
from webapp.api_compat import compatibility_breaks
from webapp.api_spec import SPEC_PATH, build_spec
from scripts import check_api_compat

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = ROOT / "docs/api/quotation-api-v1-baseline.json"
BASELINE = build_spec()


def schemas(spec):
    return spec["components"]["schemas"]


def changed(mutate):
    spec = copy.deepcopy(BASELINE)
    mutate(spec)
    return compatibility_breaks(BASELINE, spec)


def one_of(spec):
    """The create body's rule: design_files, design_model or both."""
    return schemas(spec)["CreateQuoteRequest"]["anyOf"]


def jobs_get(spec):
    return spec["paths"]["/api/v1/jobs/{job_id}"]["get"]


def parameter(location, required):
    return {"name": "X-Request-Id" if location == "header" else "view", "in": location, "required": required,
            "schema": {"type": "string"}}


def add_operation(spec):
    spec["paths"]["/api/v1/quote-requests/{id}/history"] = {
        "get": copy.deepcopy(spec["paths"]["/api/v1/quote-requests/{id}"]["get"]) | {"operationId": "history"}}


BLOCKED = {
    "removed operation": (lambda s: s["paths"].pop("/api/v1/jobs/{job_id}"), "operation removed"),
    "renamed operation": (lambda s: s["paths"]["/api/v1/jobs/{job_id}"]["get"].update(operationId="poll_job"),
                          "operationId changed"),
    "stable moved to preview": (lambda s: s["paths"]["/api/v1/jobs/{job_id}"]["get"].update(
        {"x-stability": "preview"}), "moved to preview"),
    "removed request field": (lambda s: schemas(s)["CreateQuoteRequest"]["properties"].pop("notes"),
                              "field notes removed"),
    "removed response field": (lambda s: schemas(s)["JobView"]["properties"].pop("poll_after_seconds"),
                               "field poll_after_seconds removed"),
    "new required request field": (lambda s: (
        schemas(s)["QueueDraftRequest"]["properties"].update(reason={"type": "string"}),
        schemas(s)["QueueDraftRequest"]["required"].append("reason")), "field reason became required"),
    "request field became required": (lambda s: schemas(s)["CreateQuoteRequest"]["required"].append("notes"),
                                      "field notes became required"),
    "response field became optional": (lambda s: schemas(s)["AcceptedJob"]["required"].remove("links"),
                                       "field links became optional"),
    "narrowed request enum": (lambda s: schemas(s)["ExportRequest"]["properties"]["formats"]["items"]["enum"]
                              .remove("pdf"), "enum values removed: pdf"),
    "narrowed path enum": (lambda s: s["paths"]["/api/v1/quote-requests/{id}/artifacts/{kind}"]["get"]
                           ["parameters"][1]["schema"]["enum"].remove("pdf"), "enum values removed: pdf"),
    "narrowed response enum": (lambda s: schemas(s)["JobState"]["enum"].remove("failed"),
                               "enum values removed: failed"),
    "changed type": (lambda s: schemas(s)["Revision"].update(type="string"), "type changed"),
    "changed format": (lambda s: schemas(s)["Timestamp"].update(format="date"), "format changed"),
    "tighter request bound": (lambda s: schemas(s)["CreateQuoteRequest"]["properties"]["notes"].update(
        maxLength=100), "maxLength tightened"),
    "removed variant": (lambda s: schemas(s)["EstimateLine"]["properties"]["price"]["oneOf"].pop(),
                        "oneOf variant removed"),
    "new response variant": (lambda s: schemas(s)["EstimateLine"]["properties"]["price"]["oneOf"].append(
        {"type": "string"}), "variant added to a response"),
    "changed error status": (lambda s: (s["x-error-status-codes"]["409"].remove("BASIS_STALE"),
                                        s["x-error-status-codes"]["400"].append("BASIS_STALE")),
                             "error BASIS_STALE: status 409 changed to 400"),
    "removed error code": (lambda s: s["x-error-status-codes"]["503"].remove("RECOVERY_REQUIRED"),
                           "status 503 changed to removed"),
    "changed money rule": (lambda s: s["x-money-policy"].update(rounding="ROUND_HALF_EVEN"),
                           "money or rounding rule changed"),
    "lowered limit": (lambda s: s["x-limits"].update(files=4), "limit files: lowered"),
    "shrunk scope": (lambda s: s["x-scopes"]["quote.read"].remove("poll"), "lost operations poll"),
    "removed response": (lambda s: s["paths"]["/api/v1/jobs/{job_id}"]["get"]["responses"].pop("200"),
                         "response 200 removed"),
    "removed parameter": (lambda s: s["paths"]["/api/v1/quote-requests"]["post"]["parameters"].clear(),
                          "parameter Idempotency-Key removed"),
    "new required header parameter": (lambda s: jobs_get(s)["parameters"].append(parameter("header", True)),
                                      "parameter X-Request-Id added as required"),
    "new required query parameter": (lambda s: jobs_get(s)["parameters"].append(parameter("query", True)),
                                     "parameter view added as required"),
    "enum added to a free request field": (lambda s: schemas(s)["CreateQuoteRequest"]["properties"]
                                           ["client_reference"].update(enum=["design.test-001"]),
                                           "client_reference: enum added"),
    "enum added to a free optional field": (lambda s: schemas(s)["QueueDraftRequest"]["properties"]["notes"]
                                            .update(enum=["x"]), "notes: enum added"),
    "pattern added to a request field": (lambda s: schemas(s)["QueueDraftRequest"]["properties"]["notes"]
                                         .update(pattern="^[a-z]*$"), "notes: pattern changed"),
    "range tightened": (lambda s: schemas(s)["Revision"].update(minimum=2), "minimum tightened"),
    "length tightened from below": (lambda s: schemas(s)["CreateQuoteRequest"]["properties"]["notes"]
                                    .update(minLength=1), "minLength tightened"),
    "closed type widened to null in a response": (lambda s: schemas(s)["AcceptedJob"]["properties"]["status"]
                                                  .update(type=["string", "null"]), "type changed"),
    "removed error response header": (lambda s: s["components"]["responses"]["Error429"]["headers"]
                                      .pop("Retry-After"), "response 429 header Retry-After removed"),
    "removed success response header": (lambda s: s["paths"]["/api/v1/quote-requests"]["post"]["responses"]
                                        ["202"]["headers"].pop("Location"), "response 202 header Location removed"),
    "forbidden name removed": (lambda s: s["x-forbidden-fields"].remove("markup"),
                               "x-forbidden-fields: markup no longer forbidden"),
    # The one-of rule: a body valid before must stay valid, whatever order the branches take.
    "one-of branch needs another key": (lambda s: one_of(s)[0]["required"].append("notes"),
                                        "one-of rule tightened: a body with only {design_files} is refused"),
    "one-of branch swapped for another field": (lambda s: one_of(s)[1].update(required=["client_reference"]),
                                                "one-of rule tightened: a body with only {design_model}"),
    "one-of branch removed": (lambda s: one_of(s).pop(0), "a body with only {design_files} is refused"),
    "one-of rule added to an open request": (lambda s: schemas(s)["QueueDraftRequest"].update(
        anyOf=[{"required": ["notes"]}]), "drafts body: one-of rule tightened: a body with only {} is refused"),
    "one-of rule as oneOf": (lambda s: schemas(s)["CreateQuoteRequest"].update(oneOf=one_of(s)),
                             "oneOf of bare required branches is not supported"),
}

ALLOWED = {
    "new operation": add_operation,
    "new optional request field": lambda s: schemas(s)["QueueDraftRequest"]["properties"].update(
        reason={"type": "string"}),
    "new response field": lambda s: (schemas(s)["JobView"]["properties"].update(progress={"type": "integer"}),
                                     schemas(s)["JobView"]["required"].append("progress")),
    "new response enum value": lambda s: schemas(s)["JobState"]["enum"].append("cancelled"),
    "new request enum value": lambda s: schemas(s)["ExportRequest"]["properties"]["formats"]["items"]["enum"]
    .append("csv"),
    "looser request bound": lambda s: schemas(s)["CreateQuoteRequest"]["properties"]["notes"].update(maxLength=32768),
    "higher limit": lambda s: s["x-limits"].update(files=12),
    "new error code": lambda s: s["x-error-status-codes"]["429"].append("SLOW_DOWN"),
    "new scope operation": lambda s: s["x-scopes"]["quote.read"].append("history"),
    "description change": lambda s: s["paths"]["/api/v1/jobs/{job_id}"]["get"].update(summary="Poll a job"),
    "new optional parameter": lambda s: jobs_get(s)["parameters"].append(parameter("header", False)),
    "new response header": lambda s: jobs_get(s)["responses"]["200"]["headers"].update(
        {"X-Trace": {"schema": {"type": "string"}}}),
    "new forbidden name": lambda s: s["x-forbidden-fields"].append("cost_basis"),
    "new one-of branch": lambda s: one_of(s).append({"required": ["notes"]}),
    "one-of branches reordered": lambda s: one_of(s).reverse(),
    "one-of branch needs fewer keys": lambda s: (one_of(s).append({"required": ["notes", "client_reference"]}),
                                                 one_of(s)[-1]["required"].remove("notes")),
    "one-of rule removed": lambda s: schemas(s)["CreateQuoteRequest"].pop("anyOf"),
}


class CompatibilityTest(unittest.TestCase):
    def test_each_blocked_change_kind_fails(self):
        for name, (mutate, expected) in BLOCKED.items():
            with self.subTest(change=name):
                breaks = changed(mutate)
                self.assertTrue(any(expected in line for line in breaks), breaks)

    def test_each_allowed_change_kind_passes(self):
        for name, mutate in ALLOWED.items():
            with self.subTest(change=name):
                self.assertEqual(changed(mutate), [])

    def test_an_optional_parameter_that_becomes_required_fails(self):
        baseline, current = copy.deepcopy(BASELINE), copy.deepcopy(BASELINE)
        jobs_get(baseline)["parameters"].append(parameter("query", False))
        jobs_get(current)["parameters"].append(parameter("query", True))
        self.assertIn("GET /api/v1/jobs/{job_id}: parameter view became required",
                      compatibility_breaks(baseline, current))
        self.assertEqual(compatibility_breaks(current, baseline), [])

    def test_a_closed_request_object_cannot_start_refusing_extra_fields_it_accepted(self):
        baseline, current = copy.deepcopy(BASELINE), copy.deepcopy(BASELINE)
        schemas(baseline)["QueueDraftRequest"]["additionalProperties"] = True
        self.assertTrue(any("additionalProperties closed" in line
                            for line in compatibility_breaks(baseline, current)))
        self.assertEqual(compatibility_breaks(current, baseline), [])

    def test_a_one_of_change_from_the_feature_definition_is_checked(self):
        """The rule comes from the create Field's require_any; editing it there reaches the check."""
        def spec_with(groups):
            create = replace(api_catalogue.create_request(), require_any=groups)
            return build_spec(catalogue=ApiCatalogue(replace(op, request=create) if op.name == "create" else op
                                                     for op in CATALOGUE.operations))
        for groups in ((("design_files", "notes"), ("design_model",)), (("design_files",), ("client_reference",))):
            with self.subTest(groups=groups):
                self.assertTrue(any("one-of rule tightened" in line
                                    for line in compatibility_breaks(BASELINE, spec_with(groups))))
        self.assertEqual(compatibility_breaks(BASELINE, spec_with(
            (("design_files",), ("design_model",), ("notes",)))), [])

    def test_a_response_one_of_rule_cannot_be_loosened(self):
        baseline, current = copy.deepcopy(BASELINE), copy.deepcopy(BASELINE)
        for spec in (baseline, current):
            schemas(spec)["JobView"]["properties"]["progress"] = {"type": "integer"}
        schemas(baseline)["JobView"]["anyOf"] = [{"required": ["progress"]}]
        breaks = compatibility_breaks(baseline, current)
        self.assertTrue(any(line.startswith("GET /api/v1/jobs/{job_id} 200") and "one-of rule loosened" in line
                            for line in breaks), breaks)
        self.assertEqual(compatibility_breaks(current, baseline), [])

    def test_a_preview_operation_is_outside_the_promise(self):
        baseline = copy.deepcopy(BASELINE)
        add_operation(baseline)
        baseline["paths"]["/api/v1/quote-requests/{id}/history"]["get"]["x-stability"] = "preview"
        self.assertEqual(compatibility_breaks(baseline, copy.deepcopy(BASELINE)), [])

    def test_committed_spec_is_compatible_with_the_committed_baseline(self):
        self.assertEqual(compatibility_breaks(json.loads(BASELINE_PATH.read_text(encoding="utf-8")),
                                              json.loads(SPEC_PATH.read_text(encoding="utf-8"))), [])

    def test_cli_exits_1_and_names_each_break(self):
        with tempfile.TemporaryDirectory() as folder:
            spec = copy.deepcopy(BASELINE)
            spec["paths"].pop("/api/v1/jobs/{job_id}")
            spec_path, baseline_path = Path(folder) / "spec.json", Path(folder) / "baseline.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            baseline_path.write_text(json.dumps(BASELINE), encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()) as err:
                code = check_api_compat.main(["--spec", str(spec_path), "--baseline", str(baseline_path)])
            self.assertEqual(code, 1)
            self.assertIn("GET /api/v1/jobs/{job_id}: operation removed", err.getvalue())
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(check_api_compat.main(["--spec", str(baseline_path), "--baseline",
                                                        str(baseline_path)]), 0)


if __name__ == "__main__":
    unittest.main()
