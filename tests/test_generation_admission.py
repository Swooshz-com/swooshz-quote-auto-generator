"""For generations on one revision of a quote, the latest admitted generation wins and only it publishes (#209 row 6).

Each Excel run on a saved quote is admitted under the quote-authority lock: admission bumps the quote's admission
sequence, makes the run the active one and binds it to the draft version it read. Staging and publication are
allowed only for the active run on that version; any other run ends `superseded_generation` with nothing
published. The cases follow the G0 invariant model for generation admission (states idle, active k, published k;
commands admit, stage/promote, fail, save) and run in file, SQLite and PostgreSQL storage.
"""
import contextlib
import copy
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import test_runtime_privilege_contract as runtime
from tests import test_webapp as existing

s = existing.webapp

WAIT = 20
# Owner answer Q4 on #209 (INT-SQAG-202612130014): what a stopped Excel run's tab says.
SUPERSEDED_MESSAGE = "A newer Excel for this quote was started in another tab or session. Reopen the quote to get it."


class AdmissionRun:
    """One generation job driven step by step: admitted (paused in its generator), staged (paused before
    promotion), then finished or failed."""

    def __init__(self, case, name, *, job_type="generate", versioned=True):
        self.case, self.name, self.job_type = case, name, job_type
        self.job_id = f"job-admission-{case.mode}-{name}"
        self.content = (f"PK-synthetic-{name}".encode(), b"%PDF-synthetic-" + name.encode() if job_type == "generate_pdf" else None)
        self.rendering, self.render_go = threading.Event(), threading.Event()
        self.staged, self.promote_go = threading.Event(), threading.Event()
        self.fail_render = False
        self.pause_before_promotion = False
        self.done = threading.Event()
        self.error = None
        case.outputs[self.job_id] = self.content
        case.runs[self.job_id] = self
        payload = copy.deepcopy(case.payload)
        if versioned:
            payload["expected_draft_version"] = case.draft_version()
        else:
            payload.pop("expected_draft_version", None)
        with mock.patch.object(s.threading, "Thread") as thread:
            queued = s.create_job(job_type, payload, auth_session=case.auth, requested_job_id=self.job_id)
            case.assertEqual(queued["status"], "running", queued)
            self.dispatch = thread.call_args.kwargs

    def admit(self):
        """Start the worker and wait until it has been admitted and is rendering."""
        self.start()
        self.case.assertTrue(self.rendering.wait(WAIT), f"{self.name} never reached its generator")
        return self

    def start(self):
        def work():
            try:
                self.dispatch["target"](*self.dispatch["args"])
            except BaseException as error:  # pragma: no cover - surfaced by the test
                self.error = error
            finally:
                self.done.set()
        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()
        return self

    def stage(self):
        """Let the run render and stage, then hold it just before publication (database storage only)."""
        self.pause_before_promotion = True
        self.render_go.set()
        self.case.assertTrue(self.staged.wait(WAIT), f"{self.name} never reached publication")
        return self

    def finish(self, *, fail=False):
        self.fail_render = fail
        self.render_go.set()
        self.promote_go.set()
        self.case.assertTrue(self.done.wait(WAIT), f"{self.name} did not finish")
        self.thread.join(WAIT)
        if self.error is not None:
            raise self.error
        return self.job()

    def job(self):
        return s.get_job(self.job_id, self.case.auth)


class GenerationAdmissionCases:
    """Shared journeys; subclasses choose the storage."""

    database_url = None
    modes = ()

    # --- harness -------------------------------------------------------------------------------------------------

    @contextlib.contextmanager
    def case(self, mode):
        fixture = existing.WebappServerTest()
        fixture.setUp()
        with contextlib.ExitStack() as stack:
            stack.callback(fixture.doCleanups)
            self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="adm-", dir=existing.test_temp_root())))
            self.mode = mode
            self.session_id = "quote-admission-" + mode
            self.outputs, self.runs = {}, {}
            self.auth = None if mode == "file" else fixture.platform_auth_session("workspace-admission-" + self.root.name)
            env = existing.isolated_env(
                QUOTE_DATA_ROOT=str(self.root / "data"), QUOTE_OUTPUT_ROOT=str(self.root / "out"),
                QUOTE_TMP_ROOT=str(self.root / "tmp"),
                QUOTE_LOG_ROOT=str(existing.ROOT / "_logs" / "app" / "generation-admission" / self.root.name),
            )
            if self.auth:
                database_url = self.database_url or "sqlite:///" + (self.root / "db.sqlite3").as_posix()
                env.update(fixture.platform_launch_env())
                env.update(fixture.hosted_storage_env(SQAG_DATABASE_URL=database_url, SQAG_ARTIFACT_STORAGE_MODE=mode))
            stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
            stack.enter_context(mock.patch.dict(s.JOBS, {}, clear=True))
            # A quote's folder may get the inode of one a test before it deleted, and its admission with that.
            stack.enter_context(mock.patch.dict(s.LOCAL_GENERATION_ADMISSIONS, {}, clear=True))
            stack.enter_context(mock.patch.object(s, "read_dotenv_value", side_effect=existing.env_only_dotenv_value))
            stack.enter_context(mock.patch.object(s, "configured_object_storage_backend", return_value=s.InMemoryObjectStorageBackend()))
            stack.enter_context(mock.patch.object(s, "validated_platform_auth_session", side_effect=lambda value: value))
            stack.enter_context(mock.patch.object(s.urllib.request, "urlopen", side_effect=AssertionError("EXTERNAL_NETWORK_DENIED")))
            self.payload = fixture._run466_payload(self.session_id, "Synthetic admission row", 0, quote_generated=False)
            if self.auth:
                if self.database_url is None:
                    s.apply_sqag_storage_migrations(env["SQAG_DATABASE_URL"])
                self.storage = s.app_storage_for_auth_session(self.auth)
                existing.bind_database_publication_authority(self.storage, self.payload, suffix="admission")
            else:
                self.storage = s.LocalSqagStorage()
            self.storage.create_or_update_quote_session(copy.deepcopy(self.payload))
            generate = fixture._run466_fake_generator(self.outputs)

            def paused_generator(command, **kwargs):
                run = self.runs[Path(command[command.index("--out") + 1]).name]
                run.rendering.set()
                if not run.render_go.wait(WAIT):
                    raise AssertionError("Generator barrier timed out")
                if run.fail_render:
                    return s.subprocess.CompletedProcess(command, 1, stdout="", stderr="synthetic failure")
                return generate(command, **kwargs)

            stack.enter_context(mock.patch.object(s.subprocess, "run", side_effect=paused_generator))
            finish = s.finish_generation_forensics

            def paused_finish(*args, **kwargs):
                run = self.runs.get(clean_job_id(args[1]))
                if kwargs.get("publication_storage") is not None and run is not None and run.pause_before_promotion:
                    run.staged.set()
                    if not run.promote_go.wait(WAIT):
                        raise AssertionError("Promotion barrier timed out")
                return finish(*args, **kwargs)

            stack.enter_context(mock.patch.object(s, "finish_generation_forensics", side_effect=paused_finish))

            def release_runs():
                for run in self.runs.values():
                    run.render_go.set()
                    run.promote_go.set()
                    if getattr(run, "thread", None) is not None:
                        run.thread.join(WAIT)

            stack.callback(release_runs)
            yield

    def detail(self):
        return self.storage.get_quote_session(self.session_id, include_draft_state=True)

    def draft_version(self):
        return self.detail()["draft_version"]

    def metadata(self):
        if self.auth is None:
            return s.read_quote_session_metadata(self.session_id)
        return s.app_storage_for_auth_session(self.auth)._read_quote_session_metadata(self.session_id)[0]

    def save(self, title):
        patch = copy.deepcopy(self.payload["quote_session"])
        patch["customer_summary"] = {"project_name": title}
        patch["draft_state"]["quoteDetails"]["project"]["title"] = title
        s.save_quote_session_from_browser(
            {**self.payload, "quote_session": patch, "expected_draft_version": self.draft_version()}, self.storage)

    def published_xlsx(self):
        artifact = self.storage.quote_session_export_artifact(self.session_id, "xlsx")
        return artifact["content"] if artifact else None

    def admission_row(self):
        """The quote's admission record, or None when there is none (or, before migration 019, no table)."""
        if self.auth is None:
            registry = getattr(s, "LOCAL_GENERATION_ADMISSIONS", None)
            entry = registry.get(s.LocalGenerationAdmissions._key(self.session_id)) if registry is not None else None
            return None if entry is None else {"admission_seq": entry[0], "active_run_id": entry[1], "draft_version": entry[2]}
        try:
            with self.storage.connection() as connection:
                row = connection.execute(
                    "select admission_seq, active_run_id, draft_version from sqag_quote_generation_admissions "
                    "where workspace_id = ? and session_id = ?", (self.storage.workspace_id, self.session_id)).fetchone()
        except Exception:
            return None
        return None if row is None else {key: row[key] for key in ("admission_seq", "active_run_id", "draft_version")}

    def admission_id(self, run):
        return run.job()["generation_run_id"] or run.job_id

    # --- assertions ----------------------------------------------------------------------------------------------

    def assert_published(self, run, result):
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(self.published_xlsx(), run.content[0])
        if self.auth is not None:
            self.assertEqual(self.metadata()["publication"]["run_id"], result["generation_run_id"])

    def assert_refused(self, run, result, reason):
        self.assertEqual(result["status"], "failed", result)
        body = result["result"]
        self.assertEqual(body.get("reason_code"), reason, body)
        if reason == "superseded_generation":
            self.assertEqual(body["errors"], [SUPERSEDED_MESSAGE])
        self.assertNotIn("files", body)
        self.assertNotIn("quote_session", body)
        self.assertNotEqual(self.published_xlsx(), run.content[0])
        if self.auth is not None:
            version = self.storage._publication_version_row(result["generation_run_id"])
            self.assertTrue(version is None or (version["state"] == "failed" and version["error_code"] == reason), dict(version or {}))
            with self.storage.connection() as connection:
                category = connection.execute(
                    "select error_category from sqag_generation_runs where run_id = ?", (result["generation_run_id"],)).fetchone()
            if reason == "superseded_generation":
                self.assertEqual(category["error_category"], "superseded_generation")

    def test_a_run_whose_quote_is_deleted_says_so_and_saves_no_file(self):
        """No newer Excel was started: the quote is gone (#250)."""
        for mode in self.modes:
            for staged in (False,) if mode == "file" else (False, True):
                with self.subTest(mode=mode, staged=staged), self.case(mode):
                    run = AdmissionRun(self, "gone").admit()
                    if staged:
                        run.stage()
                    self.assertTrue(self.storage.delete_quote_session(self.session_id))
                    body = run.finish()["result"]
                    # File storage finds the quote's folder retired first, and says that.
                    expected = (None, "STATE_CONFLICT", [s.QUOTE_SESSION_RETIRED_MESSAGE]) if mode == "file" else (
                        "quote_gone", "NOT_FOUND", ["This quote was deleted while its file was being made, so no file was saved."])
                    self.assertEqual((body["status"], body.get("reason_code"), body.get("error_code"), body["errors"]), ("failed", *expected))
                    self.assertNotIn("files", body)
                    self.assertFalse(self.metadata(), "the run brought the deleted quote back")

    def test_a_run_of_a_quote_that_is_gone_says_so_before_it_makes_a_file(self):
        """Deleted before the run read it, or just after (#209). An earlier page reads the reason, as before."""
        read_quote = s.read_pricing_ledger_record
        for mode in self.modes:
            for late in (False,) if mode == "file" else (False, True):
                with self.subTest(mode=mode, late=late), self.case(mode):
                    run = AdmissionRun(self, "late" if late else "early")

                    def then_deleted(*args, **kwargs):
                        found = read_quote(*args, **kwargs)
                        self.assertTrue(self.storage.delete_quote_session(self.session_id))
                        return found

                    if not late:
                        self.assertTrue(self.storage.delete_quote_session(self.session_id))
                    with mock.patch.object(s, "read_pricing_ledger_record", side_effect=then_deleted if late else read_quote):
                        body = run.start().finish()["result"]
                    self.assertEqual((body["status"], body.get("reason_code"), body.get("quote_gone")), ("failed", "quote_draft_stale", True), body)
                    self.assertFalse(run.rendering.is_set(), "a file was made for a deleted quote")

    # --- the invariant model, one row per case ------------------------------------------------------------------
    #
    # Each step is (command, run): admit / stage / finish / fail act on a run; save changes the quote's version.
    # `expect` maps each run to its outcome: published, superseded_generation or quote_draft_stale. The last
    # published run is the quote's current Excel.

    MODEL = (
        ("idle: an admitted run publishes",
         (("admit", "j"), ("finish", "j")), {"j": "published"}),
        ("active k, admit j: the earlier run finishing last is superseded",
         (("admit", "k"), ("admit", "j"), ("finish", "j"), ("finish", "k")), {"j": "published", "k": "superseded_generation"}),
        ("active k, admit j: the earlier run finishing first is refused by admission order",
         (("admit", "k"), ("admit", "j"), ("finish", "k"), ("finish", "j")), {"k": "superseded_generation", "j": "published"}),
        ("staged k, admit j: promotion of the earlier run is refused",
         (("admit", "k"), ("stage", "k"), ("admit", "j"), ("finish", "k"), ("finish", "j")),
         {"k": "superseded_generation", "j": "published"}),
        ("published k, admit j on the same version: the later run publishes",
         (("admit", "k"), ("finish", "k"), ("admit", "j"), ("finish", "j")), {"k": "published", "j": "published"}),
        ("fail active j: no resurrection of the earlier run",
         (("admit", "k"), ("admit", "j"), ("fail", "j"), ("finish", "k")), {"j": "failed", "k": "superseded_generation"}),
        ("save after admission refuses both runs; the earlier by admission order",
         (("admit", "k"), ("admit", "j"), ("save", None), ("finish", "j"), ("finish", "k")),
         {"j": "quote_draft_stale", "k": "superseded_generation"}),
        ("save after admission refuses a run that names no version",
         (("admit", "u"), ("save", None), ("finish", "u")), {"u": "quote_draft_stale"}),
        ("a run that names no version publishes onto the version it was admitted on",
         (("admit", "u"), ("finish", "u")), {"u": "published"}),
    )

    def play(self, steps):
        runs, results, published = {}, {}, None
        self.admitted = []
        for command, name in steps:
            if command == "save":
                self.save("Synthetic later save")
                continue
            if command == "admit":
                runs[name] = AdmissionRun(self, name, versioned=name != "u").admit()
                row = self.admission_row()
                self.admitted.append((row or {}).get("active_run_id") == self.admission_id(runs[name]))
                continue
            if command == "stage":
                runs[name].stage()
                continue
            results[name] = runs[name].finish(fail=command == "fail")
            if results[name]["status"] == "completed":
                published = name
        return runs, results, published

    def check_model_row(self, steps, expect):
        before = self.admission_row()
        runs, results, published = self.play(steps)
        for name, outcome in expect.items():
            with self.subTest(run=name, outcome=outcome):
                if outcome == "published":
                    self.assertEqual(results[name]["status"], "completed", results[name])
                elif outcome == "failed":
                    self.assertEqual(results[name]["status"], "failed", results[name])
                    self.assertNotIn(results[name]["result"].get("reason_code"), {"superseded_generation", "quote_draft_stale"})
                else:
                    self.assert_refused(runs[name], results[name], outcome)
        if published is not None:
            self.assert_published(runs[published], results[published])
        else:
            self.assertIsNone(self.published_xlsx())
        self.assertTrue(all(self.admitted), "a run started without becoming the quote's active admission")
        row = self.admission_row()
        admitted = sum(1 for command, _ in steps if command == "admit")
        self.assertEqual((row or {}).get("admission_seq"), (before["admission_seq"] if before else 0) + admitted)

    def test_invariant_model_rows(self):
        for mode in self.modes:
            for title, steps, expect in self.MODEL:
                if mode in {"file", "local"} and any(command == "stage" for command, _ in steps):
                    continue  # file and local-artifact storage stage and publish in one step
                with self.subTest(mode=mode, row=title), self.case(mode):
                    self.check_model_row(steps, expect)

    def test_a_failed_excel_names_the_version_of_the_quote_it_left(self):
        """The page's next save names that version, or the one it sent when the answer names none, as a failed publication
        leaves the quote as it was. With another version the save is refused as a change in another tab (#445)."""
        for mode in self.modes:
            for stops_at in ("generator", "publication", "publication after a save elsewhere"):
                if mode in {"file", "local"} and stops_at != "generator":
                    continue  # file and local-artifact storage stage and publish in one step
                with self.subTest(mode=mode, stops_at=stops_at), self.case(mode):
                    sent = self.draft_version()
                    # The page sends its draft with the run, here with a title that is not saved yet.
                    self.payload["quote_session"]["draft_state"]["quoteDetails"]["project"]["title"] = "Synthetic title typed last"
                    run = AdmissionRun(self, "fails").admit()
                    if stops_at == "generator":
                        finished = run.finish(fail=True)
                    else:
                        run.stage()
                        if stops_at != "publication":
                            self.save("Synthetic save in another tab")
                        with mock.patch.object(s.DatabaseSqagStorage, "publish_quote_session_forensic_transaction",
                                               side_effect=RuntimeError("synthetic storage failure")):
                            finished = run.finish()
                    self.assertEqual(finished["status"], "failed", finished)
                    known = (finished["result"].get("quote_session") or {}).get("draft_version") or sent
                    check = self.assertNotEqual if stops_at.endswith("elsewhere") else self.assertEqual
                    check(known, self.draft_version())

    def test_superseded_pdf_run_publishes_nothing_and_says_so(self):
        for mode in self.modes:
            with self.subTest(mode=mode), self.case(mode):
                earlier = AdmissionRun(self, "pdf-k", job_type="generate_pdf").admit()
                later = AdmissionRun(self, "pdf-j", job_type="generate_pdf").admit()
                self.assert_published(later, later.finish())
                refused = earlier.finish()
                self.assert_refused(earlier, refused, "superseded_generation")
                self.assertEqual(self.storage.quote_session_export_artifact(self.session_id, "pdf")["content"], later.content[1])

    def test_a_request_refused_for_an_undecided_line_does_not_stop_a_run_under_way(self):
        for mode in self.modes:
            with self.subTest(mode=mode), self.case(mode):
                earlier = AdmissionRun(self, "k").admit()
                honest = self.payload
                self.payload = copy.deepcopy(honest)
                self.payload["quote_session"]["draft_state"].update(basisConfirmed=False, quoteBasisSections=[
                    {"id": "floor", "title": "Floor", "lines": [{"id": "carpet", "tag": "Confirm", "text": "Synthetic carpet", "quantity": 9, "unit": "sqm"}]}])
                refused = AdmissionRun(self, "undecided")
                self.payload = honest
                answer = refused.start().finish()
                self.assert_refused(refused, answer, "quote_draft_stale")
                self.assertIs(answer["result"]["basis_undecided"], True)
                self.assertFalse(refused.rendering.is_set(), "a file was made")
                self.assert_published(earlier, earlier.finish())

    def test_admission_is_refused_when_the_quote_changed_before_it(self):
        for mode in self.modes:
            with self.subTest(mode=mode), self.case(mode):
                version = self.draft_version()
                self.save("Synthetic save before admission")
                payload = {**copy.deepcopy(self.payload), "expected_draft_version": version}
                with mock.patch.object(s.threading, "Thread") as thread:
                    queued = s.create_job("generate", payload, auth_session=self.auth, requested_job_id="job-admission-stale-first")
                    self.assertEqual(queued["status"], "running", queued)
                    dispatch = thread.call_args.kwargs
                dispatch["target"](*dispatch["args"])  # the generator would raise: no run is registered for it
                job = s.get_job("job-admission-stale-first", self.auth)
                self.assertEqual((job["status"], job["result"].get("reason_code")), ("failed", "quote_draft_stale"), job)
                self.assertIsNone(self.admission_row())

    def race(self, holder):
        """Real locks: `holder` ("publication" or "admission") holds the quote lock while the other side starts.

        Returns the earlier run, the later run, their results and whether the waiting side got the lock only after
        the holder released it.
        """
        earlier = AdmissionRun(self, "race-k").admit().stage()
        later = AdmissionRun(self, "race-j")  # created first: its job record is written before the lock is held
        admissions = s.DatabaseGenerationAdmissions
        original_lock = admissions._lock
        holding, release = threading.Event(), threading.Event()
        got_lock = {}

        def observed_lock(owner, connection, session_id):
            original_lock(owner, connection, session_id)
            current = threading.current_thread()
            side = "admission" if current is getattr(later, "thread", None) else "publication" if current is earlier.thread else ""
            if side == holder and not holding.is_set():
                holding.set()
                if not release.wait(WAIT):
                    raise AssertionError("Quote lock barrier timed out")
            elif side and side != holder:
                got_lock.setdefault(side, time.monotonic())

        with mock.patch.object(admissions, "_lock", new=observed_lock):
            if holder == "publication":
                earlier.promote_go.set()
                self.assertTrue(holding.wait(WAIT), "Publication did not take the quote lock")
                later.start()
            else:
                later.start()
                self.assertTrue(holding.wait(WAIT), "Admission did not take the quote lock")
                earlier.promote_go.set()
            blocked = self.advisory_lock_wait() if self.database_url else None
            time.sleep(1.0)
            self.assertEqual(got_lock, {}, "The other side passed the quote lock while it was held")
            released_at = time.monotonic()
            release.set()
            self.assertTrue(earlier.done.wait(WAIT))
        # On PostgreSQL the waiting side must be seen blocked on the advisory quote lock while it is held (it may
        # block in the publication's own lock step, before this hook). On SQLite its writes wait for the holder's
        # write lock instead, so it reaches the quote lock only after release, or (a waiting admission that then
        # reads the replaced version) not at all.
        waited = all(value >= released_at for value in got_lock.values()) and blocked is not False
        return earlier, later, waited

    def advisory_lock_wait(self):
        """PostgreSQL: whether another session is seen blocked on an advisory lock (the quote lock) within WAIT."""
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            with self.storage.connection() as connection:
                row = connection.execute(
                    "select count(*) as waiting from pg_catalog.pg_stat_activity "
                    "where wait_event_type = 'Lock' and wait_event = 'advisory' and datname = current_database()"
                ).fetchone()
                connection.rollback()
            if row["waiting"]:
                return True
            time.sleep(0.05)
        return False

    def test_publication_holding_the_quote_lock_makes_a_new_admission_wait(self):
        for mode in self.modes:
            if mode == "file":
                continue
            with self.subTest(mode=mode), self.case(mode):
                earlier, later, waited = self.race("publication")
                self.assertTrue(waited, "The admission did not wait for the publication's commit")
                self.assert_published(earlier, earlier.finish())
                # It read the version the publication then replaced, so it is refused, never admitted.
                self.assertTrue(later.done.wait(WAIT))
                self.assertEqual(later.job()["result"].get("reason_code"), "quote_draft_stale", later.job())
                self.assertEqual(self.admission_row()["active_run_id"], self.admission_id(earlier))

    def test_admission_holding_the_quote_lock_supersedes_a_waiting_publication(self):
        for mode in self.modes:
            if mode == "file":
                continue
            with self.subTest(mode=mode), self.case(mode):
                earlier, later, waited = self.race("admission")
                self.assertTrue(waited, "The publication did not wait for the admission's commit")
                self.assert_refused(earlier, earlier.finish(), "superseded_generation")
                self.assertTrue(later.rendering.wait(WAIT))
                self.assert_published(later, later.finish())


def clean_job_id(result):
    return result.get("job_id", "") if isinstance(result, dict) else ""


class GenerationAdmissionTest(GenerationAdmissionCases, unittest.TestCase):
    """File storage and SQLite database storage with object, database and local artifacts."""

    modes = ("file", "object", "database")

    def test_migration_creates_the_admission_table_with_its_quote_cascade(self):
        with tempfile.TemporaryDirectory(prefix="adm-schema-", dir=existing.test_temp_root()) as temporary:
            path = Path(temporary) / "db.sqlite3"
            s.apply_sqag_storage_migrations("sqlite:///" + path.as_posix())
            with contextlib.closing(sqlite3.connect(path)) as connection:
                connection.execute("pragma foreign_keys = on")
                columns = {row[1] for row in connection.execute("pragma table_info(sqag_quote_generation_admissions)")}
                self.assertEqual(columns, s.SQAG_APP_METADATA_REQUIRED_COLUMNS["sqag_quote_generation_admissions"])
                connection.execute(
                    "insert into sqag_quote_sessions (workspace_id, session_id, metadata_json, draft_files_json, created_at, updated_at) "
                    "values ('workspace-a', 'quote-a', '{}', '[]', 'now', 'now')")
                connection.execute(
                    "insert into sqag_quote_generation_admissions values ('workspace-a', 'quote-a', 1, 'run-a', 'v', 'now')")
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(
                        "insert into sqag_quote_generation_admissions values ('workspace-a', 'quote-missing', 1, 'run-b', 'v', 'now')")
                connection.execute("delete from sqag_quote_sessions where session_id = 'quote-a'")
                self.assertEqual(connection.execute("select count(*) from sqag_quote_generation_admissions").fetchone()[0], 0)


BROWSER_MESSAGE_PROBE = r"""
const assert = require("node:assert");
const vm = require("node:vm");
const source = require("node:fs").readFileSync(process.argv[1], "utf8");
function block(start) {
  const at = source.indexOf(start);
  assert.ok(at >= 0, `Missing production code: ${start}`);
  let depth = 0;
  for (let i = source.indexOf("{", at); i < source.length; i++) {
    if (source[i] === "{") depth++;
    if (source[i] === "}" && --depth === 0) return source.slice(at, i + 1);
  }
  throw new Error(`Unclosed production code: ${start}`);
}
function constant(name) {
  const match = new RegExp(`const ${name} = [^\\n]*;`).exec(source);
  return match ? match[0] : `const ${name} = undefined;`;
}
const dialogs = [];
const context = vm.createContext({
  state: { pricingDraftVersion: "v1", quoteSessionId: "quote-synthetic", activeAppView: "quote", quoteViewOnly: false },
  saveSessionState() {},
  safeQuoteSessionId: value => value, otherBoxIsOpen: () => false, queueActionButtonFocus: button => button.focus(),
  showExcelGeneratingModal: options => dialogs.push({ ...options }),
  elements: {
    excelGeneratingSpinner: {}, excelGeneratingActions: { prepend() {} }, excelGeneratingActionButton: {},
    excelGeneratingModal: { classList: { add() {} } }, saveAsNewQuoteButton: { focus() {} },
    reopenQuoteButton: {}, excelGeneratingCloseButton: { focus() {} },
  },
  genericFailureMessages: () => ["generic"], ownQuoteSaves: {}, draftFileContents: { onStanding() {} }, document: { activeElement: null },
  recoveryAcknowledgement: () => null, forgetRecoveryAcknowledgedDraft() {},
  // Codes on messages have their own test (tests/test_error_codes.py); here a message is only its words.
  withErrorCode: (text) => text, withErrorCodes: (texts) => texts, errorCodeFrom: () => "INTERNAL_ERROR",
});
vm.runInContext([
  constant("QUOTE_SAVE_CONFLICT_MESSAGE"), constant("QUOTE_SAVE_UNANSWERED_MESSAGE"), constant("QUOTE_GONE_MESSAGE"), constant("QUOTE_SAVE_UNVERIFIED_MESSAGE"), constant("GENERATION_SUPERSEDED_MESSAGE"),
  block("function requireQuoteDraftReopen("), block("function quoteHeldCode("), block("function quoteHeldMessage("), block("function showQuoteNotSavedModal("), block("function staffAreTyping("),
  block("function heldBecause("), block("function generationFailureMessages("), block("class QuoteSaveConflict {"),
  "const quoteSaveConflict = new QuoteSaveConflict({ saveAsNewButton: elements.saveAsNewQuoteButton, reopenButton: elements.reopenQuoteButton });",
  "globalThis.run = (data, version) => generationFailureMessages(data, version, false);",
].join("\n"), context);
vm.runInContext("quoteSaveConflict.beginRun()", context);
const inline = context.run({ status: "failed", reason_code: "superseded_generation", errors: ["server text"] }, "v1");
// The Excel and PDF buttons close "Generating" and ask again once the run ends: the run's own reason, once.
const afterRun = vm.runInContext("quoteSaveConflict.reportAfterRun()", context);
const later = vm.runInContext("quoteSaveConflict.reportAfterRun()", context);
const reopenShown = context.elements.reopenQuoteButton.hidden === false, held = context.state.pricingDraftVersion;
Object.assign(context.state, { pricingDraftVersion: "v2", quoteSaveUnanswered: "" });
const gone = [context.run({ status: "failed", reason_code: "quote_gone", error_code: "NOT_FOUND", errors: ["server text"] }, "v2"), dialogs.pop()?.message];
console.log(JSON.stringify({
  gone, inline, dialogs, held, afterRun, later, reopenShown,
}));
"""


class DirectRouteStatusTest(unittest.TestCase):
    def test_a_superseded_direct_generation_is_a_conflict_not_a_server_fault(self):
        status = s.generation_result_http_status
        self.assertEqual(status(s.generation_superseded("job-synthetic")), 409)
        self.assertEqual(status(s.generation_draft_conflict("job-synthetic")), 409)
        self.assertEqual(status(s.generation_draft_conflict("job-synthetic", s.GenerationQuoteGone())), 409)
        self.assertEqual(status({"status": "failed", "reason_code": "generation_failed"}), 500)
        self.assertEqual(status({"status": "completed"}), 200)


class SupersededMessageBrowserTest(unittest.TestCase):
    """The stopped run's tab: the owner's Q4 text in the existing Excel dialog, with its Reopen button."""

    def test_superseded_job_shows_the_owner_message_with_reopen(self):
        app = existing.ROOT / "webapp" / "static" / "app.js"
        completed = subprocess.run(["node", "-e", BROWSER_MESSAGE_PROBE, str(app)], capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        outcome = json.loads(completed.stdout)
        self.assertEqual(outcome["inline"], [])
        self.assertEqual(outcome["gone"][0], [])
        self.assertIn("This quote is no longer in the Dashboard: it was deleted", outcome["gone"][1])
        self.assertEqual(len(outcome["dialogs"]), 3, outcome)
        for dialog in outcome["dialogs"][:2]:  # the run's dialog, then the button's re-ask after "Generating" closes
            self.assertEqual((dialog["message"], dialog["title"]), (SUPERSEDED_MESSAGE, "Excel stopped"))
        self.assertEqual(outcome["dialogs"][2]["title"], "Quote not saved", "the run's reason outlived its run")
        self.assertTrue(outcome["reopenShown"], "the dialog does not offer Reopen")
        self.assertIs(outcome["held"], False, "the page still saves to the quote a newer Excel replaced")


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class GenerationAdmissionPostgresTest(GenerationAdmissionCases, unittest.TestCase):
    """PostgreSQL 17 as the runtime role, with the advisory quote lock real."""

    modes = ("object",)  # Postgres metadata supports object artifacts only

    @classmethod
    def setUpClass(cls):
        runtime.RuntimePrivilegeContractPostgresIntegrationTest.setUpClass()

    def setUp(self):
        fixture = runtime.RuntimePrivilegeContractPostgresIntegrationTest("runTest")
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.database_url = runtime.safe_postgres_url("sqag_runtime", fixture.database_name)


if __name__ == "__main__":
    unittest.main()
