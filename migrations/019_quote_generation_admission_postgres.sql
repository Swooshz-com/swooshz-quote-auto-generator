create table public.sqag_quote_generation_admissions (
  workspace_id text not null,
  session_id text not null,
  admission_seq bigint not null,
  active_run_id text not null,
  draft_version text not null,
  admitted_at text not null,
  primary key (workspace_id, session_id),
  foreign key (workspace_id, session_id) references public.sqag_quote_sessions (workspace_id, session_id) on delete cascade
);
revoke all privileges on table public.sqag_quote_generation_admissions from public, sqag_runtime, sqag_maintenance;
grant select, insert, update on table public.sqag_quote_generation_admissions to sqag_runtime;
