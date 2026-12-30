# SQAG PostgreSQL runtime privilege contract

## Purpose

This contract is the small repository boundary for the SQAG PostgreSQL runtime.
It proves the reviewed application namespace, the canonical migration head, the
capabilities actually used by the application, the exact Option-A provider-control
membership tuples, container ownership, and the bounded provenance of those
capabilities. Exact Git commit/tree admission remains a CI and deployment
preflight concern. The provider-control rows are explicit schema-v5 contract data,
not a hidden verifier exception; the contract contains no source revision pin,
source digest mirror, or self-referential package hash.

The machine-readable authority is
[`docs/runtime-privilege-contract.json`](runtime-privilege-contract.json).
The executable authority is
[`scripts/validate_runtime_privilege_contract.py`](../scripts/validate_runtime_privilege_contract.py).
The read-only admission path is
[`scripts/preflight_sqag_migrations.py`](../scripts/preflight_sqag_migrations.py).

## Trust boundary

The declared set is deliberately bounded to `public.sqag_*` application objects:

- the 20 canonical PostgreSQL migrations and their canonical migration-ledger checksums;
- the 36 application tables plus `sqag_schema_migrations`;
- the 39 canonical indexes;
- the four migrator-owned invoker trigger routines and two migrator-owned,
  runtime-callable security-definer hold-decision routines: historical v1 from
  migration 008 and telemetry-aware v2 from migration 009, plus the admission
  lookup routine from migration 012;
- the fixed connection search path `public, pg_catalog`;
- the reviewed runtime and maintenance capability matrices.

Any missing, extra, malformed, differently owned, or otherwise unclassified
`public.sqag_*` relation or routine is RED. The canonical provider-control
membership collection is exactly three rows: each protected role is granted to
`neondb_owner` by `cloud_admin` with `ADMIN=true`, `INHERIT=false`, and
`SET=false`. `ADMIN=true` is real administrative authority; this narrow
exception is accepted only because `neondb_owner` is outside the
application-runtime trust boundary.

## Fixed connection namespace

Every PostgreSQL connection created by the canonical storage adapter passes the
libpq option:

```text
-c search_path=public,pg_catalog
```

`$user` is not present. The setting is applied before application SQL without a
preparatory SQL statement, so a caller can still begin a read-only evidence
transaction before collecting observations.

## Mandatory session authority

Every PostgreSQL application, migration, or maintenance connection must admit the server-authoritative pair `session_user` and `current_user` before yielding a connection to protected SQL. The expected role is explicit and fixed at the call site: `sqag_runtime` for application-runtime metadata, `sqag_migrator` for migration-ledger/schema inspection or application, and `sqag_maintenance` for destructive retention. The invariant is `session_user == current_user == expected_role`; an omitted, assumed, or unexpected role fails closed without exposing the DSN, host, credential, or observed role.

Migration tooling is a separate explicit `sqag_migrator` path and is not accepted by `DatabaseSqagStorage`. The migration-ledger preflight requires the separately configured `SQAG_MIGRATOR_DATABASE_URL`; it never falls back to `SQAG_DATABASE_URL` or `SQAG_MAINTENANCE_DATABASE_URL`. The DSN username, environment, and `SET ROLE` cannot redefine application, migration, or maintenance authority. SQLite remains a separate local connection path and does not execute the PostgreSQL session-identity check.

## Roles and capabilities

The three declared roles are `sqag_runtime`, `sqag_migrator`, and
`sqag_maintenance`. All are non-superuser, non-CREATEDB, non-CREATEROLE,
non-replication, non-bypass-RLS, `NOINHERIT`, and have empty
`memberships_as_member` declarations. The migrator owns every declared
namespace object. Runtime and maintenance own no application objects and have
no grant options.

## Provider control, ownership, and effective database privileges

The exact ownership contract is database owner `neondb_owner` and public schema
owner `pg_database_owner`. Every declared `public.sqag_*` namespace object
is owned by `sqag_migrator`; `sqag_runtime` and `sqag_maintenance` own no
public application object. Unknown `sqag_*` objects remain RED.

For each of `sqag_runtime`, `sqag_migrator`, and `sqag_maintenance`, the
effective database privileges are exactly `CONNECT=true`,
`CREATE=false`, and `TEMPORARY=false`, with no database grant option.
Database ownership must not make a broader effective privilege projection pass.
The runtime role has only `CONNECT`, public-schema `USAGE`, and the operations
listed under `runtime_tables` in the JSON contract. It has no CREATE or
TEMPORARY database privilege, no schema CREATE, no sequence, routine, view,
materialized-view, column, migration-ledger, or retention-control authority.

The maintenance role is a separate projection. PostgreSQL retention must use
`SQAG_MAINTENANCE_DATABASE_URL`; it must never fall back to
`SQAG_DATABASE_URL`. Its matrix is limited to the reads, claims, deletes,
legal-hold mutations, delete authorizations, receipts, cursor updates, and
publication/object metadata operations required by the canonical retention
paths. Normal runtime connections are denied every maintenance-only table.

The local SQLite retention path is unchanged when an explicit SQLite URL or the
local default is selected. `--use-configured-database` is PostgreSQL-only and
requires the maintenance projection.

Migration 009 adds the metadata-only SQAG telemetry producer relations. The
runtime role may `SELECT` and `INSERT` `sqag_telemetry_events` and may
`SELECT`, `INSERT`, and `UPDATE` `sqag_telemetry_source_state`; it cannot update
or delete event rows and cannot delete source state. The maintenance role may
read, insert, update, and delete telemetry events and may read and update source
state only through the existing controlled retention, hold, and reconciliation
paths.
The source-state high-watermark and next-sequence values remain durable when
retention removes event rows.

## Provenance checks

Effective `has_*_privilege` observations are necessary but not sufficient. The
verifier also observes, only for the declared namespace and roles:

- normalized database, schema, table, and routine ACL entries produced through
  `aclexplode`, never raw ACL arrays;
- explicit column ACL provenance from `pg_attribute.attacl`, expanded without
  a default ACL;
- grant-option flags;
- ownership of every declared table, index, and routine, exact `pg_proc` identity and trigger linkage for every trigger routine, and each linked trigger switched on, without a condition, before the change, for each row and for the right changes;
- nonsecret role attributes;
- the complete bounded membership collection involving protected roles, matched
  exactly against the manifest role/member/grantor/ADMIN/INHERIT/SET tuples;
- relevant default ACL entries;
- the exact admission registry column matrix, absence of other runtime/maintenance
  explicit column grants, and absence of public application grants.
- each callable routine's exact SQL-language, STABLE, PARALLEL UNSAFE,
  SECURITY DEFINER metadata, fixed `pg_catalog, public` function search path,
  schema-qualified relation body, and runtime-only EXECUTE ACL. Historical v1
  remains the eight-relation migration-008 body. Telemetry-aware v2 is the
  independent nine-relation migration-009 body and includes
  `sqag_telemetry_events`, but not `sqag_telemetry_source_state`. Each installed
  `pg_proc.prosrc` body is compared with its canonical body extracted directly
  from its checksum-locked migration; only whitespace and SQL comments are
  normalized, so token, operator, literal, control-flow, and result changes fail
  closed;

The information-schema column-grant view is effective authority, so table-level
grants may appear there as per-column rows. It is not used as proof of explicit
column ACL provenance. Effective table authority remains checked independently,
including grant-option state.


It does not select passwords, authentication material, database URLs, customer
or business rows, query text, sensitive statistics, raw role graphs, function
source, object bytes, arbitrary OIDs, or provider-private values. Receipts and
validator output contain only safe statuses, counts, and fixed identifiers.

## Migration and source binding

`production_migrations` is mechanically compared with
`webapp.postgres_migrations.migration_manifest`. A migration must be at the
canonical head with no checksum drift, missing table, unexpected pending table,
missing index, missing trigger, ambiguous/wrong routine identity, wrong trigger
linkage, callable-body relation or semantic-body drift, or callable ACL drift
before the capability proof can pass. The verifier derives each expected
callable body from its checksum-locked migration source and compares it with
PostgreSQL `pg_proc.prosrc`; it does not maintain a second body hash or
source-digest registry. Historical v1 remains bound to migration 008, while
hosted runtime session deletion calls only
`public.sqag_quote_session_deletion_hold_blocked_v2(text, text)` from migration
009. The v2 authority retains the complete v1 quote-session graph and adds
direct-session, run/publication, and feedback-linked telemetry, including
linked `legal_hold=1` and enabled `telemetry_event` holds. Runtime remains
denied direct access to `public.sqag_legal_holds`. Maintenance retains its
direct forensic authority.
The 009 telemetry relations are included in the same namespace, index, trigger,
privilege, and source-binding proof; no separate telemetry service or database
authority is introduced.
Migration 010 narrows the telemetry event attempt-number check to 1-based
provider sends plus the canonical zero-send request-validation event. The exception
requires non-null `purpose`, `failure_class`, `usage_available`, and
`cost_available` values; explicit guards prevent SQL CHECK `UNKNOWN` from admitting
malformed rows. It changes
no tables, indexes, triggers, routines, or privileges; its checksum is part of
the migration-ledger contract.

The verifier performs a small source binding over the actual SQL relation names
in the canonical application files. Supported PostgreSQL relations must be in
the declared migration universe. The legacy SQLite/database-artifact names are
listed only as explicitly unsupported source branches; they are not PostgreSQL
authority. Dynamic SQL relation variables must be named in the bounded source
binding and remain constrained by the canonical allowlist. No source digest is
generated, stored, refreshed, or compared.

## Failure behavior

Unknown PostgreSQL major, wrong database identity, unsafe search path, migration
drift, unexpected namespace object, wrong database/schema/object owner, missing
or extra provider tuple, changed member/grantor/ADMIN/INHERIT/SET option,
missing capability, unexpected capability, PUBLIC drift, grant option,
membership, default-ACL drift, routine authority, or sensitive-observation
boundary failure is fail-closed. The preflight emits `safeToApply: false` and
a generic blocker; it never prints a connection value.

## Evidence and teardown

Repository CI must run the static validator and the real PostgreSQL 17 contract
tests with actual canonical migrations and storage/forensic/retention paths.
The causal fixture applies exactly 001-008, proves only 009 pending, applies
only 009, and proves v1 catalog/source/ACL identity is unchanged while v2 has
the exact catalog/source/ACL/relation contract. It exercises linked telemetry
holds, enabled telemetry-event holds, valid unheld deletion, same-workspace
unrelated telemetry, wrong-workspace telemetry, invalid hold/link fail-closed
cases, and runtime denial of direct legal-hold reads. The disposable fixture
uses separate migrator, runtime, and maintenance roles, two synthetic
workspaces, positive operations, cross-workspace negatives, and anti-false
privilege mutations. Its final receipt is emitted only after all connections
are terminated, the database and roles are removed, and negative residual
inspection proves that no fixture resource remains. Cleanup ambiguity is
`CLEANUP_UNKNOWN`, never PASS, and the uncertain fixture is never reused.

## Review rule

Adding a migration, application relation, routine, privilege, search-path entry,
role edge, ownership, or source SQL relation requires an explicit reviewed
contract change and corresponding real-runtime evidence. The three provider-
control rows are repository contract data and must remain an exact match; live
owner/ACL repair and deployment credentials remain separately gated.

The runtime role may select, insert and update quote AI spend records. The
maintenance role has no direct grant on `sqag_quote_ai_spend`. Quote deletion
removes those records through the composite foreign key after the existing
quote deletion checks.

The runtime role may select, insert, update and delete saved quote templates in
`sqag_quote_templates` (migration 013). Maintenance and PUBLIC have no grant.
Who may change a template is decided by the application's admin check, and
each change is limited to the caller's workspace.

Migration 014 adds the quote service records. The runtime role may select,
insert and update quote requests and their durable jobs (`sqag_quote_requests`,
`sqag_quote_jobs`), and may only select and insert idempotency receipts
(`sqag_quote_receipts`); it cannot delete any of them, so expiry is a state
change and retention deletion is a later, separately granted step. It may
only select workspace state (`sqag_quote_workspaces`) and caller grants
(`sqag_quote_api_caller_grants`, named scopes and caller policy per caller);
the operator writes those.
Maintenance and PUBLIC have no grant on any of the five tables (020 later lets
maintenance read the ids, states and deadlines of requests and jobs).

## Admission registry column grants

Schema v5 closes `runtime_column_privileges` to two tables. Both have empty
runtime and maintenance table-level grant lists. Runtime SELECT covers every
tenant column and every caller column except `verifier`. Tenant UPDATE is
exactly `create_minute_start`, `create_minute_count`, `create_day_start`,
`create_day_count`, `counter_revision` (012 also granted `active_jobs`, a column
021 drops); caller UPDATE is exactly
`poll_minute_start`, `poll_minute_count`, `counter_revision`. There are no
INSERT, DELETE, TRUNCATE, authority writes or grant options, including verifier
UPDATE. PUBLIC and maintenance have no registry column or routine grants.

The validator compares explicit `pg_attribute.attacl` provenance and independently
checks effective SELECT/INSERT/UPDATE/REFERENCES and grant options for every
registry column for runtime and maintenance. Missing or additional grants,
unknown roles/columns and all legacy non-owner column grants fail. Existing
role, ownership, table, routine and default-ACL checks remain required.
The TABLE-returning admission routine has its exact signature, result, body,
configuration, referenced relations and ACL bound alongside the older hold routines.

Verifier access is bounded to the one-ID routine, not to a Python call site:
the runtime role is shared, can enumerate credential IDs and can read all
verifiers by calling the lookup for each ID. Its counter grants do not provide
row isolation. The restriction is on direct column SELECT.
The unwired registry adapter checks the authenticated/active role pair before
protected SQL and rejects non-READ-COMMITTED transactions. SQLite has no ACL
analogue and proves only synthetic data/transaction invariants.

Migration 012 uses the dedicated invoker trigger function
`sqag_quote_api_reject_binding_change()`, owned by `sqag_migrator`, with no
PUBLIC/runtime/maintenance EXECUTE. Its body and properties are source-bound;
its trigger links and ACL are exact. It adds no dependencies to either older
forensic trigger function. Runtime startup, health and request readiness verify
only forensic routines and their exact links, so a database at 011 remains
usable by current code and old runtime checks remain usable after 012. Runtime
has no ledger privilege. The migrator inspection uses the exact applied prefix
to check 012 objects only after 012 is applied, rejects premature pending objects,
and rejects drift after application. The full privilege verifier remains a
final-head operator check.

### Quotation API startup proof (015)

`public.sqag_quote_api_startup_ready(text)` is a SQL security-definer
function owned by `sqag_migrator`. Its fixed search path and schema-qualified
ledger reference limit it to checking the ID, sequence and checksum of one row.
The function returns one boolean. Runtime has execute permission without a grant
option. The ledger remains migrator-only and PUBLIC and maintenance have no
execute permission.

When `SQAG_QUOTE_API_SERVICE_ENABLED` is exactly `true`, startup verifies the
function's definition and ACL, the API schema and effective runtime privileges,
the record guard of migration 021 and the proofs of migrations 014, 016, 017 and 018. It uses a fresh, time-bounded read-only
transaction with both PostgreSQL roles checked as `sqag_runtime`. A failed check
exits with status 2 and a support reference before reconciliation or listener
creation. Flag-off and staff-only startup skip this proof.

### Quotation API private uploads (016)

`sqag_quote_upload_attempts` records the workspace, service owner, scope,
backend identity and deadline before any object write. Each immutable file
version lives in `sqag_quote_upload_files`. Runtime reserves versions, advances
their write state and attaches the complete attempt in the transaction that
creates the quote request, job and receipt. The workspace-bound foreign keys
restrict deletion of attached requests and referenced custody rows. Runtime
has no delete or truncate grant for these tables.

Maintenance can fence an expired attempt and record an exact-version hold
decision or deletion outcome in `sqag_quote_upload_cleanup`. It cannot attach
attempts or change file metadata. Runtime cannot read or change cleanup or
hold state. Cleanup is exercised with a synthetic backend. An unknown hold,
potentially late PUT or indeterminate DELETE keeps the exact version available
for reconciliation. Committed objects remain outside physical cleanup.

An interrupted claim can be replaced before it authorises a DELETE. The new
token prevents the previous worker from issuing the mutation. Once the claim
authorises the DELETE, a restart can settle it only from authoritative absence
of that exact file version and a fenced writer. It makes no second DELETE.
A hold requested during a possible DELETE stays pending until the claim is
settled.

The later storage composition must supply a stable backend identity bound to
the actual provider namespace. It must also require the 016 schema and privilege
inventory and the new `sqag_quote_api_uploads_ready(text)` proof. That function
exposes only the existence of the exact ID and checksum at ledger sequence 15.
Runtime has execute permission without a grant option. The ledger stays
migrator-only.

### Quotation API staged results (017)

`sqag_quote_result_attempts` binds a staged batch to the workspace, request, job,
source upload attempt, pricing revisions, claim generation and backend identity.
`sqag_quote_result_files` reserves each output version and its expected size and
digest before the write. Runtime may update only the attempt's abandonment,
commit and render-provenance fields and each file's write state. Its readiness
proof requires the complete 017 schema and exact runtime privilege inventory;
requiring results also requires the 016 upload schema.

Runtime can execute `sqag_quote_api_lock_active_workspace(text)` to hold a
shared row lock on the named active sandbox workspace for the current result
transaction. The function returns a boolean, and workspace writes remain with
the operator. Only runtime receives an execute grant. Terminal publication
and result metadata reads take the workspace lock before request locks. The
two artifact metadata checks each have their own transaction, with storage
verification between them.

Maintenance reads attempts and files, may mark attempts abandoned, and owns the
cleanup state. Neither role can delete result rows or read the migration ledger.
The 017 readiness function exposes only the existence of its exact ID and
checksum at ledger sequence 16.

### Quotation API service custody (018)

`sqag_quote_job_authority` records the tenant, caller, operation and authority
revision each service job was admitted under. `sqag_quote_api_spend_attempts`
reserves each provider send before it happens and settles it afterwards.
`sqag_quote_api_events` holds content-free service events (ids, closed kinds,
outcome codes and ordinals only).

Runtime can read and insert authority and spend-attempt rows, and may update
only the spend attempt's state, outcome, cost, token counts and settled time.
Runtime can only insert event rows: it cannot read, change or delete them.
Maintenance has read-only access to all three tables. Neither role can delete
or truncate them (until 020, below). Its readiness proof requires the complete 018 schema,
021's record guard and the exact runtime privilege inventory; requiring service custody also requires the
016 upload and 017 result schemas. The 018 readiness function exposes only the
existence of its exact ID and checksum at ledger sequence 17.

### Quotation API clean-up grants (020)

Migration 020 adds grants only, all to maintenance, for
`scripts/clean_up_quote_api.py`: DELETE on `sqag_quote_api_events` and
`sqag_quote_api_spend_attempts` (records past 90 days); SELECT on the ids,
state and deadline columns of `sqag_quote_requests` and `sqag_quote_jobs`
(`workspace_id`, `request_id`, `uploads_expire_at`, `expires_at`; `workspace_id`,
`job_id`, `request_id`, `state`), never their content; and UPDATE of
`display_name` on `sqag_quote_upload_files`, so the client's file name goes with
its file. Runtime gains nothing, maintenance still cannot delete the job
authority, and nobody can truncate the three 018 tables. The app does not need
020; the clean-up command refuses to start without it.

### Quotation API record guard (021)

`sqag_quote_api_guard_record_delete()` is an invoker trigger function owned by
`sqag_migrator`, with a fixed search path and no PUBLIC, runtime or maintenance
EXECUTE. A row trigger before every delete on `sqag_quote_api_events` and
`sqag_quote_api_spend_attempts` calls it, so 020's DELETE grant reaches only
records past 90 days by the database clock, and only send records that are no
longer reserved and whose job has completed or failed. Any other delete raises
an error and undoes its statement, whichever role sends it. The function reads
the job's state as the deleting role, which 020 lets maintenance do. Its body,
properties, ACL and triggers are source-bound like those of 012's binding
function. The table owner can still drop or disable a trigger, or make it run after
the delete, once a statement, for replicas only or under a condition, such as one
that is never true; the validator, the migration inspection and the API's startup
check each report that for as long as it lasts.

The guard does not bind the table owner in every way. `sqag_migrator` can switch a
guard off, delete, and switch it on again; change a record so that the rules allow
its delete and then delete it; or empty either table with TRUNCATE. Emptying
`sqag_quote_jobs` or `sqag_quote_requests` with CASCADE also empties the send
records, but not the events, which point at no other table. None of these is refused,
and once the guard is back on none leaves a trace for these checks. That role is used
only for approved migrations; the app and the clean-up never use it.

The runtime role may select, insert and update quote generation admission
records (`sqag_quote_generation_admissions`). The maintenance role has no
direct grant on them. They hold ids, a counter, a draft version hash and a
timestamp only. Quote deletion removes them through the composite foreign key
after the existing quote deletion checks.

### Start-up check of the older record guards

The app's own start-up check, which needs no API, reads the eight guard triggers on
the run, audit, feedback and telemetry records with the same rule, and compares the two
functions behind them, `sqag_reject_immutable_change()` and
`sqag_require_retention_delete_authorization()`, with the text and properties their
migrations gave them. The privilege validator and the migration inspection make the same
comparison, so a guard whose function was emptied while its trigger stayed on is found by
all three. A trigger or function that is missing, switched off or changed makes the check
fail: a deployed app does not start, and a retention run stops before it deletes. On a
local SQLite database only the triggers' names are checked, and the text of the telemetry
ones.

An app that is already running runs the check when it writes one of these records. What
happens then depends on whether the record comes before or after the work, and is the
same when the guards are sound but the database refuses the record itself:

- **Refused as storage that is not available, before anything is done:** new analyses and
  Excel files, feedback, and opening or downloading a saved Excel or PDF.
- **Refused before the AI is called, in the same words:** the AI import of a pricing file,
  AI matching on a pricing reference save (nothing is then saved), the Revise chat on a
  line, and an analysis already under way. The app stores one record and takes it back
  before each AI step (`require_ai_attempt_record`), then closes its idle connections and
  forgets the checks that passed. The record after the call is still written and reads the
  guards again; if that one is refused, the AI's answer is not used. An analysis already
  under way has a run record too, and closing it needs the refused record: the run stays
  `queued` until a start of the app finds it more than 15 minutes old and closes it. That
  start can close it only once records work again; while they are still refused, the start
  of a deployed app fails. The failed start says so on its console, with the reference of
  its `forensic_reconciliation_failed` log line. The refused analysis itself has two log
  lines, `server_error` and `forensic_persistence_failed`, with two references; staff see
  the one of `server_error`. For each refused AI step that line holds the cause, the kind of error,
  the place in the code and, for an analysis or a Revise, the job id.
- **Answered as saved:** a quote save (a tick or X on a line too), a save of a company
  profile or its access, a pricing reference save without AI matching, and the choice of
  a pricing reference's quote template. These are stored before their activity record is
  written, so the page goes on from the version it stored. The missing record is one
  `forensic_persistence_failed` line in the server log with the reason
  `activity_record_refused`, its cause, what was saved and a support reference
  (`record_stored_change`). It is not written later.

Saving a quote template, and deleting a quote, profile, template or pricing reference, do
not run the check. A broken guard also turns `forensic_schema` off in the health check; a
database that refuses only the record does not, so look for that log line.

These checks do not bind the functions' owner. `sqag_migrator` can empty a function and put
it back between two checks, or keep the old text inside a comment written so that the
checks still read it as the function's own.
