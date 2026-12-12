-- Dormant private staged result custody. Only the explicit migrator applies this migration.
create table public.sqag_quote_result_attempts (
  workspace_id text not null,
  attempt_id text not null check (attempt_id ~ '^[0-9a-f]{32}$'),
  request_id text not null,
  job_id text not null,
  tenant_id text not null,
  auth_mode text not null check (auth_mode = 'service'),
  owner_subject text not null,
  caller_id text not null,
  policy text not null check (policy in ('straight_through','confirm_first')),
  basis_revision bigint not null check (basis_revision between 1 and 9223372036854775806),
  priced_revision bigint not null check (priced_revision = basis_revision),
  authority_revision text not null,
  claim_token text not null check (length(claim_token) between 1 and 128),
  claim_generation integer not null check (claim_generation between 1 and 3),
  priced_digest text not null check (priced_digest ~ '^[0-9a-f]{64}$'),
  source_attempt_id text not null,
  source_versions text not null check (length(source_versions) between 2 and 512),
  reference_id text not null,
  profile_id text not null,
  tax_rate text,
  render_provenance text check (length(render_provenance) <= 1024),
  formats text not null check (formats in ('["xlsx"]','["pdf"]','["xlsx","pdf"]')),
  backend_id text not null check (length(backend_id) between 1 and 128),
  staged_at bigint not null,
  lease_until bigint not null check (lease_until > staged_at),
  committed_at bigint,
  abandoned_at bigint,
  primary key (workspace_id, attempt_id),
  foreign key (workspace_id, request_id) references public.sqag_quote_requests (workspace_id, request_id) on update restrict on delete restrict,
  foreign key (workspace_id, job_id) references public.sqag_quote_jobs (workspace_id, job_id) on update restrict on delete restrict,
  foreign key (workspace_id, source_attempt_id) references public.sqag_quote_upload_attempts (workspace_id, attempt_id) on update restrict on delete restrict,
  check (committed_at is null or abandoned_at is null),
  check (committed_at >= staged_at and committed_at < lease_until),
  check (abandoned_at >= staged_at)
);
create unique index sqag_quote_result_staged_request_uidx on public.sqag_quote_result_attempts (workspace_id, request_id, basis_revision)
  where committed_at is null and abandoned_at is null;
create unique index sqag_quote_result_committed_request_uidx on public.sqag_quote_result_attempts (workspace_id, request_id, basis_revision)
  where committed_at is not null;

create table public.sqag_quote_result_files (
  workspace_id text not null,
  attempt_id text not null,
  kind text not null check (kind in ('xlsx','pdf')),
  version_id text not null unique check (version_id ~ '^[0-9a-f]{32}$'),
  filename text not null check (length(filename) between 1 and 255),
  media_type text not null,
  size_bytes integer not null check (size_bytes between 1 and 50331648),
  checksum_sha256 text not null check (checksum_sha256 ~ '^[0-9a-f]{64}$'),
  storage_key text not null unique,
  write_state text not null default 'reserved' check (write_state in ('reserved','writing','verified')),
  primary key (workspace_id, attempt_id, kind),
  foreign key (workspace_id, attempt_id) references public.sqag_quote_result_attempts (workspace_id, attempt_id) on update restrict on delete restrict
);

create table public.sqag_quote_result_cleanup (
  version_id text primary key references public.sqag_quote_result_files (version_id) on update restrict on delete restrict,
  hold_state text not null check (hold_state in ('clear','held')),
  phase text not null default 'idle' check (phase in ('idle','claimed','deleting','reconciled')),
  delete_token text check (delete_token ~ '^[0-9a-f]{32}$'),
  writer_quiesced integer not null default 0 check (writer_quiesced in (0,1)),
  check ((phase in ('claimed','deleting')) = (delete_token is not null))
);

-- Expose only a proof of the fixed migration 017 ledger row, never ledger access.
create function public.sqag_quote_api_results_ready(text)
returns boolean language sql stable security definer
set search_path to pg_catalog, pg_temp
as $results$
  select exists (
    select 1 from public.sqag_schema_migrations
    where sequence_no = 16
      and migration_id collate pg_catalog."C" = '017_quote_api_staged_results_postgres.sql'
      and checksum_sha256::text collate pg_catalog."C" = $1
  );
$results$;

-- Serialise final result access with suspension without granting workspace writes.
create function public.sqag_quote_api_lock_active_workspace(text)
returns boolean language sql volatile security definer
set search_path to pg_catalog, pg_temp
as $workspace$
  select exists (
    select 1 from public.sqag_quote_workspaces
    where workspace_id = $1 and state = 'active' and sandbox = 1
    for share
  );
$workspace$;

revoke all privileges on table public.sqag_quote_result_attempts, public.sqag_quote_result_files, public.sqag_quote_result_cleanup from public, sqag_runtime, sqag_maintenance;
grant select, insert on table public.sqag_quote_result_attempts, public.sqag_quote_result_files to sqag_runtime;
grant update (abandoned_at, committed_at, render_provenance) on table public.sqag_quote_result_attempts to sqag_runtime;
grant update (write_state) on table public.sqag_quote_result_files to sqag_runtime;
grant select on table public.sqag_quote_result_attempts, public.sqag_quote_result_files to sqag_maintenance;
grant update (abandoned_at) on table public.sqag_quote_result_attempts to sqag_maintenance;
grant select, insert, update on table public.sqag_quote_result_cleanup to sqag_maintenance;
revoke all privileges on function public.sqag_quote_api_results_ready(text) from public, sqag_runtime, sqag_maintenance;
grant execute on function public.sqag_quote_api_results_ready(text) to sqag_runtime;
revoke all privileges on function public.sqag_quote_api_lock_active_workspace(text) from public, sqag_runtime, sqag_maintenance;
grant execute on function public.sqag_quote_api_lock_active_workspace(text) to sqag_runtime;
