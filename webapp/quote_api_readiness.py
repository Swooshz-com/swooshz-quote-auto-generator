"""Read-only startup proof for the enabled Quotation API service transport."""

from collections.abc import Mapping

from webapp import postgres_migrations as migrations


API_RUNTIME_TABLE_PRIVILEGES = {
    "sqag_quote_api_tenants": (),
    "sqag_quote_api_callers": (),
    "sqag_quote_workspaces": ("SELECT",),
    "sqag_quote_api_caller_grants": ("SELECT",),
    "sqag_quote_requests": ("SELECT", "INSERT", "UPDATE"),
    "sqag_quote_jobs": ("SELECT", "INSERT", "UPDATE"),
    "sqag_quote_receipts": ("SELECT", "INSERT"),
}
_TENANT_COUNTER_COLUMNS = (
    "create_minute_start", "create_minute_count", "create_day_start", "create_day_count",
    "counter_revision",
)
_CALLER_COUNTER_COLUMNS = ("poll_minute_start", "poll_minute_count", "counter_revision")
API_RUNTIME_COLUMN_PRIVILEGES = {
    "sqag_quote_api_tenants": {
        "SELECT": ["tenant_id", "workspace_id", "state", "authority_revision", "policy_json",
                   "created_at", "expires_at", "revoked_at", *_TENANT_COUNTER_COLUMNS],
        "UPDATE": list(_TENANT_COUNTER_COLUMNS),
    },
    "sqag_quote_api_callers": {
        "SELECT": ["tenant_id", "caller_id", "owner_subject", "credential_id", "state",
                   "credential_revision", "authority_revision", "operations_mask", "created_at",
                   "expires_at", "revoked_at", *_CALLER_COUNTER_COLUMNS],
        "UPDATE": list(_CALLER_COUNTER_COLUMNS),
    },
}
API_UPLOAD_RUNTIME_TABLE_PRIVILEGES = {
    "sqag_quote_upload_attempts": ("SELECT", "INSERT"),
    "sqag_quote_upload_files": ("SELECT", "INSERT"),
    "sqag_quote_upload_cleanup": (),
}
API_UPLOAD_RUNTIME_COLUMN_PRIVILEGES = {
    "sqag_quote_upload_attempts": {"UPDATE": ["abandoned_at", "attached_request_id"]},
    "sqag_quote_upload_files": {"UPDATE": ["write_state"]},
}
API_RESULT_RUNTIME_TABLE_PRIVILEGES = {
    "sqag_quote_result_attempts": ("SELECT", "INSERT"),
    "sqag_quote_result_files": ("SELECT", "INSERT"),
    "sqag_quote_result_cleanup": (),
}
API_RESULT_RUNTIME_COLUMN_PRIVILEGES = {
    "sqag_quote_result_attempts": {"UPDATE": ["abandoned_at", "committed_at", "render_provenance"]},
    "sqag_quote_result_files": {"UPDATE": ["write_state"]},
}
API_SERVICE_CUSTODY_RUNTIME_TABLE_PRIVILEGES = {
    "sqag_quote_job_authority": ("SELECT", "INSERT"),
    "sqag_quote_api_spend_attempts": ("SELECT", "INSERT"),
    "sqag_quote_api_events": ("INSERT",),
}
API_SERVICE_CUSTODY_RUNTIME_COLUMN_PRIVILEGES = {
    "sqag_quote_api_spend_attempts": {
        "UPDATE": ["state", "outcome", "cost_usd", "input_tokens", "output_tokens", "settled_at"],
    },
}
_TABLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER", "MAINTAIN")
_COLUMN_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "REFERENCES")
_PROOF_NAME = migrations.QUOTE_API_READINESS_ROUTINE
_REQUIRED_OBJECTS = tuple(
    spec for spec in migrations.MIGRATION_OBJECTS if spec.migration_id in {
        migrations.QUOTE_API_ADMISSION_MIGRATION_ID,
        migrations.QUOTE_SERVICE_MIGRATION_ID,
        migrations.QUOTE_API_READINESS_MIGRATION_ID,
    }
)


def _one_true(rows):
    return (len(rows) == 1 and isinstance(rows[0], Mapping)
            and rows[0].keys() == {"ready"} and rows[0]["ready"] is True)


def _required_catalog_matches(connection, manifest, required_objects, proof_names):
    routine_specs = [routine for spec in required_objects for routine in spec.routines]
    routines, acls = migrations._fetch_public_routines(connection, [spec.name for spec in routine_specs])
    if routines.keys() != {spec.key for spec in routine_specs}:
        return False
    for spec in routine_specs:
        candidates = routines[spec.key]
        if len(candidates) != 1 or not migrations._routine_matches(
            candidates[0], spec, acls.get(spec.key, ()), manifest,
        ):
            return False
        if (spec.name in proof_names
                and candidates[0]["function_body"] != migrations._canonical_routine_body(spec, manifest)):
            return False

    tables = migrations._fetch_public_tables(connection)
    if not migrations._valid_ledger_table(tables):
        return False
    indexes = migrations._fetch_public_indexes(connection)
    triggers = {
        migrations._trigger_identity(row): row for row in migrations._fetch_public_triggers(connection)
    }
    for spec in required_objects:
        if any(table.name not in tables or not migrations._table_matches(tables[table.name], table)
               for table in spec.tables):
            return False
        if any(index.name not in indexes or not migrations._index_matches(indexes[index.name], index)
               for index in spec.indexes):
            return False
        for trigger in spec.triggers:
            key = ("public", trigger.table_name, trigger.name)
            if key not in triggers or not migrations._trigger_matches(triggers[key], trigger):
                return False
    return True


def _runtime_privileges_match(connection, required_objects, *, require_uploads, require_results,
                              require_service_custody=False):
    table_grants = {**API_RUNTIME_TABLE_PRIVILEGES, migrations.LEDGER_TABLE: ()}
    column_grants = dict(API_RUNTIME_COLUMN_PRIVILEGES)
    if require_uploads:
        table_grants.update(API_UPLOAD_RUNTIME_TABLE_PRIVILEGES)
        column_grants.update(API_UPLOAD_RUNTIME_COLUMN_PRIVILEGES)
    if require_results:
        table_grants.update(API_RESULT_RUNTIME_TABLE_PRIVILEGES)
        column_grants.update(API_RESULT_RUNTIME_COLUMN_PRIVILEGES)
    if require_service_custody:
        table_grants.update(API_SERVICE_CUSTODY_RUNTIME_TABLE_PRIVILEGES)
        column_grants.update(API_SERVICE_CUSTODY_RUNTIME_COLUMN_PRIVILEGES)
    table_checks = [
        ("public." + name, privilege, privilege in granted)
        for name, granted in table_grants.items() for privilege in _TABLE_PRIVILEGES
    ]
    column_checks = [
        ("public." + table.name, column.name, privilege, privilege in table_grants[table.name]
         or column.name in column_grants.get(table.name, {}).get(privilege, ()))
        for spec in required_objects for table in spec.tables
        for column in table.columns for privilege in _COLUMN_PRIVILEGES
    ]
    table_names, table_privileges, table_expected = map(list, zip(*table_checks))
    column_tables, column_names, column_privileges, column_expected = map(list, zip(*column_checks))
    rows = connection.execute(
        """
select
  pg_catalog.has_schema_privilege('public', 'USAGE')
  and not pg_catalog.has_schema_privilege('public', 'CREATE')
  and pg_catalog.has_function_privilege('public.sqag_quote_api_startup_ready(text)', 'EXECUTE')
  and pg_catalog.has_function_privilege('public.sqag_quote_api_admission_lookup(text)', 'EXECUTE')
  and not pg_catalog.has_function_privilege('public.sqag_quote_api_startup_ready(text)', 'EXECUTE WITH GRANT OPTION')
  and not pg_catalog.has_function_privilege('public.sqag_quote_api_admission_lookup(text)', 'EXECUTE WITH GRANT OPTION')
  and not pg_catalog.has_function_privilege('public.sqag_quote_api_reject_binding_change()', 'EXECUTE')
  and not pg_catalog.has_any_column_privilege('public.sqag_schema_migrations', 'SELECT, INSERT, UPDATE, REFERENCES')
  and not exists (
    select 1 from pg_catalog.pg_class c
    join pg_catalog.pg_namespace n on n.oid = c.relnamespace
    where n.nspname = 'public' and c.relname = any(?)
      and (c.relrowsecurity or c.relforcerowsecurity)
  )
  and not exists (
    select 1 from rows from (
      pg_catalog.unnest(?::text[]), pg_catalog.unnest(?::text[]), pg_catalog.unnest(?::boolean[])
    ) as p(relation, privilege, allowed)
    where pg_catalog.has_table_privilege(p.relation, p.privilege) is distinct from p.allowed
       or pg_catalog.has_table_privilege(p.relation, p.privilege || ' WITH GRANT OPTION') is distinct from false
  )
  and not exists (
    select 1 from rows from (
      pg_catalog.unnest(?::text[]), pg_catalog.unnest(?::text[]),
      pg_catalog.unnest(?::text[]), pg_catalog.unnest(?::boolean[])
    ) as p(relation, column_name, privilege, allowed)
    where pg_catalog.has_column_privilege(p.relation, p.column_name, p.privilege) is distinct from p.allowed
       or pg_catalog.has_column_privilege(p.relation, p.column_name, p.privilege || ' WITH GRANT OPTION') is distinct from false
  ) as ready
""",
        (list(table_grants), table_names, table_privileges, table_expected,
         column_tables, column_names, column_privileges, column_expected),
    ).fetchall()
    return _one_true(rows)


def verify_quote_api_readiness(connection, migrations_dir, *, require_uploads=False, require_results=False,
                               require_service_custody=False):
    """Check the bounded runtime snapshot without reading ledger or business rows directly."""
    manifest = migrations.migration_manifest(migrations_dir)
    checks = {migrations.QUOTE_SERVICE_MIGRATION_ID: _PROOF_NAME}
    required = _REQUIRED_OBJECTS
    require_results = require_results or require_service_custody
    require_uploads = require_uploads or require_results
    if require_uploads:
        checks[migrations.QUOTE_API_UPLOADS_MIGRATION_ID] = migrations.QUOTE_API_UPLOADS_ROUTINE
        required += tuple(spec for spec in migrations.MIGRATION_OBJECTS
                          if spec.migration_id == migrations.QUOTE_API_UPLOADS_MIGRATION_ID)
    if require_results:
        checks[migrations.QUOTE_API_RESULTS_MIGRATION_ID] = migrations.QUOTE_API_RESULTS_ROUTINE
        required += tuple(spec for spec in migrations.MIGRATION_OBJECTS
                          if spec.migration_id == migrations.QUOTE_API_RESULTS_MIGRATION_ID)
    if require_service_custody:
        checks[migrations.QUOTE_API_SERVICE_CUSTODY_MIGRATION_ID] = migrations.QUOTE_API_SERVICE_CUSTODY_ROUTINE
        required += tuple(spec for spec in migrations.MIGRATION_OBJECTS
                          if spec.migration_id in {migrations.QUOTE_API_SERVICE_CUSTODY_MIGRATION_ID,
                                                   migrations.QUOTE_API_RECORD_GUARDS_MIGRATION_ID})
    if not _required_catalog_matches(connection, manifest, required, checks.values()) or not _runtime_privileges_match(
            connection, required, require_uploads=require_uploads, require_results=require_results,
            require_service_custody=require_service_custody):
        return False
    for item in manifest:
        if item.migration_id not in checks:
            continue
        routine = checks[item.migration_id]
        rows = connection.execute(f"select public.{routine}(cast(? as text)) as ready",
                                  (item.checksum_sha256,)).fetchall()
        if not _one_true(rows):
            return False
    return True
