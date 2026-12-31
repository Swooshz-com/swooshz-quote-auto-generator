"""The quote service's feature steps on the real staff cores (#306 slice D2b-2).

A synthetic request walks create, draft, confirm, price and export through the real `QuoteService`
and `QuoteJobRunner`, with `FeatureSteps` calling the staff app's own cores, on SQLite and (when
the disposable PostgreSQL 17 service is configured) on PostgreSQL as sqag_runtime. Each row of the
step outcome table has a case; the provider is a fake that counts calls. Names state the failure
each test prevents. All data is synthetic.
"""
from __future__ import annotations

import ast
import contextlib
import copy
import csv
import dataclasses
import hashlib
import inspect
import io
import json
import os
import subprocess
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from tests import quote_steps_support as sup
from tests import test_runtime_privilege_contract as runtime
from tests.gateway_test_support import FixtureHttpResponse, responses_envelope
from tests.publication_storage_support import s
from tests.test_api_projection import money_draft
from tests.test_webapp import delete_opened_pricing_reference
from webapp import api_projection, quote_outcome
from webapp import quote_service as qs
from webapp import quote_steps
from webapp.ai_gateway import OPENROUTER_RESPONSES_URL


class Crash(BaseException):
    """A worker process dying mid-step: not an Exception, so nothing in the runner handles it."""


def outcome(world, request_id):
    record = world.request(request_id)
    return record.state, world.job(record.active_job_id or last_job(world, request_id)).error_code


def timed_out(request):
    raise TimeoutError("synthetic provider timeout")


def http_status(status):
    def reply(request):
        raise urllib.error.HTTPError(OPENROUTER_RESPONSES_URL, status, "synthetic", {}, io.BytesIO(b"{}"))
    return reply


def unusable_reply(request):
    """A complete provider reply whose text is not the draft's JSON."""
    return FixtureHttpResponse(responses_envelope(json.loads(request.data)["model"], "Synthetic text, not JSON"))


def batches_answer(synthesis):
    """Each page batch gets one synthetic observation per page; the synthesis send gets `synthesis`."""
    def reply(request):
        body = json.loads(request.data)
        if "Synthesize a single quote basis" in json.dumps(body):
            return synthesis(request)
        pages = sum(part.get("type") == "input_image" for message in body["input"] for part in message["content"])
        return FixtureHttpResponse(responses_envelope(body["model"], json.dumps(
            {"observations": [f"Synthetic observation {n}" for n in range(pages)]})))
    return reply


def last_job(world, request_id):
    with world.connections() as connection:
        rows = connection.execute(world.dialect.sql(
            "select job_id from public.sqag_quote_jobs where request_id=? order by created_at desc, job_id desc"),
            (request_id,)).fetchall()
    return qs._row(rows[0], ("job_id",))["job_id"]


def deferral_draft():
    """A synthetic analysis: one line the reference prices by catalogue row, one it has no row for."""
    return {
        "quote_basis_sections": [
            {"id": "sec-floor", "title": "Floor Design", "lines": [
                {"id": "b1", "tag": "Include", "text": "Synthetic raised platform", "confidence_pct": 90,
                 "quantity": 36, "unit": "sqm"}]},
            {"id": "sec-gfx", "title": "Graphics", "lines": [
                {"id": "b2", "tag": "Confirm", "text": "Workspace printed graphics", "confidence_pct": 95,
                 "pricing_keyword": "workspace-row", "quantity": 12, "unit": "sqm"}]},
        ],
        "line_items": [
            {"section": "Floor Design", "description": "Synthetic raised platform", "quantity": 36, "unit": "sqm",
             "source_basis_line_id": "b1"},
            {"section": "Graphics", "description": "Workspace printed graphics", "quantity": 12, "unit": "sqm",
             "pricing_keyword": "workspace-row", "source_basis_line_id": "b2"},
        ],
    }


def priced(world, **create):
    accepted = world.create(**create)
    world.runner.run_once()
    world.price(accepted.request_id)
    world.runner.run_once()
    record = world.request(accepted.request_id)
    assert (record.state, record.priced_basis_revision) == ("awaiting_confirmation", 1), record
    return accepted.request_id


class PricedCaller:
    """One confirm-first service caller's drafted request, with admin edits to its price list.

    `charged` lists each admitted charge, `catalogues` the {row id: price} list each render was handed."""

    def __init__(self, test, world):
        self.test, self.world = test, world
        self.charged, self.catalogues, self.on_charge = [], [], lambda operation: None
        self.render = world.fixture.generator.side_effect
        self.context = dataclasses.replace(world.straight(), caller_policy="confirm_first")
        self.rid = world.create(self.context).request_id
        test.assertTrue(world.runner.run_once())
        self.old_price = {item["id"]: item["sale_unit_price"] for item in self.reference()["items"]}["workspace-row"]

    def charge(self, connection, context, operation, *, check_only=False):
        self.on_charge(operation)
        self.charged.append(operation)

    def generator(self, command, **kwargs):
        catalogue = json.loads(Path(command[command.index("--template") + 1]).read_text(encoding="utf-8"))
        self.catalogues.append({item["id"]: item["sale_unit_price"] for item in catalogue["items"]})
        return self.render(command, **kwargs)

    def price_call(self, key):
        return self.world.service.price(self.context, idempotency_key=key, quote_request_id=self.rid,
                                        basis_revision=1, confirmed_basis_revision=1)

    def price(self):
        """Price the revision under a new key and run the job; returns the key."""
        key = self.world.key()
        self.test.assertFalse(self.price_call(key).replayed)
        self.test.assertTrue(self.world.runner.run_once())
        record = self.world.request(self.rid)
        self.test.assertEqual((record.state, record.priced_basis_revision), ("awaiting_confirmation", 1))
        return key

    def export(self, key=None):
        return self.world.service.export(self.context, self.rid, idempotency_key=key or self.world.key(),
                                         basis_revision=1, confirmed_basis_revision=1, formats=["xlsx"])

    @staticmethod
    def _receipt(rows):
        return {row["source_basis_line_id"]: row.get("deferred_pricing") for row in rows}["b1"]

    def receipt(self):
        """The price-later receipt the price job bound to its price list."""
        return self._receipt(self.world.request(self.rid).json("priced_json")["line_items"])

    def printed_receipt(self):
        return self._receipt(self.world.briefs[-1]["line_items"])

    def reference(self):
        return self.world.fixture.storage.pricing_reference_detail(
            self.world.authority.pricing_reference_id, source="company")

    def save(self, change):
        self.world.fixture.storage.save_pricing_reference({**self.reference(), **change})

    def edit_rows(self):
        items = self.reference()["items"]
        self.save({"items": [{**item, "sale_unit_price": 977.0, "unit_price": 977.0}
                             if item["id"] == "workspace-row" else item for item in items]})

    def delete(self):
        saved = self.reference()
        self.test.assertTrue(delete_opened_pricing_reference(self.world.fixture.storage, saved["id"]))
        return saved


class StepsCases:
    database_url = None

    def world(self):
        return sup.composed_world(self.database_url, self.admin_opener())

    def admin_opener(self):
        return None

    def test_private_upload_runs_through_the_real_draft_core_before_synthetic_analysis(self):
        from tests.test_quote_upload_storage import RecordingProvider, create_body
        from webapp.object_storage import S3CompatibleObjectStorageBackend
        from webapp.quote_uploads import PrivateUploads

        with self.world() as world:
            world.share_profile_with_workspace()
            provider = RecordingProvider(lambda: None)
            backend = S3CompatibleObjectStorageBackend(
                bucket="synthetic-uploads", client=provider, private_get_object=provider.get_object,
            )
            config = {"connections": world.connections, "dialect": world.dialect, "clock": lambda: world.now}
            uploads = PrivateUploads(**config, backend=backend, backend_id="synthetic-uploads")
            service = qs.QuoteService(**config, authority=world.authority, new_id=world.new_id, uploads=uploads,
                                      jobs=world.jobs)
            runner = qs.QuoteJobRunner(**config, steps=world.steps, uploads=uploads, jobs=world.jobs)
            context = dataclasses.replace(world.straight(), caller_policy="confirm_first")
            receipt = service.create_from_uploads(
                context, idempotency_key="synthetic-accept", raw_body=create_body(notes="Synthetic booth notes."),
            )
            with mock.patch.object(sup.s, "ai_image_data_url_from_bytes", wraps=sup.s.ai_image_data_url_from_bytes) as copied:
                self.assertTrue(runner.run_once())
            # The design check before the draft and the draft's own checks share one decode (#384).
            self.assertEqual(copied.call_count, 1)
            self.assertEqual(world.request(receipt.request_id).state, "awaiting_confirmation")
            self.assertEqual(world.provider.call_count, 1)
            self.assertEqual(world.provider.call_args.args[0]["project"]["known_details"], "Synthetic booth notes.")
            self.assertEqual(world.designs.reads, 0)

            expired = service.create_from_uploads(
                context, idempotency_key="synthetic-expiry", raw_body=create_body(),
            )
            deadline = world.request(expired.request_id).uploads_expire_at
            world.now = deadline - 1
            read_manifest = uploads.manifest
            real_draft = world.steps.draft_private
            entering_analysis = False

            def read_at_deadline(*args):
                files = read_manifest(*args)
                if entering_analysis:
                    world.now = deadline
                return files

            def draft_with_clock(request, contents, *, before_analysis, spend):
                def analyse():
                    nonlocal entering_analysis
                    entering_analysis = True
                    before_analysis()

                return real_draft(request, contents, before_analysis=analyse, spend=spend)

            with (mock.patch.object(uploads, "manifest", side_effect=read_at_deadline),
                  mock.patch.object(world.steps, "draft_private", side_effect=draft_with_clock)):
                self.assertTrue(runner.run_once())
            self.assertEqual(world.job(expired.job_id).error_code, "RESULT_EXPIRED")
            self.assertIsNone(world.job(expired.job_id).paid_step)
            self.assertEqual(world.provider.call_count, 1)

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
            # One paid call; the notes reached the analysis as known details.
            self.assertEqual(world.provider.call_count, 1)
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

    def test_straight_through_accepts_price_later_offers_and_exports_with_no_confirm_call(self):
        # S7-3 (#334 Gap A): a line the reference has no row for is accepted as priced later, as the
        # staff page's accept does, so the request reaches export in one run with that line "to be
        # discussed", never dropped and never priced.
        with self.world() as world:
            world.provider.side_effect = lambda *a, **k: deferral_draft()
            staff_rows = world.staff_rows()
            rid = world.create(world.straight()).request_id
            world.runner.run_once()
            record = world.request(rid)
            self.assertEqual(record.state, "completed")
            # The receipt's binding names no stored quote session: nothing staff-side was written.
            self.assertEqual(world.staff_rows(), staff_rows)
            self.assertEqual(world.provider.call_count, 1)
            priced = record.json("priced_json")
            rows = {row["source_basis_line_id"]: row for row in priced["line_items"]}
            self.assertRegex(rows["b1"].get("deferred_pricing") or "", "^[0-9a-f]{64}$")
            self.assertNotIn("deferred_pricing", rows["b2"], "a catalogue line was deferred instead of left for a price")
            accepted = {line["id"]: line for section in priced["quote_basis_sections"] for line in section["lines"]}
            self.assertEqual({key: accepted["b1"].get(key) for key in ("tag", "custom_pricing", "custom_confirmed")},
                             {"tag": "Custom", "custom_pricing": True, "custom_confirmed": True})
            brief_rows = {row["source_basis_line_id"]: row for row in world.briefs[-1]["line_items"]}
            self.assertEqual(brief_rows["b1"].get("deferred_pricing"), rows["b1"]["deferred_pricing"])
            entries = {entry["line_id"]: entry for bucket in ("matched", "review", "unmatched")
                       for entry in priced["outcome"][bucket]}
            self.assertEqual(quote_outcome.caller_line_view(entries["b1"]),
                             {"bucket": "unmatched", "price_status": "deferred"})
            money = api_projection.estimate_money(priced["outcome"], priced["line_items"], currency="SGD", tax=None)
            self.assertEqual(money["totals"]["unresolved_line_count"], 2)
            self.assertIn({"status": "unresolved", "unit_price": None, "amount": None, "display": "price to be discussed"},
                          [line["price"] for line in money["lines"]])

            # The real generator reads the receipt the export passed: the line is priced later, not unmatched.
            statuses = {}

            def generator(command, **kwargs):
                done = sup.real_generator(command, **kwargs)
                matches = Path(command[command.index("--out") + 1]) / "pricing_matches.csv"
                with matches.open(encoding="utf-8", newline="") as stream:
                    statuses.update({row["source_basis_line_id"]: row["status"] for row in csv.DictReader(stream)})
                return done
            world.fixture.generator.side_effect = generator
            world.create(world.straight())
            world.runner.run_once()
            self.assertEqual(statuses.get("b1"), "deferred-pricing")

    def test_the_stored_outcome_is_the_staff_outcome_of_the_same_priced_rows(self):
        # S7-5: the price step's outcome is the one the staff app builds for the same basis, with the
        # same lines accepted to be priced later, and the rows its own normalize route prices.
        with self.world() as world:
            world.provider.side_effect = lambda *a, **k: deferral_draft()
            rid = world.create().request_id
            world.runner.run_once()
            world.price(rid)
            world.runner.run_once()
            record = world.request(rid)
            priced = record.json("priced_json")
            basis = record.json("basis_json")
            confirmed = quote_steps.confirmed_basis(basis)
            receipts = {row["source_basis_line_id"]: row["deferred_pricing"] for row in priced["line_items"]
                        if row.get("deferred_pricing")}
            self.assertEqual(set(receipts), {"b1"})
            # What the staff page sends once it has accepted the same offers.
            accepted = {**world.steps._payload(record), **confirmed,
                        "session_id": quote_steps.deferral_session_id(record),
                        "quote_basis_sections": priced["quote_basis_sections"],
                        "line_items": [{**row, "deferred_pricing": receipts[row["source_basis_line_id"]]}
                                       if row.get("source_basis_line_id") in receipts else row
                                       for row in confirmed["line_items"]]}
            status, response = self.normalize(world, accepted)
            self.assertEqual(status, 200, response)
            self.assertEqual(priced["line_items"], json.loads(response)["line_items"])
            staff = s.draft_quote_outcome({"project": basis.get("project") or {},
                                           "quote_basis_sections": priced["quote_basis_sections"],
                                           "line_items": json.loads(response)["line_items"]})
            self.assertEqual(priced["outcome"], staff)

    def test_a_confirm_first_caller_accepts_price_later_offers_when_it_confirms_the_basis(self):
        # Controller answer A (INT-SQAG-202612140022): a confirm-first caller's confirmed basis accepts
        # the server's price-later offers too, so no unmatched line drops out of the quote. Price and
        # export admit staff callers only today, so the confirm-first caller here is a staff one.
        with self.world() as world:
            world.provider.side_effect = lambda *a, **k: deferral_draft()
            staff_rows = world.staff_rows()
            rid = world.create().request_id
            world.runner.run_once()
            self.assertEqual(world.request(rid).caller_policy, "confirm_first")
            world.price(rid)
            world.runner.run_once()
            priced = world.request(rid).json("priced_json")
            rows = {row["source_basis_line_id"]: row for row in priced["line_items"]}
            self.assertRegex(rows["b1"].get("deferred_pricing") or "", "^[0-9a-f]{64}$")
            self.assertNotIn("deferred_pricing", rows["b2"])
            entries = {entry["line_id"]: entry for bucket in ("matched", "review", "unmatched")
                       for entry in priced["outcome"][bucket]}
            self.assertEqual(quote_outcome.caller_line_view(entries["b1"]),
                             {"bucket": "unmatched", "price_status": "deferred"})
            world.export(rid)
            world.runner.run_once()
            self.assertEqual(world.request(rid).state, "completed")
            brief_rows = {row["source_basis_line_id"]: row for row in world.briefs[-1]["line_items"]}
            self.assertEqual(brief_rows["b1"].get("deferred_pricing"), rows["b1"]["deferred_pricing"])
            self.assertEqual(world.staff_rows(), staff_rows)

    def test_an_export_after_a_reference_switch_renders_nothing_until_priced_on_the_new_one(self):
        # Owner decision INT-SQAG-202612140024, on the real cores: what the price job bound to the old
        # reference (here a price-later receipt) never reaches a quote made on the new one. Before the
        # rule the export ran, lost the receipt and left the caller needing a paid redraft.
        with self.world() as world:
            world.provider.side_effect = lambda *a, **k: deferral_draft()
            old_id = world.authority.pricing_reference_id
            storage = world.fixture.storage
            switched = storage.pricing_reference_detail(old_id, source="company")
            switched.update(id="switched-reference", label="Switched synthetic reference")
            storage.save_pricing_reference(switched)
            caller = dataclasses.replace(world.straight(), caller_policy="confirm_first")
            revisions = {"basis_revision": 1, "confirmed_basis_revision": 1}

            def price():
                world.service.price(caller, idempotency_key=world.key(), quote_request_id=rid, **revisions)
                self.assertTrue(world.runner.run_once())
                record = world.request(rid)
                self.assertEqual((record.state, record.priced_basis_revision), ("awaiting_confirmation", 1))
                return {row["source_basis_line_id"]: row.get("deferred_pricing")
                        for row in record.json("priced_json")["line_items"]}["b1"]

            def export():
                return world.service.export(caller, rid, idempotency_key=world.key(), formats=["xlsx"], **revisions)

            rid = world.create(caller).request_id
            self.assertTrue(world.runner.run_once())
            old_receipt = price()
            world.authority.pricing_reference_id = "switched-reference"
            with self.assertRaises(qs.ServiceError) as refused:
                export()
            self.assertEqual(refused.exception.code, "BASIS_STALE")
            self.assertFalse(world.runner.run_once())
            self.assertEqual((world.renders, world.artifacts.files), (0, {}))

            new_receipt = price()
            self.assertRegex(new_receipt or "", "^[0-9a-f]{64}$")
            self.assertNotEqual(new_receipt, old_receipt)
            export()
            self.assertTrue(world.runner.run_once())
            self.assertEqual(world.request(rid).state, "completed")
            self.assertEqual(world.renders, 1)
            brief = world.briefs[-1]
            self.assertEqual({row["source_basis_line_id"]: row.get("deferred_pricing")
                              for row in brief["line_items"]}["b1"], new_receipt)
            self.assertNotIn(old_receipt, json.dumps(brief))
            self.assertEqual(world.provider.call_count, 1, "pricing again made a second paid call")

    @contextlib.contextmanager
    def priced_caller(self):
        """A confirm-first service caller with one drafted request, on the real cores and price list."""
        with self.world() as world:
            world.provider.side_effect = lambda *a, **k: deferral_draft()
            flow = PricedCaller(self, world)
            with mock.patch.object(world.authority, "charge", side_effect=flow.charge), \
                    mock.patch.object(world.fixture.generator, "side_effect", flow.generator):
                yield flow

    def test_an_export_after_the_price_list_is_edited_is_refused_until_priced_again(self):
        # Owner decision INT-SQAG-202612160003: an edit to the rows of the same pricing reference is
        # treated as a switch is. Before the rule the export ran, lost the receipt bound to the old rows
        # and left the caller needing a paid redraft.
        with self.priced_caller() as flow:
            world = flow.world
            price_key = flow.price()
            old_receipt = flow.receipt()
            before, charged = world.request(flow.rid), list(flow.charged)
            flow.edit_rows()
            export_key = world.key()
            with self.assertRaises(qs.ServiceError) as refused:
                flow.export(export_key)
            self.assertEqual((refused.exception.code, refused.exception.message),
                             ("BASIS_STALE", qs.PRICE_AGAIN_MESSAGE))
            self.assertEqual((flow.charged, world.request(flow.rid)), (charged, before))
            self.assertFalse(world.runner.run_once())
            self.assertEqual((world.renders, world.artifacts.files), (0, {}))

            # The old price key answers with the old receipt: nothing is priced and export stays refused
            # (PR 561 G2 L2). A new key prices the same revision, unpaid.
            self.assertTrue(flow.price_call(price_key).replayed)
            self.assertFalse(world.runner.run_once())
            with self.assertRaises(qs.ServiceError) as refused:
                flow.export(export_key)
            self.assertEqual((refused.exception.code, flow.charged), ("BASIS_STALE", charged))
            flow.price()
            new_receipt = flow.receipt()
            self.assertRegex(new_receipt or "", "^[0-9a-f]{64}$")
            self.assertNotEqual(new_receipt, old_receipt)

            # A refused export left no receipt, so its key still works.
            self.assertFalse(flow.export(export_key).replayed)
            self.assertTrue(world.runner.run_once())
            self.assertEqual(world.request(flow.rid).state, "completed")
            self.assertEqual((flow.printed_receipt(), flow.catalogues[-1]["workspace-row"]), (new_receipt, 977.0))
            self.assertEqual(flow.charged, [*charged, "price", "export"])
            self.assertEqual(world.provider.call_count, 1, "pricing again made a second paid call")

    def test_a_save_that_changes_no_row_never_refuses_the_export(self):
        for name, change in (("saved again", {}), ("label", {"label": "Renamed synthetic list"}),
                             ("description", {"description": "Synthetic wording only"}),
                             ("tax label", {"tax": {"label": "VAT", "rate": 0.09}}),
                             ("quote template", None)):
            with self.subTest(change=name), self.priced_caller() as flow:
                flow.price()
                receipt = flow.receipt()
                if change is None:
                    flow.world.fixture.storage.set_pricing_reference_quote_template(
                        flow.reference()["id"], s.STANDARD_QUOTE_TEMPLATE_ID)
                else:
                    flow.save(change)
                flow.export()
                self.assertTrue(flow.world.runner.run_once())
                self.assertEqual(flow.world.request(flow.rid).state, "completed")
                self.assertEqual(flow.printed_receipt(), receipt)
                # The export still takes today's tax label.
                self.assertEqual(flow.world.briefs[-1]["tax"]["label"], "VAT" if name == "tax label" else "GST")

    def test_an_admitted_export_finishes_on_the_rows_it_was_priced_on(self):
        # The contract's promise for a job already admitted: an edit, or a deletion, that lands before the
        # claim, after it, or between two claims never mixes two price lists and never strands the request.
        for timing in ("before_claim", "after_claim", "after_a_worker_died"):
            for change in ("edit_rows", "delete"):
                with self.subTest(timing=timing, change=change), self.priced_caller() as flow:
                    world = flow.world
                    flow.price()
                    receipt = flow.receipt()
                    flow.export()
                    claim = None
                    if timing == "after_claim":
                        claim = world.runner.claim()
                    elif timing == "after_a_worker_died":
                        with mock.patch.object(s.subprocess, "run", side_effect=Crash()), self.assertRaises(Crash):
                            world.runner.run_once()
                        world.now += qs.LEASE_SECONDS
                    getattr(flow, change)()
                    if claim is None:
                        self.assertTrue(world.runner.run_once())
                    else:
                        world.runner.run(claim)
                    self.assertEqual(world.request(flow.rid).state, "completed", outcome(world, flow.rid))
                    self.assertEqual((flow.printed_receipt(), flow.catalogues[-1]["workspace-row"]),
                                     (receipt, flow.old_price))
                    self.assertEqual((world.renders, world.provider.call_count), (1, 1))

    def test_an_edit_while_the_price_job_runs_leaves_prices_the_export_refuses(self):
        # The price job runs on one copy of the list; an edit that lands while it runs makes that copy old.
        with self.priced_caller() as flow:
            real = flow.world.cores.price

            def edited_while_pricing(payload, auth_session):
                flow.edit_rows()
                return real(payload, auth_session)

            cores = dataclasses.replace(flow.world.cores, price=edited_while_pricing)
            with mock.patch.object(flow.world.steps, "_cores", cores):
                flow.price()
            self.assertRegex(flow.receipt() or "", "^[0-9a-f]{64}$")
            with self.assertRaises(qs.ServiceError) as refused:
                flow.export()
            self.assertEqual(refused.exception.code, "BASIS_STALE")
            flow.price()
            flow.export()
            self.assertTrue(flow.world.runner.run_once())
            self.assertEqual(flow.world.request(flow.rid).state, "completed")

    def test_a_staff_job_whose_list_is_edited_after_it_started_drops_the_price_later_receipt(self):
        # PR 574 G2 L4: only a service job is held to the rows it was priced on. A staff job takes its own
        # copy of the list when it starts, and still checks a price-later receipt against today's rows.
        with self.priced_caller() as flow:
            flow.price()
            record, auth = flow.world.request(flow.rid), flow.world.fixture.auth
            priced = record.json("priced_json")
            payload = {**flow.world.steps._payload(record), "line_items": priced["line_items"],
                       "quote_basis_sections": priced["quote_basis_sections"],
                       "session_id": quote_steps.deferral_session_id(record)}
            self.assertIsNone(s.quote_job_preflight(payload, "draft", auth))
            held = s.pricing_reference_snapshot_for_payload(payload)
            self.assertFalse(held.pinned)

            def receipt(job):
                priced_now = s.price_line_items(job, auth)
                self.assertIsNone(priced_now.blocked)
                return flow._receipt(priced_now.line_items)
            service_job = s.payload_pinned_to_price_list(payload, priced["price_list"])
            self.assertRegex(flow.receipt(), "^[0-9a-f]{64}$")
            self.assertEqual((receipt(payload), receipt(service_job)), (flow.receipt(), flow.receipt()))
            flow.edit_rows()
            self.assertEqual((receipt(payload), receipt(service_job)), (None, flow.receipt()))

    def test_an_export_of_a_deleted_price_list_is_refused_before_any_charge(self):
        # Pricing again cannot help while the list is gone, so the caller is not told to; once it is back
        # the old prices stand.
        with self.priced_caller() as flow:
            flow.price()
            charged, before = list(flow.charged), flow.world.request(flow.rid)
            saved = flow.delete()
            with self.assertRaises(qs.ServiceError) as refused:
                flow.export()
            self.assertEqual((refused.exception.code, refused.exception.message),
                             ("PRICING_REFERENCE_UNAVAILABLE", None))
            self.assertEqual((flow.charged, flow.world.request(flow.rid)), (charged, before))
            flow.world.fixture.storage.save_pricing_reference(saved)
            flow.export()
            self.assertTrue(flow.world.runner.run_once())
            self.assertEqual(flow.world.request(flow.rid).state, "completed")

    def test_an_edit_between_the_check_and_the_charge_waits_for_the_export(self):
        # The check holds the list's row until the export commits, so no edit lands between it and the
        # charge: the edit waits, and the admitted export prints the rows it checked.
        with self.priced_caller() as flow:
            flow.price()
            receipt, saved, failures = flow.receipt(), threading.Event(), []

            def edit():
                try:
                    flow.edit_rows()
                    saved.set()
                except BaseException as error:  # Reported by the assertion below.
                    failures.append(error)

            editor = threading.Thread(target=edit)

            def edit_at_the_charge(operation):
                if operation == "export":
                    editor.start()
                    self.assertFalse(saved.wait(1), "an edit committed between the check and the charge")

            flow.on_charge = edit_at_the_charge
            flow.export()
            editor.join(30)
            self.assertEqual((editor.is_alive(), failures, saved.is_set()), (False, [], True))
            self.assertTrue(flow.world.runner.run_once())
            self.assertEqual(flow.world.request(flow.rid).state, "completed")
            self.assertEqual(flow.printed_receipt(), receipt)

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
            self.assertEqual(world.provider.call_count, 0)
            # A design file gone by export time stops the export before the generator runs.
            rid = priced(world)
            world.designs.files.clear()
            world.export(rid)
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "DESIGN_REQUIRED"))
            self.assertEqual(world.renders, 0)

    def test_a_pdf_that_is_too_much_to_read_ends_the_job_at_the_first_try(self):
        # Trying again cannot help, so the caller is told to change the file, not to come back later (#384).
        from tests.test_pdf_reference_limits import DIES_DRAWING, ENDLESS_PAGE, another_program, programs_started, slow_to_count_pdf

        with self.world() as world:
            for name, design, programs, program in (
                    ("slow to draw", ENDLESS_PAGE, 2, contextlib.nullcontext()),
                    ("slow to count", slow_to_count_pdf(), 1, contextlib.nullcontext()),
                    ("too much memory to draw", sup.synthetic_pdf(1), 2, another_program(DIES_DRAWING))):
                with (self.subTest(pdf=name), program, sup.real_provider_path(world, timed_out) as opener, programs_started() as started,
                      mock.patch.object(s.pdf_pages, "COUNT_SECONDS", 3), mock.patch.object(s.pdf_pages, "PAGE_SECONDS", 3)):
                    rid = world.create(world.straight(), design=design).request_id
                    world.runner.run_once()
                    self.assertEqual((outcome(world, rid), len(started), opener.sends, world.attempts(rid)),
                                     (("needs_input", "DESIGN_REQUIRED"), programs, 0, []))
                    world.now += qs.LEASE_SECONDS
                    self.assertFalse(world.runner.run_once())

    def test_a_server_that_cannot_read_pdfs_leaves_the_job_for_a_later_try(self):
        with self.world() as world, sup.real_provider_path(world, timed_out) as opener:
            rid = world.create(world.straight(), design=sup.synthetic_pdf(2)).request_id
            with mock.patch.object(s.pdf_pages.subprocess, "Popen", side_effect=OSError("synthetic")):
                world.runner.run_once()
            self.assertEqual((outcome(world, rid)[1], opener.sends), (None, 0))
            world.now += qs.LEASE_SECONDS
            world.runner.run_once()
            self.assertEqual(opener.sends, 1)

    def test_pricing_reference_and_quote_detail_refusals_come_before_the_paid_call(self):
        with self.world() as world:
            reference = world.authority.pricing_reference_id
            world.authority.pricing_reference_id = "synthetic-missing-pricing"
            rid = world.create().request_id
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "PRICING_REFERENCE_UNAVAILABLE"))
            world.authority.pricing_reference_id = reference
            # A company profile that lacks a detail is refused where the details are read, before any send.
            class Unavailable(dict):
                def __deepcopy__(self, memo):
                    raise quote_steps.QuoteDetailsUnavailable("synthetic")
            world.details = Unavailable()
            rid = world.create().request_id
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "PRICING_REFERENCE_UNAVAILABLE"))
            self.assertEqual(world.provider.call_count, 0)

    def test_a_blank_client_stops_the_file_and_not_the_analysis(self):
        # The analysis comes before the client's details (#732): it runs without them, and only the export asks for them.
        with self.world() as world:
            world.details["client"] = {**world.details["client"], "name": ""}
            rid = world.create().request_id
            world.runner.run_once()
            self.assertGreater(world.provider.call_count, 0)
            self.assertNotEqual(outcome(world, rid)[0], "needs_input")

    def test_a_provider_that_gave_no_answer_needs_recovery_and_is_never_called_again(self):
        # The real analysis, gateway and transport; only the HTTPS opener is fake. No reply (a
        # timeout) or an error status leaves the paid call's outcome unknown: RECOVERY_REQUIRED, and
        # the reclaim never sends again. No database connection is open at the send.
        with self.world() as world:
            for name, reply in (("timeout", timed_out), ("upstream 503", http_status(503)),
                                ("upstream 500", http_status(500)), ("rate limited 429", http_status(429))):
                with self.subTest(provider=name), sup.real_provider_path(world, reply) as opener:
                    rid = world.create().request_id
                    world.runner.run_once()
                    world.now += qs.LEASE_SECONDS
                    while world.runner.run_once():
                        pass
                    self.assertEqual((outcome(world, rid), opener.sends, opener.open_at_send),
                                     (("failed", "RECOVERY_REQUIRED"), 1, [0]))

    def test_a_reply_that_cannot_be_used_is_an_analysis_failure(self):
        with self.world() as world, sup.real_provider_path(world, unusable_reply) as opener:
            rid = world.create().request_id
            world.runner.run_once()
            self.assertEqual((outcome(world, rid), opener.sends, opener.open_at_send),
                             (("failed", "ANALYSIS_FAILED"), 1, [0]))

    def test_no_provider_credential_needs_recovery_without_a_send(self):
        with self.world() as world, sup.real_provider_path(world, timed_out) as opener,                 mock.patch.dict(os.environ):
            os.environ.pop(s.OPENROUTER_API_KEY_ENV_NAME, None)
            rid = world.create().request_id
            world.runner.run_once()
            self.assertEqual((outcome(world, rid), opener.sends, world.provider.call_count),
                             (("failed", "RECOVERY_REQUIRED"), 0, 0))

    def test_a_malformed_provider_credential_needs_recovery_without_a_send(self):
        # The gateway refuses a key holding whitespace or control characters before any send
        # (AIConfigurationError): no answer, so RECOVERY_REQUIRED, as for no key at all. A batched
        # draft (13-page render PDF) meets it inside a page batch, wrapped as a batch failure.
        with self.world() as world,                 mock.patch.dict(os.environ, {s.OPENROUTER_API_KEY_ENV_NAME: "synthetic key with a space"}):
            for name, design in (("single send", sup.DESIGN), ("page batches", sup.synthetic_pdf(13))):
                with self.subTest(draft=name), sup.real_provider_path(world, timed_out) as opener:
                    rid = world.create(design=design).request_id
                    world.runner.run_once()
                    self.assertEqual((outcome(world, rid), opener.sends), (("failed", "RECOVERY_REQUIRED"), 0))

    def test_a_batched_draft_whose_provider_gave_no_answer_needs_recovery(self):
        # A render PDF past 12 pages is drafted in page batches sent from pool threads, then one
        # synthesis send. A batch or synthesis send with no reply or an error status leaves the
        # paid outcome unknown, as a single send does: RECOVERY_REQUIRED, the reclaim never sends
        # again, and no database connection is open at any send. 13 pages: 3 batches, all in flight.
        pdf = sup.synthetic_pdf(13)
        with self.world() as world:
            for name, reply, sends in (("batch timeout", timed_out, 3), ("batch upstream 503", http_status(503), 3),
                                       ("synthesis timeout", batches_answer(timed_out), 4)):
                with self.subTest(provider=name), sup.real_provider_path(world, reply) as opener:
                    rid = world.create(design=pdf).request_id
                    world.runner.run_once()
                    world.now += qs.LEASE_SECONDS
                    while world.runner.run_once():
                        pass
                    self.assertEqual((outcome(world, rid), opener.sends, opener.open_at_send),
                                     (("failed", "RECOVERY_REQUIRED"), sends, [0] * sends))

    def test_a_batched_reply_that_cannot_be_used_is_an_analysis_failure(self):
        with self.world() as world, sup.real_provider_path(world, unusable_reply) as opener:
            rid = world.create(design=sup.synthetic_pdf(13)).request_id
            world.runner.run_once()
            self.assertEqual((outcome(world, rid), opener.sends, opener.open_at_send),
                             (("failed", "ANALYSIS_FAILED"), 3, [0, 0, 0]))

    def test_every_service_send_is_reserved_before_it_leaves_and_settled_by_its_answer(self):
        # The real analysis, gateway and transport for a service job; only the HTTPS opener is fake.
        # Each send finds its own attempt already reserved, and a complete reply settles it answered:
        # a single send, and a 13-page render PDF (3 page batches in flight, then the synthesis).
        with self.world() as world:
            for name, design, reply, ordinals in (
                    ("single send", sup.DESIGN, unusable_reply, [1]),
                    ("page batches", sup.synthetic_pdf(13), batches_answer(unusable_reply), [1, 2, 3, 4])):
                with self.subTest(draft=name):
                    seen, current = [], {}

                    def recording(request, reply=reply):
                        seen.append(sorted(state for _, state, _ in world.attempts(current["rid"])))
                        return reply(request)
                    with sup.real_provider_path(world, recording) as opener:
                        current["rid"] = rid = world.create(world.straight(), design=design).request_id
                        world.runner.run_once()
                    self.assertEqual(outcome(world, rid), ("failed", "ANALYSIS_FAILED"))
                    self.assertEqual(opener.sends, len(ordinals))
                    # Each send saw its own reservation already committed: the n-th send to go saw at
                    # least n attempts. Page batches run in parallel, so another batch may reserve
                    # between a batch's reservation and its send (the counts are not exact).
                    counts = sorted(len(states) for states in seen)
                    self.assertTrue(all(count >= n for n, count in enumerate(counts, 1)), counts)
                    self.assertEqual(counts[-1], len(ordinals))
                    self.assertTrue(all("reserved" in states for states in seen))
                    self.assertEqual(world.attempts(rid), [(n, "settled", "answered") for n in ordinals])

    def test_a_service_send_with_no_answer_is_uncertain_and_never_sent_again(self):
        # A timeout gives no answer: the attempt is uncertain, the job needs recovery and the reclaim
        # never sends. A complete HTTP error is an answer (billed or not): settled, and still recovery.
        with self.world() as world:
            for name, reply, attempt in (("timeout", timed_out, (1, "uncertain", "no_answer")),
                                         ("upstream 503", http_status(503), (1, "settled", "answered"))):
                with self.subTest(provider=name), sup.real_provider_path(world, reply) as opener:
                    rid = world.create(world.straight()).request_id
                    world.runner.run_once()
                    world.now += qs.LEASE_SECONDS
                    while world.runner.run_once():
                        pass
                    self.assertEqual((outcome(world, rid), opener.sends, world.attempts(rid)),
                                     (("failed", "RECOVERY_REQUIRED"), 1, [attempt]))

    def test_a_worker_dying_in_the_paid_call_is_never_called_again(self):
        with self.world() as world:
            world.provider.side_effect = Crash()
            rid = world.create().request_id
            with self.assertRaises(Crash):
                world.runner.run_once()
            world.provider.side_effect = lambda *a, **k: self.fail("second paid call")
            world.now += qs.LEASE_SECONDS
            while world.runner.run_once():
                pass
            self.assertEqual(outcome(world, rid), ("failed", "RECOVERY_REQUIRED"))
            self.assertEqual(world.provider.call_count, 1)

    def test_known_details_past_the_staff_limit_need_input_before_the_paid_call(self):
        with self.world() as world:
            rid = world.create(notes="Synthetic booth note. " * 100).request_id
            world.runner.run_once()
            self.assertEqual(outcome(world, rid), ("needs_input", "NEEDS_INPUT"))
            self.assertEqual(world.provider.call_count, 0)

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
                    self.assertFalse(world.runner.run_once())
                    world.now += 1 + qs.RETRY_SECONDS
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

    def test_real_generator_leaves_ungranted_catalogue_prices_for_a_person(self):
        # This stand-in analysis gives no measured unit, so the price job grants no catalogue price
        # (`tests/test_service_price_grants.py` covers the grants) and the real generator asks for
        # confirmation.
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
            # The staff generate job's chain on the same request: profile defaults, checks, reference
            # detail, and the tax the staff render derives itself (the service passes its captured tax).
            record = world.request(rid)
            payload = {**world.steps._payload(record), **quote_steps.confirmed_basis(record.json("basis_json")),
                       "images": world.steps._images(record), "line_items": record.json("priced_json")["line_items"]}
            payload = s.generation_payload_with_profile_defaults(payload, world.fixture.auth)
            self.assertEqual(s.validate_generation_payload(payload, world.fixture.auth), [])
            payload = s.payload_with_database_pricing_reference_detail(payload, world.fixture.auth)
            root = world.fixture.root / "scratch" / "svc-staff-render"
            (root / "work").mkdir(parents=True)
            render = s.render_quote_files(payload, job_id="svc-staff-render", job_tmp=root / "work",
                                          output_dir=root / "svc-staff-render", auth_session=world.fixture.auth)
            self.assertIsInstance(render, s.QuoteRender)
            staff_brief = world.briefs[-1]
            for brief in (service_brief, staff_brief):
                brief["_webapp"].pop("job_id")
                for image in brief["_webapp"]["uploaded_images"]:
                    image.pop("path", None)
            self.assertEqual(service_brief, staff_brief)
            # #209 (PR 535 G2 L2): the export records the input binding staff generation records for the same render
            # with no quote session, plus the service's own basis revision and priced rows digest.
            staff_binding = s.project_generation_input_binding(s.generation_input_binding(
                render.inputs, payload, publication_patch=None, admitted_draft_version="", draft_version_checked=False))
            binding = record.json("result_json")["input_binding"]
            self.assertEqual(binding, {**staff_binding, "basis_revision": record.basis_revision,
                                       "priced_digest": hashlib.sha256(record.priced_json.encode()).hexdigest()})
            for section, key in (("profile", "digest"), ("profile", "layout_digest"), ("profile", "layout_rules_digest"),
                                 ("pricing_reference", "digest"), ("pricing_reference", "catalogue_file_sha256")):
                self.assertRegex(binding[section][key], "^[0-9a-f]{64}$", (section, key))
            self.assertTrue(binding["pricing_reference"]["currency"])
            self.assertEqual(binding["basis_revision"], 1)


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

    PRICE_LIST = {"digest": "synthetic-digest"}

    def steps(self, **cores):
        designs = sup.Designs()
        self.inputs = {"designs": [designs.add(sup.DESIGN)]}
        return quote_steps.FeatureSteps(
            cores=dataclasses.replace(quote_steps.FeatureCores.from_server(s), **{
                "price_list": lambda payload, auth: self.PRICE_LIST, "pin_price_list": lambda payload, rows: payload,
                **cores}), designs=designs,
            artifacts=sup.Artifacts(), session_view=lambda request: None,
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
            # The AI replied that the files show no booth: the caller is asked for the design, as docs/quotation-api-v1.md says (#250).
            ({"status": "blocked", "error_reference": "ERR-1", "errors": ["Synthetic"], "reason_code": "no_quote_basis"},
             qs.StepOutcome("needs_input", error_code="DESIGN_REQUIRED")),
            ({"status": "blocked", "errors": ["Synthetic"], "quoteCommercialReview": {}},
             qs.StepOutcome("needs_input", error_code="PRICING_REFERENCE_UNAVAILABLE")),
        )
        for result, expected in cases:
            with self.subTest(result=result):
                # The job's spend operation is bound around the analysis, and only there.
                spend, seen = object(), []
                steps = self.steps(draft=lambda payload, auth, before_analysis, result=result, **kwargs: (
                    before_analysis(), seen.append(s.QUOTE_SPEND_CONTEXT.get()), s.QuoteDraft(result))[2])
                self.assertEqual(steps.draft(self.record(), spend=spend), expected)
                self.assertEqual(seen, [spend])
                self.assertIsNone(s.QUOTE_SPEND_CONTEXT.get())

    def test_design_digest_and_size_are_checked_whatever_the_media_check_says(self):
        for name, content in (("same size", b"\x00" + sup.DESIGN[1:]), ("other size", sup.DESIGN + b"\x00"),
                              ("missing", None)):
            with self.subTest(design=name):
                steps = self.steps(validate_designs=lambda payload: None,
                                   draft=lambda *a, **k: self.fail("the core ran on an unchecked design"))
                steps._designs.files = {digest: content for digest in steps._designs.files} if content else {}
                self.assertEqual(steps.draft(self.record()), qs.StepOutcome("needs_input", error_code="DESIGN_REQUIRED"))

    def test_each_draft_refusal_gives_its_v1_code_without_spend(self):
        # The v1 codes, written out here rather than read from the table they check.
        expected = {
            "known_details_invalid": "NEEDS_INPUT", "quote_details_missing": "NEEDS_INPUT",
            "images_missing": "DESIGN_REQUIRED", "image_limit": "DESIGN_REQUIRED",
            "pricing_reference_unavailable": "PRICING_REFERENCE_UNAVAILABLE",
            "pricing_reference_invalid": "PRICING_REFERENCE_UNAVAILABLE",
            "commercial_review_required": "PRICING_REFERENCE_UNAVAILABLE",
            "exchange_rate_invalid": "PRICING_REFERENCE_UNAVAILABLE",
            "profile_invalid": "PRICING_REFERENCE_UNAVAILABLE",
        }
        self.assertEqual(set(expected), set(quote_steps.DRAFT_REFUSALS))
        for category, code in expected.items():
            with self.subTest(refusal=category):
                steps = self.steps(draft=lambda *a, category=category, **k: s.QuoteDraft(
                    {"status": "blocked", "errors": ["Synthetic refusal"]}, category))
                spend = mock.Mock()
                self.assertEqual(steps.draft(self.record(), spend=spend), qs.StepOutcome("needs_input", error_code=code))
                self.assertEqual(spend.mock_calls, [])

    def test_the_price_step_stores_the_quote_outcome_of_its_priced_rows(self):
        # S7-1 at the step: the outcome of the rows the price core returned is stored with them, and
        # the caller's money is read from it: unresolved lines null and "to be discussed", known
        # subtotal of priced lines, no full total or tax amount, exact unresolved count.
        draft = money_draft()
        steps = self.steps(price=lambda payload, auth: s.LineItemPricing(copy.deepcopy(draft["line_items"])))
        done = steps.price(self.record(basis_json=json.dumps({key: draft[key] for key in (
            "project", "quote_basis_sections", "line_items")})))
        self.assertEqual(done.status, "ok")
        self.assertEqual(done.data["line_items"], draft["line_items"])

        def line(line_id, bucket, status, quantity, unit, price=None, amount=None, ref=None, confidence=None):
            return {"line_id": line_id, "section_id": "s1", "bucket": bucket, "billable": True, "price_ref_id": ref,
                    "quantity": quantity, "unit": unit, "quantity_rule": "stated", "evidence_refs": [],
                    "confidence": confidence, "price_status": status, "unit_price": price, "amount": amount}

        # Written out, not worked out again by the app: 12 x 10.50 = 126.00, and 126.00 + 450.00 = 576.00; the Included
        # line and the two without a price add nothing.
        self.assertEqual(done.data["outcome"], {
            "detected": {"line_ids": [], "booth_width": 6.0, "booth_depth": 3.0, "booth_area_sqm": None},
            "matched": [
                line("p1", "matched", "priced", 12.0, "sqm", 10.50, 126.00, "CANARY-PRICE-REF-7f3a", 88),
                line("p2", "matched", "priced", 1.0, "nos", 450.00, 450.00),
                line("p3", "matched", "included", 2.0, "nos"),
            ],
            "review": [line("p5", "review", "unresolved", 3.0, "nos")],
            "unmatched": [line("p4", "unmatched", "deferred", 1.0, "sets")],
            "totals": {
                "currency": "SGD", "known_subtotal": 576.00, "priced_line_count": 2, "included_line_count": 1,
                "deferred_line_count": 1, "unresolved_line_count": 1, "billable_line_count": 5, "complete": False,
            },
        })
        self.assertEqual(done.data["price_list"], self.PRICE_LIST)
        money = api_projection.estimate_money(done.data["outcome"], done.data["line_items"], currency="SGD",
                                              tax={"label": "GST", "rate": "0.09"})
        self.assertEqual([line["price"]["status"] for line in money["lines"]],
                         ["priced", "priced", "priced", "unresolved", "unresolved"])
        self.assertEqual({key: money["totals"][key] for key in ("known_subtotal", "subtotal", "total",
                                                                "unresolved_line_count")},
                         {"known_subtotal": "576.00", "subtotal": None, "total": None, "unresolved_line_count": 2})
        self.assertIsNone(money["tax"]["amount"])

    def test_export_pricing_refusals_are_the_pricing_reference_and_other_gaps_need_input(self):
        basis = json.dumps({"quote_basis_sections": [], "line_items": []})
        cases = [(message, "PRICING_REFERENCE_UNAVAILABLE", lambda payload, auth: payload)
                 for message in (s.PRICING_REFERENCE_SELECTION_ERROR_MESSAGE, s.QUOTE_COMMERCIAL_REVIEW_MESSAGE,
                                 s.PROFILE_SELECTION_ERROR_MESSAGE)]
        cases.append(("Synthetic missing client name.", "NEEDS_INPUT", lambda payload, auth: payload))
        cases.append((None, "PRICING_REFERENCE_UNAVAILABLE", lambda payload, auth: None))
        for message, code, resolve in cases:
            with self.subTest(error=message or "reference detail did not resolve"):
                steps = self.steps(generation_defaults=lambda payload, auth: payload,
                                   generation_errors=lambda payload, auth, message=message: (
                                       ["Synthetic other gap.", message] if message else []),
                                   resolve_pricing=resolve,
                                   render=lambda *a, **k: self.fail("rendered past a refusal"))
                record = self.record(basis_json=basis, priced_json=json.dumps({"line_items": [], "price_list": self.PRICE_LIST}))
                self.assertEqual(steps.export(record, ("xlsx",), None), qs.StepOutcome("needs_input", error_code=code))

    def test_rows_without_their_price_list_are_never_priced_or_exported(self):
        basis = json.dumps({"quote_basis_sections": [], "line_items": []})
        steps = self.steps(price_list=lambda payload, auth: None, price=lambda *a: self.fail("priced with no list"),
                           render=lambda *a, **k: self.fail("rendered with no list"))
        self.assertEqual(steps.price(self.record(basis_json=basis)),
                         qs.StepOutcome("needs_input", error_code="PRICING_REFERENCE_UNAVAILABLE"))
        with self.assertRaises(quote_steps.StepFailed):
            steps.export(self.record(basis_json=basis, priced_json=json.dumps({"line_items": []})), ("xlsx",), None)

    def test_unmapped_results_raise_never_a_silent_ok(self):
        draft_cases = (s.QuoteDraft({"status": "blocked", "errors": ["Synthetic new refusal"]}, "synthetic_new"),
                       s.QuoteDraft({"status": "blocked", "errors": ["Synthetic new refusal"]}),
                       s.QuoteDraft({"status": "synthetic"}))
        for drafted in draft_cases:
            with self.subTest(draft=drafted):
                steps = self.steps(draft=lambda *a, result=drafted, **k: result)
                with self.assertRaises(quote_steps.StepFailed):
                    steps.draft(self.record())
        stop = s.QuoteRenderStop("synthetic_stop")
        steps = self.steps(render=lambda *a, **k: stop, generation_defaults=lambda payload, auth: payload,
                           generation_errors=lambda payload, auth: [], resolve_pricing=lambda payload, auth: payload)
        basis = json.dumps({"quote_basis_sections": [], "line_items": []})
        with tempfile.TemporaryDirectory() as root:
            steps._cores = dataclasses.replace(steps._cores, work_root=lambda: Path(root))
            with self.assertRaises(quote_steps.StepFailed):
                steps.export(self.record(basis_json=basis, priced_json=json.dumps({"line_items": [], "price_list": self.PRICE_LIST})), ("xlsx",), None)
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
