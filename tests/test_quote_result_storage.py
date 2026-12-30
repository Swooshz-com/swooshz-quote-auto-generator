"""Synthetic service, renderer, storage and maintenance journeys for migration 017."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import dataclasses
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from tests import quote_steps_support as support
from tests import test_generate_quote_blank_tax as tax_fixture
from tests import test_quote_steps as steps_test
from tests import test_quote_upload_storage as upload_test
from tests import test_runtime_privilege_contract as runtime
from webapp import postgres_migrations as migrations, quote_api_readiness as readiness, quote_service as service
from webapp.object_storage import S3CompatibleObjectStorageBackend
from webapp.quote_results import PrivateResultCleanup, PrivateResults
from webapp.quote_steps import PrivateRenderScratch, StepFailed
from webapp.quote_uploads import PrivateUploads


WORKBOOK = support.ROOT / "templates/quote-layout/quotation-layout.xlsx"
RESULT_PREFIX = "/quote_api_result/"


class BareNotFound(Exception):
    response = {"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}}


class ResultHarness:
    def __init__(self, test, world, maintenance, admin):
        self.test, self.world, self.maintenance = test, world, maintenance
        self.world.share_profile_with_workspace()
        self.local = threading.local()
        self.context = world.straight()
        self.admin = admin
        self.provider = upload_test.RecordingProvider(lambda: test.assertFalse(getattr(self.local, "in_tx", False)))
        self.backend = S3CompatibleObjectStorageBackend(
            bucket="synthetic-results", client=self.provider, private_put_object=self.provider.put_object,
            private_get_object=self.provider.get_object, private_delete_object=self.provider.delete_object,
        )
        self.workbook = WORKBOOK.read_bytes()
        self.generator = world.fixture.generator.side_effect
        world.fixture.generator.side_effect = self.render_fixture
        self.render_hook = None
        self.opens = []
        self.authority, self.jobs = world.authority, world.jobs
        self.reopen()

    @contextmanager
    def connection(self):
        self.test.assertFalse(getattr(self.local, "in_tx", False))
        self.local.in_tx = True
        try:
            with self.world.connections() as connection:
                yield connection
        finally:
            self.local.in_tx = False

    def reopen(self, *, backend_id="synthetic-private-v1", connections=None, quiescent=None):
        config = {"connections": self.connection, "dialect": self.world.dialect, "clock": lambda: self.world.now}
        self.uploads = PrivateUploads(**config, backend=self.backend, backend_id="synthetic-upload-v1")
        self.results = PrivateResults(**config, backend=self.backend, backend_id=backend_id)
        self.service = service.QuoteService(**config, authority=self.authority, new_id=self.world.new_id,
                                            uploads=self.uploads, results=self.results, jobs=self.jobs,
                                            price_lists=service.StoredPriceLists(dialect=self.world.dialect))
        self.runner = service.QuoteJobRunner(**{**config, "connections": connections or self.connection},
                                             uploads=self.uploads, results=self.results, steps=self.world.steps,
                                             jobs=self.jobs)
        self.cleanup = PrivateResultCleanup(**{**config, "connections": self.maintenance}, backend=self.backend,
                                               backend_id=backend_id, writer_quiescent=quiescent)

    def admin_execute(self, sql, params=()):
        """An operator's statement: the PostgreSQL admin role, or the SQLite fixture connection."""
        if self.admin:
            with self.admin() as connection:
                cursor = connection.execute(sql.replace("?", "%s"), params)
                return cursor.fetchall() if cursor.description else []
        with self.connection() as connection:
            cursor = connection.execute(self.world.dialect.sql(sql), params)
            return cursor.fetchall() if cursor.description else []

    def use_registry(self, caller_policy="straight_through"):
        """Replace the stand-in authority with the real registry, its quotas and the production
        event sink, for one synthetic caller in the fixture workspace. Returns the registry."""
        from webapp import quote_api_registry as registry
        from webapp.quote_api_auth import secret_verifier
        from webapp.quote_context import QuoteContext
        from webapp.quote_service_spend import ServiceEvents

        world, credential = self.world, "N" * 21 + "A"
        policy = json.dumps({"version": 1, "pricing_reference_ids": [world.authority.pricing_reference_id],
                             "profile_ids": [world.authority.profile_id],
                             "active_pricing_reference_id": world.authority.pricing_reference_id,
                             "active_profile_id": world.authority.profile_id, "tax_rate": "0.09"})
        self.admin_execute("insert into public.sqag_quote_api_tenants (tenant_id, workspace_id, state, policy_json, "
                           "created_at, expires_at) values (?,?,?,?,?,?)",
                           ("tenant.registry", world.workspace_id, "active", policy, 0, 253402300000))
        self.admin_execute("insert into public.sqag_quote_api_callers (tenant_id, caller_id, owner_subject, "
                           "credential_id, verifier, state, operations_mask, created_at, expires_at) "
                           "values (?,?,?,?,?,?,?,?,?)",
                           ("tenant.registry", "caller.registry", support.SERVICE_SUBJECT, credential,
                            secret_verifier(bytes(range(32))), "active", 0, 0, 253402300000))
        self.admin_execute("insert into public.sqag_quote_api_caller_grants (tenant_id, caller_id, scopes, "
                           "caller_policy) values (?,?,?,?)",
                           ("tenant.registry", "caller.registry", "quote.read quote.write", caller_policy))
        events = ServiceEvents(dialect=world.dialect, clock=lambda: world.now)
        if self.admin:
            real = registry.PostgresCredentialRegistry(connection_factory=world.connections, audit_sink=events)
        else:
            real = registry.SQLiteCredentialRegistry(connection_factory=world.connections, clock=lambda: world.now,
                                                     audit_sink=events)
        record = real.lookup(credential)
        self.context = QuoteContext("service", record.owner_subject, record.tenant_id, record.workspace_id,
                                    record.caller_id, record.revision, record.operations, "CustomerEstimateView",
                                    record.authority_revision, (("registry_revision", record.authority_revision),),
                                    "test-reference", record.caller_policy)
        self.authority = service.AuthorityByMode(service=service.RegistryAuthority(registry=real,
                                                                                   dialect=world.dialect))
        self.jobs = service.ServiceJobAuthority(connections=world.connections, registry=real, dialect=world.dialect,
                                                events=events)
        self.reopen()
        return real

    def charges(self, operation):
        """The registry caller's quota.charged events for one operation."""
        rows = self.admin_execute("select count(*) as n from public.sqag_quote_api_events where kind='quota.charged' "
                                  "and caller_id='caller.registry' and operation=?", (operation,))
        return int(service._row(rows[0], ("n",))["n"])

    def render_fixture(self, command, **kwargs):
        output = Path(command[command.index("--out") + 1])
        self.test.assertFalse(getattr(self.local, "in_tx", False))
        work = support.s.REQUEST_WORK_CONTEXT.get()
        self.opens.append(None if work is None else work.open_connections)
        self.world.fixture.outputs[output.name] = (
            self.workbook, support.SERVICE_PDF if "--pdf-mode" in command else None)
        rendered = self.generator(command, **kwargs)
        if self.render_hook:
            rendered = self.render_hook(rendered, output)
        return rendered

    def create(self, context=None, *, formats=None, key=None, body=None):
        result = self.service.create_from_uploads(
            context or self.context, idempotency_key=key or self.world.key(),
            raw_body=body or upload_test.create_body(),
        )
        if formats:
            # Trusted fixture for a future explicit service-format admission.
            with self.connection() as connection:
                connection.execute(self.world.dialect.sql(
                    "update public.sqag_quote_jobs set formats=? where workspace_id=? and job_id=?"),
                    (" ".join(formats), self.world.workspace_id, result.job_id))
        return result

    def active_jobs(self):
        """The tenant's active service jobs, as the quota counts them (#306 E3)."""
        with self.connection() as connection:
            return service._Store(self.world.dialect).active_service_jobs(connection, self.context)

    def rows(self, table):
        with self.connection() as connection:
            rows = connection.execute(self.world.dialect.sql(f"select * from public.sqag_quote_result_{table}")).fetchall()
        return [dict(row) for row in rows]

    def result_events(self, event=None):
        return [(op, key) for op, key in self.provider.calls if RESULT_PREFIX in key and (event is None or event == op)]

    def set_workspace_state(self, state):
        sql = "update public.sqag_quote_workspaces set state=? where workspace_id=?"
        if self.admin:
            with self.admin() as connection:
                connection.execute(sql.replace("?", "%s"), (state, self.world.workspace_id))
        else:
            with self.connection() as connection:
                connection.execute(self.world.dialect.sql(sql), (state, self.world.workspace_id))


class ResultJourneyCases:
    database_url = None

    @contextmanager
    def result_world(self):
        admin = self.admin_opener()
        with support.composed_world(self.database_url, admin) as world:
            yield ResultHarness(self, world, self.maintenance_for(world), admin)

    def admin_opener(self):
        return None

    def maintenance_for(self, world):
        return world.connections

    def assert_code(self, code, function, *args, **kwargs):
        with self.assertRaises(service.ServiceError) as refused:
            function(*args, **kwargs)
        self.assertEqual(refused.exception.code, code)
        return refused.exception

    def test_default_xlsx_and_authority_on_the_shared_runner_path(self):
        with self.result_world() as h:
            before = h.world.staff_rows()
            accepted = h.create(key="same-receipt", body=upload_test.create_body(notes="Synthetic booth."))
            rid = accepted.request_id
            held_gets = []

            def still_hidden(key):
                if RESULT_PREFIX in key:
                    self.assert_code("RESULT_NOT_READY", h.service.result, h.context, rid)
                    held_gets.append(key)

            h.provider.hooks["GET"] = still_hidden
            self.assertEqual(h.active_jobs(), 1)
            with mock.patch.object(h.world.steps, "_session_view", side_effect=AssertionError("staff session used")):
                self.assertTrue(h.runner.run_once())
            del h.provider.hooks["GET"]
            record = h.world.request(rid)
            self.assertEqual(record.state, "completed")
            self.assertEqual(h.active_jobs(), 0)  # Publication returns the job's quota slot.
            attempt, = h.rows("attempts")
            file, = h.rows("files")
            self.assertEqual(record.json("result_json"), {"result_attempt": attempt["attempt_id"]})
            self.assertEqual((attempt["basis_revision"], attempt["priced_revision"], attempt["job_id"]),
                             (1, 1, accepted.job_id))
            self.assertEqual(json.loads(attempt["source_versions"]),
                             [record.json("inputs_json")["designs"][0]["version"]])
            self.assertEqual(attempt["priced_digest"], hashlib.sha256(record.priced_json.encode()).hexdigest())
            provenance = json.loads(attempt["render_provenance"])
            self.assertIn("sha256", provenance)
            # #209 (PR 535 G2 L2): the profile, layout and catalogue file digests and the currency the render consumed;
            # the row already binds the ids, revisions and priced rows digest.
            binding = provenance["input_binding"]
            self.assertEqual({section: sorted(values) for section, values in binding.items()},
                             {"profile": ["digest", "layout_digest", "layout_rules_digest"],
                              "pricing_reference": ["catalogue_file_sha256", "currency", "digest"]})
            for section, values in binding.items():
                for key, value in values.items():
                    self.assertRegex(value, "^[A-Z]{3}$" if key == "currency" else "^[0-9a-f]{64}$", (section, key))
            self.assertEqual(file["write_state"], "verified")
            self.assertEqual(held_gets, [file["storage_key"]])
            self.assertEqual(h.provider.objects[file["storage_key"]][0], h.workbook)
            self.assertEqual(h.opens, [0])
            self.assertEqual(h.world.staff_rows(), before)
            self.assertEqual((h.world.provider.call_count, h.world.designs.reads), (1, 0))
            expected = {"name": "quotation.xlsx", "media_type": file["media_type"], "bytes": len(h.workbook),
                        "sha256": hashlib.sha256(h.workbook).hexdigest()}
            self.assertEqual(h.service.result(h.context, rid), {"artifacts": {"xlsx": expected}})
            self.assertEqual(h.service.artifact(h.context, rid, "xlsx"), expected)
            count = len(h.provider.calls)
            for field, value in (("workspace_id", "elsewhere"), ("tenant_id", "tenant.other"),
                                 ("owner_subject", "service:other"), ("caller_id", "caller.other")):
                with self.subTest(foreign=field):
                    other = dataclasses.replace(h.context, **{field: value})
                    self.assert_code("AUTH_REQUIRED" if field == "workspace_id" else "NOT_FOUND",
                                     h.service.artifact, other, rid, "xlsx")
            self.assert_code("SCOPE_DENIED", h.service.artifact, dataclasses.replace(h.context, operations=frozenset()),
                             rid, "wrong")
            self.assert_code("NOT_FOUND", h.service.artifact, h.context, rid, "wrong")
            self.assertEqual(len(h.provider.calls), count)
            replay = h.create(key="same-receipt", body=upload_test.create_body(notes="Synthetic booth."))
            self.assertTrue(replay.replayed)
            self.assertEqual(replay.job_id, accepted.job_id)
            self.assertEqual(len(h.result_events("PUT")), 1)
            h.world.now = record.uploads_expire_at
            self.assertEqual(h.service.artifact(h.context, rid, "xlsx"), expected)
            reads_before = len(h.provider.calls)
            self.assert_code("RESULT_EXPIRED", h.service.draft, h.context, rid, idempotency_key=h.world.key(),
                             notes="Synthetic revision.")
            self.assertEqual(len(h.provider.calls), reads_before)
            h.world.now = record.expires_at
            self.assert_code("RESULT_EXPIRED", h.service.artifact, h.context, rid, "xlsx")
            # An unpublished kind is refused before the fence, expired request or not (PR 510 G2 L5).
            self.assert_code("NOT_FOUND", h.service.artifact, h.context, rid, "wrong")
            self.assertEqual(h.service.expire_due(), 1)
            self.assertEqual(h.rows("attempts")[0]["committed_at"], attempt["committed_at"])
            self.assertEqual(h.cleanup.reconcile(h.world.workspace_id, attempt["attempt_id"], file["version_id"]),
                             "committed")
            self.assertEqual(h.cleanup.set_hold(h.world.workspace_id, attempt["attempt_id"], file["version_id"],
                                                held=True), "held")

    def test_redraft_queued_before_cutoff_cannot_read_expired_sources(self):
        with self.result_world() as h:
            accepted = h.create()
            self.assertTrue(h.runner.run_once())
            rid = accepted.request_id
            record = h.world.request(rid)
            self.assertEqual(record.state, "completed")
            h.world.now = record.uploads_expire_at - 1
            reads_before = len(h.provider.calls)
            queued = h.service.draft(h.context, rid, idempotency_key=h.world.key(), notes="Synthetic revision.")
            self.assert_code("RESULT_NOT_READY", h.service.result, h.context, rid)
            h.world.now += 1
            self.assertTrue(h.runner.run_once())
            self.assertEqual(h.world.job(queued.job_id).error_code, "RESULT_EXPIRED")
            self.assertEqual(len(h.provider.calls), reads_before)
            self.assertIsNotNone(h.rows("attempts")[0]["committed_at"])

    def test_two_formats_are_registered_together_and_an_interrupted_put_retries_unpaid(self):
        with self.result_world() as h:
            accepted = h.create(formats=("xlsx", "pdf"))

            def interrupt_second(key):
                if RESULT_PREFIX in key:
                    self.assertEqual(len(h.rows("files")), 2)
                    if "/pdf/" in key:
                        raise steps_test.Crash()

            h.provider.hooks["PUT"] = interrupt_second
            with self.assertRaises(steps_test.Crash):
                h.runner.run_once()
            del h.provider.hooks["PUT"]
            attempt, = h.rows("attempts")
            files = {row["kind"]: row for row in h.rows("files")}
            self.assertEqual({kind: row["write_state"] for kind, row in files.items()},
                             {"xlsx": "verified", "pdf": "writing"})
            self.assert_code("RESULT_NOT_READY", h.service.result, h.context, accepted.request_id)
            self.assertEqual(h.cleanup.reconcile(h.world.workspace_id, attempt["attempt_id"], files["xlsx"]["version_id"]),
                             "staging")
            old_claim = h.world.job(accepted.job_id)
            h.world.now = old_claim.lease_expires_at
            h.reopen()
            self.assertTrue(h.runner.run_once())
            self.assertEqual(set(h.service.result(h.context, accepted.request_id)["artifacts"]), {"xlsx", "pdf"})
            self.assertEqual(h.world.provider.call_count, 1)
            self.assertEqual(len(h.result_events("PUT")), 4)
            self.assertEqual(len({key for _, key in h.result_events("PUT")}), 4)
            self.assertEqual(sum(row["committed_at"] is not None for row in h.rows("attempts")), 1)
            key = (h.world.workspace_id, attempt["attempt_id"], files["pdf"]["version_id"])
            self.assertEqual(h.cleanup.set_hold(*key, held=False), "clear")
            self.assertEqual(h.cleanup.reconcile(*key), "pending")
            self.assertFalse(h.result_events("HEAD"))
            h.reopen(quiescent=lambda item: item.owner_id == files["pdf"]["version_id"])
            self.assertEqual(h.cleanup.reconcile(*key), "reconciled")
            self.assertFalse(h.result_events("DELETE"))

    def test_hold_wins_during_head_and_uncertain_delete_is_never_resent(self):
        with self.result_world() as h:
            accepted = h.create(formats=("xlsx", "pdf"))

            def interrupt(key):
                if RESULT_PREFIX in key and "/pdf/" in key:
                    raise steps_test.Crash()

            h.provider.hooks["PUT"] = interrupt
            with self.assertRaises(steps_test.Crash):
                h.runner.run_once()
            h.world.now = h.world.job(accepted.job_id).lease_expires_at
            attempt, = h.rows("attempts")
            file = next(row for row in h.rows("files") if row["kind"] == "xlsx")
            key = (h.world.workspace_id, attempt["attempt_id"], file["version_id"])
            self.assertEqual(h.cleanup.reconcile(*key), "unknown_hold")
            self.assertEqual(h.cleanup.set_hold(*key, held=False), "clear")
            h.provider.hooks["HEAD"] = lambda _: self.assertEqual(h.cleanup.set_hold(*key, held=True), "held")
            self.assertEqual(h.cleanup.reconcile(*key), "held")
            self.assertFalse(h.result_events("DELETE"))
            del h.provider.hooks["HEAD"]
            h.cleanup.set_hold(*key, held=False)

            def lose_reply(storage_key):
                h.provider.objects.pop(storage_key)
                self.assertEqual(h.cleanup.set_hold(*key, held=True), "pending")
                raise TimeoutError("synthetic reply lost")

            h.provider.hooks["DELETE"] = lose_reply
            self.assertEqual(h.cleanup.reconcile(*key), "pending")
            h.reopen()
            h.provider.hooks["HEAD"] = lambda _: (_ for _ in ()).throw(BareNotFound())
            self.assertEqual(h.cleanup.reconcile(*key), "pending")
            del h.provider.hooks["HEAD"]
            self.assertEqual(h.cleanup.reconcile(*key), "reconciled")
            self.assertEqual(h.cleanup.set_hold(*key, held=False), "reconciled")
            self.assertEqual(h.result_events("DELETE"), [("DELETE", file["storage_key"])])

    def test_extra_missing_and_corrupt_output_and_pause_publish_nothing(self):
        def damage(case, rendered, output):
            if case == "missing":
                (output / "quotation.xlsx").unlink()
            elif case == "extra":
                (output / "quotation.pdf").write_bytes(support.SERVICE_PDF)
            elif case == "pause":
                rendered.returncode = 2
            elif case == "oversize":
                with (output / "quotation.xlsx").open("wb") as stream:
                    stream.truncate(support.s.MAX_QUOTE_ARTIFACT_BYTES + 1)
            else:
                (output / "quotation.xlsx").write_bytes({
                    "corrupt": b"PK bad workbook",
                    "truncated": h.workbook[:len(h.workbook) // 2],
                    "empty": b"",
                }[case])
            return rendered

        with self.result_world() as h:
            for case in ("missing", "extra", "corrupt", "truncated", "empty", "oversize", "pause"):
                with self.subTest(case=case):
                    accepted = h.create()
                    h.render_hook = lambda rendered, output: damage(case, rendered, output)
                    attempts, end = (1, "needs_input") if case == "pause" else (4, "failed")
                    for _ in range(attempts):
                        h.runner.run_once()
                        h.world.now += 4 * service.RETRY_SECONDS  # Past the wait before the next try.
                    self.assertEqual(h.world.request(accepted.request_id).state, end)
                    self.assertEqual(h.active_jobs(), 0)  # A failed private export returns its slot.
                    self.assert_code("RESULT_NOT_READY", h.service.result, h.context, accepted.request_id)
            self.assertFalse(h.result_events("PUT"))
            self.assertFalse(h.rows("files"))
            self.assertEqual(h.world.provider.call_count, 7)
            self.assertTrue(all(row["abandoned_at"] is not None for row in h.rows("attempts")))

    def test_upload_deadline_is_inclusive_and_staging_uses_its_own_deadline(self):
        with self.result_world() as h:
            for reaches_renderer in (False, True):
                with self.subTest(archived_after_admission=reaches_renderer):
                    accepted = h.create()
                    deadline = h.world.request(accepted.request_id).uploads_expire_at
                    h.world.now = deadline - 1
                    seen = []

                    def source_read(key):
                        if "/quote_api_upload/" in key:
                            seen.append(key)
                            if len(seen) == 2 and not reaches_renderer:
                                h.world.now = deadline

                    def render(generator_result, _):
                        h.world.now = deadline
                        return generator_result

                    h.render_hook = render
                    h.provider.hooks["GET"] = source_read
                    self.assertTrue(h.runner.run_once())
                    self.assertEqual(len(seen), 2)
                    record = h.world.request(accepted.request_id)
                    if reaches_renderer:
                        self.assertEqual(record.state, "completed")
                        self.assertIsNotNone(h.service.artifact(h.context, record.request_id, "xlsx"))
                    else:
                        self.assertEqual(record.state, "failed")
                        self.assertEqual(h.world.job(accepted.job_id).error_code, "RESULT_EXPIRED")
                        self.assertFalse(h.opens)
                        self.assertFalse(h.result_events())
            self.assertEqual(len(h.result_events("PUT")), 1)

    def test_upload_expiry_at_export_read_wins_even_when_storage_fails(self):
        with self.result_world() as h:
            start = h.world.now
            for failure, pre_expiry in (
                (None, ("completed", None)),
                ("missing", ("needs_input", "DESIGN_REQUIRED")),
                ("corrupt", ("needs_input", "DESIGN_REQUIRED")),
                ("unavailable", ("generating", None)),
            ):
                # The pre-cutoff unavailable case leaves a retryable job, so run it last.
                for at_cutoff in (True, False):
                    with self.subTest(storage=failure, at_cutoff=at_cutoff):
                        h.world.now = start
                        accepted = h.create()
                        deadline = h.world.request(accepted.request_id).uploads_expire_at
                        h.world.now = deadline - 1
                        seen = []
                        renders, result_io = len(h.opens), len(h.result_events())
                        analyses = h.world.provider.call_count

                        def source_read(key):
                            if "/quote_api_upload/" not in key:
                                return
                            seen.append(key)
                            if len(seen) != 2:
                                return
                            if at_cutoff:
                                h.world.now = deadline
                            if failure == "missing":
                                del h.provider.objects[key]
                            elif failure == "corrupt":
                                original, headers = h.provider.objects[key]
                                h.provider.objects[key] = (bytes([original[0] ^ 1]) + original[1:], headers)
                            elif failure == "unavailable":
                                raise upload_test.UnavailableNamespace()

                        h.provider.hooks["GET"] = source_read
                        self.assertTrue(h.runner.run_once())
                        del h.provider.hooks["GET"]
                        self.assertEqual(len(seen), 2)
                        self.assertEqual(h.world.provider.call_count, analyses + 1)
                        record = h.world.request(accepted.request_id)
                        job = h.world.job(accepted.job_id)
                        expected = ("failed", "RESULT_EXPIRED") if at_cutoff else pre_expiry
                        self.assertEqual((record.state, job.error_code), expected)
                        self.assertEqual(bool(job.active), expected[0] == "generating")
                        if job.active:
                            self.assertEqual(job.lease_expires_at, h.world.now + 1 + service.RETRY_SECONDS)
                        if expected[0] != "completed":
                            self.assertEqual(len(h.opens), renders)
                            self.assertEqual(len(h.result_events()), result_io)
                            self.assertIsNone(record.result_json)
                        else:
                            self.assertEqual(len(h.opens), renders + 1)
                            self.assertEqual(len(h.result_events()), result_io + 2)

    def test_commit_failure_and_lost_acknowledgement_have_distinct_recovery(self):
        with self.result_world() as h:
            for committed in (False, True):
                with self.subTest(committed=committed):
                    accepted = h.create()
                    flipped = []

                    @contextmanager
                    def interrupted_commit():
                        lost_reply = False
                        with h.connection() as connection:
                            yield connection
                            job = service._Store(h.world.dialect).job(connection, h.world.workspace_id, accepted.job_id)
                            if not flipped and job.state == "completed":
                                flipped.append(True)
                                if not committed:
                                    raise RuntimeError("synthetic rollback before commit")
                                lost_reply = True
                        if lost_reply:
                            raise RuntimeError("synthetic acknowledgement lost")

                    h.reopen(connections=interrupted_commit)
                    self.assertTrue(h.runner.run_once())
                    self.assertEqual(flipped, [True])
                    record = h.world.request(accepted.request_id)
                    attempts = [row for row in h.rows("attempts") if row["job_id"] == accepted.job_id]
                    self.assertEqual((record.state, attempts[0]["committed_at"] is not None),
                                     ("completed" if committed else "generating", committed))
                    h.reopen()
                    if not committed:
                        self.assert_code("RESULT_NOT_READY", h.service.result, h.context, record.request_id)
                        self.assertFalse(h.runner.run_once())
                        h.world.now += 1 + service.RETRY_SECONDS
                        self.assertTrue(h.runner.run_once())
                    else:
                        self.assertFalse(h.runner.run_once())
                    self.assertEqual(h.world.request(record.request_id).state, "completed")
            self.assertEqual(h.world.provider.call_count, 2)
            self.assertEqual(len(h.result_events("PUT")), 3)

    def test_one_file_download_charges_exactly_one_read_unit_on_the_real_registry(self):
        # PR 510 G2 L4: a file download is one unit of the caller's read quota, charged once,
        # whatever the storage verification and authority recheck after it do.
        with self.result_world() as h:
            h.use_registry()
            accepted = h.create()
            self.assertTrue(h.runner.run_once())
            rid = accepted.request_id
            self.assertEqual(h.world.request(rid).state, "completed")
            before = (h.charges("artifact"), h.charges("result"))
            self.assertEqual(set(h.service.artifact(h.context, rid, "xlsx")), {"name", "media_type", "bytes", "sha256"})
            self.assertEqual((h.charges("artifact"), h.charges("result")), (before[0] + 1, before[1]))
            h.service.result(h.context, rid)
            self.assertEqual((h.charges("artifact"), h.charges("result")), (before[0] + 1, before[1] + 1))
            if not h.admin:
                # The fixture clock stands still, so the caller's read bucket shows the same two units.
                count, = h.admin_execute("select poll_minute_count from public.sqag_quote_api_callers "
                                         "where caller_id='caller.registry'")
                self.assertEqual(service._row(count, ("poll_minute_count",))["poll_minute_count"], 2)

    def test_a_503_file_read_leaves_the_address_count_only_when_its_read_unit_was_charged(self):
        # PR 666 G2 M1: what bounds a call is either the caller's own quota or its address's count, never neither.
        with self.result_world() as h:
            registry = h.use_registry()
            rid = h.create().request_id
            self.assertTrue(h.runner.run_once())
            unstored = mock.patch.dict(h.provider.objects, {h.rows("files")[0]["storage_key"]: (b"x", {})})
            no_database_answer = mock.patch.object(registry, "_audit", None)
            for name, fault, units in (("the store fails after the charge", unstored, 1),
                                       ("the charge itself fails", no_database_answer, 0)):
                with self.subTest(case=name), fault, mock.patch.object(support.s, "write_local_log"):
                    uncount, before = mock.Mock(), h.charges("artifact")
                    context = dataclasses.replace(h.context, uncount=uncount)
                    self.assert_code("CAPACITY_UNAVAILABLE", h.service.artifact, context, rid, "xlsx")
                    self.assertEqual((h.charges("artifact") - before, uncount.called), (units, bool(units)))

    def test_artifact_verification_discards_in_flight_reads_and_reports_only_safe_errors(self):
        with self.result_world() as h:
            accepted = h.create()
            self.assertTrue(h.runner.run_once())
            target = h.rows("files")[0]
            key = target["storage_key"]
            original, headers = h.provider.objects[key]
            rid = accepted.request_id
            for case, entry, typed in (
                ("corrupt digest", (b"x" + original[1:], headers), "CAPACITY_UNAVAILABLE"),
                ("short payload", (original[:-1], headers), "CAPACITY_UNAVAILABLE"),
                ("oversize payload", (original + b"x", headers), "CAPACITY_UNAVAILABLE"),
                ("wrong media", (original, {**headers, "ContentType": "text/plain"}), "CAPACITY_UNAVAILABLE"),
                ("absent", None, "NOT_FOUND"),
            ):
                with self.subTest(case=case), mock.patch.object(support.s, "write_local_log") as log:
                    if entry is None:
                        h.provider.objects.pop(key)
                    else:
                        h.provider.objects[key] = entry
                    error = self.assert_code(typed, h.service.artifact, h.context, rid, "xlsx")
                    if typed == "CAPACITY_UNAVAILABLE":
                        self.assertEqual(log.call_args.args[1],
                                         {"error_reference": error.error_reference, "operation": "artifact"})
                        self.assertNotIn(key, str(error))
                    self.assertTrue(all(stream.closed for stream in h.provider.streams))
                    self.assertEqual(h.provider.read_sizes[-1], len(h.workbook) + 1)
                    self.assertEqual(set(h.service.result(h.context, rid)["artifacts"]), {"xlsx"})
            h.provider.objects[key] = (original, headers)

            def revoke_registry(*_):
                raise service.ServiceError("AUTH_REQUIRED")

            before = len(h.result_events("GET"))
            with mock.patch.object(h.world.authority, "fence") as fence:
                h.provider.hooks["GET"] = lambda _: setattr(fence, "side_effect", revoke_registry)
                self.assert_code("AUTH_REQUIRED", h.service.artifact, h.context, rid, "xlsx")
            self.assertEqual(len(h.result_events("GET")), before + 1)
            h.provider.hooks["GET"] = lambda _: h.set_workspace_state("suspended")
            self.assert_code("AUTH_REQUIRED", h.service.artifact, h.context, rid, "xlsx")
            self.assertEqual(len(h.result_events("GET")), before + 2)
            self.assert_code("AUTH_REQUIRED", h.service.result, h.context, rid)
            self.assert_code("AUTH_REQUIRED", h.service.artifact, h.context, rid, "xlsx")
            self.assertEqual(len(h.result_events("GET")), before + 2)
            h.set_workspace_state("active")
            h.provider.hooks["GET"] = lambda _: setattr(h.world, "now", h.world.request(rid).expires_at)
            self.assert_code("RESULT_EXPIRED", h.service.artifact, h.context, rid, "xlsx")

    def test_pdf_only_and_service_confirm_first_price_and_export(self):
        with self.result_world() as h:
            accepted = h.create(formats=("pdf",))
            self.assertTrue(h.runner.run_once())
            result = h.service.result(h.context, accepted.request_id)
            self.assertEqual(set(result["artifacts"]), {"pdf"})
            _, key = h.result_events("PUT")[0]
            self.assertEqual(h.provider.objects[key][0], support.SERVICE_PDF)
            confirm = dataclasses.replace(h.context, caller_policy="confirm_first")
            accepted = h.create(confirm)
            self.assertTrue(h.runner.run_once())
            rid = accepted.request_id
            self.assertEqual(h.world.request(rid).state, "awaiting_confirmation")
            # A straight-through key never prices or exports (owner E5 Q1 A).
            self.assert_code("SCOPE_DENIED", h.service.price, h.context, quote_request_id=rid,
                             idempotency_key="fixture-straight-price", basis_revision=1, confirmed_basis_revision=1)
            # A confirm-first key exports only a priced revision, then prices, exports and gets its file.
            self.assert_code("BASIS_STALE", h.service.export, confirm, rid, idempotency_key="fixture-early-export",
                             basis_revision=1, confirmed_basis_revision=1, formats=("xlsx",))
            h.service.price(confirm, quote_request_id=rid, idempotency_key="fixture-price", basis_revision=1,
                            confirmed_basis_revision=1)
            self.assertTrue(h.runner.run_once())
            self.assertEqual(h.world.request(rid).priced_basis_revision, 1)
            h.service.export(confirm, rid, idempotency_key="fixture-export", basis_revision=1,
                             confirmed_basis_revision=1, formats=("xlsx",))
            self.assertTrue(h.runner.run_once())
            self.assertEqual(h.world.request(rid).state, "completed")
            self.assertEqual(set(h.service.result(confirm, rid)["artifacts"]), {"xlsx"})

    def test_lost_lease_or_suspended_workspace_during_verification_cannot_publish(self):
        with self.result_world() as h:
            for reason in ("lease", "workspace"):
                with self.subTest(reason=reason):
                    accepted = h.create()

                    def fence_during_get(key):
                        if RESULT_PREFIX not in key:
                            return
                        if reason == "lease":
                            h.world.now = h.world.job(accepted.job_id).lease_expires_at
                        else:
                            h.set_workspace_state("suspended")

                    h.provider.hooks["GET"] = fence_during_get
                    self.assertTrue(h.runner.run_once())
                    del h.provider.hooks["GET"]
                    rows = [row for row in h.rows("attempts") if row["job_id"] == accepted.job_id]
                    self.assertEqual(len(rows), 1)
                    self.assertIsNone(rows[0]["committed_at"])
                    self.assertIsNone(h.world.request(accepted.request_id).result_json)
                    if reason == "workspace":
                        self.assert_code("AUTH_REQUIRED", h.service.result, h.context, accepted.request_id)
                        h.set_workspace_state("active")
                    else:
                        self.assert_code("RESULT_NOT_READY", h.service.result, h.context, accepted.request_id)
                        h.reopen()
                        self.assertTrue(h.runner.run_once())
                        self.assertEqual(h.world.request(accepted.request_id).state, "completed")


class PrivateRenderScratchTest(unittest.TestCase):
    def test_reconciliation_is_exact_and_requires_positive_disposition(self):
        with tempfile.TemporaryDirectory() as temporary:
            scratch = PrivateRenderScratch(Path(temporary))
            first, second = "1" * 32, "2" * 32
            path, identity = scratch.create(first)
            other_path, other_identity = scratch.create(second)
            self.assertEqual(scratch.reconcile(first, identity=identity, disposition=lambda *_: False), "pending")
            with self.assertRaises(StepFailed):
                scratch.remove(first, other_identity)
            self.assertTrue(path.is_dir())
            self.assertEqual(scratch.reconcile(first, identity=identity, disposition=lambda *_: True), "reconciled")
            self.assertFalse(path.exists())
            self.assertTrue(other_path.is_dir())

    def test_verifier_accepts_the_template_generators_synthetic_workbook(self):
        from webapp.quote_steps import private_render_files

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            output = root / "output"
            output.mkdir()
            book = output / "quotation.xlsx"
            tax_fixture.quote.write_template_quote_xlsx(
                tax_fixture.qt.load_standard_quote_template(), book, tax_fixture.brief(tax={"blank": True}),
                tax_fixture.lines(),
            )
            self.assertEqual(private_render_files(root, output, ("xlsx",)), {"xlsx": book.read_bytes()})
            texts, formulas = tax_fixture.sheet_texts_and_formulas(book)
            self.assertIn("Total", texts)
            self.assertEqual(len(formulas), 1)


class PrivateRenderProvenanceTest(unittest.TestCase):
    def test_the_largest_provenance_fits_the_attempt_rows_limit(self):
        # render_provenance holds at most 1024 characters (migration 017). The largest the export writes: a saved
        # template's id, the longest template source, and every binding field at its longest projected value.
        from webapp import forensics
        from webapp.quote_steps import private_input_binding

        digest = "f" * 64
        binding = forensics.project_generation_input_binding({
            "profile": {"digest": digest, "layout_digest": digest, "layout_rules_digest": digest},
            "pricing_reference": {"digest": digest, "currency": "A" * 256, "catalogue_file_sha256": digest},
        })
        self.assertEqual(len(binding["pricing_reference"]["currency"]), 256)
        provenance = {"id": "tpl-" + "f" * 32, "source": "workspace_default", "save_number": 1_000_000,
                      "sha256": digest, "reference_sha256": digest, "input_binding": private_input_binding(binding)}
        self.assertLessEqual(len(service._dump(provenance)), 1024)


class SQLiteQuoteResultStorageTest(ResultJourneyCases, unittest.TestCase):
    pass


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class PostgresQuoteResultStorageTest(ResultJourneyCases, unittest.TestCase):
    setUpClass = classmethod(steps_test.PostgresQuoteStepsTest.setUpClass.__func__)
    admin_opener = steps_test.PostgresQuoteStepsTest.admin_opener

    def setUp(self):
        steps_test.PostgresQuoteStepsTest.setUp(self)
        self.maintenance_url = runtime.safe_postgres_url("sqag_maintenance", self.runtime.database_name)

    def maintenance_for(self, world):
        @contextmanager
        def connect():
            with self.runtime.psycopg.connect(self.maintenance_url, row_factory=self.runtime.dict_row) as connection:
                yield support.s.PostgresConnectionAdapter(connection)
        return connect

    def assert_waiting_on_workspace_writer(self, admin_opener, waiter, blocker, waiter_future):
        timeout = time.monotonic() + 8
        with admin_opener() as observer:
            while time.monotonic() < timeout:
                if waiter_future.done():
                    waiter_future.result()
                    self.fail("Workspace operation completed while the other transaction was still held")
                blockers = observer.execute("select pg_blocking_pids(%s) as blockers", (waiter,)).fetchone()
                if blocker in blockers["blockers"]:
                    return
                time.sleep(0.02)
        self.fail("Workspace lock wait was not observed")

    def test_publication_first_blocks_workspace_suspension_until_commit(self):
        with self.result_world() as h, ThreadPoolExecutor(max_workers=2) as workers:
            accepted = h.create()
            publishing, suspending, finish = threading.Event(), threading.Event(), threading.Event()
            pids = {}
            publish = h.results.publish

            def hold_publication(connection, *args):
                answer = publish(connection, *args)
                pids["publisher"] = connection.execute("select pg_backend_pid() as pid").fetchone()["pid"]
                publishing.set()
                self.assertTrue(finish.wait(15))
                return answer

            def suspend_workspace():
                with h.admin() as admin:
                    pids["admin"] = admin.execute("select pg_backend_pid() as pid").fetchone()["pid"]
                    suspending.set()
                    admin.execute("update public.sqag_quote_workspaces set state='suspended' where workspace_id=%s",
                                  (h.world.workspace_id,))

            with mock.patch.object(h.results, "publish", side_effect=hold_publication):
                publication = workers.submit(h.runner.run_once)
                try:
                    self.assertTrue(publishing.wait(8))
                    suspension = workers.submit(suspend_workspace)
                    self.assertTrue(suspending.wait(8))
                    self.assert_waiting_on_workspace_writer(h.admin, pids["admin"], pids["publisher"], suspension)
                finally:
                    finish.set()
                self.assertTrue(publication.result(timeout=8))
                suspension.result(timeout=8)

            rid = accepted.request_id
            self.assertEqual(h.world.request(rid).state, "completed")
            self.assertEqual(h.world.job(accepted.job_id).state, "completed")
            self.assertIsNotNone(h.rows("attempts")[0]["committed_at"])
            self.assert_code("AUTH_REQUIRED", h.service.result, h.context, rid)
            self.assert_code("AUTH_REQUIRED", h.service.artifact, h.context, rid, "xlsx")
            h.set_workspace_state("active")
            self.assertEqual(h.service.result(h.context, rid)["artifacts"]["xlsx"],
                             h.service.artifact(h.context, rid, "xlsx"))

    def test_suspension_first_blocks_publication_and_discards_the_batch(self):
        with self.result_world() as h, ThreadPoolExecutor(max_workers=1) as workers:
            accepted = h.create()
            verified, finish = threading.Event(), threading.Event()
            pids = {}
            stage = h.results.stage

            def hold_verified_batch(*args, **kwargs):
                answer = stage(*args, **kwargs)
                with h.connection() as connection:
                    pids["publisher"] = connection.execute("select pg_backend_pid() as pid").fetchone()["pid"]
                verified.set()
                self.assertTrue(finish.wait(15))
                return answer

            with mock.patch.object(h.results, "stage", side_effect=hold_verified_batch), h.admin() as admin:
                publication = workers.submit(h.runner.run_once)
                try:
                    self.assertTrue(verified.wait(8))
                    with admin.transaction():
                        pid = admin.execute("select pg_backend_pid() as pid").fetchone()["pid"]
                        admin.execute("update public.sqag_quote_workspaces set state='suspended' where workspace_id=%s",
                                      (h.world.workspace_id,))
                        finish.set()
                        self.assert_waiting_on_workspace_writer(h.admin, pids["publisher"], pid, publication)
                finally:
                    finish.set()
                self.assertTrue(publication.result(timeout=8))

            rid = accepted.request_id
            record = h.world.request(rid)
            job = h.world.job(accepted.job_id)
            self.assertEqual((record.state, job.state, job.error_code), ("failed", "failed", "AUTH_REQUIRED"))
            self.assertFalse(job.active)
            self.assertIsNone(record.result_json)
            self.assertIsNone(h.rows("attempts")[0]["committed_at"])
            self.assert_code("AUTH_REQUIRED", h.service.result, h.context, rid)
            h.set_workspace_state("active")
            self.assert_code("RESULT_NOT_READY", h.service.result, h.context, rid)
            self.assert_code("RESULT_NOT_READY", h.service.artifact, h.context, rid, "xlsx")

    def test_017_runtime_and_maintenance_have_disjoint_effective_grants(self):
        psycopg = self.runtime.psycopg
        with self.result_world() as h:
            accepted = h.create()
            self.assertTrue(h.runner.run_once())
            with h.connection() as connection:
                self.assertTrue(readiness.verify_quote_api_readiness(
                    connection, support.ROOT / "migrations", require_results=True))
                self.assertFalse(connection.execute(
                    "select public.sqag_quote_api_results_ready(?) as ready", ("0" * 64,)).fetchone()["ready"])
            denied = (
                (h.connection, "select * from public.sqag_quote_result_cleanup"),
                (h.connection, "insert into public.sqag_quote_result_cleanup (version_id, hold_state) values ('unknown','clear')"),
                (h.connection, "delete from public.sqag_quote_result_files"),
                (h.connection, "update public.sqag_quote_result_files set storage_key='wrong'"),
                (h.connection, "update public.sqag_quote_result_attempts set request_id='wrong'"),
                (h.connection, "update public.sqag_quote_workspaces set state='suspended'"),
                (h.connection, "select * from public.sqag_schema_migrations"),
                (h.maintenance, "update public.sqag_quote_result_files set write_state='verified'"),
                (h.maintenance, "update public.sqag_quote_result_attempts set committed_at=null"),
                (h.maintenance, "update public.sqag_quote_result_attempts set render_provenance=null"),
                (h.maintenance, "delete from public.sqag_quote_result_cleanup"),
                (h.maintenance, "select * from public.sqag_schema_migrations"),
                (h.maintenance, "select public.sqag_quote_api_results_ready('invalid')"),
                (h.maintenance, "select public.sqag_quote_api_lock_active_workspace('invalid')"),
            )
            for factory, sql in denied:
                with self.subTest(sql=sql), self.assertRaises(psycopg.errors.InsufficientPrivilege), factory() as connection:
                    connection.execute(sql)
            self.assert_code("CAPACITY_UNAVAILABLE", PrivateResults, connections=h.maintenance,
                             dialect=h.world.dialect, backend=h.backend, backend_id="synthetic-private-v1")
            self.assertEqual(h.world.request(accepted.request_id).state, "completed")

    def test_016_prefix_atomic_upgrade_and_noop_in_disposable_postgres(self):
        from tests.disposable_database_mode import DisposableDatabase, bootstrap_settings, role_url

        psycopg = self.runtime.psycopg
        prefix = DisposableDatabase(bootstrap_settings(), migration_head=migrations.QUOTE_API_UPLOADS_MIGRATION_ID)
        self.addCleanup(prefix.drop)
        prefix.create()
        source = support.ROOT / "migrations"
        manifest = whole_ledger = migrations.migration_manifest(source)
        # This case is the 016 to 017 upgrade; later migrations (018 on) are left pending until the
        # readiness cases, which need the whole ledger.
        cut = [item.migration_id for item in manifest].index(migrations.QUOTE_API_RESULTS_MIGRATION_ID) + 1
        manifest = manifest[:cut]
        migration = manifest[-1]

        @contextmanager
        def connect(role):
            with psycopg.connect(role_url(prefix.settings, role, prefix.name), row_factory=self.runtime.dict_row) as raw:
                yield support.s.PostgresConnectionAdapter(raw)

        with connect("sqag_runtime") as connection:
            connection.execute("insert into public.sqag_quote_requests "
                               "(workspace_id, request_id, auth_mode, tenant_id, owner_subject, caller_id, caller_policy, "
                               "state, authority_revision, pricing_reference_id, profile_id, inputs_json, result_json, "
                               "created_at, uploads_expire_at, expires_at, updated_at) "
                               "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               ("ws_fixture", "qr_legacy", "staff", "tenant_fixture", "staff:fixture", "staff:fixture",
                                "confirm_first", "completed", "r1", "reference_fixture", "profile_fixture", "{}",
                                '{"historical":true}', 1, 2, 3, 1))
            original = connection.execute("select * from public.sqag_quote_requests").fetchone()
        with tempfile.TemporaryDirectory() as scratch:
            invalid = Path(scratch) / migration.path.name
            payload = migrations.canonical_migration_payload(migration.path) + b"\nselect no_such_fixture_function();\n"
            invalid.write_bytes(payload)
            bad = dataclasses.replace(migration, path=invalid, checksum_sha256=hashlib.sha256(payload).hexdigest())
            with self.assertRaises(psycopg.errors.UndefinedFunction), connect("sqag_migrator") as connection:
                migrations.apply_postgres_migrations(connection, (*manifest[:-1], bad))
        with connect("sqag_migrator") as connection:
            pending = migrations.inspect_postgres_migrations(connection, manifest)
            self.assertEqual(pending["blockers"], [])
            self.assertEqual(pending["pendingMigrationIds"], [migration.migration_id])
            self.assertEqual(migrations.apply_postgres_migrations(connection, manifest)["appliedNow"],
                             [migration.migration_id])
        with connect("sqag_migrator") as connection:
            ledger = "select sequence_no, migration_id, checksum_sha256, applied_at from public.sqag_schema_migrations"
            before = connection.execute(ledger + " order by sequence_no").fetchall()
            self.assertEqual(migrations.apply_postgres_migrations(connection, manifest)["appliedNow"], [])
            self.assertEqual(connection.execute(ledger + " order by sequence_no").fetchall(), before)
        with connect("sqag_runtime") as connection:
            self.assertEqual(connection.execute(
                f"select public.{migrations.QUOTE_API_RESULTS_ROUTINE}(?) as ready",
                (migration.checksum_sha256,)).fetchone(), {"ready": True})
            self.assertFalse(readiness.verify_quote_api_readiness(connection, source, require_results=True))
        with connect("sqag_migrator") as connection:
            migrations.apply_postgres_migrations(connection, whole_ledger)
        with connect("sqag_runtime") as connection:
            self.assertTrue(readiness.verify_quote_api_readiness(connection, source, require_results=True))
            self.assertEqual(connection.execute("select * from public.sqag_quote_requests").fetchone(), original)
        routine = "public.sqag_quote_api_lock_active_workspace(text)"
        with connect("sqag_migrator") as connection:
            connection.execute(f"alter function {routine} stable")
        with connect("sqag_runtime") as connection:
            self.assertFalse(readiness.verify_quote_api_readiness(connection, source, require_results=True))
            self.assertTrue(readiness.verify_quote_api_readiness(connection, source, require_uploads=True))
        with connect("sqag_migrator") as connection:
            connection.execute(f"alter function {routine} volatile")
            connection.execute("grant update on table public.sqag_quote_result_files to sqag_runtime")
        with connect("sqag_runtime") as connection:
            self.assertFalse(readiness.verify_quote_api_readiness(connection, source, require_results=True))
        with connect("sqag_migrator") as connection:
            connection.execute("revoke update on table public.sqag_quote_result_files from sqag_runtime")
            connection.execute("update public.sqag_schema_migrations set checksum_sha256=? where sequence_no=16",
                               ("0" * 64,))
        with connect("sqag_runtime") as connection:
            self.assertFalse(readiness.verify_quote_api_readiness(connection, source, require_results=True))
            self.assertTrue(readiness.verify_quote_api_readiness(connection, source, require_uploads=True))
