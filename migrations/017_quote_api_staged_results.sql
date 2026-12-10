-- SQLite schema fixture for staged private result custody.
create table sqag_quote_result_attempts (
  workspace_id text not null,
  attempt_id text not null check (length(attempt_id) = 32 and attempt_id not glob '*[^0-9a-f]*'),
  request_id text not null,
  job_id text not null,
  tenant_id text not null,
  auth_mode text not null check (auth_mode = 'service'),
  owner_subject text not null,
  caller_id text not null,
  policy text not null check (policy in ('straight_through','confirm_first')),
  basis_revision integer not null check (basis_revision between 1 and 9223372036854775806),
  priced_revision integer not null check (priced_revision = basis_revision),
  authority_revision text not null,
  claim_token text not null check (length(claim_token) between 1 and 128),
  claim_generation integer not null check (claim_generation between 1 and 3),
  priced_digest text not null check (length(priced_digest) = 64 and priced_digest not glob '*[^0-9a-f]*'),
  source_attempt_id text not null,
  source_versions text not null check (length(source_versions) between 2 and 512),
  reference_id text not null,
  profile_id text not null,
  tax_rate text,
  render_provenance text check (length(render_provenance) <= 1024),
  formats text not null check (formats in ('["xlsx"]','["pdf"]','["xlsx","pdf"]')),
  backend_id text not null check (length(backend_id) between 1 and 128),
  staged_at integer not null,
  lease_until integer not null check (lease_until > staged_at),
  committed_at integer,
  abandoned_at integer,
  primary key (workspace_id, attempt_id),
  foreign key (workspace_id, request_id) references sqag_quote_requests (workspace_id, request_id) on update restrict on delete restrict,
  foreign key (workspace_id, job_id) references sqag_quote_jobs (workspace_id, job_id) on update restrict on delete restrict,
  foreign key (workspace_id, source_attempt_id) references sqag_quote_upload_attempts (workspace_id, attempt_id) on update restrict on delete restrict,
  check (committed_at is null or abandoned_at is null),
  check (committed_at >= staged_at and committed_at < lease_until),
  check (abandoned_at >= staged_at)
);
create unique index sqag_quote_result_staged_request_uidx on sqag_quote_result_attempts (workspace_id, request_id, basis_revision)
  where committed_at is null and abandoned_at is null;
create unique index sqag_quote_result_committed_request_uidx on sqag_quote_result_attempts (workspace_id, request_id, basis_revision)
  where committed_at is not null;
create table sqag_quote_result_files (
  workspace_id text not null,
  attempt_id text not null,
  kind text not null check (kind in ('xlsx','pdf')),
  version_id text not null unique check (length(version_id) = 32 and version_id not glob '*[^0-9a-f]*'),
  filename text not null check (length(filename) between 1 and 255),
  media_type text not null,
  size_bytes integer not null check (size_bytes between 1 and 50331648),
  checksum_sha256 text not null check (length(checksum_sha256) = 64 and checksum_sha256 not glob '*[^0-9a-f]*'),
  storage_key text not null unique,
  write_state text not null default 'reserved' check (write_state in ('reserved','writing','verified')),
  primary key (workspace_id, attempt_id, kind),
  foreign key (workspace_id, attempt_id) references sqag_quote_result_attempts (workspace_id, attempt_id) on update restrict on delete restrict
);
create table sqag_quote_result_cleanup (
  version_id text primary key references sqag_quote_result_files (version_id) on update restrict on delete restrict,
  hold_state text not null check (hold_state in ('clear','held')),
  phase text not null default 'idle' check (phase in ('idle','claimed','deleting','reconciled')),
  delete_token text check (length(delete_token) = 32 and delete_token not glob '*[^0-9a-f]*'),
  writer_quiesced integer not null default 0 check (writer_quiesced in (0,1)),
  check ((phase in ('claimed','deleting')) = (delete_token is not null))
);
