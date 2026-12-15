-- Private input custody. Only the explicit migrator applies this migration.
create table public.sqag_quote_upload_attempts (
  workspace_id text not null,
  attempt_id text not null,
  candidate_request_id text not null,
  tenant_id text not null,
  auth_mode text not null check (auth_mode = 'service'),
  owner_subject text not null,
  caller_id text not null,
  scope_digest text not null check (scope_digest ~ '^[0-9a-f]{64}$'),
  body_digest text not null check (body_digest ~ '^[0-9a-f]{64}$'),
  backend_id text not null,
  staged_at bigint not null,
  lease_until bigint not null check (lease_until > staged_at),
  retain_until bigint not null check (retain_until > lease_until),
  abandoned_at bigint,
  attached_request_id text,
  primary key (workspace_id, attempt_id),
  unique (workspace_id, attached_request_id),
  foreign key (workspace_id, attached_request_id) references public.sqag_quote_requests (workspace_id, request_id) on update restrict on delete restrict,
  check (attached_request_id is null or attached_request_id = candidate_request_id),
  check (attached_request_id is null or abandoned_at is null)
);
create unique index sqag_quote_upload_current_uidx on public.sqag_quote_upload_attempts (workspace_id, scope_digest)
  where attached_request_id is null and abandoned_at is null;

create table public.sqag_quote_upload_files (
  workspace_id text not null,
  attempt_id text not null,
  slot integer not null check (slot between 0 and 8),
  version_id text not null unique,
  display_name text not null check (length(display_name) >= 1 and length(display_name) <= 255),
  media_type text not null,
  size_bytes integer not null check (size_bytes between 1 and 67108864),
  checksum_sha256 text not null check (checksum_sha256 ~ '^[0-9a-f]{64}$'),
  storage_key text not null unique,
  write_state text not null default 'reserved' check (write_state in ('reserved','writing','written')),
  primary key (workspace_id, attempt_id, slot),
  foreign key (workspace_id, attempt_id) references public.sqag_quote_upload_attempts (workspace_id, attempt_id) on update restrict on delete restrict
);

create table public.sqag_quote_upload_cleanup (
  version_id text primary key references public.sqag_quote_upload_files (version_id) on update restrict on delete restrict,
  hold_state text not null check (hold_state in ('clear','held')),
  phase text not null default 'idle' check (phase in ('idle','claimed','deleting','reconciled')),
  delete_token text,
  check ((phase in ('claimed','deleting')) = (delete_token is not null))
);

-- Expose only a proof of the fixed migration 016 ledger row, never ledger access.
create function public.sqag_quote_api_uploads_ready(text)
returns boolean
language sql
stable
security definer
set search_path to pg_catalog, pg_temp
as $uploads$
  select exists (
    select 1
    from public.sqag_schema_migrations
    where sequence_no = 15
      and migration_id collate pg_catalog."C" = '016_quote_api_private_uploads_postgres.sql'
      and checksum_sha256::text collate pg_catalog."C" = $1
  );
$uploads$;

revoke all privileges on table public.sqag_quote_upload_attempts, public.sqag_quote_upload_files, public.sqag_quote_upload_cleanup from public, sqag_runtime, sqag_maintenance;
grant select, insert on table public.sqag_quote_upload_attempts, public.sqag_quote_upload_files to sqag_runtime;
grant update (abandoned_at, attached_request_id) on table public.sqag_quote_upload_attempts to sqag_runtime;
grant update (write_state) on table public.sqag_quote_upload_files to sqag_runtime;
grant select on table public.sqag_quote_upload_attempts, public.sqag_quote_upload_files to sqag_maintenance;
grant update (abandoned_at) on table public.sqag_quote_upload_attempts to sqag_maintenance;
grant select, insert, update on table public.sqag_quote_upload_cleanup to sqag_maintenance;
revoke all privileges on function public.sqag_quote_api_uploads_ready(text) from public, sqag_runtime, sqag_maintenance;
grant execute on function public.sqag_quote_api_uploads_ready(text) to sqag_runtime;
