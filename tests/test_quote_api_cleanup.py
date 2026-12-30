"""The Quotation API clean-up (#306 E5): what it deletes and, for every delete, what it keeps.

Runs the real service, runner and clean-up over SQLite and, where the disposable PostgreSQL 17 service
is configured, over PostgreSQL as sqag_maintenance. Storage is a recording S3 client; data is made up."""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import clean_up_quote_api as command  # noqa: E402
from tests import test_quote_result_storage as result_test  # noqa: E402
from tests import test_quote_steps as steps_test  # noqa: E402
from webapp import postgres_migrations as migrations  # noqa: E402
from webapp import quote_service as service  # noqa: E402
from webapp import server  # noqa: E402
from webapp.quote_api_cleanup import (  # noqa: E402
    LOST_WRITE_SECONDS, RECORD_DAYS, CleanupRefused, QuoteApiCleanup,
)
from webapp.quote_service import FILE_GRACE_SECONDS, LEASE_SECONDS  # noqa: E402
from webapp.quote_steps import PrivateRenderScratch  # noqa: E402

DAY = 86400
STAFF_KEY = "workspaces/ws/quotes/q1/xlsx/quotation.xlsx"


class CleanupCases(result_test.ResultJourneyCases):
    @contextlib.contextmanager
    def cleanup_world(self):
        with self.result_world() as h, tempfile.TemporaryDirectory() as work:
            h.work = Path(work)
            # The staff app's files share the bucket; nothing here may reach them.
            h.provider.objects[STAFF_KEY] = (b"staff quote", {})
            before = h.world.staff_rows()
            yield h
            self.assertEqual(h.provider.objects[STAFF_KEY], (b"staff quote", {}))
            self.assertEqual(h.world.staff_rows(), before)

    def cleaner(self, h, backend_id="synthetic-private-v1"):
        return QuoteApiCleanup(connections=h.maintenance, dialect=h.world.dialect, backend=h.backend,
                               backend_id=backend_id, work_root=h.work, clock=lambda: h.world.now)

    def reopen_on_one_backend(self, h):
        """The composed service keeps uploads and results in one place, under one backend id."""
        for owner in (h.uploads, h.results):
            owner._backend_id = "synthetic-private-v1"

    def finished(self, h, **options):
        self.reopen_on_one_backend(h)
        accepted = h.create(**options)
        self.assertTrue(h.runner.run_once())
        record = h.world.request(accepted.request_id)
        self.assertEqual(record.state, "completed")
        return record

    def files(self, h, request_id):
        """(upload keys, result keys) of one request."""
        uploads = h.admin_execute(
            "select f.storage_key from public.sqag_quote_upload_files f join public.sqag_quote_upload_attempts a "
            "on a.attempt_id=f.attempt_id where a.candidate_request_id=?", (request_id,))
        results = h.admin_execute(
            "select f.storage_key from public.sqag_quote_result_files f join public.sqag_quote_result_attempts a "
            "on a.attempt_id=f.attempt_id where a.request_id=?", (request_id,))
        return tuple([service._row(row, ("storage_key",))["storage_key"] for row in rows] for rows in (uploads, results))

    def names(self, h):
        rows = h.admin_execute("select a.candidate_request_id as request_id, f.display_name "
                               "from public.sqag_quote_upload_files f join public.sqag_quote_upload_attempts a "
                               "on a.attempt_id=f.attempt_id")
        return {tuple(service._row(row, ("request_id", "display_name")).values()) for row in rows}

    def run_files(self, h, **options):
        report = self.cleaner(h).run(("files",), **options)["files"]
        return {kind: {state: entry["files"] for state, entry in tally.items()} for kind, tally in report.items()}

    def test_files_go_after_their_own_deadline_and_never_before(self):
        with self.cleanup_world() as h:
            old = self.finished(h)
            h.world.now += 3 * DAY
            new = self.finished(h)
            (old_upload,), (old_result,) = self.files(h, old.request_id)
            kept = {STAFF_KEY, *sum(self.files(h, new.request_id), [])}
            everything = kept | {old_upload, old_result}
            self.assertEqual(set(h.provider.objects), everything)

            h.world.now = old.uploads_expire_at + FILE_GRACE_SECONDS - 1
            for apply in (False, True):
                self.assertEqual(self.run_files(h, apply=apply), {"uploads": {"in_use": 2}, "results": {"in_use": 2}})
            self.assertEqual(set(h.provider.objects), everything)

            h.world.now += 1
            calls = len(h.provider.calls)
            self.assertEqual(self.run_files(h, apply=False),
                             {"uploads": {"removable": 1, "in_use": 1}, "results": {"in_use": 2}})
            self.assertEqual(len(h.provider.calls), calls, "a list must not touch the storage")
            self.assertEqual(h.admin_execute("select version_id from public.sqag_quote_upload_cleanup"), [])
            self.assertEqual(self.run_files(h, apply=True),
                             {"uploads": {"removed": 1, "in_use": 1}, "results": {"in_use": 2}})
            self.assertEqual(set(h.provider.objects), everything - {old_upload})
            # The result is still a client's to fetch, and the client's own file name left with its file.
            self.assertEqual(set(h.service.artifact(h.context, old.request_id, "xlsx")),
                             {"name", "media_type", "bytes", "sha256"})
            self.assertEqual(self.names(h), {(old.request_id, "removed"), (new.request_id, "front.png")})

            h.world.now = old.expires_at + FILE_GRACE_SECONDS - 1
            self.assertEqual(self.run_files(h, apply=True)["results"], {"in_use": 2})
            h.world.now += 1
            self.assertEqual(self.run_files(h, apply=True)["results"], {"removed": 1, "in_use": 1})
            self.assertNotIn(old_result, h.provider.objects)
            # `new` is past its own upload deadline by now; its result is not.
            self.assertEqual(set(h.provider.objects), {STAFF_KEY, *self.files(h, new.request_id)[1]})
            self.assertEqual(self.run_files(h, apply=True), {"uploads": {}, "results": {"in_use": 1}})

    def test_a_request_with_a_job_to_run_keeps_its_files_past_the_deadline(self):
        with self.cleanup_world() as h:
            self.reopen_on_one_backend(h)
            accepted = h.create()
            record = h.world.request(accepted.request_id)
            (upload,), _ = self.files(h, record.request_id)
            h.world.now = record.uploads_expire_at + FILE_GRACE_SECONDS
            self.assertEqual(self.run_files(h, apply=True)["uploads"], {"in_use": 1})  # queued
            claim = h.runner.claim()
            self.assertEqual(self.run_files(h, apply=True)["uploads"], {"in_use": 1})  # running
            self.assertIn(upload, h.provider.objects)
            h.runner.run(claim)
            self.assertEqual(h.world.job(accepted.job_id).error_code, "RESULT_EXPIRED")
            self.assertEqual(self.run_files(h, apply=True)["uploads"], {"removed": 1})
            self.assertNotIn(upload, h.provider.objects)

    def test_an_upload_that_never_became_a_request_goes_once_its_lease_is_past(self):
        with self.cleanup_world() as h:
            self.reopen_on_one_backend(h)

            def offline(_):
                raise TimeoutError("synthetic storage outage")

            h.provider.hooks["GET"] = offline
            self.assert_code("CAPACITY_UNAVAILABLE", h.create)
            h.provider.hooks.clear()
            self.assertEqual(len(h.provider.objects), 2)
            self.assertEqual(self.run_files(h, apply=False)["uploads"], {"removable": 1})
            self.assertEqual(self.run_files(h, apply=True)["uploads"], {"removed": 1})
            self.assertEqual(set(h.provider.objects), {STAFF_KEY})
            self.assertEqual({name for _, name in self.names(h)}, {"removed"})

    def test_a_held_request_keeps_every_file_until_it_is_released(self):
        with self.cleanup_world() as h:
            record = self.finished(h)
            other = self.finished(h)
            cleaner = self.cleaner(h)
            self.assertEqual(cleaner.files.set_hold(h.world.workspace_id, record.request_id, held=True),
                             {"uploads": {"held": 1}, "results": {"held": 1}})
            with self.assertRaises(CleanupRefused) as refused:
                cleaner.files.set_hold(h.world.workspace_id, "qr_unknown", held=True)
            self.assertEqual(refused.exception.reason, "request_has_no_stored_files")
            h.world.now = record.expires_at + FILE_GRACE_SECONDS
            for apply, word in ((False, "removable"), (True, "removed")):
                self.assertEqual(self.run_files(h, apply=apply), {"uploads": {"held": 1, word: 1},
                                                                  "results": {"held": 1, word: 1}})
            held = set(sum(self.files(h, record.request_id), []))
            self.assertEqual(set(h.provider.objects), {STAFF_KEY} | held)
            self.assertIn((record.request_id, "front.png"), self.names(h))
            self.assertIn((other.request_id, "removed"), self.names(h))
            cleaner.files.set_hold(h.world.workspace_id, record.request_id, held=False)
            self.assertEqual(self.run_files(h, apply=True), {"uploads": {"removed": 1}, "results": {"removed": 1}})
            self.assertEqual(set(h.provider.objects), {STAFF_KEY})

    def test_a_delete_with_no_answer_is_reported_and_sent_again_only_on_request(self):
        with self.cleanup_world() as h:
            record = self.finished(h)
            h.world.now = record.expires_at + FILE_GRACE_SECONDS

            def no_answer(_):
                raise TimeoutError("synthetic lost answer")

            h.provider.hooks["DELETE"] = no_answer
            cleaner = self.cleaner(h)
            report = cleaner.run(("files",), apply=True)
            self.assertTrue(cleaner.incomplete(report))
            self.assertEqual({kind: set(tally) for kind, tally in report["files"].items()},
                             {"uploads": {"unconfirmed"}, "results": {"unconfirmed"}})
            h.provider.hooks.clear()
            deletes = [call for call in h.provider.calls if call[0] == "DELETE"]
            self.assertEqual(self.run_files(h, apply=False), {"uploads": {"unconfirmed": 1}, "results": {"unconfirmed": 1}})
            self.assertEqual(self.run_files(h, apply=True), {"uploads": {"unconfirmed": 1}, "results": {"unconfirmed": 1}})
            self.assertEqual([call for call in h.provider.calls if call[0] == "DELETE"], deletes)
            report = cleaner.run(("files",), apply=True, retry_unconfirmed=True)
            self.assertFalse(cleaner.incomplete(report))
            self.assertEqual({kind: set(tally) for kind, tally in report["files"].items()},
                             {"uploads": {"removed"}, "results": {"removed"}})
            self.assertEqual(set(h.provider.objects), {STAFF_KEY})

    def test_a_write_with_no_answer_is_waited_out_before_its_file_goes(self):
        with self.cleanup_world() as h:
            self.reopen_on_one_backend(h)
            h.create()

            def killed(key):
                if result_test.RESULT_PREFIX in key:
                    raise steps_test.Crash()

            h.provider.hooks["PUT"] = killed
            with self.assertRaises(steps_test.Crash):
                h.runner.run_once()
            h.provider.hooks.clear()
            staged = h.world.now
            h.world.now = staged + LEASE_SECONDS + LOST_WRITE_SECONDS - 1
            self.assertEqual(self.run_files(h, apply=True)["results"], {"unconfirmed": 1})
            h.world.now += 1
            self.assertEqual(self.run_files(h, apply=False)["results"], {"removable": 1})
            self.assertEqual(self.run_files(h, apply=True)["results"], {"removed": 1})

    def test_files_of_another_storage_are_counted_and_left(self):
        with self.cleanup_world() as h:
            record = self.finished(h)
            h.world.now = record.expires_at + FILE_GRACE_SECONDS
            before = dict(h.provider.objects)
            report = self.cleaner(h, backend_id="another-bucket").run(("files",), apply=True)["files"]
            self.assertEqual({kind: {state: entry["files"] for state, entry in tally.items()}
                              for kind, tally in report.items()},
                             {"uploads": {"other_storage": 1}, "results": {"other_storage": 1}})
            self.assertEqual(h.provider.objects, before)

    def event(self, h, marker, age_days, extra=0):
        h.admin_execute("insert into public.sqag_quote_api_events (event_id, occurred_at, kind, outcome, workspace_id) "
                        "values (?,?,?,?,?)",
                        (marker * 32, h.world.now - age_days * DAY + extra, "quota.charged", "charged",
                         h.world.workspace_id))

    def send(self, h, accepted, ordinal, state, age_days):
        at = h.world.now - age_days * DAY
        done = ("answered", at) if state == "settled" else ("no_answer", at) if state == "uncertain" else (None, None)
        h.admin_execute("insert into public.sqag_quote_api_spend_attempts (workspace_id, job_id, ordinal, request_id, "
                        "tenant_id, generation, operation, model, state, outcome, reserved_at, settled_at) "
                        "values (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (h.world.workspace_id, accepted.job_id, ordinal, accepted.request_id, "tenant.synthetic", 1,
                         "draft", "synthetic/model", state, done[0], at, done[1]))

    def test_records_older_than_ninety_days_go_and_an_unfinished_job_keeps_its_sends(self):
        self.assertEqual(RECORD_DAYS, 90)
        with self.cleanup_world() as h:
            self.reopen_on_one_backend(h)
            ended = h.create()
            self.assertTrue(h.runner.run_once())
            running = h.create()
            self.assertIsNotNone(h.runner.claim())
            queued = h.create()
            h.world.now = int(time.time())  # The made-up clock runs ahead of the database's own.
            for marker, age, extra in (("a", 89, 0), ("b", 90, 0), ("c", 90, -1), ("d", 91, 0), ("e", 400, 0)):
                self.event(h, marker, age, extra)
            for ordinal, (state, age) in enumerate((("settled", 89), ("settled", 90), ("settled", 91),
                                                    ("uncertain", 91), ("reserved", 91)), 1):
                self.send(h, ended, ordinal, state, age)
            self.send(h, running, 1, "settled", 91)
            self.send(h, queued, 1, "uncertain", 91)

            everything = self.records(h)
            with mock.patch("webapp.quote_api_cleanup.BATCH", 2):
                cleaner = self.cleaner(h)
                self.assertEqual(cleaner.run(("records",))["records"], {
                    "events": {"removable": 3}, "send_records": {"removable": 2, "job_unfinished": 3}})
                self.assertEqual(self.records(h), everything)
                self.assertEqual(cleaner.run(("records",), apply=True)["records"], {
                    "events": {"removed": 3}, "send_records": {"removed": 2, "job_unfinished": 3}})
            self.assertEqual(self.records(h), ({"a", "b"}, {(ended.job_id, 1), (ended.job_id, 2), (ended.job_id, 5),
                                                           (running.job_id, 1), (queued.job_id, 1)}))
            self.assertEqual(cleaner.run(("records",), apply=True)["records"]["events"], {"removed": 0})

    def records(self, h):
        """What is left: event markers, and (job, ordinal) of the send records."""
        events = h.admin_execute("select event_id from public.sqag_quote_api_events")
        sends = h.admin_execute("select job_id, ordinal from public.sqag_quote_api_spend_attempts")
        return ({service._row(row, ("event_id",))["event_id"][0] for row in events},
                {tuple(service._row(row, ("job_id", "ordinal")).values()) for row in sends})

    def test_an_app_clock_ahead_of_the_databases_deletes_nothing_early_and_still_finishes(self):
        # The database refuses a record under 90 days old by its own clock, and one refused row ends the
        # whole batch: the clean-up must not ask for it.
        with self.cleanup_world() as h:
            self.reopen_on_one_backend(h)
            ended = h.create()
            self.assertTrue(h.runner.run_once())
            h.world.now = int(time.time())
            for ordinal, (marker, age) in enumerate((("a", 85), ("b", 91)), 1):
                self.event(h, marker, age)
                self.send(h, ended, ordinal, "settled", age)
            h.world.now += 10 * DAY
            for apply, word in ((False, "removable"), (True, "removed")):
                self.assertEqual(self.cleaner(h).run(("records",), apply=apply)["records"],
                                 {"events": {word: 1}, "send_records": {word: 1, "job_unfinished": 0}})
            self.assertEqual(self.records(h), ({"a"}, {(ended.job_id, 1)}))

    def test_a_killed_renders_folder_goes_and_a_live_or_unknown_one_stays(self):
        with self.cleanup_world() as h:
            old = self.finished(h)
            h.world.now += LEASE_SECONDS + FILE_GRACE_SECONDS
            new = self.finished(h)
            rows = h.admin_execute("select request_id, attempt_id from public.sqag_quote_result_attempts")
            attempts = dict(tuple(service._row(row, ("request_id", "attempt_id")).values()) for row in rows)
            scratch = PrivateRenderScratch(h.work)
            left, live, stray = (scratch.create(attempt)[0] for attempt in (
                attempts[old.request_id], attempts[new.request_id], "f" * 32))
            (left / "output").mkdir()
            (left / "output" / "quotation.xlsx").write_bytes(b"made-up quote")
            other = left.parent / "someone-elses-folder"
            other.mkdir()
            note = left.parent / f"private-result-{'e' * 32}"
            note.write_text("a file, not a render folder", encoding="utf-8")
            cleaner = self.cleaner(h)
            self.assertEqual(cleaner.run(("work-folders",))["work_folders"], {"removable": 1, "in_use": 1, "unknown": 3})
            self.assertTrue(left.is_dir())
            cleaner.files.set_hold(h.world.workspace_id, old.request_id, held=True)
            self.assertEqual(cleaner.run(("work-folders",), apply=True)["work_folders"],
                             {"held": 1, "in_use": 1, "unknown": 3})
            self.assertTrue(left.is_dir())
            cleaner.files.set_hold(h.world.workspace_id, old.request_id, held=False)
            self.assertEqual(cleaner.run(("work-folders",), apply=True)["work_folders"],
                             {"removed": 1, "in_use": 1, "unknown": 3})
            self.assertFalse(left.exists())
            for path in (live, stray, other, note):
                self.assertTrue(path.exists(), path.name)
            # PR 606 G2 L2: the hour of grace. A folder whose lease ended under an hour ago stays.
            lease_until = service._row(h.admin_execute(
                "select lease_until from public.sqag_quote_result_attempts where attempt_id=?",
                (attempts[new.request_id],))[0], ("lease_until",))["lease_until"]
            h.world.now = lease_until + FILE_GRACE_SECONDS - 1
            self.assertEqual(cleaner.run(("work-folders",), apply=True)["work_folders"], {"in_use": 1, "unknown": 3})
            self.assertTrue(live.is_dir())
            h.world.now = lease_until + FILE_GRACE_SECONDS
            self.assertEqual(cleaner.run(("work-folders",), apply=True)["work_folders"], {"removed": 1, "unknown": 3})
            self.assertFalse(live.exists())


class SQLiteQuoteApiCleanupTest(CleanupCases, unittest.TestCase):
    pass


@unittest.skipUnless(result_test.runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class PostgresQuoteApiCleanupTest(CleanupCases, unittest.TestCase):
    setUpClass = classmethod(result_test.PostgresQuoteResultStorageTest.setUpClass.__func__)
    admin_opener = result_test.PostgresQuoteResultStorageTest.admin_opener
    setUp = result_test.PostgresQuoteResultStorageTest.setUp
    maintenance_for = result_test.PostgresQuoteResultStorageTest.maintenance_for

    def command(self, h, *argv, url=None):
        """The command itself, over this database and the recording storage."""
        output = io.StringIO()
        with (mock.patch.object(server, "configured_maintenance_database_url", return_value=url or self.maintenance_url),
                mock.patch.object(server, "configured_object_storage_backend", return_value=h.backend) as storage,
                mock.patch("webapp.quote_api_cleanup.storage_backend_id", return_value="synthetic-private-v1"),
                mock.patch.object(server, "configured_tmp_root", return_value=h.work),
                contextlib.redirect_stdout(output)):
            code = command.main(list(argv))
        if storage.called:
            storage.assert_called_once_with(private_deletes=True)
        return code, json.loads(output.getvalue())

    def test_the_command_lists_then_deletes_as_the_maintenance_role(self):
        # Read before the world: the publication fixture clears the environment that names the database.
        runtime_url = result_test.runtime.safe_postgres_url("sqag_runtime", self.runtime.database_name)
        with self.cleanup_world() as h:
            # The command runs on the real clock, so the request is made three real days ago.
            now = int(time.time())
            h.world.now = now - 3 * DAY
            record = self.finished(h)
            h.admin_execute("update public.sqag_quote_requests set uploads_expire_at=?", (now - 2 * DAY,))
            h.admin_execute("insert into public.sqag_quote_api_events (event_id, occurred_at, kind, outcome, "
                            "workspace_id) values (?,?,?,?,?)", ("a" * 32, now - 91 * DAY, "quota.charged", "charged",
                                                                 h.world.workspace_id))
            # Expired for uploads by the made-up deadline above; the result's own deadline decides its file.
            h.admin_execute("update public.sqag_quote_requests set expires_at=?", (now + DAY,))
            (upload,), (result,) = self.files(h, record.request_id)
            code, listed = self.command(h)
            self.assertEqual((code, listed["mode"], listed["records"]["events"]), (0, "list", {"removable": 1}))
            self.assertEqual({kind: {state: entry["files"] for state, entry in tally.items()}
                              for kind, tally in listed["files"].items()},
                             {"uploads": {"removable": 1}, "results": {"in_use": 1}})
            self.assertIn(upload, h.provider.objects)
            code, applied = self.command(h, "--apply")
            self.assertEqual((code, applied["records"]["events"]), (0, {"removed": 1}))
            self.assertEqual(set(h.provider.objects), {STAFF_KEY, result})
            self.assertNotIn("front.png", json.dumps([listed, applied]))
            code, refused = self.command(h, "--apply", url=runtime_url)
            self.assertEqual((code, refused["mode"]), (2, "refused"))
            self.assertIn(result, h.provider.objects)

    def test_021_refuses_every_delete_the_clean_up_itself_would_not_make(self):
        # A person in a maintenance session types these; the clean-up's own code is not involved.
        refused = self.runtime.psycopg.errors.RaiseException
        kept = "SQAG Quotation API record must be kept"
        # Read before the world: the publication fixture clears the environment that names the database.
        migrator_url = result_test.runtime.safe_postgres_url("sqag_migrator", self.runtime.database_name)
        with self.cleanup_world() as h:
            self.reopen_on_one_backend(h)
            ended = h.create()
            self.assertTrue(h.runner.run_once())
            failed = h.create()
            claim = h.runner.claim()
            h.admin_execute("update public.sqag_quote_jobs set state='failed', active=0, error_code='SYNTHETIC', "
                            "lease_token=null, lease_expires_at=null where job_id=?",
                            (claim.job_id,))
            running = h.create()
            self.assertIsNotNone(h.runner.claim())
            h.world.now = int(time.time())
            for marker, age, extra in (("a", 89, 0), ("b", 90, 60), ("c", 91, 0)):
                self.event(h, marker, age, extra)
            for job, ordinal, state, age in (
                    (ended, 1, "settled", 89), (ended, 2, "reserved", 91), (ended, 3, "settled", 91),
                    (failed, 1, "uncertain", 91), (running, 1, "reserved", 91), (running, 2, "settled", 91)):
                self.send(h, job, ordinal, state, age)
            everything = self.records(h)
            one_send = "delete from public.sqag_quote_api_spend_attempts where job_id=? and ordinal=?"
            one_event = "delete from public.sqag_quote_api_events where event_id=?"

            @contextlib.contextmanager
            def migrator():
                with self.runtime.psycopg.connect(migrator_url) as raw:
                    yield result_test.support.s.PostgresConnectionAdapter(raw)

            for role, connections in (("maintenance", h.maintenance), ("migrator", migrator)):
                for name, statement, params in (
                    ("a reserved send of a running job", one_send, (running.job_id, 1)),
                    ("a reserved send of a finished job", one_send, (ended.job_id, 2)),
                    ("a settled send of a running job", one_send, (running.job_id, 2)),
                    ("a send of 89 days", one_send, (ended.job_id, 1)),
                    ("an event of 89 days", one_event, ("a" * 32,)),
                    ("an event a minute short of 90 days", one_event, ("b" * 32,)),
                    ("every event", "delete from public.sqag_quote_api_events", ()),
                    ("every send", "delete from public.sqag_quote_api_spend_attempts", ())):
                    with self.subTest(role=role, delete=name):
                        with self.assertRaisesRegex(refused, kept), connections() as connection:
                            connection.execute(statement, params)
                        self.assertEqual(self.records(h), everything)
            for statement, params in ((one_event, ("c" * 32,)), (one_send, (ended.job_id, 3)),
                                      (one_send, (failed.job_id, 1))):
                with h.maintenance() as connection:
                    self.assertEqual(connection.execute(statement, params).rowcount, 1)
            self.assertEqual(self.records(h), ({"a", "b"}, {(ended.job_id, 1), (ended.job_id, 2),
                                                            (running.job_id, 1), (running.job_id, 2)}))

    def test_020_grants_the_clean_up_and_nothing_more(self):
        denied = self.runtime.psycopg.errors.InsufficientPrivilege
        with self.cleanup_world() as h:
            self.reopen_on_one_backend(h)
            h.create()
            for role, connections, statements in (
                ("runtime", h.world.connections, ("delete from public.sqag_quote_api_events",
                                                  "delete from public.sqag_quote_api_spend_attempts",
                                                  "update public.sqag_quote_upload_files set display_name='x'")),
                ("maintenance", h.maintenance, (
                    "select notes from public.sqag_quote_requests", "select inputs_json from public.sqag_quote_requests",
                    "select client_reference from public.sqag_quote_requests",
                    "update public.sqag_quote_requests set expires_at=0", "delete from public.sqag_quote_requests",
                    "select error_code from public.sqag_quote_jobs", "delete from public.sqag_quote_jobs",
                    "delete from public.sqag_quote_job_authority", "delete from public.sqag_quote_upload_files",
                    "delete from public.sqag_quote_result_files", "truncate public.sqag_quote_api_events",
                    "update public.sqag_quote_api_events set occurred_at=0"))):
                for statement in statements:
                    with self.subTest(role=role, statement=statement), self.assertRaises(denied):
                        with connections() as connection:
                            connection.execute(statement)

    def test_without_020_the_command_refuses_and_the_api_stays_closed(self):
        from tests.disposable_database_mode import DisposableDatabase, role_url, bootstrap_settings
        from webapp import quote_api_readiness as readiness

        before = DisposableDatabase(bootstrap_settings(), migration_head=migrations.QUOTE_GENERATION_ADMISSION_MIGRATION_ID)
        self.addCleanup(before.drop)
        before.create()
        url = role_url(before.settings, "sqag_maintenance", before.name)
        with (mock.patch.object(server, "configured_maintenance_database_url", return_value=url),
                mock.patch.object(server, "configured_object_storage_backend"),
                self.assertRaises(CleanupRefused) as refused):
            QuoteApiCleanup.from_server(server)
        self.assertEqual(refused.exception.reason, "migration_020_not_applied")
        with server.postgres_storage_connection(before.runtime_url, expected_role="sqag_runtime") as connection:
            self.assertFalse(readiness.verify_quote_api_readiness(connection, ROOT / "migrations",
                                                                  require_service_custody=True))


class RecordDaysTest(unittest.TestCase):
    def test_the_database_guard_and_the_clean_up_keep_records_as_long(self):
        source = (ROOT / "migrations" / migrations.QUOTE_API_RECORD_GUARDS_MIGRATION_ID).read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"- (\d+) \* 86400;", source), [str(RECORD_DAYS)])


class CleanupCommandTest(unittest.TestCase):
    """The command an operator types: what it needs, its default, its exit codes and what it prints."""

    def call(self, *argv, cleanup=None, error=None):
        output = io.StringIO()
        with (mock.patch.object(command.QuoteApiCleanup, "from_server", return_value=cleanup, side_effect=error),
                contextlib.redirect_stdout(output)):
            code = command.main(list(argv))
        return code, json.loads(output.getvalue())

    def cleanup(self, report):
        fake = mock.create_autospec(QuoteApiCleanup, instance=True)
        fake.files = mock.Mock()
        fake.run.return_value = report
        fake.incomplete.side_effect = QuoteApiCleanup.incomplete
        return fake

    def test_the_default_lists_and_only_apply_deletes(self):
        parts = ("records", "files", "work-folders")
        fake = self.cleanup({"files": {"uploads": {"unconfirmed": {"files": 1, "bytes": 2}}}})
        self.assertEqual(self.call(cleanup=fake)[0], 0)
        fake.run.assert_called_with(parts, apply=False, retry_unconfirmed=False)
        self.assertEqual(self.call("--apply", cleanup=fake)[0], 1)
        fake.run.assert_called_with(parts, apply=True, retry_unconfirmed=False)
        done = self.cleanup({"work_folders": {"removed": 1}})
        code, report = self.call("--apply", "--only", "work-folders", "--retry-unconfirmed", cleanup=done)
        self.assertEqual((code, report["mode"]), (0, "apply"))
        done.run.assert_called_with(("work-folders",), apply=True, retry_unconfirmed=True)

    def test_hold_and_release_reach_one_request_and_delete_nothing(self):
        fake = self.cleanup({})
        fake.files.set_hold.return_value = {"uploads": {"held": 1}, "results": {}}
        for flag, held in (("--hold", True), ("--release", False)):
            self.assertEqual(self.call(flag, "ws", "qr_1", cleanup=fake)[0], 0)
            fake.files.set_hold.assert_called_with("ws", "qr_1", held=held)
        fake.run.assert_not_called()
        for argv in (("--apply", "--hold", "ws", "qr_1"), ("--retry-unconfirmed",), ("--only", "files", "--hold", "w", "q")):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                command.main(list(argv))

    def test_a_refusal_names_its_reason_and_an_outage_hides_its_text(self):
        self.assertEqual(self.call(error=CleanupRefused("migration_020_not_applied")),
                         (2, {"mode": "refused", "reason": "migration_020_not_applied"}))
        code, report = self.call(error=RuntimeError("postgresql://user:secret@db.example.test/live"))
        self.assertEqual((code, report["error"]), (2, "RuntimeError"))
        self.assertNotIn("example.test", json.dumps(report))

    def test_only_the_maintenance_connection_of_a_postgres_database_is_used(self):
        for url, reason in (("", "maintenance_database_url_absent"),
                            ("sqlite:///made-up.db", "maintenance_database_url_requires_postgres")):
            with (self.subTest(url=url), mock.patch.object(server, "configured_maintenance_database_url",
                                                           return_value=url),
                    mock.patch.object(server, "configured_database_url",
                                      return_value="postgresql://sqag_runtime@db.example.test/app"),
                    self.assertRaises(CleanupRefused) as refused):
                QuoteApiCleanup.from_server(server)
            self.assertEqual(refused.exception.reason, reason)


if __name__ == "__main__":
    unittest.main()
