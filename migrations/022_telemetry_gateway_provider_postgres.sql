-- Let a telemetry event name the AI gateway it went through (openrouter).
-- Only the provider CHECK of public.sqag_telemetry_events changes: it is found by its
-- exact definition, and a missing, duplicate, unvalidated or drifted one is refused.
-- No row, grant, index or trigger changes.
do $sqag_migration$
declare
  provider_checks integer;
  provider_check record;
begin
  select count(*)
    into provider_checks
  from pg_catalog.pg_constraint constraint_row
  join pg_catalog.pg_attribute provider_attribute
    on provider_attribute.attrelid = constraint_row.conrelid
   and provider_attribute.attname = 'provider'
   and not provider_attribute.attisdropped
  where constraint_row.conrelid = pg_catalog.to_regclass('public.sqag_telemetry_events')
    and constraint_row.contype = 'c'
    and constraint_row.conkey @> array[provider_attribute.attnum]::smallint[];

  if provider_checks <> 1 then
    raise exception 'SQAG telemetry provider migration requires exactly one historical provider constraint';
  end if;

  -- The definition of an unvalidated check ends in NOT VALID, so it is not the exact one either.
  select constraint_row.conname as name,
         pg_catalog.regexp_replace(
           pg_catalog.lower(pg_catalog.pg_get_constraintdef(constraint_row.oid)),
           '[[:space:]()]',
           '',
           'g'
         ) as definition
    into provider_check
  from pg_catalog.pg_constraint constraint_row
  join pg_catalog.pg_attribute provider_attribute
    on provider_attribute.attrelid = constraint_row.conrelid
   and provider_attribute.attname = 'provider'
   and not provider_attribute.attisdropped
  where constraint_row.conrelid = pg_catalog.to_regclass('public.sqag_telemetry_events')
    and constraint_row.contype = 'c'
    and constraint_row.conkey @> array[provider_attribute.attnum]::smallint[];

  if provider_check.definition <> 'checkproviderisnullorprovider=anyarray[''openai''::text,''deepseek''::text]' then
    raise exception 'SQAG telemetry historical provider constraint is unvalidated or drifted';
  end if;

  execute pg_catalog.format(
    'alter table public.sqag_telemetry_events drop constraint %%I',
    provider_check.name
  );
end
$sqag_migration$;

-- Added without NOT VALID, so PostgreSQL checks every stored row before the constraint exists.
alter table public.sqag_telemetry_events
  add constraint sqag_telemetry_events_provider_ck
  check (provider is null or provider in ('openai', 'deepseek', 'openrouter'));
