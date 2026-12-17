"""Migration 018 (service custody) on a disposable PostgreSQL: ordered apply, exact privileges and readiness."""

import unittest

import psycopg

from tests.disposable_database_mode import DisposableDatabase, DisposableDatabaseError, bootstrap_settings, role_url
from webapp import postgres_migrations as migrations, quote_api_readiness as readiness, server

MIGRATIONS_DIR = server.PROJECT_ROOT / "migrations"
TABLES = migrations.QUOTE_API_SERVICE_CUSTODY_TABLES
GRANTED_SPEND_COLUMNS = ("state", "outcome", "cost_usd", "input_tokens", "output_tokens", "settled_at")
OTHER_SPEND_COLUMNS = ("workspace_id", "job_id", "ordinal", "request_id", "tenant_id", "generation",
                       "operation", "model", "reserved_at")
EVENT_ID = "0123456789abcdef0123456789abcdef"


class ServiceCustodyDatabaseCase(unittest.TestCase):
    migration_head = migrations.QUOTE_API_SERVICE_CUSTODY_MIGRATION_ID

    def setUp(self):
        try:
            self.settings = bootstrap_settings()
        except DisposableDatabaseError as exc:
            self.skipTest(str(exc))
        self.database = DisposableDatabase(self.settings, migration_head=self.migration_head)
        self.addCleanup(self.database.drop)
        self.database.create()
        self.manifest = migrations.migration_manifest(MIGRATIONS_DIR)

    def connect(self, role):
        connection = server.postgres_storage_connection(
            role_url(self.settings, role, self.database.name), expected_role=role,
        )
        handle = connection.__enter__()
        self.addCleanup(connection.__exit__, None, None, None)
        return handle

    def seed_job(self):
        """Parent rows written as the table owner; the privilege cases below run as runtime or maintenance."""
        migrator = self.connect("sqag_migrator")
        migrator.execute("insert into public.sqag_quote_workspaces (workspace_id, updated_at) values ('ws_one', 1)")
        migrator.execute(
            "insert into public.sqag_quote_requests (workspace_id, request_id, auth_mode, tenant_id, owner_subject, "
            "caller_id, caller_policy, state, authority_revision, pricing_reference_id, profile_id, inputs_json, "
            "result_json, created_at, uploads_expire_at, expires_at, updated_at) values ('ws_one', 'req_one', "
            "'service', 't1', 'o1', 'c1', 'straight_through', 'completed', 't1:c1', 'ref_one', 'prof_one', '{}', "
            "'{}', 1, 2, 3, 1)")
        migrator.execute(
            "insert into public.sqag_quote_jobs (workspace_id, job_id, request_id, kind, basis_revision, state, "
            "active, created_at, updated_at) values ('ws_one', 'job_one', 'req_one', 'draft', 1, 'completed', 0, 1, 1)")
        migrator.commit()

    def denied(self, connection, sql, params=()):
        with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=sql):
            connection.execute(sql, params)
        connection.rollback()

    def insert_authority(self, runtime):
        runtime.execute(
            "insert into public.sqag_quote_job_authority (workspace_id, job_id, tenant_id, caller_id, operation, "
            "authority_revision, settings_digest, created_at) values (?, ?, ?, ?, ?, ?, ?, ?)",
            ("ws_one", "job_one", "t1", "c1", "create", "t1:c1", "a" * 64, 5))

    def insert_attempt(self, runtime):
        runtime.execute(
            "insert into public.sqag_quote_api_spend_attempts (workspace_id, job_id, ordinal, request_id, tenant_id, "
            "generation, operation, model, reserved_at) values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("ws_one", "job_one", 1, "req_one", "t1", 1, "draft", "model-x", 5))


class ServiceCustodyApplyTest(ServiceCustodyDatabaseCase):
    migration_head = migrations.QUOTE_API_RESULTS_MIGRATION_ID

    def test_018_applies_from_the_017_head_in_order_with_its_checksum(self):
        # The manifest through 018; later migrations (019 on) have their own apply tests.
        through_018 = tuple(item for item in self.manifest if item.sequence_no <= 17)
        self.assertEqual(through_018[-1].migration_id, migrations.QUOTE_API_SERVICE_CUSTODY_MIGRATION_ID)
        self.assertEqual(through_018[-1].sequence_no, 17)
        migrator = self.connect("sqag_migrator")
        report = migrations.apply_postgres_migrations(migrator, through_018)
        migrator.commit()
        self.assertEqual(report["appliedNow"], [migrations.QUOTE_API_SERVICE_CUSTODY_MIGRATION_ID])
        rows = migrator.execute(
            "select sequence_no, migration_id, checksum_sha256 from public.sqag_schema_migrations "
            "order by sequence_no").fetchall()
        migrator.rollback()
        self.assertEqual([row["sequence_no"] for row in rows], list(range(1, 18)))
        self.assertEqual(rows[-1]["checksum_sha256"], through_018[-1].checksum_sha256)
        self.assertEqual(migrations.apply_postgres_migrations(migrator, through_018)["appliedNow"], [])
        migrator.rollback()
        runtime = self.connect("sqag_runtime")
        proof = f"select public.{migrations.QUOTE_API_SERVICE_CUSTODY_ROUTINE}(cast(? as text)) as ready"
        self.assertEqual(runtime.execute(proof, (through_018[-1].checksum_sha256,)).fetchall(), [{"ready": True}])
        self.assertEqual(runtime.execute(proof, ("0" * 64,)).fetchall(), [{"ready": False}])


class ServiceCustodyPrivilegeTest(ServiceCustodyDatabaseCase):
    def test_runtime_can_write_authority_and_attempts_and_settle_only_the_granted_columns(self):
        self.seed_job()
        runtime = self.connect("sqag_runtime")
        self.insert_authority(runtime)
        self.insert_attempt(runtime)
        runtime.commit()
        self.assertEqual(len(runtime.execute("select job_id from public.sqag_quote_job_authority").fetchall()), 1)
        self.assertEqual(len(runtime.execute("select job_id from public.sqag_quote_api_spend_attempts").fetchall()), 1)
        runtime.rollback()
        for column in OTHER_SPEND_COLUMNS:
            self.denied(runtime, f"update public.sqag_quote_api_spend_attempts set {column} = {column}")
        self.denied(runtime, "update public.sqag_quote_job_authority set tenant_id = tenant_id")
        runtime.execute(
            "update public.sqag_quote_api_spend_attempts set state = 'settled', outcome = 'answered', "
            "cost_usd = '0.01', input_tokens = 1, output_tokens = 2, settled_at = 6")
        runtime.commit()
        self.assertEqual(
            runtime.execute("select state from public.sqag_quote_api_spend_attempts").fetchall(), [{"state": "settled"}])
        runtime.rollback()

    def test_runtime_can_only_append_events_and_cannot_read_change_or_delete_them(self):
        runtime = self.connect("sqag_runtime")
        runtime.execute(
            "insert into public.sqag_quote_api_events (event_id, occurred_at, kind, outcome, workspace_id) "
            "values (?, 5, 'job.claimed', 'claimed', 'ws_one')", (EVENT_ID,))
        runtime.commit()
        self.denied(runtime, "select event_id from public.sqag_quote_api_events")
        self.denied(runtime, "update public.sqag_quote_api_events set outcome = 'claimed'")

    def test_only_the_clean_up_deletes_and_nobody_truncates(self):
        # The fixture grants the contract's privileges, so migration 020 is in force here: maintenance
        # deletes events and send records past their 90 days (scripts/clean_up_quote_api.py), never the
        # job authority; the runtime deletes nothing.
        self.seed_job()
        deletable = {"sqag_quote_api_events", "sqag_quote_api_spend_attempts"}
        self.assertLess(deletable, set(TABLES))
        for role in ("sqag_runtime", "sqag_maintenance"):
            connection = self.connect(role)
            for table in TABLES:
                with self.subTest(role=role, table=table):
                    if role == "sqag_maintenance" and table in deletable:
                        connection.execute(f"delete from public.{table}")
                        connection.rollback()
                    else:
                        self.denied(connection, f"delete from public.{table}")
                    self.denied(connection, f"truncate table public.{table}")

    def test_maintenance_is_read_only_on_all_three_tables(self):
        self.seed_job()
        runtime = self.connect("sqag_runtime")
        self.insert_authority(runtime)
        self.insert_attempt(runtime)
        runtime.execute(
            "insert into public.sqag_quote_api_events (event_id, occurred_at, kind, outcome, workspace_id) "
            "values (?, 5, 'job.claimed', 'claimed', 'ws_one')", (EVENT_ID,))
        runtime.commit()
        maintenance = self.connect("sqag_maintenance")
        for table in TABLES:
            self.assertEqual(len(maintenance.execute(f"select * from public.{table}").fetchall()), 1)
            maintenance.rollback()
            self.denied(maintenance, f"update public.{table} set workspace_id = workspace_id")
        self.denied(maintenance, "insert into public.sqag_quote_api_events (event_id, occurred_at, kind, outcome, "
                    "workspace_id) values ('fedcba9876543210fedcba9876543210', 5, 'job.claimed', 'claimed', 'ws_one')")
        self.denied(maintenance, "insert into public.sqag_quote_job_authority (workspace_id, job_id, tenant_id, "
                    "caller_id, operation, authority_revision, settings_digest, created_at) "
                    "values ('ws_one', 'job_one', 't1', 'c1', 'create', 't1:c1', repeat('a', 64), 5)")


class ServiceCustodyReadinessTest(ServiceCustodyDatabaseCase):
    def check(self, **flags):
        runtime = self.connect("sqag_runtime")
        try:
            return readiness.verify_quote_api_readiness(runtime, MIGRATIONS_DIR, **flags)
        finally:
            runtime.rollback()

    def mutate(self, *statements):
        migrator = self.connect("sqag_migrator")
        for statement in statements:
            migrator.execute(statement)
        migrator.commit()

    def test_flag_off_is_unchanged_and_flag_on_passes_with_018_applied(self):
        self.assertTrue(self.check())
        self.assertTrue(self.check(require_results=True))
        self.assertTrue(self.check(require_service_custody=True))

    def test_flag_on_fails_before_018_is_applied_while_flag_off_still_passes(self):
        self.database.drop()
        self.database = DisposableDatabase(self.settings, migration_head=migrations.QUOTE_API_RESULTS_MIGRATION_ID)
        self.addCleanup(self.database.drop)
        self.database.create()
        self.assertTrue(self.check())
        self.assertTrue(self.check(require_results=True))
        self.assertFalse(self.check(require_service_custody=True))

    def test_each_privilege_drift_fails_flag_on_only(self):
        drifts = (
            ("grant delete on public.sqag_quote_job_authority to sqag_runtime",
             "revoke delete on public.sqag_quote_job_authority from sqag_runtime"),
            ("grant truncate on public.sqag_quote_api_spend_attempts to sqag_runtime",
             "revoke truncate on public.sqag_quote_api_spend_attempts from sqag_runtime"),
            ("grant select on public.sqag_quote_api_events to sqag_runtime",
             "revoke select on public.sqag_quote_api_events from sqag_runtime"),
            ("grant update (model) on public.sqag_quote_api_spend_attempts to sqag_runtime",
             "revoke update (model) on public.sqag_quote_api_spend_attempts from sqag_runtime"),
            ("revoke update (cost_usd) on public.sqag_quote_api_spend_attempts from sqag_runtime",
             "grant update (cost_usd) on public.sqag_quote_api_spend_attempts to sqag_runtime"),
            ("revoke insert on public.sqag_quote_api_events from sqag_runtime",
             "grant insert on public.sqag_quote_api_events to sqag_runtime"),
        )
        for mutation, repair in drifts:
            with self.subTest(mutation=mutation):
                self.mutate(mutation)
                self.assertFalse(self.check(require_service_custody=True))
                self.assertTrue(self.check(), "flag-off readiness must not look at 018")
                self.mutate(repair)
                self.assertTrue(self.check(require_service_custody=True))

    def test_missing_or_replaced_proof_routine_fails_flag_on_only(self):
        name = migrations.QUOTE_API_SERVICE_CUSTODY_ROUTINE
        self.mutate(f"drop function public.{name}(text)")
        self.assertFalse(self.check(require_service_custody=True))
        self.assertTrue(self.check())
        self.mutate(
            f"create function public.{name}(text) returns boolean language sql stable security definer "
            "set search_path to pg_catalog, pg_temp as $$select true$$",
            f"grant execute on function public.{name}(text) to sqag_runtime")
        self.assertFalse(self.check(require_service_custody=True))
        self.assertTrue(self.check())


if __name__ == "__main__":
    unittest.main()
