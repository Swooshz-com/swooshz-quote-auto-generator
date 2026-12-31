# SQAG PostgreSQL Migration Runbook

SQAG PostgreSQL migrations are explicit operator actions. Application startup,
ordinary pull-request CI, health checks, and readiness probes do not apply
them. PostgreSQL migration and preflight commands use the dedicated
`SQAG_MIGRATOR_DATABASE_URL`. `SQAG_DATABASE_URL` is the runtime URL and
`SQAG_MAINTENANCE_DATABASE_URL` is the maintenance URL; neither is a fallback
for the migrator URL. Secret values are supplied outside source control,
chat, logs, screenshots, and command history.

## Ledger Contract

`webapp/postgres_migrations.py` defines this immutable ordered manifest:

1. `001_platform_scoped_storage.sql`
2. `003_object_artifact_metadata.sql`
3. `004_generation_forensics_feedback_retention_postgres.sql`
4. `005_forensic_postgres_delete_guards.sql`
5. `006_quote_publication_versions_postgres.sql`
6. `007_feedback_publication_binding_postgres.sql`
7. `008_quote_session_deletion_hold_authority_postgres.sql`
8. `009_telemetry_events_postgres.sql`
9. `010_telemetry_attempt_semantics_postgres.sql`
10. `011_quote_ai_spend_postgres.sql`
11. `012_quote_api_admission_postgres.sql`
12. `013_quote_templates_postgres.sql`
13. `014_quote_service_postgres.sql`
14. `015_quote_api_startup_readiness_postgres.sql`
15. `016_quote_api_private_uploads_postgres.sql`
16. `017_quote_api_staged_results_postgres.sql`
17. `018_quote_api_service_custody_postgres.sql`
18. `019_quote_generation_admission_postgres.sql`
19. `020_quote_api_cleanup_grants_postgres.sql`
20. `021_quote_api_record_guards_postgres.sql`
21. `022_telemetry_gateway_provider_postgres.sql`

Successful applications are recorded in `public.sqag_schema_migrations` with
the sequence number, migration ID, SHA-256 source checksum, and database
applied timestamp. Checksums use strict UTF-8 migration bytes after CRLF and
bare CR line endings are normalized to LF. The same canonical bytes are
decoded and executed. A transaction-scoped PostgreSQL advisory lock
serializes migration processes, and the ledger row and its migration SQL
commit in the same transaction.

Migration 009 creates `sqag_telemetry_source_state` and
`sqag_telemetry_events`, their feed/retention/retry indexes, and the existing
append-only/delete-authorization trigger bindings. It stores only bounded
metadata, preserves workspace-scoped source ordering, and keeps source state
after event retention or deletion. Its historical v1 quote-session hold
authority remains bound to migration 008; the independent telemetry-aware v2
authority is bound to migration 009 and its callable relation inventory does
not include `sqag_telemetry_source_state`. The migration is source- and
checksum-locked like the earlier migrations; this run authorizes no live
migration. Migration 010 replaces only the validated historical attempt-number
CHECK on sqag_telemetry_events. It discovers the historical constraint by
its exact expression on the exact public table, refuses missing, duplicate,
unvalidated, or drifted checks, and installs a deterministic successor that
permits zero only for the canonical request-validation event. It changes no
rows and widens no privileges.

Migration 011 adds `sqag_quote_ai_spend`, a workspace and job key for durable
claims, and a workspace and session index. The composite foreign key cascades
on successful quote deletion, including maintenance deletion. The existing
quote deletion and legal hold checks still control that deletion. Runtime can
select, insert and update spend records. Existing quotes and telemetry are
unchanged and no historical charges are inferred. The SQLite migration adds
the corresponding table and index. File-backed quotes use a separate record
in the quote directory.

For rollout, use the existing pre-apply and post-apply checks and verify the
runtime privilege contract. Drain tracked AI jobs before switching app
versions so that old workers cannot send during cutover. The new app requires
migration 011 in database mode. Application rollback can retain the additive
table and its ledger entry. Keep analysis and Basis chat idle on the old
version until the new version is restored to avoid untracked charges and
replays. Older quote saves may remove the coverage marker. On upgrade the
reported amount remains visible and history is marked partial. A storage
rollback to a pre-migration backup would also lose charges recorded after the
backup. Use the normal restore process if that separate action is authorised.

Migration 013 adds `sqag_quote_templates`: a workspace's saved quote templates
(name, checked definition JSON, fingerprint, save number, default flag) keyed
by workspace and template ID, and a partial unique index that allows one
default per workspace. Runtime can select, insert, update and delete template
rows; maintenance and PUBLIC have no grant. It changes no existing rows and
seeds nothing: the built-in Standard template lives in the application, never
in the table. The SQLite migration adds the same table and index.

For rollout, 013 follows 012 in the manifest, so a database at 011 applies 012
and 013 in order; 013 cannot be applied on its own. The app does not require
013: until it is applied, the template endpoints answer 503
(`quote_templates_not_migrated`) and quotes for a profile that chose a
template use the Standard template (with a note when a saved template is
missing). A half-built table or a database fault is an error, never this
fallback. Remove that tolerance once 013 is applied everywhere. Applying 013
to the rehearsal or live database needs the owner's own OK naming the target
and the migration checksum. Application rollback can keep the additive table
and its ledger entry; saved templates simply go unused by the old version.

Migration 014 adds the quote service records for the Quotation API:
`sqag_quote_workspaces` (workspace state active, suspended or closed, and a
sandbox marker), `sqag_quote_api_caller_grants` (per caller: named scopes and
caller policy, `confirm_first` or `straight_through`), `sqag_quote_requests`
(owner, state, basis revisions, captured pricing reference, profile and tax,
basis and result), `sqag_quote_jobs` (durable jobs with leases, a paid-step
marker and at most one active job per request, enforced by a partial unique
index) and `sqag_quote_receipts` (idempotency receipts). Checks in the tables
hold the closed request and job states, a lease on every running job, an error
code on every failed job and no confirmation state for a straight-through
caller. Runtime can select, insert and update requests and jobs, select and
insert receipts, and only select workspaces and caller grants; maintenance and PUBLIC have no grant.
It adds empty tables. The SQLite file is a synthetic test fixture loaded after
012's.

For rollout, 014 follows 013, so a database at 012 applies 013 then 014.
Applying 014 to the rehearsal or live database needs the owner's own OK naming
the target and the migration checksum. A failed 014 transaction rolls back its
tables, indexes, grants and ledger row together and leaves the database at 013
with 014 pending (tested on a disposable PostgreSQL 17). After commit,
application rollback keeps the additive tables and ledger entry; the previous
image does not read them, though its strict preflight reports the extra ledger
entry, so inspect with current tooling. No DROP, down migration or ledger edit
is a rollback.

Migration 015 adds a read-only function owned by `sqag_migrator`. It gives
`sqag_runtime` one boolean proving that ledger sequence 13 is the committed
migration 014 with the checksum expected by the application image. The runtime
role has function execute permission without a grant option. Ledger access
stays with the migrator.

Migration 016 adds the private upload attempt, file and cleanup tables and an
independent proof of ledger sequence 15. The staff app supports earlier schema
prefixes while the API is switched off.
Before composing private uploads, require the 016 schema, privilege and ledger
proof with `verify_quote_api_readiness(..., require_uploads=True)`.

Migration 017 adds private result attempts, verified file manifests and
abandoned-version cleanup decisions. Result composition explicitly invokes
`verify_quote_api_readiness(..., require_results=True)`, which requires both
private custody proofs. App startup with the API switched off continues to
support the earlier prefixes. An interrupted apply rolls back the 017 objects, privileges
and ledger row together. Application rollback after commit leaves these
additive objects private and preserves historical staff and service rows.

Migration 018 adds the service job authority, provider spend attempt and
service event tables, plus a proof of ledger sequence 17. It is additive and
forward-only, and there is no down script. The service explicitly invokes
`verify_quote_api_readiness(..., require_service_custody=True)`, which also
requires the upload and result proofs and migration 021's record guard; app
startup with the API switched off keeps supporting the earlier prefixes. A failed apply rolls back its transaction and ledger row
together. After commit, an application rollback keeps the additive tables and
the ledger row.

Live is at 021. 014 through 021 were applied on live together on 29 December
2026, before the deploy of release b0bbdb2, with `SQAG_QUOTE_API_SERVICE_ENABLED` still off (owner
decision INT-SQAG-202612140023 on the shared quote state task, for 014 through 019): the app requires 019 in database mode,
and the ledger applies only an exact ordered prefix, so 014 through 018 did not
wait for the Quotation API go-live slice.

A later migration is applied on live with the next release, before its deploy: the release's
POST check (`migration_state_not_final`) and the live retention check
(`pending_migrations`) both refuse while any migration is pending. Each
needs its own named approval and checksum. Follow the release runbook's
rehearsal, live-data copy and acceptance order. Get the owner's approval for
the named migration target and each checksum at release time. Run PRE, apply
the approved ordered suffix, then verify POST and runtime readiness before
deploying; enabling the service stays a separate approval at the API go-live.
On an application rollback after commit, keep the schema and ledger entries,
restore the previous image and flag-off configuration under the rollback
approval, and use current tooling for preflight.

Migration 019 adds `sqag_quote_generation_admissions`, one row per saved
quote holding the latest admitted Excel or PDF generation: a counter, the
active run ID, the quote's draft version hash and the admission time. Each
generation on a saved quote bumps the counter and becomes the active run, and
only the active run may stage or publish. Rows hold ids, a counter, a hash and
a timestamp only, with no customer content. The composite foreign key to
`sqag_quote_sessions` cascades on quote deletion, after the existing deletion
and legal hold checks. Runtime can select, insert and update rows; maintenance
has no direct grant. The SQLite migration adds the corresponding table.

For rollout, use the existing pre-apply and post-apply checks and verify the
runtime privilege contract. Drain in-flight generation jobs before switching
app versions, because an old app does not record admissions and cannot be
fenced by them. Below 019 the app's health check fails, quote storage
refuses every request in database mode and, in deploy mode, the app refuses to
start, so a database needs 014 through 019 before
the app is deployed on it (live has them, as said above).
Application rollback can retain the additive table and its ledger entry.

Migration 020 is grants only: no table, column, function or row changes, and
`sqag_runtime` gains nothing. It lets `sqag_maintenance` run the Quotation API
clean-up (`scripts/clean_up_quote_api.py`): delete service events and provider
send records, read the ids, states and deadlines of requests and jobs (never
their content), and blank the client's file name of a deleted upload. The app
does not need it; the clean-up command refuses to start without it. Like every
migration, its live apply waits for the owner's approval of the named target
and checksum at release time. Live has it since 29 December 2026 (above).

Migration 021 does two things. It drops `active_jobs` from
`sqag_quote_api_tenants`, with its check and its column grants: a counter from
012 that nothing reads or writes, so no used data is lost. It adds the trigger
function `sqag_quote_api_guard_record_delete()` on `sqag_quote_api_events` and
`sqag_quote_api_spend_attempts`, so the database itself refuses to delete a
service event or a provider send record less than 90 days old by the database
clock, and any send record that is still reserved or whose job has not ended.
The refusal, `SQAG Quotation API record must be kept`, undoes the whole
statement, also one typed as `sqag_maintenance` or `sqag_migrator`. The clean-up
never asks for such a delete.

An API switched on needs the whole ledger through 021: at any earlier step its
startup check refuses, because the tenants table differs. The staff app and an
API switched off do not look at these tables. A database at any earlier step
still inspects clean, with 021 pending.

Rollback of 021: a failed apply undoes the column drop, the function, the
triggers and the ledger row together and leaves the database at 020 (tested on a
disposable PostgreSQL 17). After commit there is no down script: keep the schema
and the ledger row, restore the previous image with the API switched off, and
never edit the ledger or a checksum. The previous image's staff app does not read
these tables; its Quotation API would refuse to start, and its strict preflight
reports the extra ledger entry, so inspect with current tooling. The live apply
waits for the owner's approval of the named target and checksum, like every
migration.

Migration 022 lets the record of an AI call name the gateway the call went
through. The check on `sqag_telemetry_events.provider` allowed no provider,
`openai` or `deepseek`; it now also allows `openrouter`. Like 010, it finds the
earlier check by its exact definition, refuses a missing, second, unvalidated or
different one, and adds a named, validated successor. It changes no row and no
grant, and nothing is filled in afterwards: a record stored before it keeps the
provider it has. The provider is the gateway, never the company behind it.

Apply 022 before the release that needs it is deployed. PostgreSQL locks the
table and checks its rows once, so an activity record made at that moment waits
for the apply to finish. The earlier release works on before and after it. The
new release on a database without 022 starts, but refuses every AI step before
anything is sent, because each step first checks that its record can be stored;
the log entry says `telemetry_persistence_failed` with `CheckViolation`. The
database still inspects clean, with 022 pending.

Rollback of 022: a failed apply undoes the check and the ledger row together and
leaves the database at 021. After commit there is no down script: keep the schema
and the ledger row and restore the previous image. The previous release runs on
the new schema: it starts, stores its records with no provider and reads the
feed, records that name `openrouter` included. Its strict preflight reports the
extra ledger entry, so inspect with current tooling. A local SQLite file is
different: once this release has upgraded it, the previous release refuses it, as
with 010.

The runner accepts only an exact ordered prefix of the repository manifest.
It fails closed for checksum drift, unknown or out-of-order rows, a complete
ledger whose required objects are missing or altered, kind-specific constraint
drift, duplicate object multiplicity, invalid catalog projections, or any
known, premature, or unknown object in the reserved public `sqag_` namespace
without the trusted ledger. Unrelated provider/public objects outside that
reserved namespace do not block a first application and are not adopted. The
catalog comparison keeps `pg_catalog.pg_get_expr(conbin, conrelid)` as the
observed CHECK source. Foreign-key identity includes the exact referenced
schema, referenced table, ordered local and referenced columns, match type,
actions, validation, and deferrability state. Index identity uses an exact
ten-field catalog projection with positional tuple decoding and explicit
boolean `constraint_backed` semantics.
Trigger observations are an ordered, lossless catalog sequence. Their semantic
identity is `(schema_name, table_name, trigger_name)`; comparison also binds
timing, canonical event order, ordered update columns, row/statement level,
enabled state, the absence of a `WHEN` condition, and the linked routine
schema/name/identity arguments. Trigger
OID is projection evidence and a deterministic query tie-breaker only. A
second expected-named trigger on another public table is a managed extra, not
a replacement for the canonical trigger, and duplicate observations cannot be
collapsed by name.
CHECK comparison ignores `conkey` and permits only the documented deterministic
deparse/type-aware equivalences: comments, whitespace, redundant parentheses,
`now()`/`current_timestamp`, restricted `ANY`/`IN`, redundant literal
casts, and proven binary-compatible character relabels for the allowed regex
operators. Semantic or type-changing casts, typmods, operators, constants,
identifiers, functions, collations, validation, deferrability, and deferred
state remain significant.

## Read-only Preflight

Run the pre-apply inspection with only the dedicated migrator URL:

    python scripts/preflight_sqag_migrations.py --phase pre-apply

This opens an exact `sqag_migrator` session, starts a read-only transaction,
reads the catalog and ledger, rolls the transaction back, and prints
privacy-safe metadata. A ready pre-apply report may have a missing or present
ledger and may have pending IDs, but applied IDs must be the exact manifest
prefix and pending IDs the exact manifest suffix. A target with no reserved
public `sqag_` objects reports the complete manifest pending and is safe for a
separately approved first application, even when unrelated provider/public
tables, indexes, routines, or triggers are present. Known premature SQAG
objects and unknown `sqag_` objects remain fail-closed blockers; existing
public SQAG objects without a trusted ledger are not adopted.

The command fails closed when `SQAG_MIGRATOR_DATABASE_URL` is absent,
non-PostgreSQL, or cannot establish the true `session_user` and
`current_user` identity `sqag_migrator`. It never inspects the ledger through
the runtime or maintenance URL.

### CLI Grammar and Output

The preflight command accepts exactly one of these two argument sequences
after the program name:

    --phase pre-apply
    --phase post-apply

Every other form fails before manifest validation, configuration or URL
lookups, driver or connection setup, and PostgreSQL access. This includes a
missing or invalid phase, repeated phase options, unknown or short options,
abbreviated or case/Unicode-variant options or values, positional or extra
tokens, a standalone `--`, and `--phase=...`. Grammar failure exits `2` and
prints exactly one deterministic JSON object with no usage text, traceback,
argument echo, URL, credential, SQL, or driver detail:

    {"appliedHead":null,"appliedMigrationIds":null,"blockers":["invalid_cli_grammar"],"expectedHead":null,"ledgerState":null,"pendingMigrationIds":null,"phase":null,"safeToApply":false,"status":"unsafe"}

Once the exact phase grammar succeeds, every failure preserves that phase.
Migration fields contain only observations established before the failure;
unavailable fields are JSON `null`, never fabricated `unknown` or empty
projections. PRE failures do not contain runtime or maintenance contract
keys. POST failures contain both keys, each either its completed trustworthy
verification summary or JSON `null`. Blockers use stable privacy-safe
identifiers only.

Successful PRE output contains the actual migration report, the explicit
`"phase":"pre-apply"` field, and no runtime or maintenance contract keys.
Successful POST output contains the actual final migration report, the
explicit `"phase":"post-apply"` field, zero pending IDs and blockers, and
the verified runtime and maintenance contract summaries.

## Future Approved First Application

No database or provider operation is authorized by this runbook. After a
separate approval naming an isolated disposable or otherwise approved empty
PostgreSQL database:

1. Supply `SQAG_MIGRATOR_DATABASE_URL` through the approved secret/configuration
   path.
2. Run the pre-apply command and retain its sanitized metadata output.
3. Require `safeToApply=true`, no blockers, an empty or missing trusted ledger,
   and the expected pending suffix.
4. Run `python scripts/migrate_sqag_storage.py` once.
5. Supply the runtime and maintenance URLs only for post-apply verification,
   then run:

       python scripts/preflight_sqag_migrations.py --phase post-apply

6. Require exact expected and applied heads, no pending IDs, no blockers, and
  verified runtime and maintenance privilege projections.

The retained operator order is binding: rollback or recovery point, exact
reviewed source, PRE, separate Web approval, one forward migration, POST,
then readiness/deploy. PRE and POST are read-only evidence and do not replace
the separate migration approval or authorize live/provider operations.

The migration CLI reports migration IDs only. It does not print connection
values. It revalidates each source checksum, uses the same transaction as
the DDL and ledger writes, rolls back on failure, and performs a strict
post-apply/no-op inspection.

## Privilege and Catalog Evidence

The disposable PostgreSQL-17 matrix must include the exact manifest and
ledger, CHECK deparse/type-aware equivalence and drift cases, validation and
deferrability drift, PK/UQ/FK metadata, exact referenced-schema and match-type
drift, local/referenced column order and action/state drift, duplicate
multiplicity, standalone and constraint-backed indexes, exact index
alias/projection mismatch, empty-target grants, known and unknown managed
objects, premature suffix objects, unrelated provider objects, malformed/
out-of-order/checksum rows, rollback, advisory-lock serialization,
applied-prefix drift, post-apply and no-op behavior, and the actual CLI under
wrong runtime, maintenance, bootstrap, provider-like, and assumed-role
authorities. The real PostgreSQL-17 applied-prefix matrix holds `001` through
`008` applied with `009` pending and proves read-only RED behavior for a
missing and drifted required telemetry index and trigger, while retaining the
historical v1 routine checks from migration 008 and the exact telemetry-aware
v2 routine checks from migration 009. It also proves
lexically-before and lexically-after same-name trigger collisions, the
canonical-missing plus wrong-table-extra case, missing-ledger known and unknown
SQAG routines, an unrelated-provider-routine GREEN control, a managed-empty
GREEN control, and a valid present empty ledger with premature `009` telemetry
objects. Every applicable inspection has an identical mutation-relevant
BEFORE/AFTER snapshot.

The assumed-role case creates one generated LOGIN role with no superuser,
database, role-creation, inheritance, replication, or row-security bypass
authority. It receives only target-database `CONNECT`, `SET TRUE` membership
in `sqag_migrator` with `ADMIN FALSE` and `INHERIT FALSE`, and a
database-local connection-time `role=sqag_migrator` setting. A direct
connection first proves the authenticated `session_user` is the generated
login while `current_user=sqag_migrator`. The test then invokes the unchanged
production migration script in a child interpreter with only the migrator
database URL among SQAG database selectors and with conflicting libpq
`PG*` selectors removed. No URL `options=`, in-process CLI call, or patched
connection factory is used. The CLI must exit 2 with only the generic
privacy-safe refusal before inspector, lock, DDL, or ledger mutation.

Every wrong-authority actual-CLI run must capture deterministic
read-only BEFORE/AFTER snapshots covering ledger rows and timestamps, applied/
pending/head state, all managed relations/tables/columns/constraints, index
semantics, qualified trigger multiplicity and linkage, routine
identity/body/security/config, and object/schema/database ACLs;
the snapshots must be identical and the CLI must fail before mutation.
After the assumed-role refusal, all generated-role sessions are closed, the
database-local role setting is reset, membership and `CONNECT` are revoked,
and the role is dropped. The test proves no role, membership, database ACL,
`pg_db_role_setting`, shared dependency, or owned-object residue before
rechecking the clean `001`-`008` / pending-`009` preflight.

The causal transition is one disposable target and has no post-`009` helper
repair: complete the ACL/default-ACL fixture first, apply `001` through `008`,
take a mutation-relevant BEFORE snapshot, and execute the production preflight
script in a bounded child interpreter with a scrubbed minimal environment.
Require the actual PRE JSON to show exactly `001` through `008` applied and
only `009` pending, with an identical BEFORE/AFTER snapshot. Exercise every
wrong-authority actual-CLI negative, including the assumed-role
`session_user != current_user` case, with immutable snapshots; tear down that
role narrowly and prove no role, membership, database ACL, database-local
setting, owned-object, or related residue. Execute the actual PRE child process
again on the same clean target and require the same `001`-`008` / pending-`009`
report before applying `009`.

Apply `009` with the actual CLI through the dedicated migrator URL, immediately
prove the telemetry tables, indexes, trigger bindings, and migration-ledger
row directly from the catalog, then take a pre-POST snapshot and execute the
actual POST preflight child process with the dedicated migrator, runtime, and
maintenance URLs. Require exact final heads, zero pending IDs and blockers,
verified runtime and maintenance summaries, no URL/secret leakage, and an
identical read-only BEFORE/AFTER snapshot. Prove the v1 catalog/source/ACL
snapshot is unchanged and the v2 catalog/source/ACL/relation contract is
exact. Prove the runtime role is denied direct legal-hold SELECT. The causal
behavior must additionally prove linked held telemetry, enabled linked
`telemetry_event` holds, invalid telemetry fail-closed behavior, valid
unheld deletion, and same-workspace unrelated and wrong-workspace isolation.
Run the actual CLI a second time as an unchanged no-op with no ledger/object/
ACL mutation. A second POST is not required.

Live retention/delete verification is not a migration action. Verification
commands never grant themselves migration authority, create or populate the
ledger, execute migration files, or silently repair schema state.

## Existing Unledgered Schema

Do not run the migration command against a target containing any public
`sqag_` object without a trusted ledger. The reserved namespace is the
admission boundary: known, premature, and unknown managed objects require a
separate isolated comparison, data review, explicit baseline proposal, and
rollback point. Unrelated provider/public objects outside the reserved
namespace are allowed and are neither adopted nor changed. This repository
contains no automatic baseline or repair shortcut.

## CI Evidence

Pull-request CI uses a disposable PostgreSQL-17 service with no production
connectivity or provider credentials. It runs the focused ledger and privilege
matrix, static runtime-contract checks, the causal transition, and the full
repository test gate. CI must be checked at the exact PR head before
acceptance.

## Rollback

A failed migration transaction rolls back its SQL and ledger rows
automatically. Do not delete ledger rows, edit checksums, or run ad hoc down
migrations. Any future live rollback uses a separately approved
provider-level rollback point, followed by read-only preflight.

## Quote service admission registry

Migration 012 is additive source for the quote-internal database. It creates
only two registry tables, three indexes, two immutable-binding triggers, their
dedicated `sqag_quote_api_reject_binding_change()` invoker function, and
`sqag_quote_api_admission_lookup(text)`. The dedicated trigger function has
no PUBLIC, runtime or maintenance EXECUTE grant.
All objects belong to `sqag_migrator`. Sequence number is 11. No seed, tenant,
credential, backfill, environment switch or startup application is supplied.
The SQLite counterpart is loaded explicitly by synthetic fixtures only.

Runtime has only the column SELECT/UPDATE matrix in the
[privilege contract](runtime-privilege-contract.md) and routine EXECUTE.
It cannot select the verifier directly, change authority, insert, delete,
truncate or delegate privileges. PUBLIC and maintenance receive nothing new.
The routine is a one-ID lookup with a fixed search path and fully qualified
relations. Any code holding the shared runtime role can invoke it; this does
not enforce Python call-site secrecy or database-level tenant isolation.
Runtime can enumerate credential IDs and invoke the lookup for each, so the
column restriction does not prevent reading all verifiers through the routine.

Future application order, each step on the separately approved exact target:
preserve a recovery point and reconcile revocations; bind the reviewed source
checksum and target identity; obtain PRE with 011 applied and only 012 pending;
obtain exact-target owner application approval; invoke the existing forward
migration CLI once; obtain POST with zero pending IDs/blockers and exact column,
routine and object projections. Independent security review and disposable
PostgreSQL 17 qualification must precede application. Source approval alone
does not authorise any of these database operations.

A failed transaction aborts DDL, ACL and ledger together. After commit retain
the tables, ledger, counters and revocations. Keep service admission closed and
revert disabled code or fix forward. The dedicated binding function leaves all
pre-012 forensic routine dependencies unchanged: current code can start with
011 only, and an older app image using that forensic check can start after 012.
An older strict migration preflight still rejects the additional ledger entry
and objects; use current migration tooling for inspection. Application startup,
request and health checks stay scoped to forensic surfaces and never apply DDL.
The ledger-aware inspector fully verifies 012 only when its ledger entry exists;
the complete privilege verifier and live verification scripts require the final
head and will report 012 pending until explicitly applied. No DROP, down
migration, ledger edit, counter reset or backup restore is a rollback here.
Credential issuance, tenant provisioning, rotation/revoke execution, audit
retention binding, provider use, deployment and enablement need separate approvals.

CHECK fingerprints also recognise bounded integer BETWEEN expansion, safe
integral constant labels, modulo comparison parentheses and associative
AND/OR grouping with precedence preserved. Changed caps, operators, mixed
precedence and type-changing arithmetic casts remain significant.
