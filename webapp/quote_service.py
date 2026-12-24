"""Quote application service: requests, revisions, durable jobs and idempotency receipts.

One owner for the quotation API's persisted state (#306 slice D, migration 014). Commands
(create, draft, price, export) and reads (poll, basis, result, artifact) take an admitted
QuoteContext; the job runner claims durable jobs under a lease and runs the injected steps.
webapp/quote_api_composition.py composes it at application startup, only with the Quotation API
switch on; the v1 HTTP adapter (slice E) and the staff routes (slice D2) call it later. Records
returned are internal; slice E projects the caller views.

Admission order for a command: catalogue scope, audience and caller policy (SCOPE_DENIED,
before any lookup) -> workspace open (AUTH_REQUIRED) -> authority fence (AUTH_REQUIRED) ->
receipt replay (same body: the original receipt, no work; other body: IDEMPOTENCY_CONFLICT;
expired receipt: RESULT_EXPIRED) -> owner lookup (NOT_FOUND) -> expiry (RESULT_EXPIRED) ->
state rule (STATE_CONFLICT, BASIS_STALE) -> capture of the tenant's current pricing reference,
profile and tax (every job-creating command) -> for an export, the price job's reference is still
the active one and still holds the rows it priced on (BASIS_STALE, price again; a list that is
gone: PRICING_REFERENCE_UNAVAILABLE) -> quota charge (service callers: QUOTA_EXCEEDED or
RATE_LIMITED with a retry delay) -> compare-and-swap on state_revision, with the quota counters,
job and receipt written in the same transaction. A replay charges nothing.

Per-address count (owner E3 Q4-A and E5 Q3-A): admission counts every service call against its
address. A call comes off again (QuoteContext.uncount) only when the caller's own quota bounds it:
a command whose charge committed, a read whose unit did, and a 429 from a quota that came before any
file was decoded. Any other answer (a replay, a 503, a create capped once its files were decoded, every
other refusal) charged nothing, so it stays counted and the address limit bounds it.

Admission order for a read: catalogue scope -> id grammar and file kind (NOT_FOUND, not charged)
-> workspace -> authority fence (AUTH_REQUIRED) ->
one unit of the caller's read quota (RATE_LIMITED) -> owner, expiry and payload. A NOT_FOUND,
RESULT_EXPIRED or RESULT_NOT_READY after the charge keeps the charge.

Lock order, every transaction that takes more than one: claim lock (claims only) -> workspace ->
tenant -> caller -> request -> job -> upload, result or spend attempt. An export admission also takes
its price list's row FOR SHARE after the request and before the charge (StoredPriceLists). The only runner
transactions that take registry rows are the paid mark and each spend reservation (workspace,
then tenant, then caller FOR SHARE, before request and job).

Service job authority (#306 E4, migration 018): every service command records the authority
its job is admitted under (ServiceJobAuthority.bind, in the command's transaction). The worker
checks it again at claim (plain reads, never waiting), before the paid mark and before every
provider send (locked). A job whose tenant or caller was revoked, disabled or expired, whose
authority revision or client settings changed, whose operation left the caller's scopes, whose
workspace is not an active sandbox, or whose authority row is missing ends failed AUTH_REQUIRED
with no paid call and no attempt counted. Key rotation alone does not stop it. Claims, refusals,
spend attempts and job ends of service jobs write content-free events
(webapp.quote_service_spend.ServiceEvents) in the same transaction.

Paid step rule: the runner records the paid draft step and commits before calling the
drafter. A service draft reserves every provider send first (ServiceSpendLedger, one committed
`reserved` row per send under the locked fence) and settles it after. A job reclaimed while the
mark is set, or a drafter that raised, ends RECOVERY_REQUIRED and never makes a second paid call,
unless it is a service job with no spend attempt at all: then no send was made, so the mark is
cleared and the job reruns as unpaid work. Staff jobs have no ledger and always end
RECOVERY_REQUIRED. Unpaid steps rerun after a wait, three claims at most. At most max_running jobs run at once
under an unexpired lease, across every runner.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import wraps
import hashlib
import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable, Protocol

from webapp import model_intake
from webapp.api_catalogue import CATALOGUE, PATH_ID, API_LIMITS
from webapp.quote_api_auth import ERROR_STATUS
from webapp.quote_api_registry import (JOB_OPERATIONS, JobBinding, RegistryDenied, RegistryError, RegistryLimited,
                                       validate_policy)
from webapp.quote_context import QuoteContext
from webapp.quote_service_spend import ServiceSpendLedger, ServiceSpendOperation
from webapp.quote_states import JOB_TRANSITIONS, POLICY_TRANSITIONS


UPLOAD_SECONDS = 7 * 86400
RESULT_SECONDS = 30 * 86400
RECEIPT_SECONDS = 86400
LEASE_SECONDS = 900
MAX_ATTEMPTS = 3
RETRY_SECONDS = 5  # A failed job's first wait; each later one is twice as long.
# How long past its deadline a request's file stays, so a read that began just before it can end.
FILE_GRACE_SECONDS = 3600
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_INPUTS_BYTES = 65536
ACTIVE_STATES = ("drafting", "pricing", "generating")
# Jobs running at once across every runner: the qualified hosted number is measured at release.
DEFAULT_MAX_RUNNING = 1
CLAIM_LOCK_KEY = int.from_bytes(hashlib.sha256(b"sqag_quote_jobs\x1frunning_claims").digest()[:8],
                                byteorder="big", signed=True)
FORMATS = ("xlsx", "pdf")
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", re.ASCII)
_ID = re.compile(PATH_ID, re.ASCII)
# Codes a step may report (each a published v1 code). The runner alone sets RECOVERY_REQUIRED,
# RESULT_EXPIRED, CAPACITY_UNAVAILABLE (claims used up) and STATE_CONFLICT (inconsistent row).
STEP_ERROR_CODES = frozenset({"NEEDS_INPUT", "PRICING_REFERENCE_UNAVAILABLE", "DESIGN_REQUIRED", "ANALYSIS_FAILED"})

RENDER_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "application/pdf"})
_DESIGN_TYPES = RENDER_TYPES | {media for media, _ in model_intake.DESIGN_FORMATS.values()}
# What an expired request keeps of each design file, each only in its own shape, so no word stays in one.
_DESIGN_RECORD: dict[str, Callable[[Any], bool]] = {
    "media_type": lambda value: type(value) is str and value in _DESIGN_TYPES,
    "bytes": lambda value: type(value) is int and value >= 0,
    "sha256": lambda value: type(value) is str and re.fullmatch("[0-9a-f]{64}", value) is not None,
    "version": lambda value: type(value) is str and re.fullmatch("[0-9a-f]{32}", value) is not None,
}

REQUEST_COLUMNS = (
    "workspace_id", "request_id", "auth_mode", "tenant_id", "owner_subject", "caller_id", "caller_policy",
    "state", "state_revision", "basis_revision", "confirmed_basis_revision", "priced_basis_revision",
    "active_job_id", "authority_revision", "pricing_reference_id", "profile_id", "tax_rate", "inputs_json",
    "notes", "client_reference", "basis_json", "priced_json", "result_json", "created_at",
    "uploads_expire_at", "expires_at", "updated_at",
)
JOB_COLUMNS = (
    "workspace_id", "job_id", "request_id", "kind", "basis_revision", "state", "active", "formats",
    "attempts", "lease_token", "lease_expires_at", "paid_step", "error_code", "created_at", "updated_at",
)
RECEIPT_COLUMNS = ("body_digest", "operation", "request_id", "job_id", "expires_at")
JOB_AUTHORITY_COLUMNS = ("workspace_id", "job_id", "tenant_id", "caller_id", "operation", "authority_revision",
                         "settings_digest")


# The caller's next step when an export finds another active pricing reference than its price job's,
# or other rows in it.
PRICE_AGAIN_MESSAGE = ("The active pricing reference has changed since this request was priced. "
                       "Price it again, then export.")


class ServiceError(Exception):
    """A published v1 error code; the adapter maps it to its HTTP status. retry_after: whole
    seconds for a 429 cap (1 to 86400), computed from the database clock; None otherwise.
    message: fixed caller-safe text where the code alone does not say what to do; None otherwise.
    after_decode: the refused create had already decoded its files, so it stays in its address's count."""

    def __init__(self, code: str, *, retry_after: int | None = None, message: str | None = None):
        if code not in ERROR_STATUS:
            raise ValueError("Unknown error code")
        if retry_after is not None and (type(retry_after) is not int or not 1 <= retry_after <= 86400
                                        or ERROR_STATUS[code] != 429):
            raise ValueError("Invalid retry delay")
        self.code = code
        self.status = ERROR_STATUS[code]
        self.retry_after = retry_after
        self.message = message
        self.after_decode = False
        super().__init__(code)


class _Conflict(Exception):
    """A compare-and-swap lost a race; the transaction rolls back."""


# A read that passed the authority fence and was charged ends with one of these after its
# transaction commits, so the charge stands (it bounds id guessing). Other errors roll back.
_CHARGED_READ_REFUSALS = frozenset({"NOT_FOUND", "RESULT_EXPIRED", "RESULT_NOT_READY"})


@dataclass(frozen=True)
class _Refused:
    error: ServiceError


def _uncount(context: QuoteContext) -> None:
    if context.uncount is not None:
        context.uncount()


def _refused_by_quota(error: ServiceError) -> bool:
    """The caller's own quota refused the call before it cost a decode. A 503, or a cap met after the
    decode, charged nothing and no quota bounds its repeats."""
    return error.status == 429 and not error.after_decode


def _address_counted(command):
    """A service command: it comes off its address's count when the caller's quota charged or capped it."""
    @wraps(command)
    def run(self, context, *args, **kwargs):
        try:
            accepted = command(self, context, *args, **kwargs)
        except ServiceError as error:
            if _refused_by_quota(error):
                _uncount(context)
            raise
        if not accepted.replayed:
            _uncount(context)
        return accepted
    return run


@dataclass(frozen=True)
class CapturedAuthority:
    pricing_reference_id: str
    profile_id: str
    tax_rate: str | None  # None: blank tax, so the quote has no tax line.
    authority_revision: str


@dataclass(frozen=True)
class Accepted:
    """A command's receipt: the request and job it queued. replayed: an idempotent repeat."""
    request_id: str
    job_id: str
    operation: str
    replayed: bool = False


@dataclass(frozen=True)
class RequestRecord:
    workspace_id: str
    request_id: str
    auth_mode: str
    tenant_id: str
    owner_subject: str
    caller_id: str
    caller_policy: str
    state: str
    state_revision: int
    basis_revision: int
    confirmed_basis_revision: int | None
    priced_basis_revision: int | None
    active_job_id: str | None
    authority_revision: str
    pricing_reference_id: str
    profile_id: str
    tax_rate: str | None
    inputs_json: str
    notes: str | None
    client_reference: str | None
    basis_json: str | None
    priced_json: str | None
    result_json: str | None
    created_at: int
    uploads_expire_at: int
    expires_at: int
    updated_at: int

    def expired(self, now: int) -> bool:
        return self.state == "expired" or now >= self.expires_at

    def json(self, name: str) -> Any:
        text = getattr(self, name)
        return None if text is None else json.loads(text)

    def has_private_uploads(self) -> bool:
        inputs = self.json("inputs_json")
        return isinstance(inputs, dict) and inputs.get("private_uploads") is True


@dataclass(frozen=True)
class JobRecord:
    workspace_id: str
    job_id: str
    request_id: str
    kind: str
    basis_revision: int
    state: str
    active: int
    formats: str | None
    attempts: int
    lease_token: str | None
    lease_expires_at: int | None
    paid_step: str | None
    error_code: str | None
    created_at: int
    updated_at: int


@dataclass(frozen=True)
class JobClaim:
    workspace_id: str
    job_id: str
    request_id: str
    kind: str
    lease_token: str
    generation: int


@dataclass(frozen=True)
class StepOutcome:
    """ok: data is the step's JSON result. needs_input or failed: error_code says why."""
    status: str
    data: Any = None
    error_code: str | None = None

    def __post_init__(self):
        if self.status not in ("ok", "needs_input", "failed"):
            raise ValueError("Invalid step outcome")
        if self.status == "ok" and self.error_code is not None:
            raise ValueError("Invalid step outcome")
        if self.status != "ok" and self.error_code not in STEP_ERROR_CODES:
            raise ValueError("Invalid step outcome")


class QuoteSteps(Protocol):
    """The feature code the jobs run. draft is the paid AI step; price and export are not paid."""

    def draft(self, request: RequestRecord, *, spend=None) -> StepOutcome:
        """spend: a service job's ServiceSpendOperation, bound to every provider send the draft
        makes; None for a staff job."""

    def price(self, request: RequestRecord) -> StepOutcome: ...

    def export(self, request: RequestRecord, formats: tuple[str, ...], tax_rate: str | None) -> StepOutcome: ...


class Authority(Protocol):
    def fence(self, connection, context: QuoteContext, operation: str) -> None: ...

    def capture(self, connection, context: QuoteContext) -> CapturedAuthority: ...

    def charge(self, connection, context: QuoteContext, operation: str, *, check_only: bool = False) -> None:
        """Charge an admitted call to its quotas in this transaction, or raise. check_only: no writes."""


class PriceLists(Protocol):
    def digest(self, connection, workspace_id: str, reference_id: str) -> str | None:
        """The digest of the reference's live rows, as a price job records it in its data's
        `price_list`; None when the reference is gone or unreadable. The rows cannot change until
        the caller's transaction ends."""


class PostgresDialect:
    """PostgreSQL through an adapter that takes `?` placeholders; sessions run as sqag_runtime."""

    def sql(self, text: str) -> str:
        return text

    def begin(self, connection, role="sqag_runtime") -> None:
        row = _row(connection.execute(
            "select session_user as session_role, current_user as active_role").fetchone(),
            ("session_role", "active_role"))
        isolation = _row(connection.execute("show transaction_isolation").fetchone(), ("transaction_isolation",))
        if (row != {"session_role": role, "active_role": role}
                or isolation["transaction_isolation"] != "read committed"):
            raise ServiceError("CAPACITY_UNAVAILABLE")

    def unique_violation(self, exc: BaseException) -> bool:
        return getattr(exc, "sqlstate", None) == "23505"

    def lock_active_result_workspace(self, connection, workspace_id):
        row = connection.execute("select public.sqag_quote_api_lock_active_workspace(?) as active",
                                 (workspace_id,)).fetchone()
        return _row(row, ("active",))["active"] is True

    def lock_claims(self, connection) -> None:
        """Serialise job claims until commit. Only claims take this key, before any row lock."""
        connection.execute("select pg_catalog.pg_advisory_xact_lock(?)", (CLAIM_LOCK_KEY,))

    def require_result_custody(self, connection):
        from webapp.quote_api_readiness import verify_quote_api_readiness

        if not verify_quote_api_readiness(connection, Path(__file__).resolve().parents[1] / "migrations",
                                          require_results=True):
            raise ServiceError("CAPACITY_UNAVAILABLE")

    def require_service_custody(self, connection):
        from webapp.quote_api_readiness import verify_quote_api_readiness

        if not verify_quote_api_readiness(connection, Path(__file__).resolve().parents[1] / "migrations",
                                          require_service_custody=True):
            raise ServiceError("CAPACITY_UNAVAILABLE")

    def now(self, connection) -> int:
        """The database's own clock, in whole seconds."""
        row = connection.execute("select floor(extract(epoch from clock_timestamp()))::bigint as now").fetchone()
        return int(_row(row, ("now",))["now"])

    def cleanup_granted(self, connection) -> bool:
        """Migration 020 is applied: this session may delete old service events and read job states."""
        row = connection.execute(
            "select pg_catalog.has_table_privilege('public.sqag_quote_api_events', 'DELETE') and "
            "pg_catalog.has_column_privilege('public.sqag_quote_jobs', 'state', 'SELECT') as granted").fetchone()
        return _row(row, ("granted",))["granted"] is True


class SQLiteDialect(PostgresDialect):
    """Synthetic fixtures only: tables in main, transactions opened with `begin immediate`."""

    def sql(self, text: str) -> str:
        return (text.replace("public.", "").replace(" for update of r skip locked", "")
                .replace(" for update skip locked", "").replace(" for update", "").replace(" for share", ""))

    def begin(self, connection, role="sqag_runtime") -> None:
        if not connection.in_transaction:
            raise ServiceError("CAPACITY_UNAVAILABLE")

    def unique_violation(self, exc: BaseException) -> bool:
        import sqlite3
        return isinstance(exc, sqlite3.IntegrityError) and "UNIQUE" in str(exc)

    def lock_active_result_workspace(self, connection, workspace_id):
        # BEGIN IMMEDIATE already serialises the test transaction with workspace changes.
        return connection.execute(
            "select 1 from sqag_quote_workspaces where workspace_id=? and state='active' and sandbox=1",
            (workspace_id,),
        ).fetchone() is not None

    def lock_claims(self, connection) -> None:
        # BEGIN IMMEDIATE already serialises claim transactions.
        if not connection.in_transaction:
            raise ServiceError("CAPACITY_UNAVAILABLE")

    def require_result_custody(self, connection):
        from webapp.postgres_migrations import QUOTE_API_RESULT_TABLES, QUOTE_API_UPLOAD_TABLES

        names = sorted((*QUOTE_API_UPLOAD_TABLES, *QUOTE_API_RESULT_TABLES))
        rows = connection.execute("select name from sqlite_schema where type='table' and name in "
                                  f"({','.join('?' for _ in names)})", names)
        if sorted(row[0] for row in rows) != names:
            raise ServiceError("CAPACITY_UNAVAILABLE")

    def require_service_custody(self, connection):
        from webapp.postgres_migrations import QUOTE_API_SERVICE_CUSTODY_TABLES

        names = sorted(QUOTE_API_SERVICE_CUSTODY_TABLES)
        rows = connection.execute("select name from sqlite_schema where type='table' and name in "
                                  f"({','.join('?' for _ in names)})", names)
        if sorted(row[0] for row in rows) != names:
            raise ServiceError("CAPACITY_UNAVAILABLE")

    def now(self, connection) -> int:
        return int(connection.execute("select strftime('%s', 'now')").fetchone()[0])

    def cleanup_granted(self, connection) -> bool:
        return True  # A fixture file has no roles.


def _row(row, columns) -> dict[str, Any]:
    if row is None:
        raise ServiceError("CAPACITY_UNAVAILABLE")
    if hasattr(row, "keys"):
        return {key: row[key] for key in columns}
    return dict(zip(columns, row))


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def body_digest(body: dict[str, Any]) -> str:
    """Digest of the canonical command (sorted keys; files appear as their SHA-256 digests)."""
    return hashlib.sha256(_dump(body).encode("utf-8")).hexdigest()


class _Store:
    """SQL shared by the service and the runner; every write is a compare-and-swap.
    jobs (a JobAuthority), when given: its released(connection, job) runs in the transaction that
    ends a job or clears its paid mark (spend attempts still `reserved` become `uncertain`), then
    its ended(connection, job, state, error_code) in the transaction that moves a job to completed
    or failed, so a job's end and its events commit together.
    failures: the JobFailures of the transactions this store writes in, when failed jobs are told of."""

    def __init__(self, dialect, *, jobs=None, failures=None):
        self.d = dialect
        self._jobs = jobs
        self._failures = failures

    def x(self, connection, text, params=()):
        return connection.execute(self.d.sql(text), tuple(params))

    def workspace_open(self, connection, context: QuoteContext) -> None:
        rows = self.x(connection, "select state, sandbox from public.sqag_quote_workspaces where workspace_id=?",
                      (context.workspace_id,)).fetchall()
        if not rows:
            # A staff workspace without a row is open; a service caller needs an open sandbox row.
            if context.auth_mode == "staff":
                return
            raise ServiceError("AUTH_REQUIRED")
        row = _row(rows[0], ("state", "sandbox"))
        if row["state"] != "active" or (context.auth_mode == "service" and row["sandbox"] != 1):
            raise ServiceError("AUTH_REQUIRED")

    def lock_result_workspace(self, connection, workspace_id):
        if not self.d.lock_active_result_workspace(connection, workspace_id):
            raise ServiceError("AUTH_REQUIRED")

    def request(self, connection, workspace_id, request_id, *, lock=False) -> RequestRecord | None:
        rows = self.x(connection, "select " + ", ".join(REQUEST_COLUMNS) +
                      " from public.sqag_quote_requests where workspace_id=? and request_id=?" +
                      (" for update" if lock else ""), (workspace_id, request_id)).fetchall()
        return RequestRecord(**_row(rows[0], REQUEST_COLUMNS)) if rows else None

    def owned_request(self, connection, context, request_id, *, lock=False) -> RequestRecord:
        record = self.request(connection, context.workspace_id, request_id, lock=lock)
        if record is None or not context.owns(
                auth_mode=record.auth_mode, tenant_id=record.tenant_id, workspace_id=record.workspace_id,
                owner_subject=record.owner_subject, caller_id=record.caller_id):
            raise ServiceError("NOT_FOUND")
        return record

    def job(self, connection, workspace_id, job_id, *, lock=False) -> JobRecord | None:
        rows = self.x(connection, "select " + ", ".join(JOB_COLUMNS) +
                      " from public.sqag_quote_jobs where workspace_id=? and job_id=?" +
                      (" for update" if lock else ""), (workspace_id, job_id)).fetchall()
        return JobRecord(**_row(rows[0], JOB_COLUMNS)) if rows else None

    def update_request(self, connection, record: RequestRecord, now: int, **changes) -> RequestRecord:
        state = changes.get("state", record.state)
        if state != record.state and state not in POLICY_TRANSITIONS[record.caller_policy][record.state]:
            raise _Conflict()
        changes.update(state_revision=record.state_revision + 1, updated_at=max(now, record.updated_at))
        names = sorted(changes)
        cursor = self.x(connection, "update public.sqag_quote_requests set " +
                        ", ".join(f"{name}=?" for name in names) +
                        " where workspace_id=? and request_id=? and state_revision=?",
                        [changes[name] for name in names] +
                        [record.workspace_id, record.request_id, record.state_revision])
        if cursor.rowcount != 1:
            raise _Conflict()
        return RequestRecord(**{**record.__dict__, **changes})

    def update_job(self, connection, job: JobRecord, now: int, **changes) -> JobRecord:
        state = changes.get("state", job.state)
        if state != job.state and state not in JOB_TRANSITIONS[job.state]:
            raise _Conflict()
        if state in ("completed", "failed"):
            changes.update(active=0, lease_token=None, lease_expires_at=None, paid_step=None)
        changes["updated_at"] = max(now, job.updated_at)
        names = sorted(changes)
        # The lease token is the fence: a reclaimed or closed job no longer matches.
        cursor = self.x(connection, "update public.sqag_quote_jobs set " +
                        ", ".join(f"{name}=?" for name in names) +
                        " where workspace_id=? and job_id=? and state=? and attempts=? and "
                        "coalesce(lease_token, '')=?",
                        [changes[name] for name in names] +
                        [job.workspace_id, job.job_id, job.state, job.attempts, job.lease_token or ""])
        if state == "failed" and self._failures is not None:
            self._failures.add(job, changes["error_code"])
        if cursor.rowcount != 1:
            raise _Conflict()
        ended = state != job.state and state in ("completed", "failed")
        if self._jobs is not None and (ended or (job.paid_step is not None and changes.get("paid_step", 1) is None)):
            # No job leaves running or its paid mark with a send whose outcome was never recorded.
            self._jobs.released(connection, job)
        if self._jobs is not None and ended:
            self._jobs.ended(connection, job, state, changes.get("error_code"))
        return JobRecord(**{**job.__dict__, **changes})

    def job_authority(self, connection, workspace_id, job_id) -> JobBinding | None:
        rows = self.x(connection, "select " + ", ".join(JOB_AUTHORITY_COLUMNS) +
                      " from public.sqag_quote_job_authority where workspace_id=? and job_id=?",
                      (workspace_id, job_id)).fetchall()
        if len(rows) > 1:
            raise ServiceError("CAPACITY_UNAVAILABLE")
        if not rows:
            return None
        row = _row(rows[0], JOB_AUTHORITY_COLUMNS)
        return JobBinding(**{name: row[name] for name in JOB_AUTHORITY_COLUMNS if name != "job_id"})

    def active_service_jobs(self, connection, context: QuoteContext) -> int:
        """The tenant's active service jobs. Callers hold the tenant row lock first, so every job
        an earlier admission inserted has committed; a stale read over-counts, never under-counts."""
        row = self.x(connection, "select count(*) as n from public.sqag_quote_jobs j "
                     "join public.sqag_quote_requests r on r.workspace_id=j.workspace_id "
                     "and r.request_id=j.request_id where j.workspace_id=? and j.active=1 "
                     "and r.auth_mode='service' and r.tenant_id=?",
                     (context.workspace_id, context.tenant_id)).fetchone()
        return int(_row(row, ("n",))["n"])

    def running_jobs(self, connection, now: int) -> int:
        """Jobs running under an unexpired lease, in every workspace. An elapsed lease is reclaimable."""
        row = self.x(connection, "select count(*) as n from public.sqag_quote_jobs "
                     "where state='running' and lease_expires_at > ?", (now,)).fetchone()
        return int(_row(row, ("n",))["n"])

    def files_released(self, connection, workspace_id, request_id, deadline: str, now: int) -> bool:
        """The request's deadline column is past with its grace, so no read of these files can start,
        and none of its jobs is queued or running. A maintenance read: no request content."""
        rows = self.x(connection, f"select {deadline} from public.sqag_quote_requests "
                      "where workspace_id=? and request_id=?", (workspace_id, request_id)).fetchall()
        if len(rows) != 1 or now < _row(rows[0], (deadline,))[deadline] + FILE_GRACE_SECONDS:
            return False
        return not self.x(connection, "select job_id from public.sqag_quote_jobs where workspace_id=? and "
                          "request_id=? and state in ('queued','running')", (workspace_id, request_id)).fetchall()

    def insert_job(self, connection, record: RequestRecord, job_id: str, kind: str, formats: str | None,
                   now: int) -> None:
        self.x(connection, "insert into public.sqag_quote_jobs (workspace_id, job_id, request_id, kind, "
               "basis_revision, state, active, formats, attempts, created_at, updated_at) "
               "values (?,?,?,?,?,'queued',1,?,0,?,?)",
               (record.workspace_id, job_id, record.request_id, kind, record.basis_revision, formats, now, now))

    def close(self, connection, record: RequestRecord, job: JobRecord | None, now: int, *,
              request_state: str, error_code: str | None) -> None:
        """End the active job and move the request out of its active state, in one transaction."""
        if job is not None:
            self.update_job(connection, job, now, state="failed" if error_code else "completed",
                            error_code=error_code)
        changes = {"state": request_state, "active_job_id": None}
        if request_state == "expired":
            # Retention: the expired request keeps metadata only, never its quote content or a word the
            # client wrote: the details, their own reference and the names they gave their files.
            changes.update(basis_json=None, priced_json=None, result_json=None, notes=None,
                           confirmed_basis_revision=None, priced_basis_revision=None, client_reference=None,
                           inputs_json=_dump(_expired_inputs(record)))
        self.update_request(connection, record, now, **changes)


def _expired_inputs(record: RequestRecord) -> dict[str, Any]:
    """What an expired request keeps of its inputs: how each design file was checked and stored.

    A staff create checks only for a non-empty list and a stored row may be edited by hand, so anything
    else (text that is not JSON, an entry that is not an object, a list that is not one, any other field or
    shape) goes: it may hold a word the client wrote, and it must not stop the sweep."""
    try:
        inputs = record.json("inputs_json")
    except (ValueError, RecursionError):
        from webapp.server import write_local_log

        write_local_log("quote_service_inputs_unreadable", {"request_id": record.request_id})
        inputs = None
    inputs = inputs if isinstance(inputs, dict) else {}
    designs = inputs.get("designs")
    kept: dict[str, Any] = {"designs": [
        {name: design[name] for name, shaped in _DESIGN_RECORD.items() if shaped(design.get(name))}
        for design in (designs if isinstance(designs, list) else ()) if isinstance(design, dict)]}
    if inputs.get("private_uploads") is True:
        kept["private_uploads"] = True
    return kept


def job_reference(workspace_id: str, job_id: str) -> str:
    """The support reference of one job: the same on every poll and in every log entry about the job.

    Derived, so nothing stores it; the ids cannot be read back from it."""
    digest = hashlib.sha256("\n".join(("quotation-api-job", workspace_id, job_id)).encode("utf-8")).hexdigest()
    return "ERR-" + digest[:8].upper()


class JobFailures:
    """Tells `tell` of each job that ended failed, as (reference, kind, error_code), once the transaction
    that ended it has committed. `tell` must not raise."""

    def __init__(self, tell: Callable[[str, str, str], None]):
        self._tell = tell
        self._pending = threading.local()

    def begin(self) -> None:
        self._pending.jobs = []

    def add(self, job: JobRecord, error_code: str) -> None:
        self._pending.jobs.append((job_reference(job.workspace_id, job.job_id), job.kind, error_code))

    def committed(self) -> None:
        jobs, self._pending.jobs = self._pending.jobs, []
        for job in jobs:
            self._tell(*job)


class _Transactions:
    def __init__(self, connections, dialect, *, role="sqag_runtime", failures: JobFailures | None = None):
        self._connections = connections
        self._dialect = dialect
        self._role = role
        self._failures = failures

    def run(self, work: Callable[[Any], Any], *, retry_unique: bool = False) -> Any:
        """Run work in one transaction. A unique violation (a racing twin) retries once."""
        for attempt in range(2 if retry_unique else 1):
            if self._failures is not None:
                self._failures.begin()
            try:
                with self._connections() as connection:
                    self._dialect.begin(connection, self._role)
                    outcome = work(connection)
                if self._failures is not None:
                    self._failures.committed()
                return outcome
            except ServiceError:
                raise
            except _Conflict:
                raise ServiceError("STATE_CONFLICT") from None
            except Exception as exc:
                if retry_unique and attempt == 0 and self._dialect.unique_violation(exc):
                    continue
                raise
        raise ServiceError("CAPACITY_UNAVAILABLE")


class RegistryAuthority:
    """Service callers: the registry's locked fence, and the tenant policy captured at create."""

    def __init__(self, *, registry, dialect):
        self._registry = registry
        self._store = _Store(dialect)

    def fence(self, connection, context, operation):
        if context.auth_mode != "service":
            raise ServiceError("AUTH_REQUIRED")
        try:
            self._registry.revalidate(connection, context, operation)
        except RegistryDenied:
            raise ServiceError("AUTH_REQUIRED") from None
        except RegistryError:
            raise ServiceError("CAPACITY_UNAVAILABLE") from None

    def charge(self, connection, context, operation, *, check_only=False):
        """Sandbox quotas: the registry locks tenant then caller, rechecks authority, counts this
        tenant's active jobs from durable job rows under that lock, then charges or refuses."""
        if context.auth_mode != "service":
            raise ServiceError("AUTH_REQUIRED")
        try:
            self._registry.reserve(connection, context, operation, check_only=check_only,
                                   active_jobs=(lambda c: self._store.active_service_jobs(c, context))
                                   if operation in JOB_OPERATIONS else None)
        except RegistryLimited as limited:
            raise ServiceError(limited.code, retry_after=limited.retry_after) from None
        except RegistryDenied:
            raise ServiceError("AUTH_REQUIRED") from None
        except RegistryError:
            # A database or audit failure is unknown capacity, never a 429.
            raise ServiceError("CAPACITY_UNAVAILABLE") from None

    def capture(self, connection, context):
        rows = self._store.x(connection, "select policy_json from public.sqag_quote_api_tenants where tenant_id=?",
                             (context.tenant_id,)).fetchall()
        if len(rows) != 1:
            raise ServiceError("AUTH_REQUIRED")
        try:
            policy = validate_policy(_row(rows[0], ("policy_json",))["policy_json"])
        except RegistryError:
            raise ServiceError("PRICING_REFERENCE_UNAVAILABLE") from None
        return CapturedAuthority(policy["active_pricing_reference_id"], policy["active_profile_id"],
                                 policy["tax_rate"], context.authority_revision)


class StoredPriceLists:
    """`PriceLists` over the workspace's saved pricing references."""

    def __init__(self, *, dialect):
        self._store = _Store(dialect)

    def digest(self, connection, workspace_id, reference_id):
        from webapp.server import stored_price_list_digest

        # The share lock makes an admin's save or delete wait for the admission, and the admission
        # for a save already under way. A save takes no quote-service row, so the two cannot deadlock.
        rows = self._store.x(connection, "select payload_json from public.sqag_pricing_references "
                             "where workspace_id=? and reference_id=? for share",
                             (workspace_id, reference_id)).fetchall()
        return stored_price_list_digest(_row(rows[0], ("payload_json",))["payload_json"], reference_id) if rows else None


class AuthorityByMode:
    """Route the fence and capture to the authority for the context's auth mode."""

    def __init__(self, *, service: Authority | None = None, staff: Authority | None = None):
        self._by_mode = {"service": service, "staff": staff}

    def _pick(self, context) -> Authority:
        authority = self._by_mode.get(getattr(context, "auth_mode", None))
        if authority is None:
            raise ServiceError("AUTH_REQUIRED")
        return authority

    def fence(self, connection, context, operation):
        self._pick(context).fence(connection, context, operation)

    def capture(self, connection, context):
        return self._pick(context).capture(connection, context)

    def charge(self, connection, context, operation, *, check_only=False):
        self._pick(context).charge(connection, context, operation, check_only=check_only)


@dataclass(frozen=True)
class JobVerdict:
    """The worker fence's answer for one job. binding: the job's admitted authority, None for a
    staff job or a service job without its row. refused: the job must not run."""
    binding: JobBinding | None
    refused: bool


class JobAuthority(Protocol):
    """Service jobs' admitted authority, worker fence, spend ledger and events (ServiceJobAuthority).
    spend: the ServiceSpendLedger every service send is reserved in; None refuses service drafts."""

    spend: Any

    def released(self, connection, job: JobRecord) -> None: ...

    def bind(self, connection, context: QuoteContext, operation: str, job_id: str, now: int) -> None: ...

    def check(self, connection, record: RequestRecord, job_id: str, *, lock: bool) -> JobVerdict: ...

    def claimed(self, connection, record: RequestRecord, job_id: str, binding: JobBinding) -> None: ...

    def refused(self, connection, record: RequestRecord, job_id: str, binding: JobBinding | None) -> None: ...

    def ended(self, connection, job: JobRecord, state: str, error_code: str | None) -> None: ...


class ServiceJobAuthority:
    """Service jobs: the authority each was admitted under, the worker's fence and the job events.

    bind() records the admitting authority with the job, inside the command's locked fence.
    check() is the worker fence: lock=False at claim (plain reads, so a claim never waits on
    registry rows), lock=True before the paid mark and before every send (the workspace share
    lock, then tenant then caller FOR SHARE, before the request and job locks), so a suspension,
    revoke or policy change either commits first and the check refuses, or waits for it. `spend`
    is the job ledger every service send is reserved in. Staff jobs have no registry, no binding,
    no ledger and no events, so this is never a staff check: check() refuses a staff job, and the
    runner takes a staff fence of its own (none is composed, so it refuses staff jobs). It refuses to
    start until migration 018 is applied and its runtime grants are exact."""

    def __init__(self, *, connections, registry, dialect, events, spend: ServiceSpendLedger | None = None):
        self._registry = registry
        self._dialect = dialect
        self._store = _Store(dialect)
        self._events = events
        self.spend = spend if spend is not None else ServiceSpendLedger(dialect=dialect, events=events)
        try:
            _Transactions(connections, dialect).run(dialect.require_service_custody)
        except Exception:
            raise ServiceError("CAPACITY_UNAVAILABLE") from None

    def bind(self, connection, context, operation, job_id, now):
        try:
            binding = self._registry.job_binding(connection, context, operation)
        except RegistryDenied:
            raise ServiceError("AUTH_REQUIRED") from None
        except RegistryError:
            raise ServiceError("CAPACITY_UNAVAILABLE") from None
        if binding.workspace_id != context.workspace_id:
            raise ServiceError("AUTH_REQUIRED")
        values = {**binding.__dict__, "job_id": job_id, "created_at": now}
        names = (*JOB_AUTHORITY_COLUMNS, "created_at")
        self._store.x(connection, "insert into public.sqag_quote_job_authority (" + ", ".join(names) +
                      ") values (" + ",".join("?" for _ in names) + ")", tuple(values[name] for name in names))

    def check(self, connection, record, job_id, *, lock):
        if record.auth_mode != "service":
            return JobVerdict(None, True)
        binding = self._store.job_authority(connection, record.workspace_id, job_id)
        if binding is None or (binding.tenant_id, binding.caller_id) != (record.tenant_id, record.caller_id):
            return JobVerdict(binding, True)
        if lock:
            # The workspace share lock first (global order workspace, tenant, caller): an active sandbox only.
            workspace_open = self._dialect.lock_active_result_workspace(connection, record.workspace_id)
        try:
            self._registry.revalidate_job(
                connection, binding, caller_policy=record.caller_policy, lock="share" if lock else None)
        except RegistryDenied:
            return JobVerdict(binding, True)
        except RegistryError:
            raise ServiceError("CAPACITY_UNAVAILABLE") from None
        if not lock:
            # The claim reads the workspace after the registry rows: a service job needs an active sandbox row.
            rows = self._store.x(connection, "select state, sandbox from public.sqag_quote_workspaces "
                                 "where workspace_id=?", (record.workspace_id,)).fetchall()
            workspace_open = len(rows) == 1 and _row(rows[0], ("state", "sandbox")) == {"state": "active", "sandbox": 1}
        return JobVerdict(binding, workspace_open is not True)

    def _job_event(self, kind, outcome, record, job_id, binding):
        return {"kind": kind, "outcome": outcome, "workspace_id": record.workspace_id,
                "tenant_id": record.tenant_id, "caller_id": record.caller_id, "request_id": record.request_id,
                "job_id": job_id, "operation": None if binding is None else binding.operation}

    def claimed(self, connection, record, job_id, binding):
        self._events.stage(connection, self._job_event("job.claimed", "claimed", record, job_id, binding))

    def refused(self, connection, record, job_id, binding):
        self._events.stage(connection, self._job_event("authority.refused", "AUTH_REQUIRED", record, job_id, binding))

    def ended(self, connection, job, state, error_code):
        record = self._store.request(connection, job.workspace_id, job.request_id)
        if record is None or record.auth_mode != "service":
            return
        binding = self._store.job_authority(connection, job.workspace_id, job.job_id)
        outcome = "completed" if state == "completed" else error_code
        self._events.stage(connection, self._job_event("job.ended", outcome, record, job.job_id, binding))

    def released(self, connection, job):
        record = self._store.request(connection, job.workspace_id, job.request_id)
        if record is None or record.auth_mode != "service":
            return
        binding = self._store.job_authority(connection, job.workspace_id, job.job_id)
        self.spend.quarantine(connection, record=record, job_id=job.job_id, binding=binding)


class QuoteService:
    """Commands and reads for quote requests. Owns admission order, state rules and receipts.

    price_lists: the live price lists an export is checked against; without it every export is refused
    (CAPACITY_UNAVAILABLE), as service work is without `jobs`.
    job_queued: called after each command commits, so a sleeping runner looks for the job at once.
    failures: told of each job that ends failed here (a request that expires with a job to run)."""

    def __init__(self, *, connections, dialect, authority: Authority, clock=time.time,
                 new_id: Callable[[str], str] | None = None, uploads=None, results=None,
                 jobs: JobAuthority | None = None, price_lists: PriceLists | None = None,
                 job_queued: Callable[[], None] = lambda: None, failures: JobFailures | None = None):
        if results is not None and uploads is None:
            raise ValueError("Private result custody requires private inputs")
        self._tx = _Transactions(connections, dialect, failures=failures)
        self._jobs = jobs
        self._price_lists = price_lists
        self._job_queued = job_queued
        self._store = _Store(dialect, jobs=jobs, failures=failures)
        self._authority = authority
        self._clock = clock
        self._new_id = new_id or (lambda prefix: prefix + secrets.token_hex(16))
        self._uploads = uploads
        self._results = results

    def _now(self) -> int:
        return int(self._clock())

    @staticmethod
    def _admit(context, operation) -> None:
        op = CATALOGUE.get(operation)
        if (type(context) is not QuoteContext or op is None or operation not in context.operations
                or context.auth_mode not in op.audiences or context.caller_policy not in op.caller_policies):
            raise ServiceError("SCOPE_DENIED")

    # Commands --------------------------------------------------------------------------

    def create(self, context, *, idempotency_key, inputs, notes=None, client_reference=None) -> Accepted:
        """Create from metadata for a staff-owned design that is already stored."""
        self._admit(context, "create")
        if context.auth_mode != "staff":
            raise ServiceError("DESIGN_REQUIRED")
        return self._create_with_stored_inputs(context, idempotency_key, inputs, notes, client_reference)

    def _create_with_stored_inputs(self, context, idempotency_key, inputs, notes, client_reference):
        self._admit(context, "create")
        if not isinstance(inputs, dict) or not isinstance(inputs.get("designs"), list) or not inputs["designs"]:
            raise ServiceError("DESIGN_REQUIRED")
        if "private_uploads" in inputs:
            raise ServiceError("INVALID_REQUEST")
        notes, client_reference = self._create_text(notes, client_reference)
        body = {"inputs": inputs, "notes": notes, "client_reference": client_reference}

        def apply(connection, now):
            return self._insert_create(connection, context, self._new_id("qr_"), inputs, notes, client_reference, now)

        return self._mutate(context, "create", None, idempotency_key, body, apply)

    @_address_counted
    def create_from_uploads(self, context, *, idempotency_key, raw_body) -> Accepted:
        """Dormant service entry point for the bounded v1 create body with original bytes.

        The body's shape is checked and its receipt looked up before any file is decoded: the
        digest covers each file as the SHA-256 of its base64 text, so a replay answers from its
        receipt, and a reused key with another body is IDEMPOTENCY_CONFLICT, with no decode
        (PR 510 G2 L6). Only a new command decodes and checks its files."""
        from webapp.quote_uploads import parse_upload_body

        self._admit(context, "create")
        if context.auth_mode != "service":
            raise ServiceError("SCOPE_DENIED")
        if self._uploads is None:
            raise ServiceError("CAPACITY_UNAVAILABLE")
        scope = self._mutation_scope(context, "create", None, idempotency_key)
        envelope = parse_upload_body(raw_body)
        notes, client_reference = self._create_text(envelope.notes, envelope.client_reference)
        body = {"designs": envelope.designs(), "notes": notes, "client_reference": client_reference}
        if envelope.quote_details is not None:
            body["quote_details"] = envelope.quote_details
        digest = body_digest(body)

        def readback(connection):
            self._authorise(connection, context, "create")
            return self._existing_receipt(connection, scope, digest, "create", self._now())

        def lookup(connection):
            receipt = readback(connection)
            if receipt is None:
                # A capped tenant's files are not decoded. reserve() checks again: a cap may be reached between.
                self._authority.charge(connection, context, "create", check_only=True)
            return receipt

        try:
            receipt = self._tx.run(lookup)
        except ServiceError:
            raise
        except Exception:
            raise ServiceError("CAPACITY_UNAVAILABLE") from None
        if receipt is not None:
            return receipt
        sources = envelope.decode()
        try:
            return self._create_from_sources(context, idempotency_key, envelope, sources, scope, body, readback)
        except ServiceError as error:
            error.after_decode = True
            raise

    def _create_from_sources(self, context, idempotency_key, envelope, sources, scope, body, readback):
        """Store the decoded files, then admit the create that owns them."""
        def reserve(connection):
            receipt = readback(connection)
            if receipt is not None:
                return receipt
            # A capped tenant is refused before any upload reservation or storage write. The
            # binding charge is the admission's below; a cap reached in between refuses there
            # and gives this attempt up.
            self._authority.charge(connection, context, "create", check_only=True)
            return self._uploads.reserve(connection, context, body_digest({"scope": scope}), body_digest(body),
                                         self._new_id("qr_"), sources, self._now())

        try:
            staged = self._tx.run(reserve, retry_unique=True)
            if isinstance(staged, Accepted):
                return staged
            self._uploads.transfer(staged, sources)
        except ServiceError:
            raise
        except Exception:
            raise ServiceError("CAPACITY_UNAVAILABLE") from None
        inputs = staged.inputs(sources)
        if envelope.quote_details is not None:
            inputs["quote_details"] = envelope.quote_details

        def apply(connection, now):
            request_id, job_id = self._insert_create(
                connection, context, staged.request_id, inputs, body["notes"], body["client_reference"],
                staged.admitted_at)
            self._uploads.attach(connection, context, staged, inputs)
            return request_id, job_id

        try:
            return self._mutate(context, "create", None, idempotency_key, body, apply,
                                admitted_at=staged.admitted_at)
        except ServiceError:
            # The admission rolled back, so no request holds the stored files: free them and the key.
            try:
                self._uploads.abandon(staged)
            except Exception:
                raise ServiceError("CAPACITY_UNAVAILABLE") from None
            raise
        except Exception:
            # The commit may have reached the database even though the connection failed.
            # Read back before returning a retryable outcome. The lease keeps the keys discoverable.
            try:
                receipt = self._tx.run(readback)
            except ServiceError:
                raise
            except Exception:
                receipt = None
            if receipt is None:
                raise ServiceError("CAPACITY_UNAVAILABLE") from None
            return receipt

    def _create_text(self, notes, client_reference):
        notes = self._notes(notes)
        if client_reference is not None and (
                type(client_reference) is not str or not 1 <= len(client_reference) <= 128
                or "\x00" in client_reference or any(0xD800 <= ord(char) <= 0xDFFF for char in client_reference)):
            raise ServiceError("INVALID_REQUEST")
        return notes, client_reference

    def _insert_create(self, connection, context, request_id, inputs, notes, client_reference, now):
        inputs_json = _dump(inputs)
        if len(inputs_json.encode("utf-8")) > MAX_INPUTS_BYTES:
            raise ServiceError("INVALID_REQUEST")
        captured = self._authority.capture(connection, context)
        self._authority.charge(connection, context, "create")
        job_id = self._new_id("qj_")
        straight = context.caller_policy == "straight_through"
        self._store.x(connection, "insert into public.sqag_quote_requests (workspace_id, request_id, auth_mode, "
                      "tenant_id, owner_subject, caller_id, caller_policy, state, active_job_id, "
                      "authority_revision, pricing_reference_id, profile_id, tax_rate, inputs_json, notes, "
                      "client_reference, created_at, uploads_expire_at, expires_at, updated_at) "
                      "values (?,?,?,?,?,?,?,'drafting',?,?,?,?,?,?,?,?,?,?,?,?)",
                      (context.workspace_id, request_id, context.auth_mode, context.tenant_id,
                       context.owner_subject, context.caller_id, context.caller_policy, job_id,
                       captured.authority_revision, captured.pricing_reference_id, captured.profile_id,
                       captured.tax_rate, inputs_json, notes, client_reference, now, now + UPLOAD_SECONDS,
                       now + RESULT_SECONDS, now))
        record = self._store.request(connection, context.workspace_id, request_id)
        self._store.insert_job(connection, record, job_id, "straight_through" if straight else "draft",
                               "xlsx" if straight else None, now)
        return request_id, job_id

    @_address_counted
    def draft(self, context, request_id, *, idempotency_key, notes=None) -> Accepted:
        """Queue a new basis revision (new notes for a changed design)."""
        self._admit(context, "draft")
        notes = self._notes(notes)

        def apply(connection, now):
            record = self._locked_request(connection, context, request_id, now)
            if now >= record.uploads_expire_at:
                raise ServiceError("RESULT_EXPIRED")
            transitions = POLICY_TRANSITIONS[record.caller_policy][record.state]
            if record.state not in CATALOGUE.get("draft").from_states or "drafting" not in transitions:
                raise ServiceError("STATE_CONFLICT")
            # A redraft is a new analysis: it captures the tenant's current pricing reference,
            # profile and tax, so a client can redraft after an admin changed them (owner Q2).
            captured = self._authority.capture(connection, context)
            # A redraft reruns the paid analysis, so it counts toward the day's accepted requests.
            self._authority.charge(connection, context, "draft")
            job_id = self._new_id("qj_")
            straight = record.caller_policy == "straight_through"
            changes = {"state": "drafting", "active_job_id": job_id, "basis_revision": record.basis_revision + 1,
                       "confirmed_basis_revision": None, "priced_basis_revision": None, "basis_json": None,
                       "priced_json": None, "result_json": None, **self._captured(captured)}
            if notes is not None:
                changes["notes"] = notes
            record = self._store.update_request(connection, record, now, **changes)
            self._store.insert_job(connection, record, job_id, "straight_through" if straight else "draft",
                                   "xlsx" if straight else None, now)
            return record.request_id, job_id

        return self._mutate(context, "draft", request_id, idempotency_key, {"notes": notes}, apply)

    @_address_counted
    def price(self, context, *, idempotency_key, quote_request_id, basis_revision, confirmed_basis_revision):
        """Confirm the current basis revision and queue pricing. Like create and redraft, it
        recaptures the tenant's current pricing reference, profile and tax in its locked admission,
        so the job runs on today's settings with no redraft (owner E5 Q2 B, INT-SQAG-202612140018);
        the job's authority row records the digest of those same settings."""
        self._admit(context, "price")
        revisions = self._revisions(basis_revision, confirmed_basis_revision)
        body = {"quote_request_id": quote_request_id, "basis_revision": revisions[0],
                "confirmed_basis_revision": revisions[1]}

        def apply(connection, now):
            record = self._locked_request(connection, context, quote_request_id, now)
            if record.state != "awaiting_confirmation" or "pricing" not in POLICY_TRANSITIONS[
                    record.caller_policy][record.state]:
                raise ServiceError("STATE_CONFLICT")
            if not revisions[0] == revisions[1] == record.basis_revision or record.basis_json is None:
                raise ServiceError("BASIS_STALE")
            captured = self._authority.capture(connection, context)
            self._authority.charge(connection, context, "price")
            job_id = self._new_id("qj_")
            record = self._store.update_request(connection, record, now, state="pricing", active_job_id=job_id,
                                                confirmed_basis_revision=record.basis_revision,
                                                priced_basis_revision=None, priced_json=None,
                                                **self._captured(captured))
            self._store.insert_job(connection, record, job_id, "price", None, now)
            return record.request_id, job_id

        return self._mutate(context, "price", quote_request_id, idempotency_key, body, apply,
                            path_has_id=False)

    @_address_counted
    def export(self, context, request_id, *, idempotency_key, basis_revision, confirmed_basis_revision, formats):
        """Queue the estimate files for the priced, confirmed revision. It recaptures the current
        profile and tax as price does (owner E5 Q2 B). The line prices are the price job's, so an
        export is refused, before any charge or work, once another pricing reference is the active
        one (owner decision INT-SQAG-202612140024) or its rows were edited (INT-SQAG-202612160003);
        pricing again runs on the live rows. An admitted export finishes on the rows it was priced on."""
        self._admit(context, "export")
        revisions = self._revisions(basis_revision, confirmed_basis_revision)
        if (type(formats) not in (list, tuple) or not formats or len(set(formats)) != len(formats)
                or any(item not in FORMATS for item in formats)):
            raise ServiceError("INVALID_REQUEST")
        canonical = tuple(item for item in FORMATS if item in formats)
        body = {"basis_revision": revisions[0], "confirmed_basis_revision": revisions[1], "formats": list(canonical)}

        def apply(connection, now):
            record = self._locked_request(connection, context, request_id, now)
            if record.state != "awaiting_confirmation" or "generating" not in POLICY_TRANSITIONS[
                    record.caller_policy][record.state]:
                raise ServiceError("STATE_CONFLICT")
            if not (revisions[0] == revisions[1] == record.basis_revision == record.confirmed_basis_revision
                    == record.priced_basis_revision) or record.priced_json is None:
                raise ServiceError("BASIS_STALE")
            captured = self._authority.capture(connection, context)
            # A priced request awaiting confirmation holds the reference its price job ran on.
            if captured.pricing_reference_id != record.pricing_reference_id:
                raise ServiceError("BASIS_STALE", message=PRICE_AGAIN_MESSAGE)
            self._require_priced_rows(connection, record)
            self._authority.charge(connection, context, "export")
            job_id = self._new_id("qj_")
            record = self._store.update_request(connection, record, now, state="generating", active_job_id=job_id,
                                                **self._captured(captured))
            self._store.insert_job(connection, record, job_id, "export", " ".join(canonical), now)
            return record.request_id, job_id

        return self._mutate(context, "export", request_id, idempotency_key, body, apply)

    def _require_priced_rows(self, connection, record: RequestRecord) -> None:
        """The live price list still holds the rows the price job ran on, and does until this commits."""
        if self._price_lists is None:
            raise ServiceError("CAPACITY_UNAVAILABLE")
        live = self._price_lists.digest(connection, record.workspace_id, record.pricing_reference_id)
        if live is None:
            # Pricing again would fail too, and would cost the caller a redraft.
            raise ServiceError("PRICING_REFERENCE_UNAVAILABLE")
        priced_on = record.json("priced_json").get("price_list") or {}
        if priced_on.get("digest") != live:
            raise ServiceError("BASIS_STALE", message=PRICE_AGAIN_MESSAGE)

    @staticmethod
    def _captured(captured: CapturedAuthority) -> dict[str, Any]:
        """The request columns a recapture sets: the settings the next job runs on."""
        return {"authority_revision": captured.authority_revision,
                "pricing_reference_id": captured.pricing_reference_id, "profile_id": captured.profile_id,
                "tax_rate": captured.tax_rate}

    @staticmethod
    def _notes(notes):
        if notes is None:
            return None
        if (type(notes) is not str or not notes or "\x00" in notes
                or any(0xD800 <= ord(char) <= 0xDFFF for char in notes)
                or len(notes.encode("utf-8")) > API_LIMITS["notes_utf8_bytes"]):
            raise ServiceError("INVALID_REQUEST")
        return notes

    @staticmethod
    def _revisions(*values):
        if any(type(value) is not int or value < 1 for value in values):
            raise ServiceError("INVALID_REQUEST")
        return values

    def _locked_request(self, connection, context, request_id, now) -> RequestRecord:
        record = self._store.owned_request(connection, context, request_id, lock=True)
        if record.expired(now):
            raise ServiceError("RESULT_EXPIRED")
        return record

    @staticmethod
    def _mutation_scope(context, operation, request_id, idempotency_key, path_has_id=True):
        if type(idempotency_key) is not str or not _KEY.fullmatch(idempotency_key):
            raise ServiceError("INVALID_REQUEST")
        if request_id is not None and (type(request_id) is not str or not _ID.fullmatch(request_id)):
            raise ServiceError("NOT_FOUND")
        path = CATALOGUE.get(operation).path
        if path_has_id and request_id is not None:
            path = path.replace("{id}", request_id)
        return (context.workspace_id, context.tenant_id, context.auth_mode, context.owner_subject,
                context.caller_id, "POST", path, idempotency_key)

    def _authorise(self, connection, context, operation, *, lock_result_workspace=False):
        if lock_result_workspace:
            self._store.lock_result_workspace(connection, context.workspace_id)
        else:
            self._store.workspace_open(connection, context)
        self._authority.fence(connection, context, operation)

    def _existing_receipt(self, connection, scope, digest, operation, now):
        rows = self._store.x(connection, "select " + ", ".join(RECEIPT_COLUMNS) +
                             " from public.sqag_quote_receipts where workspace_id=? and tenant_id=? and "
                             "auth_mode=? and owner_subject=? and caller_id=? and method=? and "
                             "resource_path=? and idempotency_key=?", scope).fetchall()
        if not rows:
            return None
        receipt = _row(rows[0], RECEIPT_COLUMNS)
        if now >= receipt["expires_at"]:
            raise ServiceError("RESULT_EXPIRED")
        if receipt["body_digest"] != digest or receipt["operation"] != operation:
            raise ServiceError("IDEMPOTENCY_CONFLICT")
        return Accepted(receipt["request_id"], receipt["job_id"], operation, replayed=True)

    def _mutate(self, context, operation, request_id, idempotency_key, body, apply, *, path_has_id=True,
                admitted_at=None):
        scope = self._mutation_scope(context, operation, request_id, idempotency_key, path_has_id)
        digest = body_digest(body)

        def work(connection):
            self._authorise(connection, context, operation)
            now = self._now()
            receipt = self._existing_receipt(connection, scope, digest, operation, now)
            if receipt is not None:
                return receipt
            new_request_id, job_id = apply(connection, now)
            if context.auth_mode == "service":
                # The job's admitted authority, read under this command's fence, commits with it.
                # Without a job authority the worker could not fence the job: refuse.
                if self._jobs is None:
                    raise ServiceError("CAPACITY_UNAVAILABLE")
                self._jobs.bind(connection, context, operation, job_id, now)
            received = now if admitted_at is None else admitted_at
            self._store.x(connection, "insert into public.sqag_quote_receipts (workspace_id, tenant_id, auth_mode, "
                          "owner_subject, caller_id, method, resource_path, idempotency_key, body_digest, operation, "
                          "request_id, job_id, authority_revision, created_at, expires_at) "
                          "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (*scope, digest, operation, new_request_id, job_id, context.authority_revision,
                           received, received + RECEIPT_SECONDS))
            return Accepted(new_request_id, job_id, operation)

        accepted = self._tx.run(work, retry_unique=True)
        self._job_queued()
        return accepted

    # Reads -----------------------------------------------------------------------------

    def _charged_read(self, context, operation, work, *, lock_result_workspace=False, charge=True):
        """Every read: workspace, fresh authority, one unit of the caller's read quota, then the
        read. A refusal after the charge commits with it; any other failure rolls it back."""
        def run(connection):
            self._authorise(connection, context, operation, lock_result_workspace=lock_result_workspace)
            if charge:
                self._authority.charge(connection, context, operation)
            try:
                return work(connection)
            except ServiceError as error:
                if error.code in _CHARGED_READ_REFUSALS:
                    return _Refused(error)
                raise

        try:
            outcome = self._tx.run(run)
        except ServiceError as error:
            if _refused_by_quota(error):
                _uncount(context)
            raise
        if charge:
            _uncount(context)
        if isinstance(outcome, _Refused):
            raise outcome.error
        return outcome

    def _read(self, context, operation, request_id, work):
        self._admit(context, operation)
        if type(request_id) is not str or not _ID.fullmatch(request_id):
            raise ServiceError("NOT_FOUND")

        def run(connection):
            record = self._store.owned_request(connection, context, request_id)
            if record.expired(self._now()):
                raise ServiceError("RESULT_EXPIRED")
            return work(connection, record)

        return self._charged_read(context, operation, run)

    def poll(self, context, job_id) -> dict[str, Any]:
        self._admit(context, "poll")
        if type(job_id) is not str or not _ID.fullmatch(job_id):
            raise ServiceError("NOT_FOUND")

        def run(connection):
            job = self._store.job(connection, context.workspace_id, job_id)
            if job is None:
                raise ServiceError("NOT_FOUND")
            record = self._store.owned_request(connection, context, job.request_id)
            if record.expired(self._now()):
                raise ServiceError("RESULT_EXPIRED")
            return {"job_id": job.job_id, "quote_request_id": job.request_id, "kind": job.kind,
                    "state": job.state, "error_code": job.error_code, "request_state": record.state,
                    "error_reference": (job_reference(job.workspace_id, job.job_id)
                                        if job.state == "failed" else None)}

        return self._charged_read(context, "poll", run)

    def basis(self, context, request_id) -> RequestRecord:
        return self._read(context, "basis", request_id, lambda connection, record: record)

    def result(self, context, request_id) -> Any:
        if getattr(context, "auth_mode", None) == "service":
            return self._read_private_result(context, request_id, "result").descriptors()

        def work(connection, record):
            if record.state != "completed":
                raise ServiceError("RESULT_NOT_READY")
            return record.json("result_json")

        return self._read(context, "result", request_id, work)

    def artifact(self, context, request_id, kind) -> Any:
        self._admit(context, "artifact")
        if kind not in FORMATS:
            raise ServiceError("NOT_FOUND")
        if context.auth_mode == "service":
            return self._read_private_artifact(context, request_id, kind)

        def work(connection, record):
            if record.state != "completed":
                raise ServiceError("RESULT_NOT_READY")
            artifacts = (record.json("result_json") or {}).get("artifacts") or {}
            if kind not in artifacts:
                raise ServiceError("NOT_FOUND")
            return artifacts[kind]

        return self._read(context, "artifact", request_id, work)

    def _read_private_result(self, context, request_id, operation, *, charge=True):
        self._admit(context, operation)
        # Before the fence and the read charge, as on every read (PR 510 G2 L5).
        if type(request_id) is not str or not _ID.fullmatch(request_id):
            raise ServiceError("NOT_FOUND")

        def work(connection):
            record = self._store.owned_request(connection, context, request_id, lock=True)
            if record.expired(self._now()):
                raise ServiceError("RESULT_EXPIRED")
            if self._results is None:
                raise ServiceError("RESULT_NOT_READY")
            result = self._results.current(connection, record)
            if record.expired(self._now()):
                raise ServiceError("RESULT_EXPIRED")
            return result

        try:
            return self._charged_read(context, operation, work, charge=charge,
                                      lock_result_workspace=self._results is not None)
        except Exception as exc:
            if isinstance(exc, ServiceError) and exc.code != "CAPACITY_UNAVAILABLE":
                raise
            raise self._result_unavailable(operation) from None

    def _read_private_artifact(self, context, request_id, kind):
        # One file read is one unit: the recheck after storage verification is not charged again.
        published = self._read_private_result(context, request_id, "artifact")
        if self._now() >= published.expires_at:
            raise ServiceError("RESULT_EXPIRED")
        item = next((item for item in published.files if item.artifact_kind == kind), None)
        if item is None:
            raise ServiceError("NOT_FOUND")
        failure = None
        try:
            self._results.verify(item)
        except ServiceError as exc:
            failure = exc.code
        except Exception:
            failure = "CAPACITY_UNAVAILABLE"
        if self._read_private_result(context, request_id, "artifact", charge=False) != published:
            raise ServiceError("RESULT_NOT_READY")
        if failure == "CAPACITY_UNAVAILABLE":
            raise self._result_unavailable("artifact")
        if failure is not None:
            raise ServiceError(failure)
        return published.descriptors()["artifacts"][kind]

    @staticmethod
    def _result_unavailable(operation, reference=None):
        from webapp.server import new_error_reference, write_local_log

        error = ServiceError("CAPACITY_UNAVAILABLE")
        error.error_reference = reference or new_error_reference()
        write_local_log("quote_service_result_unavailable", {"error_reference": error.error_reference,
                                                             "operation": operation})
        return error

    # Retention -------------------------------------------------------------------------

    def expire_due(self, *, limit=100) -> int:
        """Move requests past their deadline to expired and stop their active jobs."""
        def run(connection):
            now = self._now()
            rows = self._store.x(connection, "select workspace_id, request_id from public.sqag_quote_requests "
                                 "where state <> 'expired' and expires_at <= ? order by expires_at limit ? "
                                 "for update skip locked", (now, limit)).fetchall()
            for row in rows:
                key = _row(row, ("workspace_id", "request_id"))
                record = self._store.request(connection, key["workspace_id"], key["request_id"], lock=True)
                job = (self._store.job(connection, record.workspace_id, record.active_job_id, lock=True)
                       if record.active_job_id else None)
                self._store.close(connection, record, job, now, request_state="expired",
                                  error_code="RESULT_EXPIRED")
            return len(rows)

        return self._tx.run(run)


class StaffJobFence(Protocol):
    """The worker fence for staff jobs, composed when staff work moves onto the API. Same contract
    as JobAuthority.check: lock=False at claim, lock=True before the paid mark."""

    def check(self, connection, record: RequestRecord, job_id: str, *, lock: bool) -> JobVerdict: ...


class QuoteJobRunner:
    """Claims durable jobs under a lease and runs their steps; every advance is a fenced CAS.

    jobs: the service jobs' authority; without it every service job is refused at claim.
    staff_fence: the staff jobs' fence; without it every staff job is refused at claim (failed
    AUTH_REQUIRED, no step call, no event). The composed service has none (#306 E5, controller
    decision C2): its real staff fence ships with the move of staff work onto the API. The service
    job authority cannot be given as the staff fence.
    on_error: told of each step error the runner handles, as (step, error, the job's reference), before
    it settles the job; it must not raise. An error in the runner's own work is raised to the caller.
    failures: told of each job that ends failed here, whatever ended it.

    A failed job that may run again keeps its lease until its wait is over, so no runner on the same
    database takes it sooner; it holds its running slot meanwhile.

    stop() then free_in_hand() is how a process that is ending gives its job back: see each."""

    def __init__(self, *, connections, dialect, steps: QuoteSteps, clock=time.time,
                 new_token: Callable[[], str] | None = None, lease_seconds: int = LEASE_SECONDS, uploads=None,
                 results=None, max_running: int = DEFAULT_MAX_RUNNING, jobs: JobAuthority | None = None,
                 staff_fence: StaffJobFence | None = None,
                 on_error: Callable[[str, Exception, str], None] | None = None,
                 failures: JobFailures | None = None):
        if results is not None and uploads is None:
            raise ValueError("Private result custody requires private inputs")
        if isinstance(staff_fence, ServiceJobAuthority):
            raise ValueError("The service job authority is not a staff fence")
        if type(max_running) is not int or max_running < 1:
            raise ValueError("A positive running-job bound is required")
        self._max_running = max_running
        self._tx = _Transactions(connections, dialect, failures=failures)
        # Without a job authority or a staff fence, that mode's jobs are refused at claim (fail closed).
        self._jobs = jobs
        self._staff_fence = staff_fence
        self._on_error = on_error
        self._in_hand: JobClaim | None = None
        self._stopping = threading.Event()
        self._store = _Store(dialect, jobs=jobs, failures=failures)
        self._steps = steps
        self._clock = clock
        self._new_token = new_token or (lambda: secrets.token_hex(16))
        self._lease = lease_seconds
        self._uploads = uploads
        self._results = results

    def _now(self) -> int:
        return int(self._clock())

    def _handled(self, claim, step, error) -> None:
        if self._on_error is not None:
            self._on_error(step, error, job_reference(claim.workspace_id, claim.job_id))

    @staticmethod
    def _retry_at(job, now) -> int:
        """When a failed job may be claimed again; at once after its last try, for that claim to end it."""
        if job.attempts >= MAX_ATTEMPTS:
            return now
        # Times are whole seconds rounded down, so one more keeps the wait from falling short.
        return now + 1 + RETRY_SECONDS * 2 ** (job.attempts - 1)

    def run_once(self) -> bool:
        """Claim and run one job; False when nothing was runnable."""
        if self._stopping.is_set():
            return False
        self._in_hand = claim = self.claim()
        if claim is None:
            return False
        try:
            if not self._stopping.is_set():
                self.run(claim)
        finally:
            if self._stopping.is_set():
                # A job this run did not end goes back to the queue; ended or freed already, it is not ours.
                self._tx.run(lambda connection: self._free(connection, claim))
            self._in_hand = None
        return True

    def stop(self) -> None:
        """Claim no other job and start no paid call. The job in hand may still finish."""
        self._stopping.set()

    def free_in_hand(self) -> None:
        """Give the job in hand back now, instead of leaving it to its lease, for a process that cannot
        wait for it. Its thread may still be running: from here its writes and provider sends are refused."""
        claim = self._in_hand
        if claim is not None:
            self._tx.run(lambda connection: self._free(connection, claim))

    def _free(self, connection, claim) -> None:
        now = self._now()
        held = self._held(connection, claim, now, allow_elapsed_lease=True)
        if held is None:
            return
        job, record = held
        if job.paid_step is not None and not self._unsent(connection, job, record):
            # A provider call may be out and its answer is lost with this process: never send it again.
            self._store.close(connection, record, job, now, request_state="failed", error_code="RECOVERY_REQUIRED")
        else:
            self._store.update_job(connection, job, now, paid_step=None, lease_expires_at=now)

    def next_due(self) -> tuple[int | None, int | None]:
        """Seconds until a job can be claimed and until a request expires; None when there is none.

        What a runner with nothing to do may sleep for: no other process's work is told to it."""
        def run(connection):
            row = _row(self._store.x(
                connection, "select (select min(case when state='queued' then 0 else lease_expires_at end) "
                "from public.sqag_quote_jobs where state in ('queued','running')) as job_at, "
                "(select min(expires_at) from public.sqag_quote_requests where state <> 'expired') as expiry_at"
            ).fetchone(), ("job_at", "expiry_at"))
            now = self._now()
            return tuple(None if at is None else max(0, int(at) - now) for at in row.values())

        return self._tx.run(run)

    def claim(self) -> JobClaim | None:
        while True:
            outcome = self._tx.run(self._claim_one)
            if outcome != "closed":
                return outcome

    def _claim_one(self, connection):
        # The claim lock comes before any row lock and is held to commit, so two runners cannot
        # both see room under the bound. A job under an unexpired lease holds a running slot.
        self._store.d.lock_claims(connection)
        now = self._now()
        if self._store.running_jobs(connection, now) >= self._max_running:
            return None
        rows = self._store.x(connection, "select j.workspace_id, j.job_id from public.sqag_quote_jobs j "
                             "join public.sqag_quote_requests r on r.workspace_id=j.workspace_id "
                             "and r.request_id=j.request_id "
                             "where j.state='queued' or (j.state='running' and j.lease_expires_at <= ?) "
                             "order by j.created_at, j.job_id limit 1 for update of r skip locked", (now,)).fetchall()
        if not rows:
            return None
        key = _row(rows[0], ("workspace_id", "job_id"))
        job = self._store.job(connection, key["workspace_id"], key["job_id"], lock=True)
        now = self._now()
        if job is None or not (job.state == "queued" or (job.state == "running" and job.lease_expires_at <= now)):
            return "closed"
        record = self._store.request(connection, job.workspace_id, job.request_id)
        if record.active_job_id != job.job_id or record.state not in ACTIVE_STATES:
            self._store.update_job(connection, job, now, state="failed", error_code="STATE_CONFLICT")
            return "closed"
        if record.expired(now):
            self._store.close(connection, record, job, now, request_state="expired", error_code="RESULT_EXPIRED")
            return "closed"
        unsent = job.paid_step is not None and self._unsent(connection, job, record)
        if job.paid_step is not None and not unsent:
            # The paid call may have run: never call it again.
            self._store.close(connection, record, job, now, request_state="failed", error_code="RECOVERY_REQUIRED")
            return "closed"
        if job.attempts >= MAX_ATTEMPTS:
            self._store.close(connection, record, job, now, request_state="failed",
                              error_code="CAPACITY_UNAVAILABLE")
            return "closed"
        # Lock-free authority check: plain registry reads, so a claim never waits on an admission.
        verdict = self._job_check(connection, record, job.job_id, lock=False)
        if verdict.refused:
            self._refuse(connection, record, job, now, verdict)
            return "closed"
        token = self._new_token()
        # A service job marked paid with no spend attempt made no send (every send reserves first,
        # under the job lock this claim holds): clear the mark and rerun it as unpaid work. The old
        # worker's lease token no longer matches, so it cannot reserve a send.
        self._store.update_job(connection, job, now, state="running", lease_token=token,
                               lease_expires_at=now + self._lease, attempts=job.attempts + 1,
                               **({"paid_step": None} if unsent else {}))
        if verdict.binding is not None:
            self._jobs.claimed(connection, record, job.job_id, verdict.binding)
        return JobClaim(job.workspace_id, job.job_id, job.request_id, job.kind, token, job.attempts + 1)

    def _job_check(self, connection, record, job_id, *, lock) -> JobVerdict:
        """A staff job asks the staff fence and a service job the job authority; a job whose fence
        is not composed is refused."""
        if record.auth_mode != "service":
            if self._staff_fence is None:
                return JobVerdict(None, True)
            return self._staff_fence.check(connection, record, job_id, lock=lock)
        if self._jobs is None:
            return JobVerdict(None, True)
        return self._jobs.check(connection, record, job_id, lock=lock)

    def _unsent(self, connection, job, record) -> bool:
        """True only for a service job whose ledger holds no spend attempt: it made no provider send.
        A staff job has no ledger, so its sends cannot be proved absent."""
        ledger = None if self._jobs is None else self._jobs.spend
        return (record.auth_mode == "service" and ledger is not None
                and not ledger.attempts(connection, job.workspace_id, job.job_id))

    def _spend_for(self, claim, record):
        """The service job's send accounting for one paid draft; None for a staff job."""
        if record.auth_mode != "service":
            return None
        ledger = None if self._jobs is None else self._jobs.spend
        if ledger is None:
            raise ServiceError("CAPACITY_UNAVAILABLE")
        return ServiceSpendOperation(ledger=ledger, transactions=self._tx.run, clock=self._clock,
                                     fence=lambda connection: self._send_fence(connection, claim))

    def _send_fence(self, connection, claim):
        """Before each provider send: the locked authority check (workspace, tenant, caller), then
        the exact claim (request and job locks, lease token, generation, unexpired lease) with the
        paid mark set. None refuses the send; a refusal by authority commits its event."""
        ahead = self._store.request(connection, claim.workspace_id, claim.request_id)
        if ahead is None or ahead.auth_mode != "service":
            return None
        verdict = self._job_check(connection, ahead, claim.job_id, lock=True)
        held = self._held(connection, claim, self._now())
        if held is None:
            return None
        job, record = held
        if (job.paid_step != "draft"
                or (record.auth_mode, record.tenant_id, record.caller_id) != (ahead.auth_mode, ahead.tenant_id,
                                                                              ahead.caller_id)):
            return None
        if verdict.refused:
            if self._jobs is not None:
                self._jobs.refused(connection, record, job.job_id, verdict.binding)
            return None
        return record, job, verdict.binding

    def _refuse(self, connection, record, job, now, verdict):
        """End a job whose authority changed: no paid call, AUTH_REQUIRED (a claim already made stays counted).
        The request fails and stays open to a redraft by a caller who has authority. Only service
        jobs write events."""
        if self._jobs is not None and record.auth_mode == "service":
            self._jobs.refused(connection, record, job.job_id, verdict.binding)
        self._store.close(connection, record, job, now, request_state="failed", error_code="AUTH_REQUIRED")

    def _held(self, connection, claim, now, *, allow_elapsed_lease=False):
        """Lock request before job and verify the exact current claim."""
        record = self._store.request(connection, claim.workspace_id, claim.request_id, lock=True)
        if record is None or record.active_job_id != claim.job_id:
            return None
        job = self._store.job(connection, claim.workspace_id, claim.job_id, lock=True)
        if (job is None or job.state != "running" or not job.active or job.lease_token != claim.lease_token
                or job.attempts != claim.generation
                or job.request_id != record.request_id or job.kind != claim.kind
                or job.basis_revision != record.basis_revision):
            return None
        now = max(now, self._now())
        if record.expired(now):
            self._store.close(connection, record, job, now, request_state="expired", error_code="RESULT_EXPIRED")
            return None
        if not allow_elapsed_lease and now >= job.lease_expires_at:
            return None
        return job, record

    def _step_for(self, job: JobRecord, record: RequestRecord) -> str | None:
        allowed = {"draft": ("drafting",), "price": ("pricing",), "export": ("generating",),
                   "straight_through": ACTIVE_STATES}[job.kind]
        if record.state not in allowed:
            return None
        return {"drafting": "draft", "pricing": "price", "generating": "export"}[record.state]

    def run(self, claim: JobClaim) -> None:
        while True:
            prepared = self._tx.run(lambda connection: self._prepare(connection, claim))
            if prepared is None:
                return
            step, record, formats = prepared
            if step == "private_draft":
                if not self._run_private_draft(claim, record):
                    return
                continue
            if step == "private_export":
                self._run_private_export(claim, record)
                return
            spend = None
            try:
                if step == "draft":
                    spend = self._spend_for(claim, record)
                    outcome = self._steps.draft(record, spend=spend)
                    if spend is not None and spend.failed:
                        # A refused or failed reservation or settlement, or a send with no answer:
                        # whatever the draft returned, its paid outcome is not fully recorded.
                        raise ServiceError("RECOVERY_REQUIRED")
                elif step == "price":
                    outcome = self._steps.price(record)
                else:
                    # The tenant's captured tax goes in explicitly; None means blank tax (no tax line).
                    outcome = self._steps.export(record, tuple(formats.split(" ")), record.tax_rate)
                if type(outcome) is not StepOutcome:
                    raise TypeError("Invalid step outcome")
            except Exception as exc:
                self._handled(claim, step, exc)
                self._tx.run(lambda connection: self._step_raised(connection, claim, step))
                return
            if not self._tx.run(lambda connection: self._finish(connection, claim, step, outcome)):
                return

    def _prepare(self, connection, claim):
        verdict = None
        ahead = self._store.request(connection, claim.workspace_id, claim.request_id)
        if ahead is not None and ahead.state == "drafting" and not ahead.has_private_uploads():
            # The paid mark comes next: the locked authority check (tenant then caller FOR SHARE)
            # runs first, keeping the global order registry rows -> request -> job.
            verdict = self._job_check(connection, ahead, claim.job_id, lock=True)
        now = self._now()
        held = self._held(connection, claim, now)
        if held is None:
            return None
        job, record = held
        now = self._now()
        step = self._step_for(job, record)
        if step is None:
            self._store.update_job(connection, job, now, state="failed", error_code="STATE_CONFLICT")
            return None
        if step == "draft":
            if job.paid_step is not None or self._stopping.is_set():
                return None
            if now >= record.uploads_expire_at:
                self._store.close(connection, record, job, now, request_state="failed", error_code="RESULT_EXPIRED")
                return None
            if record.has_private_uploads():
                return "private_draft", record, job.formats
            if verdict is None:
                # The request changed after the read above: no mark without the locked check.
                return None
            if verdict.refused:
                self._refuse(connection, record, job, now, verdict)
                return None
            # Record the paid step before the paid call; a reclaim then refuses to call again
            # (a claim ends a job with the mark set before it counts an attempt).
            self._store.update_job(connection, job, now, paid_step="draft")
        if step == "export" and record.has_private_uploads():
            return "private_export", record, job.formats
        return step, record, job.formats

    def _run_private_export(self, claim, record):
        """Keep private reads, local renders and provider I/O outside terminal SQL locks."""
        from webapp.quote_steps import RenderedBatch

        attempt = None

        def locked(connection, *, terminal=False):
            if terminal:
                # Order with suspension before locking the request, job and attempt.
                self._store.lock_result_workspace(connection, record.workspace_id)
            held = self._held(connection, claim, self._now())
            if held is None or held[1] != record or held[0].paid_step is not None or record.state != "generating":
                raise ServiceError("STATE_CONFLICT")
            if not terminal:
                self._store.workspace_open(connection, record)
            return held[0]

        def source_admission(connection):
            now = self._now()
            chosen = self._uploads.manifest(connection, record, claim, now, purpose="export")
            if chosen != source:
                raise ServiceError("DESIGN_REQUIRED")
            return now

        def reserve(connection):
            job = locked(connection)
            now = source_admission(connection)
            return self._results.reserve(connection, record, job, source, now)

        def staged_fence(connection, *, terminal=False):
            job = locked(connection, terminal=terminal)
            lineage, files = self._uploads.attached_source(connection, record)
            if lineage["attempt_id"] != source.attempt_id or files != source.files:
                raise ServiceError("DESIGN_REQUIRED")
            self._results.check_staged(connection, attempt, record, job, source, self._now())
            return job

        def before_render():
            def fence(connection):
                staged_fence(connection)
                source_admission(connection)

            self._tx.run(fence)
            now = self._now()
            if now >= record.uploads_expire_at:
                raise ServiceError("RESULT_EXPIRED")
            if now >= attempt.lease_until:
                raise ServiceError("STATE_CONFLICT")

        def publish(connection):
            job = staged_fence(connection, terminal=True)
            marker, now = self._results.publish(connection, attempt, files, self._now())
            current = self._store.update_request(connection, record, now, result_json=_dump(marker))
            self._store.close(connection, current, job, now, request_state="completed", error_code=None)

        try:
            if self._results is None:
                raise ServiceError("CAPACITY_UNAVAILABLE")
            source, contents = self._uploads.load_for_export(record, claim)
            attempt = self._tx.run(reserve)
            rendered = self._steps.export_private(record, attempt.formats, contents,
                                                  attempt_id=attempt.attempt_id, before_render=before_render)
            if type(rendered) is StepOutcome and rendered.status != "ok":
                self._tx.run(lambda connection: self._private_export_failed(
                    connection, claim, attempt, rendered.error_code, state=rendered.status))
                return
            if type(rendered) is not RenderedBatch:
                raise ServiceError("CAPACITY_UNAVAILABLE")
            files = self._results.stage(attempt, rendered, staged_fence)
        except Exception as exc:
            self._handled(claim, "export", exc)
            code = exc.code if isinstance(exc, ServiceError) else "CAPACITY_UNAVAILABLE"
            self._tx.run(lambda connection: self._private_export_failed(connection, claim, attempt, code))
            return
        try:
            self._tx.run(publish)
        except Exception as exc:
            self._handled(claim, "publish", exc)
            # A lost terminal acknowledgement does not authorise another attempt.
            try:
                committed = self._tx.run(lambda connection: self._results.committed(connection, attempt, claim.job_id))
            except Exception:
                # Leave the job and exact candidates for ordinary claim recovery.
                QuoteService._result_unavailable("publish", job_reference(claim.workspace_id, claim.job_id))
                return
            if not committed:
                code = exc.code if isinstance(exc, ServiceError) else "CAPACITY_UNAVAILABLE"
                self._tx.run(lambda connection: self._private_export_failed(connection, claim, attempt, code))

    def _private_export_failed(self, connection, claim, attempt, code, *, state=None):
        now = self._now()
        held = self._held(connection, claim, now)
        if held is None or code == "STATE_CONFLICT":
            return
        job, request = held
        now = self._now()
        if attempt is not None:
            self._results.abandon(connection, request.workspace_id, attempt.attempt_id, now)
        if code == "CAPACITY_UNAVAILABLE":
            self._store.update_job(connection, job, now, lease_expires_at=self._retry_at(job, now))
            return
        if state is None:
            state = "needs_input" if code == "DESIGN_REQUIRED" else "failed"
        self._store.close(connection, request, job, now, request_state=state, error_code=code)

    def _run_private_draft(self, claim, record):
        marked = False

        def check_deadlines(lease_expires_at):
            now = self._now()
            if now >= record.uploads_expire_at:
                raise ServiceError("RESULT_EXPIRED")
            if now >= lease_expires_at:
                raise ServiceError("STATE_CONFLICT")
            return now

        def fence(connection, manifest, *, mark=False):
            if mark and self._stopping.is_set():
                raise ServiceError("STATE_CONFLICT")  # run_once gives the job back, unpaid.
            # Before the paid mark: the locked authority check, ahead of the request and job locks.
            verdict = self._job_check(connection, record, claim.job_id, lock=True) if mark else None
            held = self._held(connection, claim, self._now())
            if held is None or held[1] != record or held[0].paid_step is not None:
                raise ServiceError("STATE_CONFLICT")
            job, _ = held
            now = check_deadlines(job.lease_expires_at)
            if verdict is not None and verdict.refused:
                # Commit the refusal; the caller then stops before analysis.
                self._refuse(connection, record, job, now, verdict)
                return None
            selected = self._uploads.manifest(connection, record, claim, now)
            now = check_deadlines(job.lease_expires_at)
            if selected.files != manifest:
                raise ServiceError("DESIGN_REQUIRED")
            if mark:
                self._store.update_job(connection, job, now, paid_step="draft")
            return job.lease_expires_at

        def before_analysis():
            nonlocal marked
            lease_expires_at = self._tx.run(lambda connection: fence(connection, manifest, mark=True))
            if lease_expires_at is None:
                raise ServiceError("AUTH_REQUIRED")
            marked = True
            try:
                # The marker's commit may itself have taken us past a deadline.
                check_deadlines(lease_expires_at)
            except ServiceError:
                # This callback has not let analysis begin. Release only its own unused marker.
                self._tx.run(lambda connection: self._release_unspent_draft(connection, claim))
                marked = False
                raise

        try:
            if self._uploads is None:
                raise ServiceError("CAPACITY_UNAVAILABLE")
            manifest, contents = self._uploads.load(record, claim)
            self._tx.run(lambda connection: fence(connection, manifest))
            spend = self._spend_for(claim, record)
            outcome = self._steps.draft_private(record, contents, before_analysis=before_analysis, spend=spend)
            if type(outcome) is not StepOutcome or (outcome.status == "ok" and not marked):
                raise TypeError("Invalid private draft outcome")
            if spend is not None and spend.failed:
                # A send's outcome is not fully recorded, whatever the draft returned.
                raise ServiceError("RECOVERY_REQUIRED")
        except Exception as exc:
            self._handled(claim, "draft", exc)
            if marked:
                self._tx.run(lambda connection: self._step_raised(connection, claim, "draft"))
            else:
                code = exc.code if isinstance(exc, ServiceError) else "CAPACITY_UNAVAILABLE"
                self._tx.run(lambda connection: self._private_draft_failed(connection, claim, code))
            return False
        return self._tx.run(lambda connection: self._finish(connection, claim, "draft", outcome,
                                                             private_mark=marked))

    def _release_unspent_draft(self, connection, claim):
        now = self._now()
        held = self._held(connection, claim, now, allow_elapsed_lease=True)
        if held is not None and held[0].paid_step == "draft":
            self._store.update_job(connection, held[0], now, paid_step=None)

    def _private_draft_failed(self, connection, claim, code):
        now = self._now()
        held = self._held(connection, claim, now)
        if held is None or code == "STATE_CONFLICT":
            return
        job, record = held
        if now >= job.lease_expires_at or job.paid_step is not None:
            return
        if now >= record.uploads_expire_at:
            code = "RESULT_EXPIRED"
        state = "needs_input" if code == "DESIGN_REQUIRED" else "failed"
        self._store.close(connection, record, job, now, request_state=state, error_code=code)

    def _step_raised(self, connection, claim, step):
        now = self._now()
        held = self._held(connection, claim, now)
        if held is None:
            return
        job, record = held
        if step == "draft" and job.paid_step == "draft" and self._unsent(connection, job, record):
            # A service draft with no spend attempt made no send: clear the mark, so a claim after the
            # wait reruns it as unpaid work (three claims at most).
            self._store.update_job(connection, job, now, paid_step=None, lease_expires_at=self._retry_at(job, now))
        elif step == "draft":
            # The provider outcome is uncertain: never retry a paid call.
            self._store.close(connection, record, job, now, request_state="failed", error_code="RECOVERY_REQUIRED")
        else:
            # Unpaid: a claim after the wait reruns it (three claims at most).
            self._store.update_job(connection, job, now, lease_expires_at=self._retry_at(job, now))

    def _finish(self, connection, claim, step, outcome, *, private_mark=None) -> bool:
        """Commit a step's outcome. True when the same job has a next step to run."""
        now = self._now()
        held = self._held(connection, claim, now)
        if held is None:
            return False
        job, record = held
        now = self._now()
        if private_mark is not None and private_mark != (job.paid_step == "draft"):
            return False
        data = None
        if outcome.status == "ok":
            data = _dump(outcome.data)
            if len(data.encode("utf-8")) > MAX_JSON_BYTES:
                outcome = StepOutcome("failed", error_code="ANALYSIS_FAILED")
                self._handled(claim, step, ServiceError("ANALYSIS_FAILED"))
        if outcome.status != "ok":
            state = "needs_input" if outcome.status == "needs_input" else "failed"
            self._store.close(connection, record, job, now, request_state=state, error_code=outcome.error_code)
            return False
        straight = record.caller_policy == "straight_through"
        if step == "draft":
            if straight:
                self._store.update_request(connection, record, now, state="pricing", basis_json=data)
                self._store.update_job(connection, job, now, paid_step=None, lease_expires_at=now + self._lease)
                return True
            record = self._store.update_request(connection, record, now, basis_json=data)
            self._store.close(connection, record, job, now, request_state="awaiting_confirmation", error_code=None)
            return False
        if step == "price":
            if straight:
                self._store.update_request(connection, record, now, state="generating", priced_json=data,
                                           priced_basis_revision=record.basis_revision)
                self._store.update_job(connection, job, now, lease_expires_at=now + self._lease)
                return True
            record = self._store.update_request(connection, record, now, priced_json=data,
                                                priced_basis_revision=record.basis_revision)
            self._store.close(connection, record, job, now, request_state="awaiting_confirmation", error_code=None)
            return False
        record = self._store.update_request(connection, record, now, result_json=data)
        self._store.close(connection, record, job, now, request_state="completed", error_code=None)
        return False
