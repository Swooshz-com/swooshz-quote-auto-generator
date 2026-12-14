-- Quotation API service custody (#306 slice E4): SQLite synthetic-fixture twin only.
-- The checks approximate the PostgreSQL grammars; the service validates every value first.
create table sqag_quote_job_authority (
  workspace_id text not null,
  job_id text not null,
  tenant_id text not null check (length(tenant_id) between 1 and 128),
  caller_id text not null check (length(caller_id) between 1 and 128),
  operation text not null check (operation in ('create','draft','price','export')),
  authority_revision text not null check (authority_revision glob 't[1-9]*:c[1-9]*' and length(authority_revision) <= 41),
  settings_digest text not null check (length(settings_digest) = 64 and settings_digest not glob '*[^0-9a-f]*'),
  created_at integer not null check (created_at between 0 and 253402300799),
  primary key (workspace_id, job_id),
  foreign key (workspace_id, job_id) references sqag_quote_jobs (workspace_id, job_id) on update restrict on delete cascade
);

create table sqag_quote_api_spend_attempts (
  workspace_id text not null,
  job_id text not null,
  ordinal integer not null check (ordinal between 1 and 18),
  request_id text not null check (length(request_id) between 1 and 128),
  tenant_id text not null check (length(tenant_id) between 1 and 128),
  generation integer not null check (generation between 1 and 3),
  operation text not null check (length(operation) between 1 and 64 and operation not glob '*[^a-z0-9_]*'),
  model text not null check (length(model) between 1 and 128),
  state text not null default 'reserved' check (state in ('reserved','settled','uncertain')),
  outcome text check (outcome in ('answered','no_answer')),
  cost_usd text check (length(cost_usd) between 1 and 22 and cost_usd not glob '*[^0-9.]*'),
  input_tokens integer check (input_tokens between 0 and 1000000000000),
  output_tokens integer check (output_tokens between 0 and 1000000000000),
  reserved_at integer not null check (reserved_at between 0 and 253402300799),
  settled_at integer check (settled_at between 0 and 253402300799 and settled_at >= reserved_at),
  primary key (workspace_id, job_id, ordinal),
  foreign key (workspace_id, job_id) references sqag_quote_jobs (workspace_id, job_id) on update restrict on delete restrict,
  check (state <> 'reserved' or (outcome is null and settled_at is null)),
  check (state <> 'settled' or (outcome = 'answered' and settled_at is not null)),
  check (state <> 'uncertain' or outcome is null or outcome = 'no_answer'),
  check (outcome is null or settled_at is not null),
  check ((cost_usd is null and input_tokens is null and output_tokens is null) or outcome = 'answered')
);

create table sqag_quote_api_events (
  event_id text not null check (length(event_id) = 32 and event_id not glob '*[^0-9a-f]*'),
  occurred_at integer not null check (occurred_at between 0 and 253402300799),
  kind text not null check (kind in ('quota.charged','job.claimed','authority.refused','spend.reserved',
                                     'spend.settled','spend.uncertain','job.ended')),
  outcome text not null check (outcome in ('charged','claimed','reserved','answered','no_answer','completed')
                               or (length(outcome) between 1 and 40 and outcome not glob '*[^A-Z_]*')),
  workspace_id text not null check (length(workspace_id) between 1 and 128),
  tenant_id text check (length(tenant_id) between 1 and 128),
  caller_id text check (length(caller_id) between 1 and 128),
  request_id text check (length(request_id) between 1 and 128),
  job_id text check (length(job_id) between 1 and 128),
  attempt_ordinal integer check (attempt_ordinal between 1 and 18),
  operation text check (length(operation) between 1 and 64),
  primary key (event_id)
);
