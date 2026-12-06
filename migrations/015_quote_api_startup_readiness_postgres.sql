-- Migration 014 has ledger sequence 13. Expose only a proof of that fixed row.
create function public.sqag_quote_api_startup_ready(text)
returns boolean
language sql
stable
security definer
set search_path to pg_catalog, pg_temp
as $readiness$
  select exists (
    select 1
    from public.sqag_schema_migrations
    where sequence_no = 13
      and migration_id collate pg_catalog."C" = '014_quote_service_postgres.sql'
      and checksum_sha256::text collate pg_catalog."C" = $1
  );
$readiness$;

revoke all privileges on function public.sqag_quote_api_startup_ready(text)
  from public, sqag_runtime, sqag_maintenance;
grant execute on function public.sqag_quote_api_startup_ready(text) to sqag_runtime;
