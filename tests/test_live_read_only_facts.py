"""scripts/live_read_only_facts.py: what a release reads inside live's container. Made-up rows, no network.

The last class asks CI's disposable PostgreSQL 17, on rows written the way the app writes them.
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from scripts import live_read_only_facts as facts
from tests import test_copy_live_objects_to_rehearsal as rows
from webapp import forensics, model_intake

SCRIPT = Path(facts.__file__)
ADDRESS = "postgresql://planted-user:planted-password@live.example.test/db"
ENV = {"SQAG_DATABASE_URL": ADDRESS + "\n"}
NOW = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


class FakeConnection:
    def __init__(self, answer):
        self.answer, self.read_only, self.asked = answer, None, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def execute(self, statement, values):
        self.asked.append((self.read_only, statement, values))
        if isinstance(self.answer, Exception):
            raise self.answer
        return mock.Mock(fetchall=lambda: self.answer)


class LiveFactsTests(unittest.TestCase):
    RE = "A Re message is not counted, and a deploy ends one too.\n"

    def ask(self, *argv, answer=(), env=ENV, app_start=datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc)):
        self.connection = FakeConnection(answer if isinstance(answer, Exception) else list(answer))
        self.addresses = []

        def connector(address):
            self.addresses.append(address)
            return self.connection

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = facts.main(list(argv), env, connector, NOW, lambda _now: app_start)
        self.assertNotIn("planted", out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def test_running_jobs_are_told_with_their_age(self):
        code, out, _ = self.ask("running", answer=[("draft", "2027-01-01T11:20:30Z"), ("generate", "2027-01-01T11:59:00Z")])
        self.assertEqual((code, out), (0, "2 running now\n  draft, for 39 minutes\n  generate, for 1 minutes\n" + self.RE))
        self.assertEqual(self.ask("running")[:2], (0, "0 running now\n" + self.RE))

    def test_a_run_from_before_the_apps_start_is_no_reason_to_wait(self):
        # Jobs live in the app's own process. The app closes such a run only at a start, and only when it is 15 minutes old.
        rows_ = [("draft", "2027-01-01T11:20:30Z"), ("generate", "2027-01-01T11:59:00Z")]
        code, out, _ = self.ask("running", answer=rows_, app_start=datetime(2027, 1, 1, 11, 30, tzinfo=timezone.utc))
        self.assertEqual((code, out), (0, "1 running now\n  generate, for 1 minutes\n"
                                          "1 cut off by a deploy or restart: not running, do not wait for it\n  draft, begun 39 minutes ago\n" + self.RE))

    def test_when_the_apps_start_is_not_known_nothing_is_called_cut_off(self):
        _, out, _ = self.ask("running", answer=[("draft", "2026-12-01T00:00:00Z")], app_start=None)
        self.assertTrue(out.startswith("1 running now\n  draft, for "), out)
        self.assertIn("a line older than live's container is not running", out)

    @unittest.skipUnless(sys.platform.startswith("linux"), "reads /proc")
    def test_the_apps_start_is_that_of_the_first_program_in_the_container(self):
        now = datetime.now(timezone.utc)
        started = facts.app_start(now)
        self.assertLess(started, now)
        (boot,) = [int(line.split()[1]) for line in Path("/proc/stat").read_text(encoding="utf-8").splitlines() if line.startswith("btime ")]
        ticks = int(Path("/proc/1/stat").read_text(encoding="utf-8").rpartition(")")[2].split()[19])
        self.assertAlmostEqual(started.timestamp(), boot + ticks / os.sysconf("SC_CLK_TCK"), delta=5)

    def test_quotes_with_a_3d_file_are_told_by_id(self):
        code, out, _ = self.ask("3d-quotes", answer=[(rows.QUOTE_A, "2027-01-01T09:00:00Z")])
        self.assertEqual((code, out), (0, f"1 quotes hold a 3D file\n  {rows.QUOTE_A}, added 2027-01-01T09:00:00Z\n"))

    def test_each_question_is_asked_once_and_read_only(self):
        for question in facts.QUESTIONS:
            with self.subTest(question):
                self.ask(question)
                self.assertEqual(self.addresses, [ADDRESS])
                ((read_only, statement, _),) = self.connection.asked
                self.assertIs(read_only, True)
                self.assertRegex(statement, r"^select ")

    def test_no_answer_is_never_an_empty_one(self):
        # "0 running now" would let a deploy end somebody's analysis.
        for label, options in (("database", {"answer": RuntimeError(f"could not reach {ADDRESS}")}), ("setting", {"env": {}})):
            with self.subTest(label):
                code, out, err = self.ask("running", **options)
                self.assertEqual((code, out), (1, ""))
                self.assertIn("not answered: ", err)

    def test_another_word_asks_nothing(self):
        for argv in ((), ("drop",), ("running", "3d-quotes")):
            with self.subTest(argv):
                self.assertEqual((self.ask(*argv)[0], self.addresses), (2, []))

    def test_the_states_and_types_are_the_apps(self):
        self.assertEqual(set(facts.RUNNING_STATES), forensics.NON_TERMINAL_RUN_STATES)
        self.assertEqual(set(facts.DESIGN_TYPES), {entry.media_type for entry in model_intake.STAFF_DESIGN_FORMATS.values()})

    def test_it_runs_from_stdin_without_the_repository(self):
        # The way it reaches the container: whatever PowerShell or ssh does to a text, plain ASCII survives it.
        text = SCRIPT.read_bytes()
        self.assertTrue(text.isascii())
        done = subprocess.run([sys.executable, "-I", "-", "nothing"], input=text, capture_output=True, timeout=60, cwd=SCRIPT.anchor)
        self.assertEqual((done.returncode, done.stderr.split()[:3]), (2, [b"say", b"one", b"of:"]))


class LiveFactsOnAppRowsTests(rows.CopyQueryOnAppRowsTests):
    """The two questions on the migrations live has, as the app's own database role."""

    test_the_query_finds_exactly_the_files_a_walk_of_the_listed_quotes_reads = None
    test_plan_then_copy_take_only_those_files_and_never_write_the_source = None
    test_the_copy_session_cannot_write_the_database = None

    def ask(self, question):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = facts.main([question], {"SQAG_DATABASE_URL": self.database.runtime_url}, app_start=lambda _now: None)
        self.assertEqual((code, err.getvalue()), (0, ""))
        return out.getvalue().splitlines()

    def test_a_running_job_is_counted_and_a_finished_one_is_not(self):
        self.assertEqual(self.ask("running")[0], "0 running now")
        for run_id, status in (("run-live", "running"), ("run-done", "completed")):
            self.app.sql(
                "insert into sqag_generation_runs (run_id, workspace_id, actor_tracking_id, actor_key_version, job_id, job_type, status, "
                "started_at, evidence_schema_version, retention_expires_at, original_retention_expires_at) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, rows.APP_WORKSPACE, "actor-fixture", "test-v1", "job-" + run_id, "draft", status, rows.APP_TIME, "v1",
                 "2027-11-22T00:00:00Z", "2027-11-22T00:00:00Z"))
        said = self.ask("running")
        self.assertEqual(said[0], "1 running now")
        self.assertRegex(said[1], r"^  draft, for \d+ minutes$")
        self.assertNotIn("draft", "".join(said[2:]))

    def test_only_a_quote_that_still_holds_a_3d_file_is_listed(self):
        self.assertEqual(self.ask("3d-quotes"), ["0 quotes hold a 3D file"])
        self.app.file("uploaded_reference", rows.LISTED_A, "uploaded_reference_8", "booth.blend", "application/x-blender")
        self.app.file("uploaded_reference", rows.LISTED_B, "uploaded_reference_9", "old.glb", "model/gltf-binary", deleted=True)
        said = self.ask("3d-quotes")
        self.assertEqual((said[0], len(said)), ("1 quotes hold a 3D file", 2))
        self.assertTrue(said[1].startswith(f"  {rows.LISTED_A}, added "), said)


if __name__ == "__main__":
    unittest.main()
