"""The quote service's feature steps on the real staff cores (#306 slice D2b-2).

A synthetic request walks create, draft, confirm, price and export through the real `QuoteService`
and `QuoteJobRunner`, with `FeatureSteps` calling the staff app's own cores, on SQLite and (when
the disposable PostgreSQL 17 service is configured) on PostgreSQL as sqag_runtime. Each row of the
step outcome table has a case; the provider is a fake that counts calls. Names state the failure
each test prevents. All data is synthetic.
"""
from __future__ import annotations

import ast
import copy
import dataclasses
import hashlib
import inspect
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import quote_steps_support as sup
from tests import test_runtime_privilege_contract as runtime
from tests.publication_storage_support import s
from webapp import quote_service as qs
from webapp import quote_steps


class Crash(BaseException):
    """A worker process dying mid-step: not an Exception, so nothing in the runner handles it."""


def outcome(world, request_id):
    record = world.request(request_id)
    return record.state, world.job(record.active_job_id or last_job(world, request_id)).error_code


def last_job(world, request_id):
    with world.connections() as connection:
        rows = connection.execute(world.dialect.sql(
            "select job_id from public.sqag_quote_jobs where request_id=? order by created_at desc, job_id desc"),
            (request_id,)).fetchall()
    return qs._row(rows[0], ("job_id",))["job_id"]


def priced(world, **create):
    accepted = world.create(**create)
    world.runner.run_once()
    world.price(accepted.request_id)
    world.runner.run_once()
    record = world.request(accepted.request_id)
    assert (record.state, record.priced_basis_revision) == ("awaiting_confirmation", 1), record
    return accepted.request_id


class StepsCases:
    database_url = None

    def world(self):
        return sup.composed_world(self.database_url, self.admin_opener())

    def admin_opener(self):
        return None

    def test_confirm_first_walk_runs_the_real_cores_and_writes_no_staff_rows(self):
        with self.world() as world:
            staff_rows = world.staff_rows()
            accepted = world.create(notes="Synthetic note: confirm the back wall graphics.")
            rid = accepted.request_id
            world.runner.run_once()
            record = world.request(rid)
            self.assertEqual(record.state, "awaiting_confirmation")
            basis = record.json("basis_json")
            self.assertEqual(basis["status"], "drafted")
            self.assertFalse([key for key in basis if key.startswith("_")])
            # One paid call, marked before it ran; the notes reached the analysis as known details.
            self.assertEqual(world.provider.call_count, 1)
            self.assertEqual(world.spend.marks, [(rid, 0)])
            sent = world.provider.call_args.args[0]
            self.assertEqual(sent["project"]["known_details"], "Synthetic note: confirm the back wall graphics.")
            self.assertEqual(len(sent["images"]), 1)

            world.price(rid)
            world.runner.run_once()
            record = world.request(rid)
            self.assertEqual((record.state, record.priced_basis_revision), ("awaiting_confirmation", 1))
            # The priced rows are what the staff normalize route answers for the same basis and reference.
            body = {**world.steps._payload(record), **quote_steps.confirmed_basis(basis)}
            status, response = self.normalize(world, body)
            self.assertEqual(status, 200, response)
            self.assertEqual(record.json("priced_json")["line_items"], json.loads(response)["line_items"])

            world.export(rid, ("xlsx", "pdf"))
            world.runner.run_once()
            record = world.request(rid)
            self.assertEqual(record.state, "completed")
            artifacts = record.json("result_json")["artifacts"]
            for kind, content in (("xlsx", sup.SERVICE_XLSX), ("pdf", sup.SERVICE_PDF)):
                digest = hashlib.sha256(content).hexdigest()
                self.assertEqual(world.artifacts.files[(rid, kind)], (content, digest))
                self.assertEqual((artifacts[kind]["bytes"], artifacts[kind]["sha256"]), (len(content), digest))
                self.assertEqual(world.service.artifact(world.staff(), rid, kind), artifacts[kind])
            self.assertEqual(world.briefs[-1]["tax"], {"label": "GST", "rate": 0.09})
            self.assertEqual(world.provider.call_count, 1)
            self.assertEqual(world.staff_rows(), staff_rows, "a service step wrote a staff quote, publication or run")

    def normalize(self, world, body):
        fixture = world.fixture
        headers = {"Cookie": f"{s.SESSION_COOKIE_NAME}={s.signed_cookie_value(fixture.auth)}",
                   "Content-Type": "application/json", "Origin": fixture.runner.base_url}
        headers[s.configured_csrf_header_name()] = s.csrf_token_for_cookie_header(headers["Cookie"])
        import http.client
        host, port = fixture.runner.server.server_address[:2]
        connection = http.client.HTTPConnection(host, port, timeout=60)
        try:
            connection.request("POST", "/api/line-items/normalize", body=json.dumps(body), headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_straight_through_walk_with_blank_tax_reaches_completed_in_one_run(self):
        with self.world() as world:
            world.authority.tax = None
            rid = world.create(world.straight()).request_id
            world.runner.run_once()
            record = world.request(rid)
            self.assertEqual((record.state, record.tax_rate), ("completed", None))
            # Blank tax reaches the generator as an explicit blank, never the reference's default rate.
            self.assertEqual(world.briefs[-1]["tax"], {"blank": True})
            self.assertEqual(world.renders, 1)
            self.assertEqual(set(record.json("result_json")["artifacts"]), {"xlsx"})

    def test_unusable_design_files_stop_before_any_spend_or_provider_call(self):
        with self.world() as world:
            digest = hashlib.sha256(sup.DESIGN).hexdigest()
            cases = (
                ("missing", sup.DESIGN, lambda: world.designs.files.pop(digest)),
                ("same size, other bytes", sup.DESIGN,
                 lambda: world.designs.files.__setitem__(digest, b"\x00" + sup.DESIGN[1:])),
                ("other size", sup.DESIGN, lambda: world.designs.files.__setitem__(digest, sup.DESIGN + b"\x00")),
                ("not an image", b"synthetic text, not a render", lambda: None),
            )
            for name, design, damage in cases:
                with self.subTest(design=name):
                    accepted = world.create(design=design)
                    damage()
                    world.runner.run_once()
                    self.assertEqual(outcome(world, accepted.request_id), ("needs_input", "DESIGN_REQUIRED"))
                    world.designs.add(sup.DESIGN)
            self.assertEqual((world.provider.call_count, world.spend.marks), (0, []))
            # A design file gone by export time stops the export before the generator runs.
            rid = priced(world)
            world.designs.files.clear()
            world.export(rid)
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "DESIGN_REQUIRED"))
            self.assertEqual(world.renders, 0)

    def test_pricing_reference_and_quote_detail_refusals_come_before_the_paid_call(self):
        with self.world() as world:
            reference = world.authority.pricing_reference_id
            world.authority.pricing_reference_id = "synthetic-missing-pricing"
            rid = world.create().request_id
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "PRICING_REFERENCE_UNAVAILABLE"))
            world.authority.pricing_reference_id = reference
            world.details["client"] = {**world.details["client"], "name": ""}
            rid = world.create().request_id
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "NEEDS_INPUT"))
            self.assertEqual((world.provider.call_count, world.spend.marks), (0, []))

    def test_unusable_analysis_fails_and_a_provider_error_never_calls_again(self):
        with self.world() as world:
            world.provider.side_effect = s.OpenAIAnalysisError(
                "synthetic unusable answer", diagnostics={"failure_boundary": "model_output_json"})
            rid = world.create().request_id
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("failed", "ANALYSIS_FAILED"))
            self.assertEqual(world.provider.call_count, 1)

            world.provider.side_effect = RuntimeError("synthetic transport failure")
            rid = world.create().request_id
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("failed", "RECOVERY_REQUIRED"))
            world.now += qs.LEASE_SECONDS
            while world.runner.run_once():
                pass
            self.assertEqual(world.provider.call_count, 2)

            # A worker dying inside the paid call: the reclaim ends it, never a second call.
            world.provider.side_effect = Crash()
            rid = world.create().request_id
            with self.assertRaises(Crash):
                world.runner.run_once()
            world.provider.side_effect = lambda *a, **k: self.fail("second paid call")
            world.now += qs.LEASE_SECONDS
            while world.runner.run_once():
                pass
            self.assertEqual(outcome(world, rid), ("failed", "RECOVERY_REQUIRED"))
            self.assertEqual(world.provider.call_count, 3)
            self.assertEqual([mark[1] for mark in world.spend.marks], [0, 1, 2])

    def test_export_outcomes_and_reruns(self):
        with self.world() as world:
            # Profile layout gone: the profile no longer resolves.
            rid = priced(world)
            with mock.patch.object(s, "write_database_profile_layout_for_generation", return_value=None):
                world.export(rid)
                world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "PRICING_REFERENCE_UNAVAILABLE"))

            # Quote details no longer complete at export: the generation guard asks for input.
            rid = priced(world)
            details = copy.deepcopy(world.details)
            world.details["client"] = {**world.details["client"], "name": ""}
            world.export(rid)
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "NEEDS_INPUT"))
            world.details = details

            # The generator asks for confirmation (exit 2): the request needs input.
            rid = priced(world)
            fake = world.fixture.generator.side_effect

            def confirm(command, **kwargs):
                fake(command, **kwargs)
                return subprocess.CompletedProcess(command, 2, stdout="Missing / Need Confirmation\n", stderr="")
            world.fixture.generator.side_effect = confirm
            world.export(rid)
            world.runner.run_once()
            world.fixture.generator.side_effect = fake
            self.assertEqual(outcome(world, rid), ("needs_input", "NEEDS_INPUT"))

            # A generator crash and a storage error are reruns; the next claim renders again.
            for name, patch in (
                    ("crash", mock.patch.object(s.subprocess, "run", side_effect=OSError("synthetic crash"))),
                    ("storage", mock.patch.object(s, "resolve_quote_template", side_effect=s.SqagStorageAccessError(
                        "synthetic storage outage", status=503, reason="quote_template_storage_unavailable")))):
                with self.subTest(rerun=name):
                    rid = priced(world)
                    renders = world.renders
                    world.export(rid)
                    with patch:
                        world.runner.run_once()
                    self.assertEqual(world.request(rid).state, "generating")
                    world.runner.run_once()
                    self.assertEqual(world.request(rid).state, "completed")
                    self.assertEqual(world.renders, renders + 1)

            # A worker dying in the generator: the reclaim reruns the render.
            rid = priced(world)
            world.export(rid)
            with mock.patch.object(s.subprocess, "run", side_effect=Crash()):
                with self.assertRaises(Crash):
                    world.runner.run_once()
            world.now += qs.LEASE_SECONDS
            world.runner.run_once()
            self.assertEqual(world.request(rid).state, "completed")

    def test_price_refusal_is_the_pricing_reference(self):
        with self.world() as world:
            rid = world.create().request_id
            world.runner.run_once()
            world.price(rid)
            with mock.patch.object(s, "payload_with_database_pricing_reference_detail", return_value=None):
                world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "PRICING_REFERENCE_UNAVAILABLE"))

    def test_real_generator_leaves_unconfirmed_catalogue_prices_for_a_person(self):
        # Staff confirm catalogue prices into a quote session's pricing ledger; a service request has
        # none yet (slice E), so its rows stay unmatched and the real generator asks for confirmation.
        with self.world() as world:
            world.fixture.generator.side_effect = sup.real_generator
            rid = priced(world)
            self.assertEqual({row["status"] for row in world.request(rid).json("priced_json")["line_items"]},
                             {"unmatched"})
            world.export(rid)
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "NEEDS_INPUT"))
            self.assertNotIn((rid, "xlsx"), world.artifacts.files)

    def test_export_gives_the_generator_what_the_staff_render_core_builds(self):
        with self.world() as world:
            rid = priced(world)
            world.export(rid)
            world.runner.run_once()
            self.assertEqual(world.request(rid).state, "completed")
            service_brief = world.briefs[-1]
            # The staff generate job's chain on the same request: profile defaults, checks, reference detail.
            record = world.request(rid)
            payload = {**world.steps._payload(record), **quote_steps.confirmed_basis(record.json("basis_json")),
                       "images": world.steps._images(record), "line_items": record.json("priced_json")["line_items"]}
            payload = s.generation_payload_with_profile_defaults(payload, world.fixture.auth)
            self.assertEqual(s.validate_generation_payload(payload, world.fixture.auth), [])
            payload = s.payload_with_database_pricing_reference_detail(payload, world.fixture.auth)
            root = world.fixture.root / "scratch" / "svc-staff-render"
            (root / "work").mkdir(parents=True)
            render = s.render_quote_files(payload, job_id="svc-staff-render", job_tmp=root / "work",
                                          output_dir=root / "svc-staff-render", auth_session=world.fixture.auth,
                                          brief_tax={"label": "GST", "rate": 0.09})
            self.assertIsInstance(render, s.QuoteRender)
            staff_brief = world.briefs[-1]
            for brief in (service_brief, staff_brief):
                brief["_webapp"].pop("job_id")
                for image in brief["_webapp"]["uploaded_images"]:
                    image.pop("path", None)
            self.assertEqual(service_brief, staff_brief)


class StepTableTest(unittest.TestCase):
    """The outcome table itself: every refusal the draft guards can give is mapped, and nothing unmapped is ok."""

    def test_every_draft_guard_category_has_a_row(self):
        categories = set()
        for function in (s.quote_job_preflight, s.quote_job_admission):
            for node in ast.walk(ast.parse(inspect.getsource(function))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "QuoteJobRefusal":
                    categories.add(node.args[1].value)
                if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple) and len(node.value.elts) == 2:
                    last = node.value.elts[1]
                    if isinstance(last, ast.Constant) and isinstance(last.value, str):
                        categories.add(last.value)
        self.assertTrue(categories)
        self.assertEqual(categories, set(quote_steps.DRAFT_REFUSALS))

    def steps(self, **cores):
        designs = sup.Designs()
        self.inputs = {"designs": [designs.add(sup.DESIGN)]}
        return quote_steps.FeatureSteps(
            cores=dataclasses.replace(quote_steps.FeatureCores.from_server(s), **cores), designs=designs,
            artifacts=sup.Artifacts(), spend=mock.Mock(), session_view=lambda request: None,
            quote_details=lambda request: {})

    def record(self, **values):
        fields = {name: None for name in qs.REQUEST_COLUMNS}
        fields.update(workspace_id="ws", request_id="qr_1", state="drafting", state_revision=1, basis_revision=1,
                      pricing_reference_id="book", profile_id="profile", inputs_json=json.dumps(self.inputs),
                      created_at=0, uploads_expire_at=1, expires_at=1, updated_at=0)
        fields.update(values)
        return qs.RequestRecord(**fields)

    def test_draft_result_rows(self):
        drafted = {"status": "drafted", "source": "openai", "line_items": [], "_forensic_pricing_counts": {}}
        cases = (
            (drafted, qs.StepOutcome("ok", {"status": "drafted", "source": "openai", "line_items": []})),
            ({**drafted, "source": "local", "ai_failed": True}, qs.StepOutcome("failed", error_code="ANALYSIS_FAILED")),
            ({"status": "blocked", "errors": ["Synthetic"], "error_reference": "ERR-0000000A"},
             qs.StepOutcome("failed", error_code="ANALYSIS_FAILED")),
            ({"status": "blocked", "errors": [s.PROFILE_SELECTION_ERROR_MESSAGE]},
             qs.StepOutcome("needs_input", error_code="PRICING_REFERENCE_UNAVAILABLE")),
            ({"status": "blocked", "errors": ["Synthetic"], "quoteCommercialReview": {}},
             qs.StepOutcome("needs_input", error_code="PRICING_REFERENCE_UNAVAILABLE")),
        )
        for result, expected in cases:
            with self.subTest(result=result):
                spend = []
                steps = self.steps(draft=lambda payload, auth, before_analysis, result=result: (
                    before_analysis(), s.QuoteDraft(result))[1])
                steps._spend = mock.Mock(record=spend.append)
                self.assertEqual(steps.draft(self.record()), expected)
                self.assertEqual(len(spend), 1)

    def test_design_digest_and_size_are_checked_whatever_the_media_check_says(self):
        for name, content in (("same size", b"\x00" + sup.DESIGN[1:]), ("other size", sup.DESIGN + b"\x00"),
                              ("missing", None)):
            with self.subTest(design=name):
                steps = self.steps(validate_designs=lambda payload: None,
                                   draft=lambda *a, **k: self.fail("the core ran on an unchecked design"))
                steps._designs.files = {digest: content for digest in steps._designs.files} if content else {}
                self.assertEqual(steps.draft(self.record()), qs.StepOutcome("needs_input", error_code="DESIGN_REQUIRED"))

    def test_unmapped_results_raise_never_a_silent_ok(self):
        draft_cases = (s.QuoteDraft({"status": "blocked", "errors": ["Synthetic new refusal"]}, "synthetic_new"),
                       s.QuoteDraft({"status": "blocked", "errors": ["Synthetic new refusal"]}),
                       s.QuoteDraft({"status": "synthetic"}))
        for drafted in draft_cases:
            with self.subTest(draft=drafted):
                steps = self.steps(draft=lambda *a, result=drafted, **k: result)
                with self.assertRaises(quote_steps.StepFailed):
                    steps.draft(self.record())
        for code, drafted in (("NEEDS_INPUT", s.QuoteDraft({}, "quote_details_missing")),
                              ("PRICING_REFERENCE_UNAVAILABLE", s.QuoteDraft({}, "exchange_rate_invalid")),
                              ("DESIGN_REQUIRED", s.QuoteDraft({}, "image_limit"))):
            steps = self.steps(draft=lambda *a, result=drafted, **k: result)
            self.assertEqual(steps.draft(self.record()), qs.StepOutcome("needs_input", error_code=code))
        stop = s.QuoteRenderStop("synthetic_stop")
        steps = self.steps(render=lambda *a, **k: stop, generation_defaults=lambda payload, auth: payload,
                           generation_errors=lambda payload, auth: [], resolve_pricing=lambda payload, auth: payload)
        basis = json.dumps({"quote_basis_sections": [], "line_items": []})
        with tempfile.TemporaryDirectory() as root:
            steps._cores = dataclasses.replace(steps._cores, work_root=lambda: Path(root))
            with self.assertRaises(quote_steps.StepFailed):
                steps.export(self.record(basis_json=basis, priced_json=json.dumps({"line_items": []})), ("xlsx",), None)
            self.assertEqual(list(Path(root).iterdir()), [], "the export left its work folder behind")


class SQLiteQuoteStepsTest(StepsCases, unittest.TestCase):
    pass


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class PostgresQuoteStepsTest(StepsCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime.RuntimePrivilegeContractPostgresIntegrationTest.setUpClass()

    def setUp(self):
        self.runtime = runtime.RuntimePrivilegeContractPostgresIntegrationTest("runTest")
        self.addCleanup(self.runtime.doCleanups)
        self.runtime.setUp()
        self.database_url = runtime.safe_postgres_url("sqag_runtime", self.runtime.database_name)

    def admin_opener(self):
        return sup.postgres_admin_opener(
            runtime.safe_postgres_url(self.runtime.bootstrap_role, self.runtime.database_name))


if __name__ == "__main__":
    unittest.main()
