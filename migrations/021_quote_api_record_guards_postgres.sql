-- Quotation API record guards (#306). Only the explicit migrator applies this migration.

-- Active jobs are counted from the job rows, so nothing reads or writes this counter.
-- Its check and its column grants go with it.
alter table public.sqag_quote_api_tenants drop column active_jobs;

-- Migration 020 lets sqag_maintenance delete service events and provider send records. This guard
-- holds every such delete, also one typed by hand, to the clean-up's own rules
-- (webapp/quote_api_cleanup.py): a record goes only after its 90 days, and a send record only once
-- it is no longer reserved and its job has ended. The database clock decides.
create function public.sqag_quote_api_guard_record_delete() returns trigger
language plpgsql volatile parallel unsafe security invoker
set search_path to pg_catalog, pg_temp
as $guard$
declare
  cutoff constant bigint := floor(extract(epoch from clock_timestamp()))::bigint - 90 * 86400;
begin
  if tg_table_name = 'sqag_quote_api_events' then
    if old.occurred_at < cutoff then
      return old;
    end if;
  elsif tg_table_name = 'sqag_quote_api_spend_attempts' then
    if old.reserved_at < cutoff and old.state <> 'reserved' and exists (
      select 1 from public.sqag_quote_jobs job
      where job.workspace_id = old.workspace_id and job.job_id = old.job_id
        and job.state in ('completed', 'failed')
    ) then
      return old;
    end if;
  end if;
  raise exception 'SQAG Quotation API record must be kept';
end
$guard$;
alter function public.sqag_quote_api_guard_record_delete() owner to sqag_migrator;
revoke all privileges on function public.sqag_quote_api_guard_record_delete() from public, sqag_runtime, sqag_maintenance;
create trigger sqag_quote_api_events_guard_delete before delete
  on public.sqag_quote_api_events for each row execute function public.sqag_quote_api_guard_record_delete();
create trigger sqag_quote_api_spend_attempts_guard_delete before delete
  on public.sqag_quote_api_spend_attempts for each row execute function public.sqag_quote_api_guard_record_delete();
