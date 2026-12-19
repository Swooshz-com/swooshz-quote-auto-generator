"""The Quotation API's startup composition: the startup matrix, the runner loop's states, the quote
details and one made-up job worked from start to end by the composed assembly, on SQLite and
disposable PostgreSQL 17. All data is synthetic, the AI gateway records and never sends, and object
storage is in memory.
"""
from __future__ import annotations

import ast
import contextlib
import dataclasses
import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
import zipfile

from tests import quote_steps_support as support
from tests import test_quote_result_storage as result_test
from tests import test_runtime_privilege_contract as runtime
from tests.gateway_test_support import FixtureHttpResponse, responses_envelope
from tests.test_generate_quote import cell_value
from tests.test_quote_steps import deferral_draft, timed_out
from tests.test_quote_upload_storage import create_body
from tests.test_s3_client_retry_config import isolated_aws_environment, synthetic_env
from webapp import api_projection
from webapp import quote_api_composition as composition
from webapp import quote_api_details as details
from webapp import quote_service as qs
from webapp import quote_steps
from webapp import server
from webapp.quote_steps import QuoteDetailsUnavailable
from webapp.quote_uploads import parse_upload_body

PROCESS_ENV = {key: value for key, value in os.environ.items() if not key.startswith(("SQAG_", "QUOTE_"))}
CANARY = "private-canary"
CLIENT = {"name": "Synthetic Client Pte Ltd", "attention": "Sample Contact", "title": "Project Manager",
          "address": "1 Example Street\nSingapore 000001"}
PROJECT = {"title": "Synthetic Booth 2027"}


class SteppedStop:
    """The loop's stop and wake events in one; their waits advance a made-up clock, and it stops the loop
    after `waits` of them."""

    def __init__(self, waits):
        self.now, self.left, self.waited, self.stopped = 0.0, waits, [], False

    def is_set(self):
        return self.stopped

    def set(self):
        self.stopped = True

    def clear(self):
        """The wake event's; a stop stays set."""

    def wait(self, seconds):
        self.waited.append(seconds)
        self.now += seconds
        self.left -= 1
        self.stopped = self.stopped or self.left <= 0
        return self.stopped


class RunnerLoopTest(unittest.TestCase):
    """M6: idle, working, sweeping, in error and stopping, with every wait on a made-up clock."""

    def run_loop(self, jobs, sweeps=(), waits=4, due=(), **options):
        """Run the loop to its stop. jobs, sweeps and due: what each call returns or raises in turn; a job
        call past the end finds nothing to run, a due call nothing due. Returns (calls, waits, reports)."""
        stop = SteppedStop(waits)
        calls, reports = [], []
        scripts = {"run": list(jobs), "sweep": list(sweeps), "due": list(due)}

        def play(name, last):
            answer = scripts[name].pop(0) if scripts[name] else last
            calls.append(name)
            if isinstance(answer, Exception):
                raise answer
            if answer == "stop":
                stop.set()
            return answer
        loop = composition.RunnerLoop(
            run_once=lambda: play("run", False), expire=lambda: play("sweep", 0),
            next_due=lambda: play("due", (None, None)),
            report=lambda doing, exc: reports.append((doing, type(exc).__name__)),
            clock=lambda: stop.now, stop=stop, woken=stop, **options)
        with mock.patch.object(stop, "set", wraps=stop.set):
            loop.start()
            loop._thread.join(10)  # The script ends the loop; close() would cut it short.
        self.assertFalse(loop.running)
        return calls, stop.waited, reports

    def test_states_waits_and_reports(self):
        bad = RuntimeError(CANARY)
        cases = {
            "idle waits between looks": ([], [], 3, ["sweep", "run", "run", "run"], [5, 5, 5], []),
            "jobs run back to back": ([True, True, False], [], 1, ["sweep", "run", "run", "run"], [5], []),
            "an error waits longer each time, and a good turn resets it": (
                [bad, bad, bad, False, bad], [], 5, ["sweep"] + ["run"] * 5, [5, 10, 20, 5, 5],
                [("run", "RuntimeError")] * 4),
            "a failing sweep is reported and the jobs still run": (
                [True, False], [bad], 2, ["sweep", "run", "run"], [5, 5], [("sweep", "RuntimeError")]),
            "stopped while a job runs": (["stop"], [], 9, ["sweep", "run"], [], []),
            "stopped while sweeping": ([], ["stop"], 9, ["sweep"], [], []),
        }
        for name, (jobs, sweeps, waits, calls, waited, reports) in cases.items():
            with self.subTest(state=name):
                self.assertEqual(self.run_loop(jobs, sweeps, waits), (calls, waited, reports))

    def test_backoff_stops_growing_at_its_cap(self):
        waited = self.run_loop([RuntimeError(CANARY)] * 12, waits=12)[1]
        self.assertEqual(waited, [5, 10, 20, 40] + [60] * 8)

    def test_an_error_that_cannot_be_reported_does_not_end_the_loop(self):
        bad, stop, calls = RuntimeError(CANARY), SteppedStop(4), []

        def run_once():
            calls.append(stop.now)
            raise bad
        loop = composition.RunnerLoop(run_once=run_once, expire=lambda: 0, clock=lambda: stop.now, stop=stop,
                                      woken=stop, report=mock.Mock(side_effect=OSError(CANARY)))
        with mock.patch.object(sys, "stderr", io.StringIO()) as stderr:
            loop.start()
            loop._thread.join(10)
        self.assertEqual(calls, [0, 5, 15, 35])
        self.assertEqual(stderr.getvalue().count("\n"), 4, "each lost report leaves one line for the operator")
        self.assertNotIn(CANARY, stderr.getvalue())

    def test_sweeps_keep_their_cadence_whether_idle_or_in_error(self):
        idle = self.run_loop([], waits=121)[0]
        self.assertEqual((idle.count("sweep"), idle.index("sweep", 1)), (3, 61))  # at 0, 300 and 600 s
        # A sweep that always fails comes round once per cadence, never in place of the jobs.
        calls = self.run_loop([], [RuntimeError(CANARY)] * 9, waits=121)[0]
        self.assertEqual(calls.count("sweep"), 3)
        self.assertGreater(calls.count("run"), 100)

    def test_after_its_first_minutes_an_idle_loop_leaves_the_database_alone(self):
        def idle(due, waits=3):
            return self.run_loop([], due=due, waits=waits, warm_seconds=0)
        cases = {
            "nothing due": ([], [3600, 3600, 3600]),
            "a job another process holds frees up": ([(40, None)], [40, 3600, 3600]),
            "a queued job this runner may not take yet": ([(0, None)], [5, 3600, 3600]),
            "a request expires later": ([(None, 900)], [900, 3600, 3600]),
            "one expires inside the sweep's cadence": ([(None, 20)], [300, 3600, 3600]),
            "the nearer of the two": ([(700, 400)], [400, 3600, 3600]),
            "far away": ([(90_000, 90_000)], [3600, 3600, 3600]),
        }
        for name, (due, waits) in cases.items():
            with self.subTest(due=name):
                calls, waited, reports = idle(due)
                self.assertEqual((waited, reports), (waits, []))
                self.assertEqual(calls.count("run"), 3)
        # Ten minutes of looks every five seconds after the start, then at most one an hour.
        calls, waited, _ = self.run_loop([], waits=125)
        self.assertEqual(waited, [5] * 120 + [3600] * 5)
        self.assertEqual(calls.count("due"), 5)
        bad = RuntimeError(CANARY)
        self.assertEqual(idle([bad, bad], waits=3)[1:], ([5, 10, 3600], [("run", "RuntimeError")] * 2))

    def test_a_command_wakes_a_sleeping_loop_at_once_even_while_it_looks(self):
        looks, looking, go_on = [], threading.Event(), threading.Event()
        self.addCleanup(go_on.set)

        def run_once():
            looks.append(1)
            looking.set()
            if len(looks) == 1:
                go_on.wait(10)
            return False
        loop = composition.RunnerLoop(run_once=run_once, expire=lambda: 0, report=lambda *a: self.fail(a),
                                      warm_seconds=0)
        self.addCleanup(loop.close)
        loop.start()
        self.assertTrue(looking.wait(10))
        looking.clear()
        loop.wake()  # The command commits after this look read the table and before the loop sleeps.
        go_on.set()
        self.assertTrue(looking.wait(10), "the loop slept through a command")
        looking.clear()
        self.assertFalse(looking.wait(0.2), "nothing woke the loop, yet it looked")
        loop.wake()
        self.assertTrue(looking.wait(10))

    def test_close_lets_the_job_in_hand_finish_and_starts_no_other(self):
        started, release, runs = threading.Event(), threading.Event(), []
        self.addCleanup(release.set)

        def run_once():
            runs.append("started")
            started.set()
            release.wait(10)
            runs.append("finished")
            return True
        loop = composition.RunnerLoop(run_once=run_once, expire=lambda: 0, report=lambda *a: runs.append(a))
        loop.start()
        self.assertTrue(started.wait(10))
        with self.assertRaises(RuntimeError):
            loop.start()
        closing = threading.Thread(target=loop.close)
        closing.start()
        closing.join(0.2)
        self.assertTrue(closing.is_alive(), "close() left a running job behind")
        release.set()
        closing.join(10)
        self.assertEqual((closing.is_alive(), loop.running, runs), (False, False, ["started", "finished"]))

    def test_close_is_bounded_and_safe_before_the_start(self):
        composition.RunnerLoop(run_once=self.fail, expire=self.fail, report=self.fail).close()
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def stuck():
            started.set()
            release.wait(10)
        told, reports = [], []

        def give_back():
            told.append("give back")
            raise RuntimeError(CANARY)
        loop = composition.RunnerLoop(run_once=stuck, expire=lambda: 0, stop_seconds=0.05, give_back=give_back,
                                      stopping=lambda: told.append("stopping"),
                                      report=lambda doing, exc: reports.append((doing, type(exc).__name__)))
        loop.start()
        self.assertTrue(started.wait(10))
        loop.close()
        self.assertTrue(loop.running, "a stuck job must not hold the process past the bound")
        self.assertEqual((told, reports), (["stopping", "give back"], [("stop", "RuntimeError")]))
        self.assertLess(composition.STOP_SECONDS, 10, "a container stop kills the process after ten seconds")


class CreateDetailsTest(unittest.TestCase):
    """The create call's optional client and project fields."""

    def test_given_fields_are_kept_as_given(self):
        for given in ({"client": CLIENT, "project": PROJECT}, {"client": {"name": "A"}}, {"project": PROJECT},
                      {"client": {"address": "x" * 500}}, {"client": {"name": "x" * 200}},
                      {"client": {"name": "=HYPERLINK(1)"}}):
            with self.subTest(given=given):
                self.assertEqual(parse_upload_body(create_body(**given)).quote_details, given)
        for empty in ({}, {"client": {}}, {"client": {}, "project": {}}):
            with self.subTest(given=empty):
                self.assertIsNone(parse_upload_body(create_body(**empty)).quote_details)

    def test_bad_fields_are_refused(self):
        for bad in ({"client": {"name": ""}}, {"client": {"name": " \n"}}, {"client": {"name": "x" * 201}},
                    {"client": {"address": "x" * 501}}, {"project": {"title": "x" * 201}},
                    {"client": {"name": "two\nlines"}}, {"client": {"address": "tab\there"}},
                    {"client": {"address": "a\r\nb"}}, {"client": {"title": "a\x00"}}, {"client": {"title": "a\x7f"}},
                    {"client": {"name": "a\ud800"}}, {"client": {"name": "a\uffff"}}, {"client": {"name": 7}},
                    {"client": {"name": None}}, {"client": None}, {"client": "A"}, {"client": {"email": "a"}},
                    {"project": {"number": "1"}}):
            with self.subTest(bad=bad), self.assertRaises(qs.ServiceError) as refused:
                parse_upload_body(create_body(**bad))
            self.assertEqual(refused.exception.code, "INVALID_REQUEST")


class StartupMatrixTest(unittest.TestCase):
    """M1: switch, readiness, composition and port, each way. What starts is asserted, not only the exit code."""

    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, {
            "APP_MODE": "local", "SQAG_DISABLE_DOTENV": "1",
            server.OPENROUTER_API_KEY_ENV_NAME: support.SYNTHETIC_PROVIDER_KEY}, clear=True))
        self.startup = self.enterContext(mock.patch.multiple(
            server, parse_args=mock.DEFAULT, configured_output_root=mock.DEFAULT, configured_tmp_root=mock.DEFAULT,
            reconcile_forensic_runs_on_startup=mock.DEFAULT, check_quote_api_startup_readiness=mock.DEFAULT,
            safe_stdout=mock.DEFAULT, safe_stderr=mock.DEFAULT, write_local_log=mock.DEFAULT))
        self.startup["parse_args"].return_value = SimpleNamespace(
            check_deploy_uat_env=False, check_production_readiness=False, host="127.0.0.1", port=0)
        self.compose = self.enterContext(mock.patch.object(composition.QuoteApiAssembly, "from_server"))
        self.assembly = self.compose.return_value = composition.QuoteApiAssembly(
            admission=server.QuoteApiAdmission(registry=object()), service=None, runner=None,
            loop=composition.RunnerLoop(run_once=lambda: False, expire=lambda: 0, report=lambda *a: None))

    def start(self):
        """Run main() with a server that returns as soon as it would serve; what it saw by then."""
        seen = {}

        def serve_forever(httpd, *args, **kwargs):
            seen.update(quote_api=httpd.quote_api, admission=httpd.quote_api_admission,
                        running=None if httpd.quote_api is None else httpd.quote_api.running,
                        threads=[thread.name for thread in threading.enumerate()])
        with mock.patch.object(server.ThreadingHTTPServer, "serve_forever", serve_forever):
            seen["exit"] = server.main()
        return seen

    def test_anything_but_exactly_true_composes_nothing(self):
        for value in (None, "", "false", "TRUE", "True", " true", "true ", "1", "yes"):
            with self.subTest(value=value):
                os.environ.pop(server.SERVICE_FLAG, None)
                if value is not None:
                    os.environ[server.SERVICE_FLAG] = value
                seen = self.start()
                self.assertEqual((seen["exit"], seen["quote_api"], seen["admission"]._registry), (0, None, None))
                self.assertNotIn("quote-api-runner", seen["threads"])
        self.startup["check_quote_api_startup_readiness"].assert_not_called()
        self.compose.assert_not_called()

    def run_python(self, code):
        done = subprocess.run([sys.executable, "-c", code], cwd=server.PROJECT_ROOT, capture_output=True, text=True,
                              env={**PROCESS_ENV, "SQAG_DISABLE_DOTENV": "1", "APP_MODE": "local"}, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_app_run_as_a_script_is_the_module_the_service_imports(self):
        # `python webapp/server.py` is __main__; a second copy would have its own PDFium lock.
        self.run_python(
            "import runpy, sys\n"
            "sys.argv = ['server.py', '--help']\n"
            "try:\n    runpy.run_path('webapp/server.py', run_name='__main__')\nexcept SystemExit:\n    pass\n"
            "assert 'webapp.quote_api_composition' not in sys.modules, 'loaded with the switch off'\n"
            "from webapp import server\n"
            "assert server.__name__ == '__main__', server.__name__")

    def test_a_failed_readiness_check_stops_startup_before_anything_is_composed(self):
        os.environ[server.SERVICE_FLAG] = "true"
        self.startup["check_quote_api_startup_readiness"].return_value = False
        self.assertEqual(self.start(), {"exit": 2})
        self.compose.assert_not_called()
        self.startup["reconcile_forensic_runs_on_startup"].assert_not_called()

    def test_a_part_that_cannot_be_composed_stops_startup_before_the_port_opens(self):
        os.environ[server.SERVICE_FLAG] = "true"
        self.compose.side_effect = RuntimeError(CANARY)
        with mock.patch.object(server.ThreadingHTTPServer, "server_bind") as bind:
            self.assertEqual(self.start(), {"exit": 2})
        bind.assert_not_called()
        (event, entry), _ = self.startup["write_local_log"].call_args
        self.assertEqual((event, entry["reason"], entry["error_type"]),
                         ("quote_api_startup_refused", "composition_failed", "RuntimeError"))
        message = self.startup["safe_stderr"].call_args.args[0]
        self.assertIn(entry["error_reference"], message)
        self.assertNotIn(CANARY, message + json.dumps(entry))

    def test_no_ai_key_stops_startup_before_anything_is_composed(self):
        os.environ[server.SERVICE_FLAG] = "true"
        for value in (None, "", "  "):
            with self.subTest(key=value), mock.patch.object(server.ThreadingHTTPServer, "server_bind") as bind:
                os.environ.pop(server.OPENROUTER_API_KEY_ENV_NAME, None)
                if value is not None:
                    os.environ[server.OPENROUTER_API_KEY_ENV_NAME] = value
                self.assertEqual(self.start(), {"exit": 2})
                bind.assert_not_called()
                self.compose.assert_not_called()
                (event, entry), _ = self.startup["write_local_log"].call_args
                self.assertEqual((event, entry["reason"]), ("quote_api_startup_refused", "ai_key_missing"))
                self.assertIn(entry["error_reference"], self.startup["safe_stderr"].call_args.args[0])
        # With the switch off the app starts without a key, as it always has.
        del os.environ[server.SERVICE_FLAG]
        self.assertEqual(self.start()["exit"], 0)

    def test_a_container_stop_closes_the_service_and_then_ends_the_process_as_before(self):
        os.environ[server.SERVICE_FLAG] = "true"
        before, killed = signal.getsignal(signal.SIGTERM), threading.Event()

        def serve_until_stopped(httpd, *args, **kwargs):
            handler = signal.getsignal(signal.SIGTERM)
            self.assertIsNot(handler, before)
            with mock.patch.object(composition.os, "kill", side_effect=lambda *a: killed.set()) as kill:
                handler(signal.SIGTERM, None)
                self.assertTrue(killed.wait(20))
            kill.assert_called_once_with(os.getpid(), signal.SIGTERM)
            self.assertFalse(self.assembly.running)
            self.assertIs(signal.getsignal(signal.SIGTERM), before)
        with mock.patch.object(server.ThreadingHTTPServer, "serve_forever", serve_until_stopped):
            self.assertEqual(server.main(), 0)
        self.assertIs(signal.getsignal(signal.SIGTERM), before)
        del os.environ[server.SERVICE_FLAG]
        with mock.patch.object(server.ThreadingHTTPServer, "serve_forever",
                               lambda httpd: self.assertIs(signal.getsignal(signal.SIGTERM), before)):
            self.assertEqual(server.main(), 0)

    def test_ready_starts_one_runner_after_the_port_is_bound_and_stops_it(self):
        os.environ[server.SERVICE_FLAG] = "true"
        order, bind = [], server.ThreadingHTTPServer.server_bind

        def bound(httpd):
            order.append(("bound", self.assembly.running))
            bind(httpd)
        with mock.patch.object(server.ThreadingHTTPServer, "server_bind", bound):
            seen = self.start()
        self.assertEqual((seen["exit"], order, seen["running"]), (0, [("bound", False)], True))
        self.assertIs(seen["quote_api"], self.assembly)
        self.assertIs(seen["admission"], self.assembly.admission)
        self.assertEqual(seen["threads"].count("quote-api-runner"), 1)
        self.assertFalse(self.assembly.running)
        self.compose.assert_called_once_with(server)

    def test_a_port_that_cannot_open_never_starts_the_runner(self):
        os.environ[server.SERVICE_FLAG] = "true"
        with mock.patch.object(server.ThreadingHTTPServer, "server_bind", side_effect=OSError("in use")), \
                self.assertRaises(OSError):
            self.start()
        self.assertFalse(self.assembly.running)


class SettingsTest(unittest.TestCase):
    def test_the_running_job_bound(self):
        for raw, expected in (("", 1), (" 2 ", 2), ("1", 1), ("8", 8), ("0", None), ("9", None), ("-1", None),
                              ("two", None), ("1.5", None), ("\u0662", None)):
            with self.subTest(raw=raw):
                settings = SimpleNamespace(read_dotenv_value=lambda name, raw=raw: raw)
                if expected is None:
                    with self.assertRaises(composition.ConfigurationInvalid):
                        composition.configured_max_running(settings)
                else:
                    self.assertEqual(composition.configured_max_running(settings), expected)

    def test_storage_parts_come_from_the_app_settings_with_single_attempt_private_clients(self):
        self.enterContext(isolated_aws_environment())

        def stores(**changes):
            env = {**synthetic_env(), **changes}
            with mock.patch.object(server, "read_dotenv_value", side_effect=lambda name, *a, **k: env.get(name, "")), \
                    mock.patch.object(server, "configured_database_url",
                                      return_value="postgresql://sqag_runtime@database.invalid/synthetic"):
                return composition.QuoteApiStores.from_server(server)
        first = stores()
        self.assertIsNotNone(first.backend._private_get_object)
        self.assertIsNotNone(first.backend._private_put_object)
        self.assertIsNone(first.backend._private_delete_object, "the web process holds no private delete")
        self.assertRegex(first.backend_id, r"\As3-[0-9a-f]{32}\Z")
        self.assertEqual(stores().backend_id, first.backend_id)
        self.assertNotEqual(stores(SQAG_OBJECT_STORAGE_BUCKET="another-synthetic-bucket").backend_id,
                            first.backend_id)


class ConnectionLimitsTest(unittest.TestCase):
    def test_only_the_quotation_api_asks_for_limits(self):
        with mock.patch("psycopg.connect") as connect:
            opener = server.postgres_driver_connection_factory()
            opener("postgresql://database.example.test/synthetic")
            with server.time_limited_database_connections():
                opener("postgresql://database.example.test/synthetic")
        staff, service = (call.kwargs for call in connect.call_args_list)
        staff.pop("row_factory"), service.pop("row_factory")
        self.assertEqual(staff, {"options": "-c search_path=public,pg_catalog"})
        self.assertEqual(service, {
            "options": "-c search_path=public,pg_catalog -c statement_timeout=30000", "connect_timeout": 10,
            "keepalives_idle": 15, "keepalives_interval": 5, "keepalives_count": 3, "tcp_user_timeout": 30_000})


class LogEventsTest(unittest.TestCase):
    # Written but never logged since before #306; each needs its own decision. Only ever shorten this.
    KNOWN_DROPPED = {
        "forensic_manifest_compacted", "pdf_page_render_unavailable", "pricing_reference_resolution_blocked",
        "profile_resolution_blocked", "runtime_database_warm"}

    def test_every_other_event_the_app_writes_reaches_the_log(self):
        # A name missing from the allow-list is dropped without a word, which hid two staff failures.
        written = {}
        for path in sorted((Path(server.PROJECT_ROOT) / "webapp").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant)
                        and getattr(node.func, "attr", getattr(node.func, "id", "")) == "write_local_log"):
                    written.setdefault(node.args[0].value, path.name)
        self.assertGreater(len(written), 30)
        self.assertEqual({name for name in written if not server.is_loggable_event(name)}, self.KNOWN_DROPPED)
        self.assertLess({"quote_publication_projection_failed", "quote_publication_read_failed",
                         "quote_service_job_failed"}, set(written))


class ComposedCases:
    """One assembly from `QuoteApiAssembly.from_server` on the publication fixture: the real registry,
    service, stores, steps and runner; the recording gateway and the fixture's renderer."""

    database_url = None
    loop_options: dict = {}
    result_world = result_test.ResultJourneyCases.result_world

    @contextlib.contextmanager
    def composed(self, caller_policy="straight_through", change_stores=lambda parts: parts):
        with self.result_world() as h, mock.patch.object(server, "write_local_log") as logs:
            registry = h.use_registry(caller_policy)
            self.stores_used = change_stores(self.stores(h, registry))
            h.assembly = composition.QuoteApiAssembly.from_server(
                server, stores=self.stores_used, clock=lambda: h.world.now,
                loop_options={"idle_seconds": 0.01, "max_backoff_seconds": 0.02, **self.loop_options})
            h.logs = lambda: [call.args for call in logs.call_args_list
                              if call.args[0].startswith(("quote_api_runner", "quote_service"))]
            h.clear_logs = logs.reset_mock
            yield h

    def stores(self, h, registry):
        return composition.QuoteApiStores(
            connections=h.world.connections, dialect=h.world.dialect, registry=lambda events: registry,
            backend=h.backend, backend_id="synthetic-private-v1")

    @contextlib.contextmanager
    def serving(self, h):
        """The app's own HTTP server on a free port with the assembly, its runner thread running."""
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.QuoteRunnerHandler, quote_api=h.assembly)
        try:
            self.assertTrue(h.assembly.running)
            yield httpd
        finally:
            httpd.server_close()
        self.assertFalse(h.assembly.running)

    def create(self, h, **fields):
        return h.assembly.service.create_from_uploads(h.context, idempotency_key=h.world.key(),
                                                      raw_body=create_body(**fields)).request_id

    def wait_until(self, h, request_id, ready):
        until = time.monotonic() + 60
        while time.monotonic() < until:
            record = h.world.request(request_id)
            if ready(record):
                return record
            time.sleep(0.02)
        self.fail(f"the runner left the request {record.state}: {h.logs()}")

    def wait_for(self, h, request_id, state):
        return self.wait_until(h, request_id, lambda record: record.state == state)

    def test_the_composed_runner_works_a_made_up_job_from_start_to_end_and_stops(self):
        with self.composed() as h:
            self.assertFalse(h.assembly.running, "composing starts nothing")
            staff_rows = h.world.staff_rows()
            with self.serving(h) as httpd:
                self.assertIs(httpd.quote_api_admission, h.assembly.admission)
                rid = self.create(h, client=CLIENT, project=PROJECT)
                self.wait_for(h, rid, "completed")
            files = h.assembly.service.result(h.context, rid)["artifacts"]
            self.assertEqual(set(files), {"xlsx"})
            self.assertEqual((h.world.provider.call_count, len(h.world.briefs)), (1, 1))
            self.assertEqual(h.world.staff_rows(), staff_rows)
            self.assertEqual(h.logs(), [])
            # Stopped means stopped: a later job stays queued.
            later = self.create(h)
            time.sleep(0.1)
            self.assertEqual((h.world.request(later).state, h.world.provider.call_count), ("drafting", 1))

    def test_no_connection_stays_open_through_the_paid_call(self):
        # The quote details read the profile before the analysis; a lost answer is never sent for again.
        with self.composed() as h, support.real_provider_path(h.world, timed_out) as opener:
            rid = self.create(h)
            self.assertTrue(h.assembly.runner.run_once())
            h.world.now += qs.LEASE_SECONDS
            self.assertFalse(h.assembly.runner.run_once())
            self.assertEqual((h.world.request(rid).state, opener.sends, opener.open_at_send), ("failed", 1, [0]))

    def test_a_confirm_first_caller_prices_and_exports_through_the_composed_price_lists(self):
        # PR 574: without price_lists=StoredPriceLists(...) in the composition, this export is refused.
        with self.composed("confirm_first") as h, self.serving(h):
            rid = self.create(h)
            self.wait_for(h, rid, "awaiting_confirmation")
            revisions = {"basis_revision": 1, "confirmed_basis_revision": 1}
            h.assembly.service.price(h.context, quote_request_id=rid, idempotency_key="price-1", **revisions)
            self.wait_until(h, rid, lambda record: record.state == "awaiting_confirmation"
                            and record.priced_basis_revision == 1)
            h.assembly.service.export(h.context, rid, idempotency_key="export-1", formats=("xlsx",), **revisions)
            self.wait_for(h, rid, "completed")

    def test_the_quote_carries_the_captured_profile_and_the_details_given(self):
        with self.composed() as h:
            profile = h.world.fixture.storage.profile_detail(
                h.world.authority.profile_id, source="company")["defaults"]
            rids = []
            for fields in ({"client": CLIENT, "project": PROJECT}, {"client": {"name": "Synthetic Client"}}, {}):
                rids.append(self.create(h, **fields))
                self.assertTrue(h.assembly.runner.run_once())
            given, part, bare = rids
            briefs = {brief["project_number"]: brief for brief in h.world.briefs}
            unknown = details.TO_BE_CONFIRMED
            for rid, client, title in (
                    (given, CLIENT, PROJECT["title"]),
                    (part, {**dict.fromkeys(CLIENT, unknown), "name": "Synthetic Client"}, unknown),
                    (bare, dict.fromkeys(CLIENT, unknown), unknown)):
                with self.subTest(request=rid):
                    self.assertEqual(h.world.request(rid).state, "completed")
                    brief = briefs[rid]
                    seen = {key: brief["client"][key] for key in CLIENT}
                    if isinstance(seen["address"], list):
                        seen["address"] = "\n".join(seen["address"])
                    self.assertEqual(seen, client)
                    self.assertEqual(brief["project"]["title"], title)
                    self.assertEqual(brief["company"]["name"], profile["company"]["name"])
                    self.assertEqual(brief["signature"]["company_signatory"],
                                     profile["signature"]["company_signatory"])
            # 1,800,000,000 is 16:00 on 15 January 2027 in Singapore.
            record, source = h.world.request(bare), details.ServiceQuoteDetails.from_server(server)
            self.assertEqual(source(record)["quote_date"], "2027-01-15")
            # 16:00 UTC is already the next day there.
            late = dataclasses.replace(record, created_at=1_800_028_800)
            self.assertEqual(source(late)["quote_date"], "2027-01-16")

    def printed(self, h, request_id):
        """The stored workbook's first sheet, and every text in the file, for one finished request."""
        key = h.assembly.service.result(h.context, request_id)["artifacts"]["xlsx"]["sha256"]
        content, = [body for body, _ in h.provider.objects.values() if hashlib.sha256(body).hexdigest() == key]
        with zipfile.ZipFile(io.BytesIO(content)) as book:
            sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
            texts = "\n".join("".join(ET.fromstring(book.read(name)).itertext())
                              for name in book.namelist() if name.endswith(".xml"))
        return (lambda ref: cell_value(sheet, ref)), texts

    @staticmethod
    def real_render(command, **kwargs):
        """The real generator on the app's own brief. The fixture's analysis gives no measured unit, so its lines
        have no catalogue price and each gets a made-up one here; nothing else in the brief changes."""
        path = Path(command[command.index("--brief") + 1])
        brief = json.loads(path.read_text(encoding="utf-8"))
        brief.pop("_pricing_authority_enforced")
        for line in brief["line_items"]:
            line.update(status="manual-price", price_mode="Priced", unit_price_override=20.0)
            line.pop("pricing_authority", None)
        path.write_text(json.dumps(brief), encoding="utf-8")
        return support.real_generator(command)

    def test_a_straight_through_quote_prices_the_catalogue_line_it_matched(self):
        # 12 sqm at the reference's 20.00 is 240.00; the other line has no catalogue row. The grants'
        # own cases are in tests/test_service_price_grants.py.
        def reply(request):
            return FixtureHttpResponse(responses_envelope(
                json.loads(request.data)["model"], json.dumps({**deferral_draft(), "analysis_findings": []})))
        with self.composed() as h, support.real_provider_path(h.world, reply) as provider:
            h.generator = support.real_generator
            rid = self.create(h, client=CLIENT, project=PROJECT)
            self.assertTrue(h.assembly.runner.run_once())
            record = h.world.request(rid)
            self.assertEqual((record.state, provider.sends), ("completed", 1))
            cell, _texts = self.printed(h, rid)
            self.assertEqual([cell(ref) for ref in ("B24", "C24", "E24", "C28", "E28")],
                             ["12 sqm", "Workspace printed graphics", "240.0",
                              "Synthetic raised platform", "Price to be discussed"])
            priced = record.json("priced_json")
            money = api_projection.estimate_money(priced["outcome"], priced["line_items"], currency="SGD", tax=None)
            self.assertEqual([(line["price_status"], line["price"]["amount"]) for line in money["lines"]],
                             [("priced", "240.00"), ("deferred", None)])

    def test_client_text_saved_in_the_profile_never_prints_on_a_clients_quote(self):
        # A staff profile import keeps the file's defaults whole, so a profile can hold another client's text.
        def other(text):
            return f"<div>Other Customer {text}</div>"

        def plant(profile):
            defaults = profile["defaults"]
            defaults.setdefault("rich_text", {}).update(
                clientName=other("name"), clientAddress=other("address"), clientAttention=other("contact"),
                clientTitle=other("title"), projectTitle=other("project"), projectNumber=other("number"),
                quoteDate=other("date"), headerDetails="<div>Own Rich Header</div>",
                acceptanceText="<div>Own rich acceptance</div>")
            defaults.update(
                client=dict.fromkeys(CLIENT, "Other Customer"), project={"title": "Other Customer"},
                quote_date="2020-01-01", project_number="Other Customer", notes="Other Customer",
                default_quote_basis={"surfaces": "Other Customer"},
                fallback_line_items=[{"description": "Other Customer", "quantity": 1, "unit": "No"}])
            profile.update(default_quote_basis={"surfaces": "Other Customer"}, label="Other Customer",
                           description="Other Customer")
        unknown = details.TO_BE_CONFIRMED
        with self.composed() as h:
            self.edit_profile(h, plant)
            h.generator = self.real_render
            for fields, client, title in (
                    ({"client": CLIENT, "project": PROJECT}, CLIENT, PROJECT["title"]),
                    ({}, dict.fromkeys(CLIENT, unknown), unknown)):
                with self.subTest(given=sorted(fields)):
                    rid = self.create(h, **fields)
                    self.assertTrue(h.assembly.runner.run_once())
                    self.assertEqual(h.world.request(rid).state, "completed")
                    cell, texts = self.printed(h, rid)
                    address = client["address"].split("\n")
                    self.assertEqual(
                        [cell("A6"), [cell(f"A{7 + row}") for row in range(len(address))], cell("B12"), cell("B13"),
                         cell("A16"), cell("A18")],
                        [client["name"], address, client["attention"], client["title"], "46402.0", title])  # 15 January 2027
                    self.assertNotIn("Other Customer", texts)
                    self.assertIn("Own Rich Header", texts)
                    self.assertIn("Own rich acceptance", texts)

    def test_every_rich_text_key_is_the_companys_or_the_requests(self):
        # A new key has to be given an owner before a service quote can print it.
        self.assertEqual(quote_steps.COMPANY_RICH_TEXT | {
            "clientName", "clientAddress", "clientAttention", "clientTitle", "projectTitle", "projectNumber",
            "quoteDate"}, server.RICH_TEXT_DETAIL_KEYS)

    def assert_profile_refused(self, change):
        """One test per case: the composed fixture's tenant needs a PostgreSQL database of its own."""
        with self.composed() as h:
            accepted = h.assembly.service.create_from_uploads(h.context, idempotency_key="one",
                                                              raw_body=create_body())
            rid = accepted.request_id
            self.edit_profile(h, change)
            self.assertTrue(h.assembly.runner.run_once())
            self.assertEqual((h.world.request(rid).state, h.world.job(accepted.job_id).error_code),
                             ("needs_input", "PRICING_REFERENCE_UNAVAILABLE"))
            self.assertEqual((h.world.provider.call_count, h.world.attempts(rid), h.world.briefs), (0, [], []))
            # A refusal is not an error, but its job failed: one entry carries the reference a caller quotes.
            self.assertEqual([(event, entry["code"]) for event, entry in h.logs()],
                             [("quote_service_job_failed", "PRICING_REFERENCE_UNAVAILABLE")])

    def test_a_profile_hidden_from_the_service_is_refused_before_any_paid_call(self):
        self.assert_profile_refused(lambda profile: profile["_access"].update(visibility="user"))

    def test_a_profile_with_no_company_is_refused_before_any_paid_call(self):
        self.assert_profile_refused(lambda profile: profile["defaults"].update(company={}))

    def test_a_profile_with_no_signature_is_refused_before_any_paid_call(self):
        self.assert_profile_refused(lambda profile: profile["defaults"].pop("signature"))

    def test_a_deleted_profile_is_refused_before_any_paid_call(self):
        self.assert_profile_refused(None)

    def test_another_workspaces_profile_is_refused_before_any_paid_call(self):
        self.assert_profile_refused("move")

    def edit_profile(self, h, change):
        where = " where workspace_id=? and profile_id=?"
        keys = (h.world.workspace_id, h.world.authority.profile_id)
        if change is None:
            h.admin_execute("delete from public.sqag_profiles" + where, keys)
        elif change == "move":
            h.admin_execute("update public.sqag_profiles set workspace_id=?" + where, ("ws-elsewhere", *keys))
        else:
            row = h.admin_execute("select payload_json from public.sqag_profiles" + where, keys)[0]
            profile = json.loads(qs._row(row, ("payload_json",))["payload_json"])
            change(profile)
            h.admin_execute("update public.sqag_profiles set payload_json=?" + where, (json.dumps(profile), *keys))

    def test_a_profile_that_cannot_be_read_is_an_outage_not_a_missing_profile(self):
        with self.composed() as h:
            record = h.world.request(self.create(h))
            source = details.ServiceQuoteDetails.from_server(server)
            with mock.patch.object(server, "app_storage_for_auth_session",
                                   side_effect=server.SqagStorageAccessError(CANARY)), \
                    self.assertRaises(server.SqagStorageAccessError):
                source(record)
            self.assertTrue(source(record)["company"])
            with self.assertRaises(QuoteDetailsUnavailable):  # never a staff request
                source(dataclasses.replace(record, auth_mode="staff"))

    def test_the_client_details_leave_with_the_request(self):
        with self.composed() as h:
            rid = self.create(h, client=CLIENT, project=PROJECT, client_reference="synthetic-po-1", notes="Synthetic")
            self.assertEqual(h.world.request(rid).client_reference, "synthetic-po-1")
            self.assertTrue(h.assembly.runner.run_once())
            kept = h.world.request(rid).json("inputs_json")
            self.assertEqual(kept["quote_details"], {"client": CLIENT, "project": PROJECT})
            h.world.now = h.world.request(rid).expires_at
            self.assertEqual(h.assembly.service.expire_due(), 1)
            record = h.world.request(rid)
            design, = kept["designs"]
            self.assertEqual(design["name"], "front.png")
            del kept["quote_details"], design["name"]
            self.assertEqual((record.state, record.json("inputs_json")), ("expired", kept))
            self.assertEqual((record.client_reference, record.notes), (None, None))

    def test_the_client_details_are_part_of_what_a_key_means(self):
        with self.composed() as h:
            def create(**fields):
                return h.assembly.service.create_from_uploads(h.context, idempotency_key="same-key",
                                                              raw_body=create_body(**fields))
            first = create(client=CLIENT)
            again = create(client=CLIENT)
            self.assertEqual((again.replayed, again.request_id), (True, first.request_id))
            for other in ({}, {"client": {**CLIENT, "name": "Another"}}, {"client": CLIENT, "project": PROJECT}):
                with self.subTest(body=other), self.assertRaises(qs.ServiceError) as refused:
                    create(**other)
                self.assertEqual(refused.exception.code, "IDEMPOTENCY_CONFLICT")

    def test_a_step_error_is_logged_without_content_and_the_loop_carries_on(self):
        with self.composed() as h:
            broken, render = [True], h.generator

            def failing(command, **kwargs):
                if broken:
                    broken.clear()
                    raise RuntimeError(CANARY)
                return render(command, **kwargs)
            h.generator = failing
            with self.serving(h):
                rid = self.create(h, client=CLIENT)
                self.wait_until(h, rid, lambda record: h.logs())
                second, wait_over = self.create(h, client=CLIENT), h.world.now + 20

                def done(record):
                    h.world.now = min(h.world.now + 1, wait_over)
                    return record.state == "completed"
                self.wait_until(h, rid, done)  # The failed job is tried again once its wait is over.
                self.wait_for(h, second, "completed")
            entry, = [entry for event, entry in h.logs() if event == "quote_api_runner_error"]
            self.assertEqual((entry["doing"], entry["error_type"]), ("export", "StepFailed"))
            for event, entry in h.logs():
                self.assertTrue(server.is_loggable_event(event))
                self.assertRegex(entry["error_reference"], r"\AERR-[0-9A-F]{8}\Z")
                for private in (CANARY, CLIENT["name"], rid, h.world.workspace_id):
                    self.assertNotIn(private, json.dumps(entry))

    def run_out(self, h, request_id, waits=12):
        """Work one request with the production waits, on a made-up clock, until the loop has waited often
        enough to have ended it. Returns the waits."""
        stop = SteppedStop(waits)
        wait = stop.wait

        def moving(seconds):
            h.world.now += seconds
            return wait(seconds)
        stop.wait = moving
        app = composition.QuoteApiAssembly.from_server(
            server, stores=self.stores_used, clock=lambda: h.world.now,
            loop_options={"clock": lambda: stop.now, "stop": stop, "woken": stop})
        app.start()
        app._loop._thread.join(120)
        self.assertFalse(app.running)
        return stop.waited

    def test_a_failed_step_waits_before_each_retry_and_is_logged(self):
        with self.composed() as h:
            tries, render = [], h.generator

            def broken(key=None, **kwargs):
                tries.append(h.world.now)
                raise RuntimeError(CANARY)

            def store_refuses(key):
                if result_test.RESULT_PREFIX in key:
                    broken()
            for name, code, error in (("render", None, "StepFailed"), ("store", "CAPACITY_UNAVAILABLE", "ServiceError")):
                with self.subTest(fault=name):
                    tries.clear()
                    h.clear_logs()
                    h.generator = broken if name == "render" else render
                    h.provider.hooks = {"PUT": store_refuses} if name == "store" else {}
                    sends = h.world.provider.call_count
                    rid = self.create(h, client=CLIENT)
                    self.run_out(h, rid)
                    record = h.world.request(rid)
                    self.assertEqual((record.state, h.world.provider.call_count - sends), ("failed", 1))
                    gaps = [after - before for before, after in zip(tries, tries[1:])]
                    self.assertEqual(len(tries), qs.MAX_ATTEMPTS)
                    self.assertTrue(all(5 <= gap <= 60 for gap in gaps), gaps)
                    self.assertGreater(gaps[1], gaps[0])
                    entries = [entry for event, entry in h.logs() if event == "quote_api_runner_error"]
                    self.assertEqual([(entry["doing"], entry["error_type"], entry.get("code")) for entry in entries],
                                     [("export", error, code)] * qs.MAX_ATTEMPTS)
                    # One reference for the job: in each try's entry, in the entry that it failed, on each poll.
                    job_id, = [job["job_id"] for job in self.jobs(h, rid)]
                    polls = [h.assembly.service.poll(h.context, job_id) for _ in range(2)]
                    self.assertEqual(polls[0], polls[1])
                    self.assertEqual((polls[0]["state"], polls[0]["error_code"]), ("failed", "CAPACITY_UNAVAILABLE"))
                    reference = polls[0]["error_reference"]
                    self.assertRegex(reference, r"\AERR-[0-9A-F]{8}\Z")
                    self.assertEqual({entry["error_reference"] for _event, entry in h.logs()
                                      if _event != "quote_service_render_failed"}, {reference})
                    self.assertEqual([entry for event, entry in h.logs() if event == "quote_service_job_failed"],
                                     [{"error_reference": reference, "kind": "straight_through",
                                       "code": "CAPACITY_UNAVAILABLE"}])
                    self.assertNotIn(CANARY, json.dumps(h.logs()))

    def test_a_short_fault_costs_no_paid_draft(self):
        # The fault lasts as long as two tries in a row used to take; the waits outlast it.
        with self.composed() as h:
            render, until = h.generator, h.world.now + 4

            def recovering(command, **kwargs):
                if h.world.now < until:
                    raise RuntimeError(CANARY)
                return render(command, **kwargs)
            h.generator = recovering
            rid = self.create(h)
            self.run_out(h, rid, waits=5)
            self.assertEqual((h.world.request(rid).state, h.world.provider.call_count), ("completed", 1))

    def test_no_runner_takes_a_failed_job_before_its_wait_is_over(self):
        with self.composed() as h:
            def broken(command, **kwargs):
                raise RuntimeError(CANARY)
            h.generator = broken
            rid, later = self.create(h), [0.9]
            # Two processes on one database. Job times are whole seconds; the wait must not lose the fraction.
            first, second = (composition.QuoteApiAssembly.from_server(
                server, stores=self.stores_used, clock=lambda: h.world.now + later[0]).runner for _ in range(2))
            self.assertTrue(first.run_once())
            for seconds, taken in ((0, False), (4.9, False), (6.1, True)):
                later[0] = 0.9 + seconds
                self.assertEqual(second.run_once(), taken, seconds)
            self.assertEqual(h.world.request(rid).state, "generating")

    def test_a_design_that_cannot_be_read_is_logged(self):
        with self.composed() as h:
            rid = self.create(h)

            def refuse(key):
                raise RuntimeError(CANARY)
            h.provider.hooks = {"GET": refuse}
            self.assertTrue(h.assembly.runner.run_once())
            self.assertEqual((h.world.request(rid).state, h.world.provider.call_count), ("failed", 0))
            (event, entry), (ended, last) = h.logs()
            self.assertEqual((event, entry["doing"], entry["code"]),
                             ("quote_api_runner_error", "draft", "CAPACITY_UNAVAILABLE"))
            self.assertEqual((ended, last["error_reference"]), ("quote_service_job_failed", entry["error_reference"]))
            self.assertNotIn(CANARY, json.dumps(entry))

    def test_a_step_error_that_cannot_be_logged_still_settles_its_job(self):
        with self.composed() as h:
            def broken(command, **kwargs):
                raise RuntimeError(CANARY)
            h.generator = broken
            accepted = self.create(h)

            def full_disk(event, _details):
                if event == "quote_api_runner_error":
                    raise ValueError(CANARY)
            with mock.patch.object(server, "write_local_log", side_effect=full_disk), \
                    mock.patch.object(sys, "stderr", io.StringIO()) as stderr:
                self.assertTrue(h.assembly.runner.run_once())
            job = h.world.job(h.world.request(accepted).active_job_id)
            self.assertLess(job.lease_expires_at, h.world.now + 60, "the job was left to its 15-minute lease")
            self.assertTrue(stderr.getvalue())
            self.assertNotIn(CANARY, stderr.getvalue())

    def test_a_database_outage_is_logged_and_the_job_still_finishes(self):
        down = []

        def flaky(parts):
            @contextlib.contextmanager
            def connections():
                if down:
                    down.pop()
                    raise ConnectionError(CANARY)
                with parts.connections() as connection:
                    yield connection
            return dataclasses.replace(parts, connections=connections)
        with self.composed(change_stores=flaky) as h:
            rid = self.create(h)
            down.extend([1, 1, 1])
            with self.serving(h):
                self.wait_for(h, rid, "completed")
            self.assertEqual([(event, entry["doing"], entry["error_type"]) for event, entry in h.logs()],
                             [("quote_api_runner_error", "sweep", "ConnectionError")]
                             + [("quote_api_runner_error", "run", "ConnectionError")] * 2)
            self.assertNotIn(CANARY, json.dumps(h.logs()))
            self.assertEqual(h.world.provider.call_count, 1)

    def jobs(self, h, request_id):
        rows = h.admin_execute("select job_id, state, error_code, paid_step, attempts from public.sqag_quote_jobs "
                               "where request_id=? order by created_at, job_id", (request_id,))
        return [qs._row(row, ("job_id", "state", "error_code", "paid_step", "attempts")) for row in rows]

    def test_a_job_that_did_not_fail_has_no_reference_and_a_rolled_back_failure_is_not_logged(self):
        with self.composed() as h:
            rid = self.create(h)
            job_id = self.jobs(h, rid)[0]["job_id"]
            self.assertIsNone(h.assembly.service.poll(h.context, job_id)["error_reference"])
            h.world.now = h.world.request(rid).expires_at
            with mock.patch.object(qs._Store, "update_request", side_effect=RuntimeError(CANARY)), \
                    self.assertRaises(RuntimeError):
                h.assembly.service.expire_due()
            self.assertEqual(h.logs(), [])
            self.assertEqual(h.assembly.service.expire_due(), 1)
            self.assertEqual(h.logs(), [("quote_service_job_failed", {
                "error_reference": qs.job_reference(h.world.workspace_id, job_id), "kind": "straight_through",
                "code": "RESULT_EXPIRED"})])
            others = {qs.job_reference(*key) for key in ((h.world.workspace_id, "other"), ("other", job_id))}
            self.assertNotIn(h.logs()[0][1]["error_reference"], others)

    def test_an_oversize_result_is_logged(self):
        with self.composed() as h, mock.patch.object(qs, "MAX_JSON_BYTES", 64):
            rid = self.create(h, client=CLIENT)
            self.assertTrue(h.assembly.runner.run_once())
            job, = self.jobs(h, rid)
            self.assertEqual((h.world.request(rid).state, job["error_code"]), ("failed", "ANALYSIS_FAILED"))
            reference = qs.job_reference(h.world.workspace_id, job["job_id"])
            self.assertEqual([(event, entry["error_reference"], entry.get("doing"), entry["code"])
                              for event, entry in h.logs()],
                             [("quote_api_runner_error", reference, "draft", "ANALYSIS_FAILED"),
                              ("quote_service_job_failed", reference, None, "ANALYSIS_FAILED")])
            self.assertNotIn(CLIENT["name"], json.dumps(h.logs()))

    def test_a_publish_that_fails_is_logged_and_its_job_runs_again(self):
        with self.composed() as h:
            rid = self.create(h, client=CLIENT)
            results = h.assembly.runner._results
            with mock.patch.object(results, "publish", side_effect=RuntimeError(CANARY)):
                self.assertTrue(h.assembly.runner.run_once())
            job, = self.jobs(h, rid)
            (event, entry), = h.logs()
            self.assertEqual((event, entry["doing"], entry["error_type"], entry["error_reference"], job["state"]),
                             ("quote_api_runner_error", "publish", "RuntimeError",
                              qs.job_reference(h.world.workspace_id, job["job_id"]), "running"))
            self.assertNotIn(CANARY, json.dumps(entry))
            h.world.now += 60
            self.assertTrue(h.assembly.runner.run_once())
            self.assertEqual((h.world.request(rid).state, h.world.provider.call_count), ("completed", 1))

    def test_a_sleeping_runner_wakes_for_a_command(self):
        self.loop_options = {"idle_seconds": 60, "warm_seconds": 0}
        with self.composed() as h:
            with self.serving(h):
                h.assembly._loop._woken.clear()
                time.sleep(0.2)
                rid = self.create(h)
                self.wait_for(h, rid, "completed")

    def test_what_is_due_next(self):
        with self.composed() as h:
            runner = h.assembly.runner
            self.assertEqual(runner.next_due(), (None, None))
            rid = self.create(h)
            left = h.world.request(rid).expires_at - h.world.now
            self.assertEqual(runner.next_due(), (0, left))
            runner.claim()
            h.world.now += 10
            self.assertEqual(runner.next_due(), (qs.LEASE_SECONDS - 10, left - 10))
            h.world.now += left
            self.assertEqual(runner.next_due(), (0, 0))
            h.assembly.service.expire_due()
            self.assertEqual(runner.next_due(), (None, None))

    @contextlib.contextmanager
    def stopped_inside(self, h, owner, name, before=lambda: None):
        """Start the assembly and stop it while its job is inside the call `owner.name`. Yields a function
        that lets that call return and waits for its thread to end."""
        inside, release, call = threading.Event(), threading.Event(), getattr(owner, name)

        def held(*args, **kwargs):
            before()
            inside.set()
            release.wait(60)
            return call(*args, **kwargs)

        def let_go():
            release.set()
            h.assembly._loop._thread.join(60)
            self.assertFalse(h.assembly.running)
        setattr(owner, name, held)
        try:
            h.assembly.start()
            self.assertTrue(inside.wait(60), h.logs())
            h.assembly.close()
            self.assertTrue(h.assembly.running)
            yield let_go
        finally:
            let_go()
            setattr(owner, name, call)

    def test_a_stop_frees_an_unpaid_job_at_once_and_the_next_process_finishes_it(self):
        self.loop_options = {"stop_seconds": 0.05}
        with self.composed() as h:
            rid = self.create(h)
            h.world.now += 1
            waiting = self.create(h)
            with self.stopped_inside(h, h, "generator") as let_go:
                job, = self.jobs(h, rid)
                self.assertEqual((job["state"], h.world.job(job["job_id"]).lease_expires_at),
                                 ("running", h.world.now))
                let_go()
            # The stopped thread's render came back late: nothing of it was kept, and it took no other job.
            self.assertEqual((h.world.request(rid).state, self.jobs(h, rid)[0]["attempts"]), ("generating", 1))
            self.assertEqual(self.jobs(h, waiting)[0]["state"], "queued")
            second = composition.QuoteApiAssembly.from_server(
                server, stores=self.stores_used, clock=lambda: h.world.now)
            self.assertTrue(second.runner.run_once())
            self.assertTrue(second.runner.run_once())
            self.assertEqual([h.world.request(each).state for each in (rid, waiting)], ["completed", "completed"])
            self.assertEqual(h.world.provider.call_count, 2, "one paid draft for each request")

    def test_a_stop_ends_a_job_whose_paid_call_is_out_and_never_sends_it_again(self):
        self.loop_options = {"stop_seconds": 0.05}
        with self.composed() as h:
            def send():
                spend = server.QUOTE_SPEND_CONTEXT.get()
                self.assertIsNotNone(spend.reserve(operation="draft", model="synthetic/model"))
            rid = self.create(h)
            with self.stopped_inside(h, h.world.provider, "side_effect", before=send) as let_go:
                job, = self.jobs(h, rid)
                self.assertEqual((h.world.request(rid).state, job["state"], job["error_code"]),
                                 ("failed", "failed", "RECOVERY_REQUIRED"))
                let_go()
            self.assertEqual((h.world.request(rid).state, self.jobs(h, rid)), ("failed", [job]))
            second = composition.QuoteApiAssembly.from_server(server, stores=self.stores_used,
                                                              clock=lambda: h.world.now)
            self.assertFalse(second.runner.run_once())
            self.assertEqual(h.world.provider.call_count, 1)

    def test_a_stopping_runner_starts_no_paid_call_and_gives_the_job_back(self):
        with self.composed() as h:
            rid = self.create(h)
            uploads = h.assembly.runner._uploads
            load = uploads.load

            def stopped_while_loading(*args):
                h.assembly.runner.stop()
                return load(*args)
            with mock.patch.object(uploads, "load", stopped_while_loading):
                self.assertTrue(h.assembly.runner.run_once())
            job, = self.jobs(h, rid)
            self.assertEqual((job["state"], job["paid_step"], h.world.provider.call_count), ("running", None, 0))
            self.assertEqual(h.world.job(job["job_id"]).lease_expires_at, h.world.now)
            self.assertFalse(h.assembly.runner.run_once(), "a stopped runner claims nothing")

    def test_the_loop_expires_requests_past_their_deadline(self):
        with self.composed() as h:
            rid = self.create(h)
            h.world.now = h.world.request(rid).expires_at
            with self.serving(h):
                self.wait_for(h, rid, "expired")
            self.assertEqual(h.world.provider.call_count, 0)

    def test_the_composed_service_takes_no_staff_work(self):
        # PR 543 G2 L2: the composed runner ends a staff job at claim with no step call, and the composed
        # service admits no staff caller.
        with self.composed() as h:
            queued = h.world.create(h.world.staff())
            with mock.patch.object(h.assembly.runner, "_steps") as steps:
                self.assertFalse(h.assembly.runner.run_once())
            self.assertEqual(steps.mock_calls, [])
            job = h.world.job(queued.job_id)
            self.assertEqual((job.state, job.error_code, job.attempts), ("failed", "AUTH_REQUIRED", 0))
            self.assertEqual((h.world.provider.call_count, [(event, entry["code"]) for event, entry in h.logs()]),
                             (0, [("quote_service_job_failed", "AUTH_REQUIRED")]))
            with self.assertRaises(qs.ServiceError) as refused:
                h.assembly.service.basis(h.world.staff(), queued.request_id)
            self.assertEqual(refused.exception.code, "AUTH_REQUIRED")


class SQLiteComposedTest(ComposedCases, unittest.TestCase):
    admin_opener = result_test.ResultJourneyCases.admin_opener
    maintenance_for = result_test.ResultJourneyCases.maintenance_for


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class PostgresComposedTest(ComposedCases, unittest.TestCase):
    """The same journeys with the app's own PostgreSQL connections and registry, as sqag_runtime."""

    def test_the_services_connections_and_its_steps_give_up_in_time(self):
        # Read before the world: the publication fixture clears the environment that names the database.
        url = runtime.safe_postgres_url("sqag_runtime", self.runtime.database_name)
        with self.composed() as h:
            limits = []

            def statement_timeout(connection):
                row = connection.execute("select current_setting('statement_timeout') as value").fetchone()
                limits.append(row["value"])
            with mock.patch.object(server, "configured_database_url", return_value=url), \
                    mock.patch.object(server, "configured_object_storage_backend"):
                with composition.QuoteApiStores.from_server(server).connections() as connection:
                    statement_timeout(connection)
            with h.assembly.runner._steps._cores.work_scope(), \
                    server.postgres_storage_connection(url, expected_role="sqag_runtime") as connection:
                statement_timeout(connection)
            with server.postgres_storage_connection(url, expected_role="sqag_runtime") as connection:
                statement_timeout(connection)  # The staff app's own connections keep the server's setting.
            self.assertEqual(limits, ["30s", "30s", "0"])

    setUpClass = classmethod(result_test.PostgresQuoteResultStorageTest.setUpClass.__func__)
    setUp = result_test.PostgresQuoteResultStorageTest.setUp
    admin_opener = result_test.PostgresQuoteResultStorageTest.admin_opener
    maintenance_for = result_test.PostgresQuoteResultStorageTest.maintenance_for

    def stores(self, h, registry):
        with mock.patch.object(server, "configured_object_storage_backend", return_value=h.backend) as backend:
            parts = composition.QuoteApiStores.from_server(server)
        backend.assert_called_once_with(private_reads=True, private_writes=True)
        return parts


if __name__ == "__main__":
    unittest.main()
