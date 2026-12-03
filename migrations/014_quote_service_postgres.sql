-- Explicit operator migration source; no startup application or seed data.
-- Quote service records: workspace state, caller grants (named scopes and caller policy),
-- quote requests, durable jobs with leases and idempotency receipts (#306 slice D).
create table public.sqag_quote_workspaces (
  workspace_id text not null check (workspace_id ~ '^[A-Za-z0-9_-]{1,128}$'),
  state text not null default 'active' check (state in ('active','suspended','closed')),
  sandbox integer not null default 0 check (sandbox in (0,1)),
  revision bigint not null default 1 check (revision between 1 and 9223372036854775806),
  updated_at bigint not null check (updated_at between 0 and 253402300799),
  primary key (workspace_id)
);
create table public.sqag_quote_api_caller_grants (
  tenant_id text not null,
  caller_id text not null,
  scopes text not null check (scopes in ('quote.read','quote.write','quote.read quote.write')),
  caller_policy text not null check (caller_policy in ('confirm_first','straight_through')),
  primary key (tenant_id, caller_id),
  foreign key (tenant_id, caller_id) references public.sqag_quote_api_callers (tenant_id, caller_id) on update restrict on delete restrict
);
create table public.sqag_quote_requests (
  workspace_id text not null check (workspace_id ~ '^[A-Za-z0-9_-]{1,128}$'),
  request_id text not null check (request_id ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$'),
  auth_mode text not null check (auth_mode in ('staff','service')),
  tenant_id text not null check (length(tenant_id) >= 1 and length(tenant_id) <= 512),
  owner_subject text not null check (length(owner_subject) >= 1 and length(owner_subject) <= 512),
  caller_id text not null check (length(caller_id) >= 1 and length(caller_id) <= 512),
  caller_policy text not null check (caller_policy in ('confirm_first','straight_through')),
  state text not null check (state in ('drafting','awaiting_confirmation','pricing','generating','completed','needs_input','failed','expired')),
  state_revision bigint not null default 1 check (state_revision between 1 and 9223372036854775806),
  basis_revision bigint not null default 1 check (basis_revision between 1 and 9223372036854775806),
  confirmed_basis_revision bigint check (confirmed_basis_revision = basis_revision),
  priced_basis_revision bigint check (priced_basis_revision = basis_revision),
  active_job_id text check (active_job_id ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$'),
  authority_revision text not null check (length(authority_revision) >= 1 and length(authority_revision) <= 512),
  pricing_reference_id text not null check (pricing_reference_id ~ '^[A-Za-z0-9_-]{1,128}$'),
  profile_id text not null check (profile_id ~ '^[A-Za-z0-9_-]{1,128}$'),
  tax_rate text check (tax_rate ~ '^(0|1|0\.[0-9]{0,5}[1-9])$'),
  inputs_json text not null check (octet_length(inputs_json) between 2 and 65536),
  notes text check (octet_length(notes) between 1 and 16384),
  client_reference text check (length(client_reference) >= 1 and length(client_reference) <= 128),
  basis_json text check (octet_length(basis_json) between 2 and 8388608),
  priced_json text check (octet_length(priced_json) between 2 and 8388608),
  result_json text check (octet_length(result_json) between 2 and 8388608),
  created_at bigint not null check (created_at between 0 and 253402300799),
  uploads_expire_at bigint not null check (uploads_expire_at between 1 and 253402300799 and uploads_expire_at > created_at),
  expires_at bigint not null check (expires_at between 1 and 253402300799 and expires_at >= uploads_expire_at),
  updated_at bigint not null check (updated_at between 0 and 253402300799 and updated_at >= created_at),
  primary key (workspace_id, request_id),
  check ((active_job_id is not null) = (state in ('drafting','pricing','generating'))),
  check (state <> 'awaiting_confirmation' or caller_policy = 'confirm_first'),
  check (state <> 'completed' or result_json is not null),
  check (priced_basis_revision is null or caller_policy = 'straight_through' or confirmed_basis_revision is not null)
);
create table public.sqag_quote_jobs (
  workspace_id text not null,
  job_id text not null check (job_id ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$'),
  request_id text not null,
  kind text not null check (kind in ('draft','price','export','straight_through')),
  basis_revision bigint not null check (basis_revision between 1 and 9223372036854775806),
  state text not null default 'queued' check (state in ('queued','running','completed','failed')),
  active integer not null default 1 check (active in (0,1)),
  formats text check (formats in ('xlsx','pdf','xlsx pdf')),
  attempts integer not null default 0 check (attempts between 0 and 3),
  lease_token text check (lease_token ~ '^[0-9a-f]{32}$'),
  lease_expires_at bigint check (lease_expires_at between 1 and 253402300799),
  paid_step text check (paid_step = 'draft'),
  error_code text check (error_code ~ '^[A-Z][A-Z_]{0,39}$'),
  created_at bigint not null check (created_at between 0 and 253402300799),
  updated_at bigint not null check (updated_at between 0 and 253402300799 and updated_at >= created_at),
  primary key (workspace_id, job_id),
  foreign key (workspace_id, request_id) references public.sqag_quote_requests (workspace_id, request_id) on update restrict on delete cascade,
  check ((active = 1) = (state in ('queued','running'))),
  check ((state = 'running') = (lease_token is not null)),
  check ((lease_token is null) = (lease_expires_at is null)),
  check ((state = 'failed') = (error_code is not null)),
  check ((formats is not null) = (kind in ('export','straight_through')))
);
create table public.sqag_quote_receipts (
  workspace_id text not null,
  tenant_id text not null,
  auth_mode text not null check (auth_mode in ('staff','service')),
  owner_subject text not null,
  caller_id text not null,
  method text not null check (method = 'POST'),
  resource_path text not null check (length(resource_path) >= 1 and length(resource_path) <= 512),
  idempotency_key text not null check (idempotency_key ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$'),
  body_digest text not null check (body_digest ~ '^[0-9a-f]{64}$'),
  operation text not null check (operation in ('create','draft','price','export')),
  request_id text not null,
  job_id text not null,
  authority_revision text not null check (length(authority_revision) >= 1 and length(authority_revision) <= 512),
  created_at bigint not null check (created_at between 0 and 253402300799),
  expires_at bigint not null check (expires_at between 1 and 253402300799 and expires_at > created_at),
  primary key (workspace_id, tenant_id, auth_mode, owner_subject, caller_id, method, resource_path, idempotency_key),
  foreign key (workspace_id, request_id) references public.sqag_quote_requests (workspace_id, request_id) on update restrict on delete cascade,
  foreign key (workspace_id, job_id) references public.sqag_quote_jobs (workspace_id, job_id) on update restrict on delete cascade
);
create unique index sqag_quote_jobs_active_uidx on public.sqag_quote_jobs (workspace_id, request_id) where active = 1;
create index sqag_quote_jobs_claim_idx on public.sqag_quote_jobs (state, created_at);
create index sqag_quote_requests_expiry_idx on public.sqag_quote_requests (expires_at);
revoke all privileges on table public.sqag_quote_workspaces, public.sqag_quote_api_caller_grants, public.sqag_quote_requests, public.sqag_quote_jobs, public.sqag_quote_receipts from public, sqag_runtime, sqag_maintenance;
grant select on table public.sqag_quote_workspaces, public.sqag_quote_api_caller_grants to sqag_runtime;
grant select, insert, update on table public.sqag_quote_requests, public.sqag_quote_jobs to sqag_runtime;
grant select, insert on table public.sqag_quote_receipts to sqag_runtime;
