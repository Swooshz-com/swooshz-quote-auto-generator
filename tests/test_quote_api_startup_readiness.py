import os
from types import SimpleNamespace
import unittest
from unittest import mock

from tests.disposable_database_mode import DisposableDatabase, DisposableDatabaseError, bootstrap_settings, role_url
from tests.test_s3_client_retry_config import synthetic_env
from webapp import postgres_migrations as migrations, quote_api_readiness as readiness, server

# The migrations whose proofs startup checks, in ledger order: requests and jobs, private uploads,
# staged results, service job authority with spend and events.
PROVEN = (migrations.QUOTE_SERVICE_MIGRATION_ID, migrations.QUOTE_API_UPLOADS_MIGRATION_ID,
          migrations.QUOTE_API_RESULTS_MIGRATION_ID, migrations.QUOTE_API_SERVICE_CUSTODY_MIGRATION_ID)


class QuoteApiStartupReadinessTest(unittest.TestCase):
    def setUp(self):
        self.environment = {
            "APP_MODE": "local",
            "SQAG_DISABLE_DOTENV": "1",
            "SQAG_STORAGE_MODE": "database",
            "SQAG_DATABASE_URL": "postgresql://sqag_runtime@database.invalid/synthetic",
        }
        self.startup = self.enterContext(mock.patch.multiple(
            server,
            parse_args=mock.DEFAULT,
            configured_output_root=mock.DEFAULT,
            configured_tmp_root=mock.DEFAULT,
            reconcile_forensic_runs_on_startup=mock.DEFAULT,
            ThreadingHTTPServer=mock.DEFAULT,
            safe_stdout=mock.DEFAULT,
            safe_stderr=mock.DEFAULT,
            write_local_log=mock.DEFAULT,
            composed_quote_api=mock.DEFAULT,
        ))
        self.startup["parse_args"].return_value = SimpleNamespace(
            check_deploy_uat_env=False, check_production_readiness=False,
            host="127.0.0.1", port=0,
        )
        self.raw = mock.Mock()
        self.raw.execute.return_value.fetchone.return_value = {
            "session_role": "sqag_runtime", "active_role": "sqag_runtime",
        }
        self.connect = self.enterContext(mock.patch.object(
            server, "postgres_runtime_warm_connection_factory",
        )).return_value
        self.connect.return_value = self.raw

    def assert_refused(self, reason=None):
        self.startup["ThreadingHTTPServer"].assert_not_called()
        self.startup["composed_quote_api"].assert_not_called()
        self.startup["reconcile_forensic_runs_on_startup"].assert_not_called()
        self.startup["write_local_log"].assert_called_once()
        _, details = self.startup["write_local_log"].call_args.args
        if reason:
            self.assertEqual(details["reason"], reason)
        self.assertIn(details["error_reference"], self.startup["safe_stderr"].call_args.args[0])
        self.assertNotIn("private-canary", str(self.startup["write_local_log"].call_args))
        self.assertNotIn("private-canary", str(self.startup["safe_stderr"].call_args))

    def test_nonexact_flags_and_staff_only_skip_the_database_probe(self):
        for value in (None, "false", "True", "1", " true", "true "):
            with self.subTest(value=value), mock.patch.dict(os.environ, self.environment, clear=True):
                os.environ[server.STAFF_FLAG] = "true"
                if value is not None:
                    os.environ[server.SERVICE_FLAG] = value
                self.startup["ThreadingHTTPServer"].reset_mock()
                self.assertEqual(server.main(), 0)
                self.startup["ThreadingHTTPServer"].assert_called_once()
        self.connect.assert_not_called()
        self.startup["composed_quote_api"].assert_not_called()

    def test_enabled_refuses_unsupported_storage_or_connection_failure(self):
        for settings in ({"SQAG_DATABASE_URL": "sqlite:///private-canary"},
                         {"SQAG_STORAGE_MODE": "local"}, {}):
            with self.subTest(settings=settings), mock.patch.dict(os.environ, {
                **self.environment, **settings, server.SERVICE_FLAG: "true",
            }, clear=True):
                self.connect.reset_mock(side_effect=True)
                self.connect.side_effect = RuntimeError("private-canary")
                self.startup["write_local_log"].reset_mock()
                self.assertEqual(server.main(), 2)
                self.assert_refused()
                self.assertEqual(self.connect.call_count, int(not settings))

    def test_role_mismatch_and_timeout_close_the_connection_before_refusal(self):
        for identities, error in (
            (("private-canary", "private-canary"), None),
            (("private-canary", "sqag_runtime"), None),
            (("sqag_runtime", "private-canary"), None),
            ((" sqag_runtime", "sqag_runtime"), None),
            (("sqag_runtime", "sqag_runtime "), None),
            (("sqag_runtime", "sqag_runtime"), TimeoutError("private-canary")),
            (("sqag_runtime", "sqag_runtime"), PermissionError("private-canary")),
        ):
            with self.subTest(identities=identities, error=error), mock.patch.dict(os.environ, {
                **self.environment, server.SERVICE_FLAG: "true",
            }, clear=True):
                self.raw.execute.return_value.fetchone.return_value = dict(zip(
                    ("session_role", "active_role"), identities,
                ))
                self.raw.execute.side_effect = [self.raw.execute.return_value] * 4 + [error] if error else None
                self.raw.close.reset_mock()
                self.startup["write_local_log"].reset_mock()
                with mock.patch.object(
                    readiness, "_required_catalog_matches", wraps=readiness._required_catalog_matches,
                ) as catalog:
                    self.assertEqual(server.main(), 2)
                    self.assertEqual(catalog.call_count, int(error is not None))
                self.assert_refused("runtime_check_failed")
                self.raw.close.assert_called_once()

    def test_exact_proof_shape_and_close_before_reconciliation_and_listener(self):
        self.assertTrue(server.is_loggable_event("quote_api_startup_refused"))
        for rows, expected in (
            ([{"ready": True}], 0),
            ([{"ready": False}], 2),
            ([{"ready": None}], 2),
            ([{"ready": 1}], 2),
            ([(True,)], 2),
            ([{"ready": True, "extra": True}], 2),
            ([], 2),
            ([{"ready": True}, {"ready": True}], 2),
        ):
            with self.subTest(rows=rows), mock.patch.dict(os.environ, {
                **self.environment, server.SERVICE_FLAG: "true",
            }, clear=True), mock.patch.multiple(
                readiness, _required_catalog_matches=mock.DEFAULT, _runtime_privileges_match=mock.DEFAULT,
            ) as checks:
                self.raw.reset_mock()
                for target in self.startup.values():
                    target.reset_mock()
                self.raw.execute.return_value.fetchall.return_value = rows
                calls = mock.Mock()
                calls.attach_mock(self.raw.close, "close")
                calls.attach_mock(self.startup["reconcile_forensic_runs_on_startup"], "reconcile")
                calls.attach_mock(self.startup["ThreadingHTTPServer"], "listen")
                self.assertEqual(server.main(), expected)
                self.assertEqual(
                    [call[0] for call in calls.mock_calls if call[0] in ("close", "reconcile", "listen")],
                    ["close"] if expected else ["close", "reconcile", "listen"],
                )
                for check in checks.values():
                    check.assert_called_once()
                executed = [call.args[0] for call in self.raw.execute.call_args_list]
                self.assertEqual(executed[:3], [
                    "begin isolation level repeatable read read only",
                    "set local transaction_timeout = '10s'",
                    "set local search_path = pg_catalog, public",
                ])
                # Every proof when each is good; the first bad one ends the check.
                proofs = self.raw.execute.call_args_list[4:]
                checksums = {item.migration_id: item.checksum_sha256
                             for item in migrations.migration_manifest(server.PROJECT_ROOT / "migrations")}
                self.assertEqual([call.args[1] for call in proofs],
                                 [(checksums[name],) for name in (PROVEN[:1] if expected else PROVEN)])
                self.assertIn("public.sqag_quote_api_startup_ready", proofs[0].args[0])
                if expected:
                    self.assert_refused()


class QuoteApiStartupReadinessPostgresTest(unittest.TestCase):
    def setUp(self):
        try:
            self.settings = bootstrap_settings()
        except DisposableDatabaseError as exc:
            self.skipTest(str(exc))
        self.database = DisposableDatabase(self.settings, migration_head="013_quote_templates_postgres.sql")
        self.addCleanup(self.database.drop)
        self.database.create()
        manifest = migrations.migration_manifest(server.PROJECT_ROOT / "migrations")
        self.migrations = {item.migration_id: item for item in manifest}
        # Startup also checks 021's guard, so it opens the API at that step and at none before it.
        head = self.migrations[migrations.QUOTE_API_RECORD_GUARDS_MIGRATION_ID].sequence_no
        self.manifest = tuple(item for item in manifest if item.sequence_no <= head)
        self.environment = {
            "APP_MODE": "local", "SQAG_DISABLE_DOTENV": "1", "SQAG_STORAGE_MODE": "database",
            "SQAG_DATABASE_URL": self.database.runtime_url, **synthetic_env(),
            # Startup refuses the switch without an AI key; nothing here calls the provider.
            server.OPENROUTER_API_KEY_ENV_NAME: "sk-synthetic-startup-readiness",
        }
        plan = self.enterContext(mock.patch.multiple(
            server, parse_args=mock.DEFAULT, configured_output_root=mock.DEFAULT,
            configured_tmp_root=mock.DEFAULT, write_local_log=mock.DEFAULT,
            reconcile_forensic_runs_on_startup=mock.DEFAULT, safe_stdout=mock.DEFAULT,
            safe_stderr=mock.DEFAULT, ThreadingHTTPServer=mock.DEFAULT,
        ))
        plan["parse_args"].return_value = SimpleNamespace(
            check_deploy_uat_env=False, check_production_readiness=False, host="127.0.0.1", port=0,
        )
        self.listener = plan["ThreadingHTTPServer"]
        self.reconcile = plan["reconcile_forensic_runs_on_startup"]
        self.log = plan["write_local_log"]
        self.stderr = plan["safe_stderr"]

    def run_startup(self, enabled=True, url=None):
        for target in (self.listener, self.reconcile, self.log, self.stderr):
            target.reset_mock()
        env = {**self.environment, server.STAFF_FLAG: "true"}
        if enabled:
            env[server.SERVICE_FLAG] = "true"
        if url:
            env["SQAG_DATABASE_URL"] = url
        with mock.patch.dict(os.environ, env, clear=True):
            result = server.main()
        self.assertEqual(self.listener.call_count, int(result == 0))
        self.assertEqual(self.reconcile.call_count, int(result == 0))
        if result == 0:
            # The whole service is composed on the checked database, and only with the switch on.
            assembly = self.listener.call_args.kwargs.get("quote_api")
            self.assertEqual(assembly is not None, enabled)
            if enabled:
                self.assertIsNotNone(assembly.admission._registry)
                self.assertFalse(assembly.running)
        if result:
            _, details = self.log.call_args.args
            self.assertIn(details["error_reference"], self.stderr.call_args.args[0])
            self.assertNotIn(self.database.name, self.stderr.call_args.args[0])
        return result

    def test_real_runtime_startup_across_prefixes_and_drift(self):
        self.assertEqual(self.run_startup(enabled=False), 0)
        self.assertEqual(self.run_startup(), 2)
        migrator_url = role_url(self.settings, "sqag_migrator", self.database.name)
        with server.postgres_storage_connection(
            migrator_url, expected_role=server.SQAG_MIGRATOR_DATABASE_ROLE,
        ) as migrator:
            for last in range(self.migrations[PROVEN[0]].sequence_no, self.manifest[-1].sequence_no):
                with self.subTest(database_at=last):
                    migrations.apply_postgres_migrations(
                        migrator, tuple(item for item in self.manifest if item.sequence_no <= last))
                    migrator.commit()
                    self.assertEqual(self.run_startup(), 2)
            migrations.apply_postgres_migrations(migrator, self.manifest)
            self.assertEqual(self.run_startup(), 2, "an uncommitted function must be invisible")
            migrator.commit()
            def verify_snapshot(connection, path, **options):
                self.assertEqual(connection.execute("show transaction_read_only").fetchone(), {"transaction_read_only": "on"})
                self.assertEqual(connection.execute("show transaction_isolation").fetchone(),
                                 {"transaction_isolation": "repeatable read"})
                self.assertEqual(connection.execute("show transaction_timeout").fetchone(), {"transaction_timeout": "10s"})
                self.assertEqual(options, {"require_service_custody": True})
                return readiness.verify_quote_api_readiness(connection, path, **options)

            with mock.patch.object(server, "verify_quote_api_readiness", side_effect=verify_snapshot) as verify:
                self.assertEqual(self.run_startup(), 0)
                verify.assert_called_once()
            self.assertEqual(self.run_startup(url=migrator_url), 2)

            for mutation, repair in (
                ("delete from public.sqag_schema_migrations where sequence_no = 13",
                 "insert into public.sqag_schema_migrations (sequence_no, migration_id, checksum_sha256) "
                 "values (13, '014_quote_service_postgres.sql', ?)"),
                ("update public.sqag_schema_migrations set sequence_no = 30 where sequence_no = 13",
                 "update public.sqag_schema_migrations set sequence_no = 13 where sequence_no = 30"),
                ("update public.sqag_schema_migrations set checksum_sha256 = repeat('0', 64) where sequence_no = 13",
                 "update public.sqag_schema_migrations set checksum_sha256 = ? where sequence_no = 13"),
                ("drop index public.sqag_quote_jobs_claim_idx",
                 "create index sqag_quote_jobs_claim_idx on public.sqag_quote_jobs (state, created_at)"),
                ("revoke update on public.sqag_quote_jobs from sqag_runtime",
                 "grant update on public.sqag_quote_jobs to sqag_runtime"),
                ("revoke select (workspace_id) on public.sqag_quote_api_tenants from sqag_runtime",
                 "grant select (workspace_id) on public.sqag_quote_api_tenants to sqag_runtime"),
                ("revoke insert on public.sqag_quote_api_spend_attempts from sqag_runtime",
                 "grant insert on public.sqag_quote_api_spend_attempts to sqag_runtime"),
                ("alter table public.sqag_quote_api_events disable trigger sqag_quote_api_events_guard_delete",
                 "alter table public.sqag_quote_api_events enable trigger sqag_quote_api_events_guard_delete"),
                ("grant execute on function public.sqag_quote_api_startup_ready(text) to public",
                 "revoke execute on function public.sqag_quote_api_startup_ready(text) from public"),
                ("create or replace function public.sqag_quote_api_startup_ready(text) returns boolean "
                 "language sql stable security definer set search_path to pg_catalog, pg_temp as $$select true$$",
                 None),
            ):
                with self.subTest(mutation=mutation):
                    migrator.execute(mutation)
                    migrator.commit()
                    self.assertEqual(self.run_startup(), 2)
                    if repair:
                        params = (self.migrations[PROVEN[0]].checksum_sha256,) if "?" in repair else ()
                        migrator.execute(repair, params)
                    else:
                        migrator.execute("drop function public.sqag_quote_api_startup_ready(text)")
                        migrations.execute_migration_sql(migrator, self.migrations[
                            migrations.QUOTE_API_READINESS_MIGRATION_ID].path.read_text(encoding="utf-8"))
                    migrator.commit()
                    self.assertEqual(self.run_startup(), 0)


    def test_result_readiness_requires_upload_schema_and_checks_017_proof(self):
        connection = mock.Mock()
        connection.execute.return_value.fetchall.return_value = [{"ready": True}]
        with mock.patch.object(readiness, "_required_catalog_matches", return_value=True) as catalog, \
             mock.patch.object(readiness, "_runtime_privileges_match", return_value=True) as privileges:
            self.assertTrue(readiness.verify_quote_api_readiness(
                connection, server.PROJECT_ROOT / "migrations", require_results=True,
            ))
        required = catalog.call_args.args[2]
        self.assertIn(migrations.QUOTE_API_UPLOADS_MIGRATION_ID, {item.migration_id for item in required})
        self.assertIn(migrations.QUOTE_API_RESULTS_MIGRATION_ID, {item.migration_id for item in required})
        self.assertTrue(privileges.call_args.kwargs["require_uploads"])
        self.assertTrue(privileges.call_args.kwargs["require_results"])
        proof_names = [call.args[0] for call in connection.execute.call_args_list]
        self.assertTrue(any(migrations.QUOTE_API_RESULTS_ROUTINE in sql for sql in proof_names))

    def test_service_custody_readiness_requires_017_schema_and_checks_018_proof(self):
        connection = mock.Mock()
        connection.execute.return_value.fetchall.return_value = [{"ready": True}]
        with mock.patch.object(readiness, "_required_catalog_matches", return_value=True) as catalog, \
             mock.patch.object(readiness, "_runtime_privileges_match", return_value=True) as privileges:
            self.assertTrue(readiness.verify_quote_api_readiness(
                connection, server.PROJECT_ROOT / "migrations", require_service_custody=True,
            ))
        required = {item.migration_id for item in catalog.call_args.args[2]}
        self.assertLessEqual({migrations.QUOTE_API_UPLOADS_MIGRATION_ID, migrations.QUOTE_API_RESULTS_MIGRATION_ID,
                              migrations.QUOTE_API_SERVICE_CUSTODY_MIGRATION_ID,
                              migrations.QUOTE_API_RECORD_GUARDS_MIGRATION_ID}, required)
        self.assertTrue(privileges.call_args.kwargs["require_service_custody"])
        proof_names = [call.args[0] for call in connection.execute.call_args_list]
        self.assertTrue(any(migrations.QUOTE_API_SERVICE_CUSTODY_ROUTINE in sql for sql in proof_names))

    def test_flag_off_readiness_does_not_require_018(self):
        connection = mock.Mock()
        connection.execute.return_value.fetchall.return_value = [{"ready": True}]
        with mock.patch.object(readiness, "_required_catalog_matches", return_value=True) as catalog, \
             mock.patch.object(readiness, "_runtime_privileges_match", return_value=True) as privileges:
            self.assertTrue(readiness.verify_quote_api_readiness(connection, server.PROJECT_ROOT / "migrations"))
        self.assertNotIn(migrations.QUOTE_API_SERVICE_CUSTODY_MIGRATION_ID,
                         {item.migration_id for item in catalog.call_args.args[2]})
        self.assertFalse(privileges.call_args.kwargs["require_service_custody"])
        self.assertFalse(any(migrations.QUOTE_API_SERVICE_CUSTODY_ROUTINE in call.args[0]
                             for call in connection.execute.call_args_list))


if __name__ == "__main__":
    unittest.main()
