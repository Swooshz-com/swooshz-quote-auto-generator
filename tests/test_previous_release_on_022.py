"""TEMPORARY, removed before review: the release live runs (b0bbdb2) on a database at migration 022 (#271 row 7)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.test_runtime_privilege_contract import postgres_test_enabled

ROOT = Path(__file__).resolve().parents[1]
PREVIOUS = "b0bbdb2365be4cd251437f56ea906684209cd819"

# This release: apply 022 to the previous release's database, then store and read one AI attempt.
THIS_RELEASE = """
import json, sys
from tests.disposable_database_mode import live_migrations, APP_MIGRATION_HEAD
from webapp import server
from webapp.forensics import AI_PROVIDER_OPENROUTER, ForensicStore
from webapp.postgres_migrations import apply_postgres_migrations, inspect_postgres_migrations
migrator, runtime = sys.argv[1:]
with server.postgres_storage_connection(migrator, expected_role="sqag_migrator") as connection:
    result = apply_postgres_migrations(connection, live_migrations(APP_MIGRATION_HEAD))
    connection.commit()
with server.postgres_storage_connection(migrator, expected_role="sqag_migrator") as connection:
    pending = inspect_postgres_migrations(connection, live_migrations(APP_MIGRATION_HEAD))["pendingMigrationIds"]
with server.postgres_storage_connection(runtime, expected_role="sqag_runtime") as connection:
    ForensicStore(connection, "workspace-runtime", "pid-v1-this-release").append_telemetry_event(
        "ai_provider_attempt", "succeeded", ai_operation="draft_basis", attempt_number=1, provider=AI_PROVIDER_OPENROUTER,
        lineage_reference="telemetry-lineage-" + "a" * 32)
print("RESULT " + json.dumps({"applied": result["appliedNow"], "pending": pending}))
"""

# The previous release, in its own folder, with its own test helpers.
PREVIOUS_RELEASE = """
import contextlib, json, os, subprocess, sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from tests import test_runtime_dependency_health as health
from tests.test_runtime_privilege_contract import safe_postgres_url
from tests.gateway_test_support import install_mock_responses_transport, json_response, revise_line_reply, synthetic_configuration
from webapp import server
from webapp.postgres_migrations import inspect_postgres_migrations, migration_manifest
new_folder, new_code = sys.argv[1:]
out = {"folder": str(Path(server.__file__).resolve().parents[1])}
case = health.RuntimeDependencyHealthPostgresIntegrationTest("runTest")
session = {"auth_mode": server.INTERNAL_AUTH_MODE, "user": {"subject": "user-runtime", "account": "workspace-runtime", "internal_role": "owner"}}
sections = [{"id": "platform", "title": "Platform", "lines": [{"tag": "Confirm", "text": "100mm raised platform"}]}]
payload = {"quote_basis_sections": sections, "quote_basis": server.quote_basis_from_sections(sections),
           "basis_chat": {"question": "What does this mean?", "scope": "line", "field": "platform", "line_index": 0,
                          "line": "Confirm: 100mm raised platform"}}

def ask(environment):
    values = synthetic_configuration(credential="synthetic-key")
    with contextlib.ExitStack() as stack:
        install_mock_responses_transport(SimpleNamespace(enterContext=stack.enter_context))
        stack.enter_context(mock.patch.dict(os.environ, environment, clear=True))
        for name, value in (("configured_app_mode", "local"), ("platform_workspace_id_from_auth_session", "workspace-runtime"),
                            ("platform_user_id_from_auth_session", "user-runtime")):
            stack.enter_context(mock.patch.object(server, name, return_value=value))
        stack.enter_context(mock.patch.object(server, "read_dotenv_value", side_effect=lambda key, *a, **k: values.get(key) or environment.get(key)))
        stack.enter_context(mock.patch.object(server, "write_local_log"))
        sends = stack.enter_context(mock.patch.object(server.urllib.request, "urlopen",
            side_effect=lambda request, **_k: json_response(json.loads(request.data)["model"], revise_line_reply("answer"))))
        with server.ai_log_tracking_scope({}, auth_session=session):
            server.request_configured_basis_chat(payload)
        return sends.call_count

def feed(environment):
    with mock.patch.dict(os.environ, environment, clear=True), server.forensic_store_for_auth_session(session) as store:
        result = store.feed_telemetry_events(limit=100)
    return [(event["event_type"], event["provider"], event["attempt_number"]) for event in result["events"]]

with health.disposable_privilege_fixture() as fixture:
    environment = case.health_env(fixture)
    out["sends_at_021"] = ask(environment)
    out["feed_at_021"] = feed(environment)
    migrator = safe_postgres_url("sqag_migrator", fixture.database_name)
    done = subprocess.run([sys.executable, "-c", new_code, migrator, environment["SQAG_DATABASE_URL"]], cwd=new_folder,
                          env={**os.environ, "PYTHONPATH": new_folder}, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    out["this_release"] = json.loads(done.stdout.split("RESULT ", 1)[1])
    status = case.health_status(fixture)
    out["health"] = [status["status"], [check["name"] for check in status["checks"] if not check["ok"]]]
    code, listener, _ = case.deploy_start(fixture)
    out["deploy_start"] = [code, listener.call_count]
    out["sends_at_022"] = ask(environment)
    out["feed_at_022"] = feed(environment)
    try:
        with server.postgres_storage_connection(migrator, expected_role="sqag_migrator") as connection:
            out["preflight"] = inspect_postgres_migrations(connection, migration_manifest(Path("migrations")))["ledgerState"]
    except Exception as error:
        out["preflight"] = f"{type(error).__name__}: {error}"
print("RESULT " + json.dumps(out))
"""


@unittest.skipUnless(postgres_test_enabled(), "needs the disposable PostgreSQL 17")
class PreviousReleaseOn022Test(unittest.TestCase):
    def test_it_starts_records_and_reads_the_feed(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for command in (["init", "-q"], ["remote", "add", "origin", "https://github.com/Swooshz-com/swooshz-quote-auto-generator.git"],
                            ["fetch", "-q", "--depth", "1", "origin", PREVIOUS], ["checkout", "-q", "FETCH_HEAD"]):
                subprocess.run(["git", *command], cwd=folder, check=True, timeout=120)
            done = subprocess.run([sys.executable, "-c", PREVIOUS_RELEASE, str(ROOT), THIS_RELEASE], cwd=folder,
                                  env={**os.environ, "PYTHONPATH": folder}, capture_output=True, text=True, timeout=240)
            self.assertEqual(done.returncode, 0, done.stderr[-4000:])
            out = json.loads(done.stdout.split("RESULT ", 1)[1])
        print("PREVIOUS RELEASE ON 022:", json.dumps(out), file=sys.stderr, flush=True)
        self.assertEqual(Path(out["folder"]).resolve(), Path(folder).resolve())
        self.assertEqual(out["this_release"], {"applied": ["022_telemetry_gateway_provider_postgres.sql"], "pending": []})
        self.assertEqual((out["health"], out["deploy_start"]), (["ok", []], [0, 1]))
        self.assertEqual((out["sends_at_021"], out["sends_at_022"]), (1, 1))
        before = ["ai_provider_attempt", None, 1]
        self.assertEqual(out["feed_at_021"], [before])
        self.assertEqual(out["feed_at_022"], [before, ["ai_provider_attempt", "openrouter", 1], before])

    def test_each_postgresql_rule_taken_out_turns_a_test_red(self):
        migration, forensics = "migrations/022_telemetry_gateway_provider_postgres.sql", "webapp/forensics.py"
        ledger = "tests.test_postgres_migration_ledger"
        left_at_021 = ["tests.test_telemetry_producer", "-k", "GatewayRecordOnPostgresTest"]
        cases = (
            ("nothing taken out", migration, None, None, [ledger, "-k", "gateway_provider"], False),
            ("nothing taken out, AI step", migration, None, None, left_at_021, False),
            ("exactly one check", migration, "if provider_checks <> 1 then", "if false then", [ledger, "-k", "gateway_provider"], True),
            ("validated", migration, "if not provider_check.validated\n     or", "if", [ledger, "-k", "gateway_provider"], True),
            ("exact definition", migration, "or provider_check.definition <>", "or false and provider_check.definition <>", [ledger, "-k", "gateway_provider"], True),
            ("other names refused", migration, "'deepseek', 'openrouter'))", "'deepseek', 'openrouter', 'unknown'))", [ledger, "-k", "gateway_provider"], True),
            ("the check before the call names the gateway", forensics, "provider=AI_PROVIDER_OPENROUTER, commit=False", "commit=False", left_at_021, True),
        )
        names = subprocess.run(["git", "ls-files", "webapp", "tests", "scripts", "migrations", "templates", "docs"], cwd=ROOT, check=True,
                               capture_output=True, text=True).stdout.splitlines()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for name in names:
                target = Path(folder, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / name).read_bytes())
            for case, name, old, new, tests, red in cases:
                with self.subTest(case=case):
                    path = Path(folder, name)
                    original = path.read_bytes()
                    if old is not None:
                        text = original.decode("utf-8")
                        self.assertEqual(text.count(old), 1)
                        path.write_bytes(text.replace(old, new).encode("utf-8"))
                    done = subprocess.run([sys.executable, "-m", "unittest", *tests], cwd=folder, env={**os.environ, "PYTHONPATH": folder},
                                          capture_output=True, text=True, timeout=240)
                    path.write_bytes(original)
                    lines = [line[:220] for line in done.stderr.splitlines() if line.startswith(("FAIL:", "ERROR:", "Ran", "OK", "FAILED", "AssertionError"))]
                    print(f"RULE {case}: {'RED' if done.returncode else 'GREEN'} {lines}", file=sys.stderr, flush=True)
                    self.assertNotIn("skipped", done.stderr)
                    self.assertEqual(bool(done.returncode), red, done.stderr[-2500:])


if __name__ == "__main__":
    unittest.main()
