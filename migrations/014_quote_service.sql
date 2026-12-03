-- Synthetic fixture only. Never included in runtime SQLite migrations. Load after 012's fixture.
pragma foreign_keys = on;
create table if not exists sqag_quote_workspaces (
  workspace_id text not null check (length(workspace_id) between 1 and 128 and workspace_id not glob '*[^A-Za-z0-9_-]*') check (typeof(workspace_id) = 'text'),
  state text not null default 'active' check (state in ('active','suspended','closed')),
  sandbox integer not null default 0 check (sandbox in (0,1)) check (typeof(sandbox) = 'integer'),
  revision integer not null default 1 check (revision between 1 and 9223372036854775806) check (typeof(revision) = 'integer'),
  updated_at integer not null check (updated_at between 0 and 253402300799) check (typeof(updated_at) = 'integer'),
  primary key (workspace_id)
);
create table if not exists sqag_quote_api_caller_grants (
  tenant_id text not null,
  caller_id text not null,
  scopes text not null check (scopes in ('quote.read','quote.write','quote.read quote.write')),
  caller_policy text not null check (caller_policy in ('confirm_first','straight_through')),
  primary key (tenant_id, caller_id),
  foreign key (tenant_id, caller_id) references sqag_quote_api_callers (tenant_id, caller_id) on update restrict on delete restrict
);
create table if not exists sqag_quote_requests (
  workspace_id text not null check (length(workspace_id) between 1 and 128 and workspace_id not glob '*[^A-Za-z0-9_-]*'),
  request_id text not null check (length(request_id) between 1 and 128 and substr(request_id,1,1) glob '[A-Za-z0-9]' and request_id not glob '*[^A-Za-z0-9_-]*'),
  auth_mode text not null check (auth_mode in ('staff','service')),
  tenant_id text not null check (length(tenant_id) between 1 and 512),
  owner_subject text not null check (length(owner_subject) between 1 and 512),
  caller_id text not null check (length(caller_id) between 1 and 512),
  caller_policy text not null check (caller_policy in ('confirm_first','straight_through')),
  state text not null check (state in ('drafting','awaiting_confirmation','pricing','generating','completed','needs_input','failed','expired')),
  state_revision integer not null default 1 check (state_revision between 1 and 9223372036854775806) check (typeof(state_revision) = 'integer'),
  basis_revision integer not null default 1 check (basis_revision between 1 and 9223372036854775806) check (typeof(basis_revision) = 'integer'),
  confirmed_basis_revision integer check (confirmed_basis_revision = basis_revision),
  priced_basis_revision integer check (priced_basis_revision = basis_revision),
  active_job_id text check (length(active_job_id) between 1 and 128 and substr(active_job_id,1,1) glob '[A-Za-z0-9]' and active_job_id not glob '*[^A-Za-z0-9_-]*'),
  authority_revision text not null check (length(authority_revision) between 1 and 512),
  pricing_reference_id text not null check (length(pricing_reference_id) between 1 and 128 and pricing_reference_id not glob '*[^A-Za-z0-9_-]*'),
  profile_id text not null check (length(profile_id) between 1 and 128 and profile_id not glob '*[^A-Za-z0-9_-]*'),
  tax_rate text check (tax_rate in ('0','1') or (tax_rate glob '0.*' and length(tax_rate) between 3 and 8 and substr(tax_rate,3) not glob '*[^0-9]*' and substr(tax_rate,-1) <> '0')),
  inputs_json text not null check (length(cast(inputs_json as blob)) between 2 and 65536),
  notes text check (length(cast(notes as blob)) between 1 and 16384),
  client_reference text check (length(client_reference) between 1 and 128),
  basis_json text check (length(cast(basis_json as blob)) between 2 and 8388608),
  priced_json text check (length(cast(priced_json as blob)) between 2 and 8388608),
  result_json text check (length(cast(result_json as blob)) between 2 and 8388608),
  created_at integer not null check (created_at between 0 and 253402300799) check (typeof(created_at) = 'integer'),
  uploads_expire_at integer not null check (uploads_expire_at between 1 and 253402300799 and uploads_expire_at > created_at),
  expires_at integer not null check (expires_at between 1 and 253402300799 and expires_at >= uploads_expire_at),
  updated_at integer not null check (updated_at between 0 and 253402300799 and updated_at >= created_at),
  primary key (workspace_id, request_id),
  check ((active_job_id is not null) = (state in ('drafting','pricing','generating'))),
  check (state <> 'awaiting_confirmation' or caller_policy = 'confirm_first'),
  check (state <> 'completed' or result_json is not null),
  check (priced_basis_revision is null or caller_policy = 'straight_through' or confirmed_basis_revision is not null)
);
create table if not exists sqag_quote_jobs (
  workspace_id text not null,
  job_id text not null check (length(job_id) between 1 and 128 and substr(job_id,1,1) glob '[A-Za-z0-9]' and job_id not glob '*[^A-Za-z0-9_-]*'),
  request_id text not null,
  kind text not null check (kind in ('draft','price','export','straight_through')),
  basis_revision integer not null check (basis_revision between 1 and 9223372036854775806) check (typeof(basis_revision) = 'integer'),
  state text not null default 'queued' check (state in ('queued','running','completed','failed')),
  active integer not null default 1 check (active in (0,1)),
  formats text check (formats in ('xlsx','pdf','xlsx pdf')),
  attempts integer not null default 0 check (attempts between 0 and 3),
  lease_token text check (length(lease_token) = 32 and lease_token not glob '*[^0-9a-f]*'),
  lease_expires_at integer check (lease_expires_at between 1 and 253402300799),
  paid_step text check (paid_step = 'draft'),
  error_code text check (length(error_code) between 1 and 40 and substr(error_code,1,1) glob '[A-Z]' and error_code not glob '*[^A-Z_]*'),
  created_at integer not null check (created_at between 0 and 253402300799),
  updated_at integer not null check (updated_at between 0 and 253402300799 and updated_at >= created_at),
  primary key (workspace_id, job_id),
  foreign key (workspace_id, request_id) references sqag_quote_requests (workspace_id, request_id) on update restrict on delete cascade,
  check ((active = 1) = (state in ('queued','running'))),
  check ((state = 'running') = (lease_token is not null)),
  check ((lease_token is null) = (lease_expires_at is null)),
  check ((state = 'failed') = (error_code is not null)),
  check ((formats is not null) = (kind in ('export','straight_through')))
);
create table if not exists sqag_quote_receipts (
  workspace_id text not null,
  tenant_id text not null,
  auth_mode text not null check (auth_mode in ('staff','service')),
  owner_subject text not null,
  caller_id text not null,
  method text not null check (method = 'POST'),
  resource_path text not null check (length(resource_path) between 1 and 512),
  idempotency_key text not null check (length(idempotency_key) between 1 and 128 and substr(idempotency_key,1,1) glob '[A-Za-z0-9]' and idempotency_key not glob '*[^A-Za-z0-9._-]*'),
  body_digest text not null check (length(body_digest) = 64 and body_digest not glob '*[^0-9a-f]*'),
  operation text not null check (operation in ('create','draft','price','export')),
  request_id text not null,
  job_id text not null,
  authority_revision text not null check (length(authority_revision) between 1 and 512),
  created_at integer not null check (created_at between 0 and 253402300799),
  expires_at integer not null check (expires_at between 1 and 253402300799 and expires_at > created_at),
  primary key (workspace_id, tenant_id, auth_mode, owner_subject, caller_id, method, resource_path, idempotency_key),
  foreign key (workspace_id, request_id) references sqag_quote_requests (workspace_id, request_id) on update restrict on delete cascade,
  foreign key (workspace_id, job_id) references sqag_quote_jobs (workspace_id, job_id) on update restrict on delete cascade
);
create unique index if not exists sqag_quote_jobs_active_uidx on sqag_quote_jobs (workspace_id, request_id) where active = 1;
create index if not exists sqag_quote_jobs_claim_idx on sqag_quote_jobs (state, created_at);
create index if not exists sqag_quote_requests_expiry_idx on sqag_quote_requests (expires_at);
