"""Offline catalogue projections; real PostgreSQL qualification is separate."""

import contextlib
import copy
from dataclasses import asdict
from pathlib import Path
import unittest
from unittest import mock

from webapp import postgres_migrations as migrations
from webapp import quote_api_readiness as readiness
from webapp import server
from scripts import validate_runtime_privilege_contract as contract


ROOT = Path(__file__).resolve().parents[1]
DEDICATED = "sqag_quote_api_reject_binding_change"
MIGRATION_012 = "012_quote_api_admission_postgres.sql"
MIGRATION_013 = "013_quote_templates_postgres.sql"
MIGRATION_014 = "014_quote_service_postgres.sql"
MIGRATION_015 = migrations.QUOTE_API_READINESS_MIGRATION_ID
MIGRATION_016 = migrations.QUOTE_API_UPLOADS_MIGRATION_ID
MIGRATION_017 = migrations.QUOTE_API_RESULTS_MIGRATION_ID
MIGRATION_018 = migrations.QUOTE_API_SERVICE_CUSTODY_MIGRATION_ID
MIGRATION_019 = migrations.QUOTE_GENERATION_ADMISSION_MIGRATION_ID
MIGRATION_020 = migrations.QUOTE_API_CLEANUP_GRANTS_MIGRATION_ID
MIGRATION_021 = migrations.QUOTE_API_RECORD_GUARDS_MIGRATION_ID
MIGRATION_022 = migrations.TELEMETRY_GATEWAY_PROVIDER_MIGRATION_ID
RECORD_GUARD = migrations.QUOTE_API_RECORD_GUARD_ROUTINE
LEGACY_ROUTINES = {"sqag_reject_immutable_change", "sqag_require_retention_delete_authorization"}
# Frozen pre-012 dependencies, independent of the current manifest.
LEGACY_LINKS = {
    "sqag_reject_immutable_change": frozenset({
        ("sqag_generation_evidence_no_update", "sqag_generation_evidence"),
        ("sqag_audit_events_no_update", "sqag_audit_events"),
        ("sqag_feedback_linkage_no_update", "sqag_feedback"),
        ("sqag_telemetry_source_state_no_delete", "sqag_telemetry_source_state"),
        ("sqag_telemetry_events_no_update", "sqag_telemetry_events"),
    }),
    "sqag_require_retention_delete_authorization": frozenset({
        ("sqag_generation_evidence_guard_delete", "sqag_generation_evidence"),
        ("sqag_audit_events_guard_delete", "sqag_audit_events"),
        ("sqag_telemetry_events_guard_delete", "sqag_telemetry_events"),
    }),
}


def assert_runtime_surfaces(test, url):
    """Exercise actual startup, uncached health and request admission checks."""
    with (
        mock.patch.object(server, "configured_database_url", return_value=url),
        mock.patch.object(server, "configured_storage_mode", return_value="database"),
        mock.patch.object(server, "configured_artifact_storage_mode", return_value="local"),
        mock.patch.object(server, "configured_app_mode", return_value="local"),
        mock.patch.object(server, "platform_workspace_id_from_auth_session", return_value="test-workspace"),
        mock.patch.object(server, "platform_user_id_from_auth_session", return_value="test-user"),
        mock.patch.object(server, "privacy_safe_audit_tracking_id", return_value="actor-test"),
    ):
        storage = server.DatabaseSqagStorage(url, "test-workspace", expected_session_role="sqag_runtime")
        storage.ensure_runtime_forensic_ready()
        test.assertEqual(server.reconcile_forensic_runs_on_startup(), 0)
        health = server.uncached_health_status()
        checks = {row["name"]: row["ok"] for row in health["checks"]}
        test.assertTrue(checks["forensic_schema"])
        test.assertTrue(checks["database_metadata_schema"])
        with server.forensic_store_for_auth_session({}) as store:
            test.assertEqual(store.workspace_id, "test-workspace")


class Cursor:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class Catalog:
    """Project canonical objects without mocking any safety predicate."""
    def __init__(self, applied_count):
        self.manifest = migrations.migration_manifest(ROOT / "migrations")
        self.ledger = [dict(sequence_no=m.sequence_no, migration_id=m.migration_id,
                            checksum_sha256=m.checksum_sha256, applied_at="synthetic")
                       for m in self.manifest[:applied_count]]
        self.relations, self.tables, self.indexes, self.triggers = [], {}, {}, []
        self.routines, self.acls, self.calls = {}, {}, []
        specs = migrations.MIGRATION_OBJECTS[:applied_count]
        table_names = {s.name for item in specs for s in item.tables}
        tables = [migrations._effective_table_spec(name, applied_count) for name in sorted(table_names)]
        tables.append(migrations._LEDGER_TABLE_SPEC)
        for table in tables:
            relation = dict(name=table.name, oid=len(self.relations) + 1, relkind="r",
                            relpersistence="p", relispartition=False, owner=table.owner)
            self.relations.append(relation)
            self.tables[table.name] = dict(
                relation=relation,
                columns=tuple((c.name, c.type_name, c.nullable, c.default_sql, c.identity, c.generated)
                              for c in table.columns),
                constraints=[asdict(c) for c in table.constraints],
            )
        for item in specs:
            for index in item.indexes:
                self.relations.append(dict(name=index.name, oid=len(self.relations) + 1, relkind="i"))
                self.indexes[index.name] = dict(
                    name=index.name, oid=self.relations[-1]["oid"], table_name=index.table_name,
                    owner=index.owner, unique=index.unique, constraint_backed=False, valid=True,
                    ready=True, key_definitions=index.key_semantics, predicate=index.predicate,
                )
            for routine in item.routines:
                body = migrations._canonical_routine_body(routine, self.manifest)
                self.routines[routine.key] = [dict(
                    schema_name="public", name=routine.name, identity_arguments=routine.identity_arguments,
                    prokind="f", result_type=routine.result_type, language=routine.language,
                    owner=routine.owner, security_definer=routine.security_definer,
                    volatility=routine.volatility, parallel=routine.parallel, leakproof=routine.leakproof,
                    proconfig=routine.proconfig, function_body=body, function_definition=body,
                    function_oid=len(self.routines) + 100,
                )]
                self.acls[routine.key] = [dict(grantee=g, privilege=p, grantable=a) for g, p, a in routine.direct_acl]
            for trigger in item.triggers:
                self.triggers.append(dict(name=trigger.name, table_schema="public", table_name=trigger.table_name,
                                          tgtype=3 | sum({"insert": 4, "delete": 8, "update": 16}[e] for e in trigger.events),
                                          columns=trigger.columns, enabled=trigger.enabled, conditional=False,
                                          routine_key=trigger.routine_key))

    def with_generation_admissions_table(self):
        """Add only the 019 table: the app requires it in database mode, whatever else the prefix lacks."""
        table = migrations.TABLE_SPECS_BY_NAME["sqag_quote_generation_admissions"]
        relation = dict(name=table.name, oid=len(self.relations) + 1, relkind="r",
                        relpersistence="p", relispartition=False, owner=table.owner)
        self.relations.append(relation)
        self.tables[table.name] = dict(
            relation=relation,
            columns=tuple((c.name, c.type_name, c.nullable, c.default_sql, c.identity, c.generated)
                          for c in table.columns),
            constraints=[asdict(c) for c in table.constraints],
        )
        return self

    def execute(self, sql, params=()):
        self.calls.append(sql)
        if "from public.sqag_schema_migrations order by" in sql:
            return Cursor(self.ledger)
        if "from information_schema.columns" in sql:
            return Cursor([dict(table_name=t, column_name=c[0]) for t in params
                           for c in self.tables[t]["columns"]])
        if "from pg_catalog.pg_indexes" in sql:
            return Cursor([dict(name=i["name"], definition="create " + ("unique " if i["unique"] else "") + "index")
                           for i in self.indexes.values()])
        if "from pg_catalog.pg_trigger t" in sql:
            return Cursor([dict(trigger_oid=number, trigger_name=t["name"], table_schema="public", table_name=t["table_name"],
                                tgtype=t["tgtype"], tgenabled=t["enabled"], conditional=t["conditional"], columns=t["columns"],
                                function_schema=t["routine_key"][0], function_name=t["routine_key"][1],
                                identity_arguments=t["routine_key"][2]) for number, t in enumerate(self.triggers, 1)])
        if "from pg_catalog.pg_proc p" in sql:
            [names] = params
            return Cursor([dict(r, proname=r["name"], prosecdef=r["security_definer"], provolatile=r["volatility"],
                                proparallel=r["parallel"], proleakproof=r["leakproof"])
                           for rows in self.routines.values() for r in rows if r["name"] in names])
        if sql.startswith("select distinct workspace_id from sqag_generation_runs"):
            return Cursor([])
        raise AssertionError("Unexpected SQL: " + sql)

    def inspect(self):
        with contextlib.ExitStack() as stack:
            for name, value in (("_fetch_public_relations", self.relations), ("_fetch_public_tables", self.tables),
                                ("_fetch_public_indexes", self.indexes), ("_fetch_public_triggers", self.triggers),
                                ("_fetch_public_routines", (self.routines, self.acls))):
                stack.enter_context(mock.patch.object(migrations, name, return_value=value))
            return migrations.inspect_postgres_migrations(self, self.manifest)

    def check_routines(self):
        """Feed real routine/ACL verification with the projected catalogue."""
        routine_rows = [dict(r, proname=r["name"], prosecdef=r["security_definer"],
                             provolatile=r["volatility"], proparallel=r["parallel"], proleakproof=r["leakproof"])
                        for rows in self.routines.values() for r in rows]
        acl_rows = [dict(proname=key[1], identity_arguments=key[2], grantee=a["grantee"],
                         privilege_type=a["privilege"], is_grantable=a["grantable"])
                    for key, entries in self.acls.items() for a in entries]
        errors = []
        with mock.patch.object(contract, "_rows", side_effect=[routine_rows, acl_rows]), \
                mock.patch.object(contract, "_fetch_public_triggers", return_value=self.triggers):
            contract._check_routines(self, errors)
        return errors


class AdmissionSchemaCompatibilityTest(unittest.TestCase):
    def test_code_ahead_of_database_011_passes_full_manifest_and_runtime_surfaces(self):
        catalog = Catalog(10)
        report = catalog.inspect()
        self.assertTrue(report["safeToApply"], report)
        self.assertEqual(report["blockers"], [])
        self.assertEqual(report["appliedMigrationIds"], [m.migration_id for m in catalog.manifest[:10]])
        self.assertEqual(report["pendingMigrationIds"], [MIGRATION_012, MIGRATION_013, MIGRATION_014,
                                                        MIGRATION_015, MIGRATION_016, MIGRATION_017, MIGRATION_018, MIGRATION_019, MIGRATION_020, MIGRATION_021, MIGRATION_022])
        with mock.patch.object(server.DatabaseSqagStorage, "connection", side_effect=lambda: contextlib.nullcontext(catalog.with_generation_admissions_table())):
            assert_runtime_surfaces(self, "postgresql://sqag_runtime@localhost/synthetic")
        self.assertFalse(any("sqag_schema_migrations" in sql for sql in catalog.calls[1:]))

    def test_old_image_forensic_inventory_on_012_still_passes_and_shared_dependency_mutant_fails(self):
        catalog = Catalog(11)
        old_manifest = catalog.manifest[:10]
        self.assertEqual(old_manifest[-1].migration_id, "011_quote_ai_spend_postgres.sql")
        old_ids = {m.migration_id for m in old_manifest}
        old_links = {name: frozenset((t.name, t.table_name)
                                    for item in migrations.MIGRATION_OBJECTS if item.migration_id in old_ids
                                    for t in item.triggers if t.routine_key[1] == name)
                     for name in LEGACY_ROUTINES}
        self.assertEqual(old_links, LEGACY_LINKS)
        self.assertEqual({name: migrations.EXPECTED_TRIGGER_ROUTINE_LINKS[name] for name in LEGACY_ROUTINES}, LEGACY_LINKS)
        # Model the exact pre-012 routine query/link inventory with the real check.
        with (mock.patch.object(server, "EXPECTED_TRIGGER_ROUTINE_LINKS", LEGACY_LINKS),
              mock.patch.object(server, "SQAG_FORENSIC_POSTGRES_REQUIRED_ROUTINES", LEGACY_ROUTINES),
              mock.patch.object(server.DatabaseSqagStorage, "connection", side_effect=lambda: contextlib.nullcontext(catalog.with_generation_admissions_table()))):
            assert_runtime_surfaces(self, "postgresql://sqag_runtime@localhost/synthetic")
            for trigger in catalog.triggers:
                if trigger["routine_key"][1] == DEDICATED:
                    trigger["routine_key"] = ("public", "sqag_reject_immutable_change", "")
            storage = server.DatabaseSqagStorage("postgresql://sqag_runtime@localhost/synthetic", "test-workspace")
            with self.assertRaises(server.SqagStorageAccessError):
                storage.ensure_runtime_forensic_ready()

    def test_an_older_guard_that_is_off_or_has_a_condition_is_reported_by_every_check(self):
        catalog = Catalog(len(migrations.MIGRATION_FILE_NAMES))
        storage = server.DatabaseSqagStorage("postgresql://sqag_runtime@localhost/synthetic", "test-workspace")
        guard = next(row for row in catalog.triggers if row["name"] == "sqag_audit_events_guard_delete")
        with mock.patch.object(server.DatabaseSqagStorage, "connection", side_effect=lambda: contextlib.nullcontext(catalog)):
            for field, weak in (("enabled", "D"), ("enabled", "R"), ("conditional", True)):
                with self.subTest(field=field, weak=weak), mock.patch.dict(guard, {field: weak}):
                    self.assertEqual(catalog.inspect()["blockers"],
                                     ["applied_prefix_drift:trigger:public.sqag_audit_events.sqag_audit_events_guard_delete"])
                    self.assertEqual(catalog.check_routines(),
                                     ["trigger_state_mismatch:sqag_audit_events.sqag_audit_events_guard_delete"])
                    with self.assertRaises(server.SqagStorageAccessError):
                        storage.ensure_runtime_forensic_ready()
            storage.ensure_runtime_forensic_ready()
            self.assertEqual((catalog.inspect()["blockers"], catalog.check_routines()), ([], []))

    def test_an_older_guard_whose_function_was_changed_is_reported_by_every_check(self):
        """The trigger is still there and switched on, but the function it runs no longer guards anything (#306)."""
        catalog = Catalog(len(migrations.MIGRATION_FILE_NAMES))
        storage = server.DatabaseSqagStorage("postgresql://sqag_runtime@localhost/synthetic", "test-workspace")
        with mock.patch.object(server.DatabaseSqagStorage, "connection", side_effect=lambda: contextlib.nullcontext(catalog)):
            for name in sorted(LEGACY_ROUTINES):
                [routine] = catalog.routines[("public", name, "")]
                body = routine["function_body"]
                changes = [("function_body", weak) for weak in (
                    "begin return old; end", "begin return new; end", body.replace("raise exception", "raise notice"))]
                changes += [("language", "sql"), ("volatility", "s"), ("leakproof", True), ("proconfig", ("search_path=pg_temp",))]
                for field, weak in changes:
                    with self.subTest(routine=name, field=field, weak=weak), mock.patch.dict(routine, {field: weak}):
                        self.assertEqual(catalog.inspect()["blockers"], [f"applied_prefix_drift:routine:public.{name}()"])
                        self.assertEqual(catalog.check_routines(), [f"routine_properties_mismatch:{name}"])
                        for check, reason in ((storage.ensure_runtime_forensic_ready, "storage_runtime_forensics_not_migrated"),
                                              (storage.ensure_retention_ready, "storage_forensics_database_not_migrated")):
                            with self.assertRaises(server.SqagStorageAccessError) as refused:
                                check()
                            self.assertEqual(refused.exception.reason, reason)
                # The same function in other spacing, or with a remark, is the same function.
                with self.subTest(routine=name, same=True), \
                        mock.patch.dict(routine, function_body="\n -- a remark\n" + body + "\n\n"):
                    storage.ensure_runtime_forensic_ready()
                    storage.ensure_retention_ready()
                    self.assertEqual((catalog.inspect()["blockers"], catalog.check_routines()), ([], []))

    def test_011_runtime_mutant_requiring_012_dependencies_fails(self):
        catalog = Catalog(10)
        links = copy.deepcopy(migrations.EXPECTED_TRIGGER_ROUTINE_LINKS)
        links["sqag_reject_immutable_change"] |= links[DEDICATED]
        with (mock.patch.object(server, "EXPECTED_TRIGGER_ROUTINE_LINKS", links),
              mock.patch.object(server.DatabaseSqagStorage, "connection", side_effect=lambda: contextlib.nullcontext(catalog))):
            storage = server.DatabaseSqagStorage("postgresql://sqag_runtime@localhost/synthetic", "test-workspace")
            with self.assertRaises(server.SqagStorageAccessError) as raised:
                storage.ensure_runtime_forensic_ready()
            self.assertEqual(raised.exception.reason, "storage_runtime_forensics_not_migrated")

    def test_applied_012_objects_are_fully_checked_and_each_missing_object_or_routine_drift_fails(self):
        self.assertEqual(Catalog(11).inspect()["blockers"], [])
        self.assertEqual(Catalog(len(migrations.MIGRATION_FILE_NAMES)).check_routines(), [])
        with mock.patch.object(server.DatabaseSqagStorage, "connection", side_effect=lambda: contextlib.nullcontext(Catalog(11).with_generation_admissions_table())):
            assert_runtime_surfaces(self, "postgresql://sqag_runtime@localhost/synthetic")
        for kind in ("table", "index", "trigger", "routine", "body", "owner"):
            catalog = Catalog(11)
            spec = next(item for item in migrations.MIGRATION_OBJECTS if item.migration_id == MIGRATION_012)
            if kind == "table":
                catalog.relations = [r for r in catalog.relations if r["name"] != spec.tables[0].name]
            elif kind == "index":
                del catalog.indexes[spec.indexes[0].name]
            elif kind == "trigger":
                catalog.triggers = [t for t in catalog.triggers if t["name"] != spec.triggers[0].name]
            elif kind == "routine":
                del catalog.routines[("public", DEDICATED, "")]
            else:
                key = ("public", DEDICATED, "")
                catalog.routines[key][0]["function_body" if kind == "body" else "owner"] = "invalid"
            with self.subTest(kind=kind):
                self.assertFalse(catalog.inspect()["safeToApply"])

    def test_dedicated_routine_properties_and_acl_drift_fail_real_privilege_verifier(self):
        for field, value in (("function_body", "begin return old; end"), ("language", "sql"),
                             ("volatility", "s"), ("parallel", "s"), ("leakproof", True),
                             ("proconfig", ("search_path=public",)), ("owner", "sqag_runtime"),
                             ("security_definer", True)):
            for routine in (*sorted(LEGACY_ROUTINES), DEDICATED, RECORD_GUARD):
                catalog = Catalog(len(migrations.MIGRATION_FILE_NAMES))
                catalog.routines[("public", routine, "")][0][field] = value
                with self.subTest(routine=routine, field=field):
                    self.assertIn("routine_properties_mismatch:" + routine, catalog.check_routines())
        for role in ("PUBLIC", "sqag_runtime", "sqag_maintenance"):
            for routine in (*sorted(LEGACY_ROUTINES), DEDICATED, RECORD_GUARD):
                catalog = Catalog(len(migrations.MIGRATION_FILE_NAMES))
                catalog.acls[("public", routine, "")] = [dict(grantee=role, privilege="EXECUTE", grantable=False)]
                with self.subTest(routine=routine, role=role):
                    self.assertIn("routine_escalation:" + routine, catalog.check_routines())

    def test_pending_suffix_control_rejects_premature_012_objects_without_ledger_entry(self):
        catalog = Catalog(11)
        catalog.ledger.pop()
        report = catalog.inspect()
        self.assertFalse(report["safeToApply"])
        self.assertTrue(any(b.startswith("pending_suffix_present:") for b in report["blockers"]))

    def test_code_ahead_of_database_012_runs_without_quote_templates_until_013_is_applied(self):
        catalog = Catalog(11)
        report = catalog.inspect()
        self.assertTrue(report["safeToApply"], report)
        self.assertEqual(report["pendingMigrationIds"], [MIGRATION_013, MIGRATION_014, MIGRATION_015,
                                                        MIGRATION_016, MIGRATION_017, MIGRATION_018, MIGRATION_019, MIGRATION_020, MIGRATION_021, MIGRATION_022])
        self.assertNotIn("sqag_quote_templates", catalog.tables)
        # Quote templates are optional until 013 is applied: admission must not require the table.
        with mock.patch.object(server.DatabaseSqagStorage, "connection", side_effect=lambda: contextlib.nullcontext(catalog.with_generation_admissions_table())):
            assert_runtime_surfaces(self, "postgresql://sqag_runtime@localhost/synthetic")

    def test_applied_013_objects_are_checked_and_each_missing_object_fails(self):
        catalog = Catalog(12)
        report = catalog.inspect()
        self.assertEqual(report["blockers"], [])
        self.assertEqual(report["pendingMigrationIds"], [MIGRATION_014, MIGRATION_015, MIGRATION_016, MIGRATION_017, MIGRATION_018, MIGRATION_019, MIGRATION_020, MIGRATION_021, MIGRATION_022])
        self.assertEqual(report["appliedMigrationIds"][-1], MIGRATION_013)
        spec = next(item for item in migrations.MIGRATION_OBJECTS if item.migration_id == MIGRATION_013)
        for kind in ("table", "index"):
            catalog = Catalog(12)
            if kind == "table":
                catalog.relations = [r for r in catalog.relations if r["name"] != spec.tables[0].name]
            else:
                del catalog.indexes[spec.indexes[0].name]
            with self.subTest(kind=kind):
                self.assertFalse(catalog.inspect()["safeToApply"])

    def test_code_ahead_of_database_013_runs_without_quote_service_tables_until_014_is_applied(self):
        catalog = Catalog(12)
        report = catalog.inspect()
        self.assertTrue(report["safeToApply"], report)
        self.assertEqual(report["pendingMigrationIds"], [MIGRATION_014, MIGRATION_015, MIGRATION_016, MIGRATION_017, MIGRATION_018, MIGRATION_019, MIGRATION_020, MIGRATION_021, MIGRATION_022])
        self.assertNotIn("sqag_quote_requests", catalog.tables)
        # The ordinary runtime surfaces remain compatible before the service transport is enabled.
        with mock.patch.object(server.DatabaseSqagStorage, "connection", side_effect=lambda: contextlib.nullcontext(catalog.with_generation_admissions_table())):
            assert_runtime_surfaces(self, "postgresql://sqag_runtime@localhost/synthetic")

    def test_applied_014_objects_are_checked_and_each_missing_object_fails(self):
        catalog = Catalog(13)
        report = catalog.inspect()
        self.assertEqual((report["blockers"], report["pendingMigrationIds"]),
                         ([], [MIGRATION_015, MIGRATION_016, MIGRATION_017, MIGRATION_018, MIGRATION_019, MIGRATION_020, MIGRATION_021, MIGRATION_022]))
        self.assertEqual(report["appliedMigrationIds"][-1], MIGRATION_014)
        spec = next(item for item in migrations.MIGRATION_OBJECTS if item.migration_id == MIGRATION_014)
        self.assertEqual(len(spec.tables), 5)
        self.assertEqual(len(spec.indexes), 3)
        for table in spec.tables:
            catalog = Catalog(13)
            catalog.relations = [r for r in catalog.relations if r["name"] != table.name]
            with self.subTest(table=table.name):
                self.assertFalse(catalog.inspect()["safeToApply"])
        for index in spec.indexes:
            catalog = Catalog(13)
            del catalog.indexes[index.name]
            with self.subTest(index=index.name):
                self.assertFalse(catalog.inspect()["safeToApply"])

    def test_015_proof_inventory_and_definition_drift(self):
        key = ("public", migrations.QUOTE_API_READINESS_ROUTINE, "text")
        for mutation in ("absent", "body", "owner", "acl", "premature"):
            with self.subTest(mutation=mutation):
                catalog = Catalog(len(migrations.MIGRATION_FILE_NAMES))
                self.assertTrue(catalog.inspect()["safeToApply"])
                if mutation == "absent":
                    del catalog.routines[key]
                elif mutation == "body":
                    catalog.routines[key][0]["function_body"] = "select true"
                elif mutation == "owner":
                    catalog.routines[key][0]["owner"] = "sqag_runtime"
                elif mutation == "acl":
                    catalog.acls[key].append(dict(grantee="PUBLIC", privilege="EXECUTE", grantable=False))
                else:
                    del catalog.ledger[13:]  # 015 and later are there with no ledger row
                self.assertFalse(catalog.inspect()["safeToApply"])
                if mutation != "premature":
                    self.assertTrue(catalog.check_routines())

    def test_016_upload_inventory_is_required_only_after_its_ledger_entry(self):
        prefix = Catalog(14)
        self.assertEqual(prefix.inspect()["pendingMigrationIds"], [MIGRATION_016, MIGRATION_017, MIGRATION_018, MIGRATION_019, MIGRATION_020, MIGRATION_021, MIGRATION_022])
        self.assertTrue(prefix.inspect()["safeToApply"])
        head = Catalog(15)
        self.assertTrue(head.inspect()["safeToApply"])
        self.assertEqual(head.inspect()["pendingMigrationIds"], [MIGRATION_017, MIGRATION_018, MIGRATION_019, MIGRATION_020, MIGRATION_021, MIGRATION_022])
        for table in migrations.QUOTE_API_UPLOAD_TABLES:
            with self.subTest(table=table):
                head = Catalog(15)
                head.relations = [row for row in head.relations if row["name"] != table]
                self.assertFalse(head.inspect()["safeToApply"])
        key = ("public", migrations.QUOTE_API_UPLOADS_ROUTINE, "text")
        for mutation in ("checksum_proof", "index", "premature"):
            with self.subTest(mutation=mutation):
                head = Catalog(15)
                if mutation == "checksum_proof":
                    head.routines[key][0]["function_body"] = "select true"
                elif mutation == "index":
                    del head.indexes["sqag_quote_upload_current_uidx"]
                else:
                    head.ledger.pop()
                self.assertFalse(head.inspect()["safeToApply"])

    def test_017_result_inventory_and_proof_follow_the_exact_ledger_prefix(self):
        prefix = Catalog(15)
        self.assertTrue(prefix.inspect()["safeToApply"])
        self.assertEqual(prefix.inspect()["pendingMigrationIds"], [MIGRATION_017, MIGRATION_018, MIGRATION_019, MIGRATION_020, MIGRATION_021, MIGRATION_022])
        head = Catalog(16)
        self.assertTrue(head.inspect()["safeToApply"])
        self.assertEqual(head.inspect()["pendingMigrationIds"], [MIGRATION_018, MIGRATION_019, MIGRATION_020, MIGRATION_021, MIGRATION_022])
        for mutation in (*migrations.QUOTE_API_RESULT_TABLES, "routine", "premature"):
            with self.subTest(mutation=mutation):
                head = Catalog(16)
                if mutation == "routine":
                    head.routines[("public", migrations.QUOTE_API_RESULTS_ROUTINE, "text")][0]["function_body"] = "select true"
                elif mutation == "premature":
                    head.ledger.pop()
                else:
                    head.relations = [row for row in head.relations if row["name"] != mutation]
                self.assertFalse(head.inspect()["safeToApply"])

    def test_018_service_custody_inventory_and_proof_follow_the_exact_ledger_prefix(self):
        head = Catalog(17)
        self.assertEqual(len(migrations.MIGRATION_FILE_NAMES), 21)
        self.assertTrue(head.inspect()["safeToApply"])
        self.assertEqual(head.inspect()["pendingMigrationIds"], [MIGRATION_019, MIGRATION_020, MIGRATION_021, MIGRATION_022])
        self.assertEqual(head.inspect()["appliedMigrationIds"][-1], MIGRATION_018)
        for mutation in (*migrations.QUOTE_API_SERVICE_CUSTODY_TABLES, "routine", "premature"):
            with self.subTest(mutation=mutation):
                head = Catalog(17)
                if mutation == "routine":
                    head.routines[("public", migrations.QUOTE_API_SERVICE_CUSTODY_ROUTINE, "text")][0]["function_body"] = "select true"
                elif mutation == "premature":
                    head.ledger.pop()
                else:
                    head.relations = [row for row in head.relations if row["name"] != mutation]
                self.assertFalse(head.inspect()["safeToApply"])

    def test_020_adds_grants_only_and_the_ledger_takes_it_in_order(self):
        head = Catalog(18)
        self.assertTrue(head.inspect()["safeToApply"])
        self.assertEqual(head.inspect()["pendingMigrationIds"], [MIGRATION_020, MIGRATION_021, MIGRATION_022])
        spec = next(item for item in migrations.MIGRATION_OBJECTS if item.migration_id == MIGRATION_020)
        self.assertEqual(spec, migrations.MigrationObjectSpec(MIGRATION_020))
        source = (ROOT / "migrations" / MIGRATION_020).read_text(encoding="utf-8")
        statements = [line for line in source.splitlines() if line and not line.startswith("--")]
        self.assertEqual(len(statements), 4)
        for line in statements:
            self.assertRegex(line, r"^grant .* to sqag_maintenance;$")
        applied = Catalog(19)
        self.assertTrue(applied.inspect()["safeToApply"])
        self.assertEqual(applied.inspect()["pendingMigrationIds"], [MIGRATION_021, MIGRATION_022])

    def test_021_drops_the_unused_counter_and_guards_record_deletes(self):
        def columns(catalog):
            return [column[0] for column in catalog.tables["sqag_quote_api_tenants"]["columns"]]

        before, after = Catalog(19), Catalog(20)
        self.assertEqual(columns(before)[-2:], ["active_jobs", "counter_revision"])
        self.assertEqual(columns(after), [name for name in columns(before) if name != "active_jobs"])
        report = after.inspect()
        self.assertEqual((report["blockers"], report["pendingMigrationIds"]), ([], [MIGRATION_022]))
        tenants = "applied_prefix_drift:table:public.sqag_quote_api_tenants"
        guard = ("public", RECORD_GUARD, "")
        for name, head, change, blocker in (
            ("dropped early", 19, lambda c: c.tables.update(sqag_quote_api_tenants=after.tables["sqag_quote_api_tenants"]), tenants),
            ("still there", 20, lambda c: c.tables.update(sqag_quote_api_tenants=before.tables["sqag_quote_api_tenants"]), tenants),
            ("no guard", 20, lambda c: c.triggers.pop(), "applied_prefix_missing:trigger:"),
            ("guard switched off", 20, lambda c: c.triggers[-1].update(enabled="D"), "applied_prefix_drift:trigger:"),
            ("guard lets all through", 20, lambda c: c.routines[guard][0].update(function_body="begin return old; end"),
             "applied_prefix_drift:routine:"),
            ("guard early", 20, lambda c: c.ledger.pop(), "pending_suffix_present:trigger:"),
        ):
            with self.subTest(name):
                catalog = Catalog(head)
                change(catalog)
                report = catalog.inspect()
                self.assertFalse(report["safeToApply"])
                self.assertTrue(any(found.startswith(blocker) for found in report["blockers"]), report["blockers"])

    def test_022_changes_only_the_provider_check_and_each_drift_of_it_fails(self):
        def provider(catalog):
            [check] = [row for row in catalog.tables["sqag_telemetry_events"]["constraints"] if (row["expression"] or "").startswith("(provider is null)")]
            return check

        before, after = Catalog(20), Catalog(21)
        for catalog, pending in ((before, [MIGRATION_022]), (after, [])):
            self.assertEqual((catalog.inspect()["blockers"], catalog.inspect()["pendingMigrationIds"]), ([], pending))
        rest = [[row for row in catalog.tables["sqag_telemetry_events"]["constraints"] if row != provider(catalog)] for catalog in (before, after)]
        self.assertEqual(rest[0], rest[1])
        for name, head, change in (
            ("widened early", 20, provider(after)),
            ("still the old one", 21, provider(before)),
            ("any name", 21, {"expression": "provider is null or length(provider) > 0"}),
            ("another name for the check", 21, {"name": "sqag_telemetry_events_provider_check"}),
            ("not validated", 21, {"validated": False}),
        ):
            with self.subTest(name):
                catalog = Catalog(head)
                provider(catalog).update(change)
                self.assertEqual(catalog.inspect()["blockers"], ["applied_prefix_drift:table:public.sqag_telemetry_events"])

    def test_startup_checks_the_catalog_before_trying_the_readiness_function(self):
        key = ("public", migrations.QUOTE_API_READINESS_ROUTINE, "text")
        for mutation in (None, "body", "owner", "acl", "table", "index", "trigger"):
            with self.subTest(mutation=mutation), contextlib.ExitStack() as stack:
                catalog = Catalog(len(migrations.MIGRATION_FILE_NAMES))
                if mutation == "body":
                    catalog.routines[key][0]["function_body"] = "select true"
                elif mutation == "owner":
                    catalog.routines[key][0]["owner"] = "sqag_runtime"
                elif mutation == "acl":
                    catalog.acls[key][0]["grantable"] = True
                elif mutation == "table":
                    del catalog.tables["sqag_quote_requests"]
                elif mutation == "index":
                    del catalog.indexes["sqag_quote_jobs_claim_idx"]
                elif mutation == "trigger":
                    catalog.triggers = [row for row in catalog.triggers if row["table_name"] != "sqag_quote_api_tenants"]
                allowed_routine_names = {key[1], DEDICATED, "sqag_quote_api_admission_lookup"}

                def project_routines(connection, names):
                    self.assertEqual(set(names), allowed_routine_names)
                    return ({k: v for k, v in catalog.routines.items() if k[1] in names},
                            {k: v for k, v in catalog.acls.items() if k[1] in names})

                stack.enter_context(mock.patch.object(migrations, "_fetch_public_routines", side_effect=project_routines))
                for name, value in (("_fetch_public_tables", catalog.tables), ("_fetch_public_indexes", catalog.indexes),
                                    ("_fetch_public_triggers", catalog.triggers)):
                    stack.enter_context(mock.patch.object(migrations, name, return_value=value))
                connection = mock.Mock()
                connection.execute.return_value.fetchall.return_value = [{"ready": True}]
                self.assertEqual(readiness.verify_quote_api_readiness(connection, ROOT / "migrations"), mutation is None)
                self.assertEqual(connection.execute.call_count, 2 if mutation is None else 0)


if __name__ == "__main__":
    unittest.main()
