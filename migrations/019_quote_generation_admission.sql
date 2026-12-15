create table if not exists sqag_quote_generation_admissions (
  workspace_id text not null,
  session_id text not null,
  admission_seq integer not null,
  active_run_id text not null,
  draft_version text not null,
  admitted_at text not null,
  primary key (workspace_id, session_id),
  foreign key (workspace_id, session_id) references sqag_quote_sessions (workspace_id, session_id) on delete cascade
);
