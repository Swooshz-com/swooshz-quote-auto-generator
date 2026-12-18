-- What the Quotation API clean-up (scripts/clean_up_quote_api.py) needs as sqag_maintenance (#306 E5).
-- Grants only: no table, column, function or row changes, and the runtime role gains nothing.

-- Service events and provider send records past their 90 days.
grant delete on table public.sqag_quote_api_events, public.sqag_quote_api_spend_attempts to sqag_maintenance;

-- Whether a request is past its deadlines and still has a job to run. Ids, states and times only:
-- the client's notes, details, basis, prices and result stay unreadable to this role.
grant select (workspace_id, request_id, uploads_expire_at, expires_at) on table public.sqag_quote_requests to sqag_maintenance;
grant select (workspace_id, job_id, request_id, state) on table public.sqag_quote_jobs to sqag_maintenance;

-- The client's own file name goes when its file does.
grant update (display_name) on table public.sqag_quote_upload_files to sqag_maintenance;
