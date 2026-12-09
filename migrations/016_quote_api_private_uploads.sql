-- Private input custody. Only the explicit migrator applies this migration.
create table sqag_quote_upload_attempts (
  workspace_id text not null,
  attempt_id text not null,
  candidate_request_id text not null,
  tenant_id text not null,
  auth_mode text not null check (auth_mode = 'service'),
  owner_subject text not null,
  caller_id text not null,
  scope_digest text not null check (length(scope_digest) = 64 and scope_digest not glob '*[^0-9a-f]*'),
  body_digest text not null check (length(body_digest) = 64 and body_digest not glob '*[^0-9a-f]*'),
  backend_id text not null,
  staged_at integer not null,
  lease_until integer not null check (lease_until > staged_at),
  retain_until integer not null check (retain_until > lease_until),
  abandoned_at integer,
  attached_request_id text,
  primary key (workspace_id, attempt_id),
  unique (workspace_id, attached_request_id),
  foreign key (workspace_id, attached_request_id) references sqag_quote_requests (workspace_id, request_id) on update restrict on delete restrict,
  check (attached_request_id is null or attached_request_id = candidate_request_id),
  check (attached_request_id is null or abandoned_at is null)
);
create unique index sqag_quote_upload_current_uidx on sqag_quote_upload_attempts (workspace_id, scope_digest)
  where attached_request_id is null and abandoned_at is null;

create table sqag_quote_upload_files (
  workspace_id text not null,
  attempt_id text not null,
  slot integer not null check (slot between 0 and 8),
  version_id text not null unique,
  display_name text not null check (length(display_name) >= 1 and length(display_name) <= 255),
  media_type text not null,
  size_bytes integer not null check (size_bytes between 1 and 67108864),
  checksum_sha256 text not null check (length(checksum_sha256) = 64 and checksum_sha256 not glob '*[^0-9a-f]*'),
  storage_key text not null unique,
  write_state text not null default 'reserved' check (write_state in ('reserved','writing','written')),
  primary key (workspace_id, attempt_id, slot),
  foreign key (workspace_id, attempt_id) references sqag_quote_upload_attempts (workspace_id, attempt_id) on update restrict on delete restrict
);

create table sqag_quote_upload_cleanup (
  version_id text primary key references sqag_quote_upload_files (version_id) on update restrict on delete restrict,
  hold_state text not null check (hold_state in ('clear','held')),
  phase text not null default 'idle' check (phase in ('idle','claimed','deleting','reconciled')),
  delete_token text,
  check ((phase in ('claimed','deleting')) = (delete_token is not null))
);
