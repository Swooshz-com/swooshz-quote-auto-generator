-- Quotation API service custody (#306 slice E4). Only the explicit migrator applies this migration.
-- Three new tables; no existing table changes. The runtime role cannot delete any of them or
-- change an event.

-- The authority each service job was admitted under, written with the job.
create table public.sqag_quote_job_authority (
  workspace_id text not null,
  job_id text not null,
  tenant_id text not null check (tenant_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
  caller_id text not null check (caller_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
  operation text not null check (operation in ('create','draft','price','export')),
  authority_revision text not null check (authority_revision ~ '^t[1-9][0-9]{0,18}:c[1-9][0-9]{0,18}$'),
  settings_digest text not null check (settings_digest ~ '^[0-9a-f]{64}$'),
  created_at bigint not null check (created_at between 0 and 253402300799),
  primary key (workspace_id, job_id),
  foreign key (workspace_id, job_id) references public.sqag_quote_jobs (workspace_id, job_id) on update restrict on delete cascade
);

-- One row per provider send of a service job, reserved before the send and settled after it.
create table public.sqag_quote_api_spend_attempts (
  workspace_id text not null,
  job_id text not null,
  ordinal integer not null check (ordinal between 1 and 18),
  request_id text not null check (request_id ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$'),
  tenant_id text not null check (tenant_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
  generation integer not null check (generation between 1 and 3),
  operation text not null check (operation ~ '^[a-z][a-z0-9_]{0,63}$'),
  model text not null check (model ~ '^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$'),
  state text not null default 'reserved' check (state in ('reserved','settled','uncertain')),
  outcome text check (outcome in ('answered','no_answer')),
  cost_usd text check (cost_usd ~ '^(0|[1-9][0-9]{0,8})([.][0-9]{1,12}){0,1}$'),
  input_tokens bigint check (input_tokens between 0 and 1000000000000),
  output_tokens bigint check (output_tokens between 0 and 1000000000000),
  reserved_at bigint not null check (reserved_at between 0 and 253402300799),
  settled_at bigint check (settled_at between 0 and 253402300799 and settled_at >= reserved_at),
  primary key (workspace_id, job_id, ordinal),
  foreign key (workspace_id, job_id) references public.sqag_quote_jobs (workspace_id, job_id) on update restrict on delete restrict,
  check (state <> 'reserved' or (outcome is null and settled_at is null)),
  check (state <> 'settled' or (outcome = 'answered' and settled_at is not null)),
  check (state <> 'uncertain' or outcome is null or outcome = 'no_answer'),
  check (outcome is null or settled_at is not null),
  check ((cost_usd is null and input_tokens is null and output_tokens is null) or outcome = 'answered')
);

-- Content-free service events: ids, closed kinds, outcome codes and ordinals only. Append-only.
create table public.sqag_quote_api_events (
  event_id text not null check (event_id ~ '^[0-9a-f]{32}$'),
  occurred_at bigint not null check (occurred_at between 0 and 253402300799),
  kind text not null check (kind in ('quota.charged','job.claimed','authority.refused','spend.reserved',
                                     'spend.settled','spend.uncertain','job.ended')),
  outcome text not null check (outcome in ('charged','claimed','reserved','answered','no_answer','completed')
                               or outcome ~ '^[A-Z][A-Z_]{0,39}$'),
  workspace_id text not null check (workspace_id ~ '^[A-Za-z0-9_-]{1,128}$'),
  tenant_id text check (tenant_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
  caller_id text check (caller_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
  request_id text check (request_id ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$'),
  job_id text check (job_id ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$'),
  attempt_ordinal integer check (attempt_ordinal between 1 and 18),
  operation text check (operation ~ '^[a-z][a-z0-9_]{0,63}$'),
  primary key (event_id)
);

-- Expose only a proof of the fixed migration 018 ledger row, never ledger access.
create function public.sqag_quote_api_service_custody_ready(text)
returns boolean language sql stable security definer
set search_path to pg_catalog, pg_temp
as $custody$
  select exists (
    select 1 from public.sqag_schema_migrations
    where sequence_no = 17
      and migration_id collate pg_catalog."C" = '018_quote_api_service_custody_postgres.sql'
      and checksum_sha256::text collate pg_catalog."C" = $1
  );
$custody$;

revoke all privileges on table public.sqag_quote_job_authority, public.sqag_quote_api_spend_attempts, public.sqag_quote_api_events from public, sqag_runtime, sqag_maintenance;
grant select, insert on table public.sqag_quote_job_authority, public.sqag_quote_api_spend_attempts to sqag_runtime;
grant update (state, outcome, cost_usd, input_tokens, output_tokens, settled_at) on table public.sqag_quote_api_spend_attempts to sqag_runtime;
grant insert on table public.sqag_quote_api_events to sqag_runtime;
grant select on table public.sqag_quote_job_authority, public.sqag_quote_api_spend_attempts, public.sqag_quote_api_events to sqag_maintenance;
revoke all privileges on function public.sqag_quote_api_service_custody_ready(text) from public, sqag_runtime, sqag_maintenance;
grant execute on function public.sqag_quote_api_service_custody_ready(text) to sqag_runtime;
