# SQAG Platform-Scoped Storage Mode

This runbook covers where the app keeps profiles, pricing references, quotes
and generated files. Local mode is the default and uses runtime storage under
`QUOTE_DATA_ROOT` and related local roots. The internal app runs database mode
with object artifacts: rows in Postgres and file bytes in S3-compatible object
storage. App data and artifacts have separate settings.

## Boundary

Swooshz Platform owns users, login, platform sessions, workspaces, membership
roles, app access, invites, and billing. SQAG stores only quote-generator app
data scoped to one workspace ID: the one in the signed SQAG platform session,
or, with staff password sign-in, the configured internal workspace
([staff access](internal-password-auth-mode.md)).

SQAG storage must not store raw platform launch tokens, provider tokens, raw
provider claims, auth codes, OIDC state, nonce, platform cookies, platform
session secrets, database passwords in logs, private local paths, or private
profile/pricing files in Git.

## Modes

Local mode is the default:

```powershell
$env:SQAG_STORAGE_MODE="local"
$env:SQAG_ARTIFACT_STORAGE_MODE="local"
```

Database mode requires a configured SQAG database URL and a signed-in session
that carries a workspace: a platform-launched one, as below, or a staff password
one, whose settings are in [staff access](internal-password-auth-mode.md).

```powershell
$env:SQAG_PLATFORM_LAUNCH_MODE="platform"
$env:SQAG_PLATFORM_BASE_URL="https://swooshz.com"
$env:SQAG_PUBLIC_BASE_URL="https://quote.swooshz.com"
$env:SQAG_STORAGE_MODE="database"
$env:SQAG_ARTIFACT_STORAGE_MODE="object"
$env:SQAG_DATABASE_URL="sqlite:///C:/path/to/local/sqag-storage.sqlite3"
```

SQLite remains the reviewed local-UAT migration path. The runtime also has a
Postgres/Neon-compatible metadata adapter boundary for workspace-scoped
profiles, pricing references, quote sessions, and object-artifact metadata.
Unsupported database URL schemes, missing drivers, connection failures, missing
schema, and missing workspace context fail closed with a generic app-facing
storage error and privacy-safe logs. `SQAG_ARTIFACT_STORAGE_MODE=database`
stores generated quote exports and file assets in workspace-scoped SQLite BLOB
rows for local-UAT and synthetic verifier coverage only; it is not a
hosted/protected/deploy readiness or production artifact path and is not part of
the Postgres metadata adapter.
`SQAG_ARTIFACT_STORAGE_MODE=object` requires database storage plus a configured
S3-compatible object backend. Object mode stores generated artifact bytes in the
object backend and safe workspace-owned metadata in the database; it must not
fall back to local artifacts or database BLOB artifacts when the provider is
missing, incomplete, unauthorized, or failing.

## Local pricing reference saves

The app prepares a complete pricing reference beside its current pack. Its
per-pack lock covers preparation, publication, and any interrupted save
recovery. A save takes effect when the complete new pack moves into place.
An interruption before that point leaves the previous pack or restores it at
the next app access. After publication, the app keeps the new pack and retries
cleanup of its old copy if needed. Corrupt storage returns a support reference.
Pricing lists leave out a damaged local pack or database row and log a support
reference for it, so one bad pack cannot stop profiles and pricing loading.
Detail, export, edit and quote use of that pack still fail closed with a support
reference. A confirmed delete also removes the pack's recovery folder, so lists
stop checking deleted packs.

The app uses the same lock for pricing detail, lists, export and quote
snapshots. Quote generation uses its own copy of the selected catalogue.
During a rollout, stop any older app writer before using the new save path.
Direct filesystem tools do not participate in the lock. Process-exit recovery
is covered by tests. Power-loss durability depends on the filesystem.

## Migration

SQLite remains the local-UAT migration path. Review the files in `migrations/`,
then apply them explicitly:

```powershell
$env:SQAG_DATABASE_URL="sqlite:///C:/path/to/local/sqag-storage.sqlite3"
python scripts/migrate_sqag_storage.py
```

Postgres/Neon-compatible metadata migrations are governed by the immutable
manifest, checksum ledger, advisory lock, read-only preflight, and operator
sequence in `docs/postgres-migration-runbook.md`. Do not apply individual SQL
files or silently baseline an existing schema. The app does not auto-run
migrations on startup.

## Backup, Restore, Retention, And Rollback Evidence

Database artifact mode is not a hosted/protected/deploy readiness path and is
not final production storage. The synthetic verifier remains useful as a
metadata-only local-UAT guard, but it cannot make DB/BLOB artifact storage
launch-ready:

```powershell
python scripts/verify_database_backup_restore.py
python scripts/check_production_readiness.py --with-backup-restore-evidence
```

The verifier creates synthetic SQLite rows and BLOB artifacts only. It backs up
and restores the database and database-artifact rows together, compares
metadata checksums and row counts, verifies workspace/session ownership metadata
survives restore, validates the machine-readable retention policy in
`docs/internal-alpha-retention-policy.json`, and verifies rollback to a prior
known-good synthetic state.

Verifier output is metadata-only. It must not include DB URLs, absolute private
paths, artifact bytes, generated quote contents, customer data, pricing/profile
payloads, staff emails, OAuth values, cookies, tokens, or API keys.

This evidence does not replace hosted smoke testing, hosted logging/monitoring,
or production object storage. Hosted/protected/deploy and production readiness
require object storage plus DB metadata, retention state, and backup/restore
evidence for DB rows and objects together.

## Object Artifact Mode

SQAG is the canonical operator-facing prefix for storage mode, object-storage
provider, and live-evidence environment variables. Pre-rename storage names are
not compatibility aliases and do not satisfy live-provider or
production-readiness evidence. Active runtime configuration uses
`SQAG_STORAGE_MODE`, `SQAG_ARTIFACT_STORAGE_MODE`, `SQAG_DATABASE_URL`, and
canonical `SQAG_OBJECT_STORAGE_*` names only.

The internal app stores its files in object artifact mode. The required
environment variable names are:

- `SQAG_OBJECT_STORAGE_PROVIDER`
- `SQAG_OBJECT_STORAGE_ENDPOINT_URL`
- `SQAG_OBJECT_STORAGE_BUCKET`
- `SQAG_OBJECT_STORAGE_REGION`
- `SQAG_OBJECT_STORAGE_ACCESS_KEY_ID`
- `SQAG_OBJECT_STORAGE_SECRET_ACCESS_KEY`

Only the names should appear in docs, diagnostics, tests, and readiness output.
Do not print or commit provider values, bucket values, endpoints, access keys,
secret keys, object keys, DB URLs, generated artifacts, uploaded content, or
private paths.

The S3-compatible adapter stores, retrieves and deletes files and checks their
workspace metadata and checksum. Repository tests run it against stubs, so they
do not prove live provider credentials, provider IAM policy, network
reachability, DB+object backup/restore, retention/delete jobs, alert delivery,
or production deployment operations.

The live-provider verifier is explicit opt-in. In addition to the provider env
names above, it requires `SQAG_LIVE_OBJECT_STORAGE_EVIDENCE` to be enabled by an
operator in the execution environment. The repo-controlled Python dependencies
in `requirements.txt` include pinned `boto3`/`botocore` plus compatible pinned
transitive packages so the S3-compatible provider path is reproducible from repo
dependencies. Real provider values still belong only in the host secret manager
or operator environment, never in Git. The verifier stores, retrieves, checks,
and deletes synthetic XLSX/PDF bytes only, and its output is metadata-only. It
must not print or commit provider values, object keys, generated artifact bytes,
DB URLs, private paths, customer data, uploaded content, or secrets.

```powershell
python -m pip install --only-binary=:all: -r requirements.txt
python scripts/verify_live_object_storage_provider.py
python scripts/check_production_readiness.py --with-live-object-storage-provider-evidence
```

Without complete provider configuration and the live-evidence opt-in, the
verifier fails closed and production readiness remains false. A test-injected or
synthetic backend can exercise verifier logic, but it is not live-provider
evidence and cannot satisfy hosted/protected/deploy readiness.

## Production Database Readiness Boundary

SQLite remains local-UAT and synthetic verifier storage only. The hosted
database is Neon/Postgres-compatible metadata storage for workspace-scoped
profiles, pricing references, quote sessions, and object artifact metadata.
The database stores rows and metadata only; generated
XLSX/PDF bytes stay in object storage.

`scripts/verify_production_database_provider.py` is the current metadata-only
production database boundary checker. It classifies the configured database URL
family without printing the value, verifies the repo-declared metadata migration
tables by file name only, and confirms the Postgres/Neon-compatible runtime
adapter boundary for metadata rows. Live DB evidence remains a separate explicit
opt-in gate: without `SQAG_LIVE_DATABASE_EVIDENCE`, the verifier does not
connect to a live database and fails closed.

With the opt-in, an operator supplies DB values outside Git/chat and the verifier
runs sanitized live Postgres/Neon evidence using synthetic, namespaced metadata
rows only. It checks the runtime-required workspace app metadata tables and
object-artifact metadata table, inserts/reads/updates/deletes synthetic
profile/pricing/session/object metadata for two workspaces, proves workspace
isolation, and cleans up the synthetic rows. It does not require DB-BLOB artifact
tables, does not store generated XLSX/PDF artifact bytes in the database, and
does not touch R2/object storage. Output remains booleans/counts/schema version
only and omits DB URLs, hostnames, usernames, provider values, object keys,
artifact bytes, private paths, and tenant/customer/staff/profile/pricing data.

Passing this DB evidence can drop only the `postgres_neon_database_evidence_missing`
blocker. It does not make SQAG production-ready. Remaining blockers still include
live DB+object backup/restore, live retention/delete, hosted logging/monitoring,
hosted smoke, production deployment operations, live Platform-to-SQAG launch
smoke, session/business hardening, and the final production audit.

Object artifact lifecycle evidence is synthetic/stubbed only:

```powershell
python scripts/verify_object_artifact_lifecycle.py
python scripts/check_production_readiness.py --with-object-storage-evidence --with-object-artifact-lifecycle-evidence --with-live-object-storage-provider-evidence
```

The lifecycle verifier uses synthetic SQLite metadata and the in-memory object
backend to check metadata backup/restore, restored object retrieval, missing
object detection, checksum mismatch detection, tombstoned artifact denial,
wrong-workspace denial, and local staging cleanup. It does not prove live
provider retention/delete, live DB+object backup/restore, production alerts, or
host operations. Object mode must not fall back to local artifacts or database
BLOB artifacts when object storage is unavailable, stale, deleted, corrupt,
unauthorized, or failing.

Live DB+object backup/restore evidence has an opt-in operator drill path:

```powershell
python scripts/verify_live_db_object_backup_restore.py
```

The drill remains fail-closed unless `SQAG_LIVE_DB_OBJECT_BACKUP_RESTORE_EVIDENCE`
is enabled, the active DB/object env names and restore DB/object env names are
present, active and restore targets are distinct, and backup ownership plus
restore-window decision markers are present. Missing or non-isolated restore
targets report `blocked_isolated_restore_target_missing`; missing backup
ownership or restore-window decisions report
`blocked_backup_restore_decision_missing`.

When enabled by an operator, the drill uses synthetic namespaced metadata rows
and one tiny synthetic generated artifact payload only. It applies the existing
guarded SQAG metadata migrations where needed, writes active DB metadata plus an
active object, then probes the restore DB and restore object backend before any
restore writes. The restore DB must not see the active synthetic profile,
pricing, session, or object metadata rows, and the restore object backend must
not read the active synthetic object; either visibility fails closed with a
sanitized blocker. Only after those live synthetic visibility checks pass does
the drill restore equivalent synthetic rows and bytes into isolated restore
targets, verify checksum/content type/byte size and DB+object metadata pairing,
prove workspace isolation, and delete the synthetic rows and objects from both
active and restore targets. Cleanup failure, restore mismatch, non-isolated
targets, missing env, missing decisions, DB write/read failure, or object
write/read failure all fail closed. Reports contain only schema/status booleans,
counts, blocker IDs, and privacy booleans; they must not include DB URLs,
hostnames, usernames, passwords, provider values, bucket names, object keys,
access keys, artifact bytes, private paths, tenant data, generated quote
contents, backup dumps, or restore dumps.

A passing non-test-injected drill can remove only
`db_object_backup_restore_live_evidence_missing`. `production_ready=false`
remains until live retention/delete evidence, hosted logging/monitoring and
alert delivery, hosted smoke evidence, production deployment operations
evidence, live Platform-to-SQAG launch smoke, session/business hardening, and
the final production audit are complete.

Live retention/delete evidence has an opt-in operator drill path:

```powershell
python scripts/verify_live_retention_delete.py
```

The drill remains fail-closed unless `SQAG_LIVE_RETENTION_DELETE_EVIDENCE=1`,
`SQAG_DATABASE_URL`, `SQAG_STORAGE_MODE=database`,
`SQAG_ARTIFACT_STORAGE_MODE=object`, and the canonical
`SQAG_OBJECT_STORAGE_*` env names are present in the execution environment.
It validates those runtime modes before writing synthetic rows or objects. It
uses the active SQAG Postgres-compatible metadata DB and active object backend
only, with synthetic namespaced rows and one tiny synthetic generated artifact
object. It verifies active DB metadata, object write/read,
checksum/content type/byte size, DB+object metadata pairing, workspace-scoped
access, and an active runtime export download through
`quote_session_export_artifact()` before tombstone/delete. It then verifies
runtime tombstone/delete behavior, denied deleted downloads, missing object
fail-closed handling, wrong-workspace denial, repeated delete safety, and
cleanup. Missing env, wrong runtime mode, DB/schema failure, object write/read
failure, active runtime download failure, metadata/object mismatch,
tombstone/delete mismatch, wrong-workspace access, missing-object handling,
repeated delete safety failure, or cleanup failure all fail closed.

Reports contain only schema/status booleans, counts, blocker IDs, and privacy
booleans. They must not include DB URLs, hostnames, usernames, passwords,
connection strings, endpoints, bucket names, provider values, object keys,
access keys, secret keys, OAuth values, cookies/tokens, private paths,
tenant/customer/staff/profile/pricing data, generated quote contents, artifact
bytes, backup dumps, restore dumps, or secrets. A passing non-test-injected
run can remove only `object_retention_delete_live_evidence_missing`;
`production_ready=false` remains until hosted logging/monitoring and alert
delivery, hosted smoke evidence, production deployment operations evidence,
live Platform-to-SQAG launch smoke, session/business hardening, and the final
production audit are complete.

## Maintenance Tools

Nothing runs these on a schedule or at startup. A run against the live app needs
the owner's OK naming it.

- `scripts/migrate_inline_draft_files_to_object_storage.py --workspace-id <id>`
  moves draft reference files that an older quote row still holds inline into
  object storage. It needs `SQAG_DATABASE_URL` and object artifact mode, and only
  counts rows unless `--apply` is given. `--limit` takes 1 to 1000 rows (default
  100) and `--after-session-id` continues from the last run's `next_cursor`. It
  reports candidate, migrated, failed and remaining counts. A row that fails
  keeps its inline files.
- `scripts/enforce_forensic_retention.py --workspace-id <id>` permanently deletes
  one workspace's old records, **whole saved quotes and their files included**.
  It takes exactly one of `--dry-run` and `--apply`.
  - **What `--apply` deletes**, once past its date:
    - Generation records: each AI draft, Excel or PDF attempt (a run), failed
      ones too, with its evidence, audit and activity events.
    - Whole saved quotes: when an expired run is the only run a quote has left,
      the quote goes with it, with every version, Excel, PDF and uploaded
      reference file. This includes a quote that was drafted but never generated.
    - Older versions of a quote that stays, with their files.
    - Closed feedback, with its history, audit and activity events.
    - Other audit and activity events, and old deletion receipts.
  - **The date it counts from:** three calendar years from the start of the run,
    the last closing of the feedback, the event, or the deletion a receipt
    records. Saving or editing a quote later does not move its date, so a quote
    saved today can go if its last run is over three years old. An activity event
    linked to a run or feedback takes the date that record had at the time.
  - **What it keeps:** anything under a legal hold, with the quote it belongs to;
    open feedback; a run with linked feedback, or with an evidence, audit or
    activity record not yet past its own date; a quote that still has another
    run, linked feedback or an activity event from outside the expired run; a
    quote with no run at all; and a kept quote's current version with its run.
    Closed feedback and other runs stop protecting a quote once they are deleted
    themselves, which can happen in the same run of the tool.
  - **The dry run does not mention quotes.** Neither does the `--apply` report:
    both only count records (`parents_processed` is runs and feedback together).
    List the quotes at risk separately before asking for the owner's OK.
  - **Which database:** `--use-configured-database` uses the Postgres one in
    `SQAG_MAINTENANCE_DATABASE_URL`; `--database-url` accepts only a local SQLite
    database. With neither, the tool uses (and creates) a local
    `forensics.sqlite3` under `QUOTE_DATA_ROOT` and `--apply` still reports
    `completed`, so that result says nothing about the live app.
  - **Size of one run:** `--batch-size` takes 1 to 500 (default 100), and one run
    scans at most 16 times the batch, never over 5,000 records.
- `scripts/enforce_log_retention.py --mode production` (90 days) or
  `--mode local_uat` (30 days) removes old `.jsonl` and `.md` logs, only with
  `--apply`. A custom `--log-root` must be repeated in `--expected-log-root`.
  `--legal-hold-manifest` names a file whose `held_relative_paths` are kept.

Retention periods for records and files are in
`docs/internal-alpha-retention-policy.json`. Its 30 days for logs is for local
testing only; the 90 days for live logs is in
`docs/hosted-observability-policy.json`. An error line may carry the staff
member's email (see [the privacy baseline](privacy-pdpa-gdpr-baseline.md)), so
treat a log file as personal data: never copy its lines into an issue, a pull
request or evidence, and let the log retention tool remove them.

## Workspace Scope

Database rows are keyed by the session's workspace ID (see
[Boundary](#boundary)). Profiles, pricing references, and quote sessions saved by workspace A
must not list, read, export, or delete from workspace B.

## Included App Data

The boundary covers:

- quote-company profile list, save, delete, and export payload resolution
- profile pack layout asset persistence when artifact database or object mode is
  enabled
- pricing-reference list, detail, save, delete, and export payload resolution
- pricing-reference visual asset persistence when artifact database or object
  mode is enabled
- quote-session list, read, save, delete, and download metadata resolution
- generated `quotation.xlsx` and optional `quotation.pdf` artifact persistence
  when artifact database mode is enabled
- generated `quotation.xlsx` and optional `quotation.pdf` object metadata when
  artifact object mode is enabled with a usable object backend
- object-mode generated artifact tombstone status, retention status, and
  synthetic lifecycle evidence for generated quote artifacts

Local profile/pricing/session/artifact behavior remains the default and continues
to use runtime storage. Database artifact mode enforces allowed generated
quote artifact names, workspace keys, and size limits. It does not store arbitrary
uploaded reference files as permanent artifacts.

## Out Of Scope

This does not add a platform admin dashboard, invites or member management,
SQAG-owned login/auth, fake login, billing, Stripe, deployment, DNS/TLS, public
signup, live object-storage credentials or provider accounts, private
profile/pricing files, arbitrary permanent uploads, or generated customer quotes
in Git.

## Disabled quote service registry

With `SQAG_QUOTE_API_SERVICE_ENABLED` exactly `true`, startup composes the
PostgreSQL registry in `webapp/quote_api_registry.py` with the rest of the
Quotation API ([startup composition](quotation-api-v1.md)); with the switch off
nothing composes it. It has no cache, automatic DDL or fallback. PostgreSQL migration
012 requires separate exact-target application approval; its SQLite counterpart
is synthetic-fixture-only and is absent from runtime startup migrations.
Both quote API transport flags retain their default-off behaviour. Registry
counter primitives do not create jobs, accept requests or dispatch providers.
See the [migration runbook](postgres-migration-runbook.md) before any database use.
