"""Injected admission storage. Application startup composes the PostgreSQL adapter only with the
Quotation API switch on (webapp/quote_api_composition.py).

PostgreSQL connections must authenticate directly as sqag_runtime and use READ
COMMITTED. SQLite is a synthetic-fixture adapter only, with explicit fixture DDL.
Mutation callers own the transaction and must supply a trusted audit sink whose
stage(connection, event) enlists durable evidence in that same transaction; the production
sink is webapp.quote_service_spend.ServiceEvents (a `quota.charged` event with registry ids).
No operator protocol is composed.
Worker fence (#306 E4): job_binding records the authority a job is admitted under and
revalidate_job checks it again at claim (no locks) and before paid work (tenant then caller
FOR SHARE), from the same current-authority check the command fence uses.
Sandbox quotas: creates use the tenant's minute and UTC-day buckets, redrafts the day
bucket, every read the caller's minute bucket. The active-job cap is not a stored counter:
the caller passes a count of the tenant's active jobs, read after the tenant row lock, so
a job's slot returns when its durable job row leaves the active state. A real cap raises
RegistryLimited, never RegistryDenied, so a cap is never mistaken for lost authority.
A caller's operations come from its named scopes and its caller policy from
sqag_quote_api_caller_grants (migration 014); a caller without a grant row keeps its
migration 012 operations_mask and confirms first. Both adapters need migration 014.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import re

from webapp import plan_limits
from webapp.api_catalogue import CALLER_POLICIES, CATALOGUE, SCOPES
from webapp.quote_api_auth import ServiceCredential
from webapp.quote_context import QuoteContext


MAX_REVISION = 9223372036854775806
# Sandbox quotas, also enforced by migration 012's column checks.
CREATES_PER_MINUTE_PER_TENANT = plan_limits.limit("api_requests_per_minute").most
ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT = plan_limits.limit("api_requests_per_day").most
ACTIVE_JOBS_PER_TENANT = plan_limits.limit("api_jobs_at_once").most
# Every read counts (status, basis, result, file); the published limit keeps its v1 name.
POLLS_PER_MINUTE_PER_CALLER = plan_limits.limit("api_reads_per_minute").most
MAX_TIME = 253402300799
OPERATIONS = CATALOGUE.stored_operations()
JOB_OPERATIONS = CATALOGUE.names(scope="quote.write")
READ_OPERATIONS = CATALOGUE.names(scope="quote.read")
# Retry-After for the active-job cap: no clock edge frees a slot, so ask again in a minute.
ACTIVE_JOB_RETRY_SECONDS = 60
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)
RESOURCE = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)
CREDENTIAL = re.compile(r"[A-Za-z0-9_-]{21}[AQgw]", re.ASCII)
TENANT_COLUMNS = ("tenant_id", "workspace_id", "state", "authority_revision", "policy_json",
                  "created_at", "expires_at", "revoked_at", "create_minute_start",
                  "create_minute_count", "create_day_start", "create_day_count", "counter_revision")
CALLER_COLUMNS = ("tenant_id", "caller_id", "owner_subject", "credential_id", "state",
                  "credential_revision", "authority_revision", "operations_mask", "created_at",
                  "expires_at", "revoked_at", "poll_minute_start", "poll_minute_count", "counter_revision")
LOOKUP_COLUMNS = ("credential_id", "verifier", "tenant_id", "workspace_id", "caller_id",
                  "owner_subject", "credential_revision", "tenant_revision", "caller_revision",
                  "operations_mask", "expires_at", "caller_state", "tenant_state", "policy_json")
GRANT_COLUMNS = ("scopes", "caller_policy")
GRANT_LOOKUP = ("select scopes, caller_policy from public.sqag_quote_api_caller_grants "
                "where tenant_id=? and caller_id=?")
FIXTURE_LOOKUP = """select c.credential_id, c.verifier, c.tenant_id, t.workspace_id,
    c.caller_id, c.owner_subject, c.credential_revision,
    t.authority_revision as tenant_revision, c.authority_revision as caller_revision,
    c.operations_mask, min(c.expires_at,t.expires_at) as expires_at,
    c.state as caller_state, t.state as tenant_state, t.policy_json
    from public.sqag_quote_api_callers c join public.sqag_quote_api_tenants t
    on t.tenant_id=c.tenant_id where c.credential_id=?"""


class RegistryError(RuntimeError):
    def __init__(self):
        super().__init__("Quote registry unavailable")


class RegistryDenied(RegistryError):
    """Missing, foreign, stale or expired authority; no writes."""


class RegistryLimited(Exception):
    """A real sandbox cap; no writes. Not a RegistryError: a cap is neither lost authority nor
    a fault. code: RATE_LIMITED (a minute bucket) or QUOTA_EXCEEDED (the day bucket or the
    active-job cap). retry_after: whole seconds, from the database clock."""

    def __init__(self, code, retry_after):
        if code not in ("RATE_LIMITED", "QUOTA_EXCEEDED") or type(retry_after) is not int \
                or not 1 <= retry_after <= 86400:
            raise RegistryError()
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


def _require(condition):
    if not condition:
        raise RegistryError()


def _integer(value, low, high):
    _require(type(value) is int and low <= value <= high)
    return value


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def validate_policy(text):
    """Closed, bounded policy references. Resource resolution is a later fence."""
    _require(type(text) is str and 2 <= len(text.encode("utf-8")) <= 65536)
    try:
        policy = json.loads(text, object_pairs_hook=_pairs,
                            parse_constant=lambda _: (_ for _ in ()).throw(RegistryError()))
        _require(type(policy) is dict and set(policy) == {
            "version", "pricing_reference_ids", "profile_ids", "active_pricing_reference_id",
            "active_profile_id", "tax_rate"})
        _require(type(policy["version"]) is int and policy["version"] == 1)
        for plural, active in (("pricing_reference_ids", "active_pricing_reference_id"),
                              ("profile_ids", "active_profile_id")):
            values = policy[plural]
            _require(type(values) is list and len(values) <= 256)
            _require(all(type(v) is str and RESOURCE.fullmatch(v) for v in values))
            _require(len(set(values)) == len(values))
            _require(policy[active] is None or (type(policy[active]) is str and policy[active] in values))
        tax = policy["tax_rate"]
        _require(tax is None or (type(tax) is str and re.fullmatch(
            r"(?:0|1|0\.[0-9]{0,5}[1-9])", tax, re.ASCII)))
        # A missing active pair is unavailable, even if the credential is disabled.
        _require(policy["active_pricing_reference_id"] is not None and policy["active_profile_id"] is not None)
        return policy
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise RegistryError() from None


def _projection(row, columns):
    _require(row is not None)
    if hasattr(row, "keys"):
        _require(set(row.keys()) == set(columns))
        return {key: row[key] for key in columns}
    _require(len(row) == len(columns))
    return dict(zip(columns, row))


def _authority(mask, grant):
    """(operations, caller policy): named scopes from a grant row, else the 012 mask.
    A grant row with a nonzero mask is ambiguous authority and fails closed."""
    mask = _integer(mask, 0, 255)
    if grant is None:
        return CATALOGUE.operations_from_mask(mask), "confirm_first"
    g = _projection(grant, GRANT_COLUMNS)
    _require(mask == 0 and type(g["scopes"]) is str and g["caller_policy"] in CALLER_POLICIES)
    scopes = g["scopes"].split(" ")
    _require(scopes == sorted(set(scopes)) and set(scopes) <= SCOPES)
    return frozenset().union(*(CATALOGUE.names(scope=scope) for scope in scopes)), g["caller_policy"]


def _grant(connection, sql, tenant_id, caller_id):
    rows = connection.execute(sql, (tenant_id, caller_id)).fetchall()
    _require(len(rows) <= 1)
    return rows[0] if rows else None


def _revision(tenant, caller):
    return f't{tenant["authority_revision"]}:c{caller["authority_revision"]}'


def settings_digest(policy_json, operations, caller_policy):
    """One digest of every client setting a job runs on, so any change shows (owner decision
    INT-SQAG-202612130013 Q2: a queued job stops on any client settings change)."""
    _require(type(policy_json) is str and caller_policy in CALLER_POLICIES
             and all(type(op) is str for op in operations))
    text = json.dumps({"caller_policy": caller_policy, "operations": sorted(operations), "policy": policy_json},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class JobBinding:
    """The authority a service job was admitted under (sqag_quote_job_authority, migration 018)."""
    workspace_id: str
    tenant_id: str
    caller_id: str
    operation: str
    authority_revision: str
    settings_digest: str


def _record(row, grant=None):
    r = _projection(row, LOOKUP_COLUMNS)
    for key, grammar in (("credential_id", CREDENTIAL), ("tenant_id", ID),
                         ("caller_id", ID), ("workspace_id", RESOURCE)):
        _require(type(r[key]) is str and grammar.fullmatch(r[key]))
    _require(type(r["owner_subject"]) is str and r["owner_subject"].startswith("service:")
             and CREDENTIAL.fullmatch(r["owner_subject"][8:]))
    verifier = r["verifier"]
    if isinstance(verifier, memoryview):
        verifier = verifier.tobytes()
    _require(type(verifier) is bytes and len(verifier) == 32)
    for key in ("credential_revision", "tenant_revision", "caller_revision"):
        _integer(r[key], 1, MAX_REVISION)
    operations, policy = _authority(r["operations_mask"], grant)
    _integer(r["expires_at"], 1, MAX_TIME)
    _require(r["caller_state"] in ("active", "disabled", "revoked")
             and r["tenant_state"] in ("active", "disabled", "revoked"))
    validate_policy(r["policy_json"])
    return ServiceCredential(
        credential_id=r["credential_id"], verifier=verifier, tenant_id=r["tenant_id"],
        workspace_id=r["workspace_id"], caller_id=r["caller_id"], owner_subject=r["owner_subject"],
        revision=str(r["credential_revision"]),
        authority_revision=f't{r["tenant_revision"]}:c{r["caller_revision"]}',
        operations=operations, caller_policy=policy,
        expires_at=r["expires_at"], enabled=r["caller_state"] == "active",
        tenant_enabled=r["tenant_state"] == "active",
        revoked="revoked" in (r["caller_state"], r["tenant_state"]))


class PostgresCredentialRegistry:
    """Own fresh lookups and transaction-local counter fences, with no cache."""

    def __init__(self, *, connection_factory, audit_sink=None):
        self._connections = connection_factory
        self._audit = audit_sink

    def _identity(self, connection):
        row = connection.execute("select session_user as session_role, current_user as active_role").fetchone()
        roles = _projection(row, ("session_role", "active_role"))
        _require(roles == {"session_role": "sqag_runtime", "active_role": "sqag_runtime"})
        row = connection.execute("show transaction_isolation").fetchone()
        _require(_projection(row, ("transaction_isolation",))["transaction_isolation"] == "read committed")

    def _now(self, connection):
        row = connection.execute("select floor(extract(epoch from clock_timestamp()))::bigint as now").fetchone()
        return _integer(_projection(row, ("now",))["now"], 0, MAX_TIME)

    def _sql(self, sql):
        return sql

    def lookup(self, credential_id):
        if type(credential_id) is not str or not CREDENTIAL.fullmatch(credential_id):
            return None
        try:
            with self._connections() as connection:
                self._identity(connection)
                rows = connection.execute(
                    "select credential_id, verifier, tenant_id, workspace_id, caller_id, owner_subject, "
                    "credential_revision, tenant_revision, caller_revision, operations_mask, expires_at, "
                    "caller_state, tenant_state, policy_json from public.sqag_quote_api_admission_lookup(?)",
                    (credential_id,)).fetchall()
                _require(len(rows) <= 1)
                record = None
                if rows:
                    r = _projection(rows[0], LOOKUP_COLUMNS)
                    record = _record(rows[0], _grant(connection, self._sql(GRANT_LOOKUP), r["tenant_id"], r["caller_id"]))
                _require(record is None or record.credential_id == credential_id)
                return record
        except Exception:
            raise RegistryError() from None

    def _current(self, connection, tenant_id, caller_id, lock):
        """The one check of current authority: tenant then caller (locked as `lock` says), their
        grant, active state, no revocation and an unexpired pair, by the registry clock.
        Returns (tenant, caller, now, operations, caller policy) or raises RegistryDenied."""
        suffix = {"update": " for update", "share": " for share", None: ""}[lock]
        tenant = connection.execute(self._sql(
            "select " + ", ".join(TENANT_COLUMNS) +
            " from public.sqag_quote_api_tenants where tenant_id=?" + suffix), (tenant_id,)).fetchone()
        caller = connection.execute(self._sql(
            "select " + ", ".join(CALLER_COLUMNS) +
            " from public.sqag_quote_api_callers where tenant_id=? and caller_id=?" + suffix),
            (tenant_id, caller_id)).fetchone()
        if tenant is None or caller is None:
            raise RegistryDenied()
        t, c = _projection(tenant, TENANT_COLUMNS), _projection(caller, CALLER_COLUMNS)
        now = self._now(connection)
        validate_policy(t["policy_json"])
        for row in (t, c):
            _integer(row["authority_revision"], 1, MAX_REVISION)
            _integer(row["counter_revision"], 0, MAX_REVISION)
            _integer(row["created_at"], 0, MAX_TIME)
            _integer(row["expires_at"], row["created_at"] + 1, MAX_TIME)
        _integer(c["credential_revision"], 1, MAX_REVISION)
        operations, policy = _authority(
            c["operations_mask"], _grant(connection, self._sql(GRANT_LOOKUP), tenant_id, caller_id))
        if (c["tenant_id"] != t["tenant_id"] or t["tenant_id"] != tenant_id or c["caller_id"] != caller_id
                or t["state"] != "active" or c["state"] != "active"
                or t["revoked_at"] is not None or c["revoked_at"] is not None
                or now >= min(t["expires_at"], c["expires_at"])):
            raise RegistryDenied()
        return t, c, now, operations, policy

    def _locked(self, connection, context, operation):
        _require(type(context) is QuoteContext and operation in OPERATIONS)
        self._identity(connection)
        t, c, now, current_ops, current_policy = self._current(
            connection, context.tenant_id, context.caller_id, "update")
        if (not context.owns(auth_mode="service", tenant_id=t["tenant_id"], workspace_id=t["workspace_id"],
                             owner_subject=c["owner_subject"], caller_id=c["caller_id"])
                or context.auth_revision != str(c["credential_revision"])
                or context.authority_revision != _revision(t, c)
                or context.authority_snapshot != (("registry_revision", context.authority_revision),)
                or context.operations != current_ops or operation not in current_ops
                or context.caller_policy != current_policy):
            raise RegistryDenied()
        return t, c, now

    def job_binding(self, connection, context, operation):
        """The authority a new job is admitted under, read inside the command's locked fence.
        The settings digest covers every client setting the job runs on: the tenant's policy
        (pricing references, profiles, tax), the caller's operations and its caller policy."""
        try:
            _require(operation in JOB_OPERATIONS)
            t, c, _ = self._locked(connection, context, operation)
            operations, policy = context.operations, context.caller_policy
            return JobBinding(workspace_id=t["workspace_id"], tenant_id=t["tenant_id"], caller_id=c["caller_id"],
                              operation=operation, authority_revision=_revision(t, c),
                              settings_digest=settings_digest(t["policy_json"], operations, policy))
        except RegistryError:
            raise
        except Exception:
            raise RegistryError() from None

    def revalidate_job(self, connection, binding, *, caller_policy, lock):
        """Worker fence for a queued or running service job. lock "share" holds tenant then caller
        until the transaction ends, so an operator change (which locks them for update) either
        commits first and this refuses, or waits until this transaction ends. lock None reads
        without locks (the claim). Refuses (RegistryDenied) when the current authority is not the
        authority the job was admitted under, by revision and by settings digest (tenant policy,
        operations, caller policy), when the job's operation left the caller's operations, or when
        the request's caller policy is no longer the caller's. Every job-creating command (create,
        redraft, price, export) captures the request's settings and reads this digest in the same
        locked transaction, so the digest covers the settings the job runs on. Key rotation alone
        (credential revision) does not refuse: queued work belongs to the caller, not the key."""
        try:
            _require(type(binding) is JobBinding and lock in ("share", None))
            self._identity(connection)
            t, c, _, operations, policy = self._current(connection, binding.tenant_id, binding.caller_id, lock)
            if (t["workspace_id"] != binding.workspace_id
                    or _revision(t, c) != binding.authority_revision
                    or binding.operation not in operations
                    or policy != caller_policy
                    or settings_digest(t["policy_json"], operations, policy) != binding.settings_digest):
                raise RegistryDenied()
        except RegistryError:
            raise
        except Exception:
            raise RegistryError() from None

    def revalidate(self, connection, context, operation):
        """Read-only fence. The caller keeps locks until its transaction ends."""
        try:
            self._locked(connection, context, operation)
        except RegistryError:
            raise
        except Exception:
            raise RegistryError() from None

    @contextmanager
    def _atomic(self, connection):
        connection.execute("savepoint sqag_registry_counter")
        try:
            yield
            connection.execute("release savepoint sqag_registry_counter")
        except Exception as exc:
            connection.execute("rollback to savepoint sqag_registry_counter")
            connection.execute("release savepoint sqag_registry_counter")
            if isinstance(exc, (RegistryDenied, RegistryLimited)):
                raise
            raise RegistryError() from None

    @staticmethod
    def _bucket(start, count, now, size, cap):
        _integer(start, 0, MAX_TIME)
        _integer(count, 0, cap)
        _require(start % size == 0 and start <= now)
        current = now // size * size
        return current, count if start == current else 0

    def reserve(self, connection, context, operation, *, active_jobs=None, check_only=False):
        """Charge one admitted call to the sandbox quotas inside the caller's transaction.

        Locks tenant then caller and rechecks authority first, so a cap never hides lost authority.
        active_jobs(connection) counts the tenant's active jobs: job-creating operations need it, and
        it runs only after the tenant row lock, so it sees every committed earlier job. check_only
        runs the same checks and writes nothing (a precheck before costly work; the binding charge
        runs later). Durable receipt/outbox admission is not supplied here."""
        try:
            self._reserve(connection, context, operation, active_jobs, check_only)
        except (RegistryError, RegistryLimited):
            raise
        except Exception:
            raise RegistryError() from None

    def _reserve(self, connection, context, operation, active_jobs, check_only):
        _require(operation in JOB_OPERATIONS | READ_OPERATIONS and self._audit is not None
                 and type(check_only) is bool and (active_jobs is not None) == (operation in JOB_OPERATIONS))
        self._identity(connection)
        with self._atomic(connection):
            t, c, now = self._locked(connection, context, operation)
            _require(t["counter_revision"] < MAX_REVISION and c["counter_revision"] < MAX_REVISION)
            minute, creates = self._bucket(t["create_minute_start"], t["create_minute_count"], now, 60,
                                           CREATES_PER_MINUTE_PER_TENANT)
            day, daily = self._bucket(t["create_day_start"], t["create_day_count"], now, 86400,
                                      ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT)
            read_minute, reads = self._bucket(c["poll_minute_start"], c["poll_minute_count"], now, 60,
                                              POLLS_PER_MINUTE_PER_CALLER)
            tenant, caller = {}, {}
            if operation in READ_OPERATIONS:
                if reads >= POLLS_PER_MINUTE_PER_CALLER:
                    raise RegistryLimited("RATE_LIMITED", read_minute + 60 - now)
                caller.update(poll_minute_start=read_minute, poll_minute_count=reads + 1)
            else:
                active = active_jobs(connection)
                _require(type(active) is int and active >= 0)
                # The longest wait first: a caller told to retry sooner would only be refused again.
                if operation in ("create", "draft"):
                    if daily >= ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT:
                        raise RegistryLimited("QUOTA_EXCEEDED", day + 86400 - now)
                    tenant.update(create_day_start=day, create_day_count=daily + 1)
                if active >= ACTIVE_JOBS_PER_TENANT:
                    raise RegistryLimited("QUOTA_EXCEEDED", ACTIVE_JOB_RETRY_SECONDS)
                if operation == "create":
                    if creates >= CREATES_PER_MINUTE_PER_TENANT:
                        raise RegistryLimited("RATE_LIMITED", minute + 60 - now)
                    tenant.update(create_minute_start=minute, create_minute_count=creates + 1)
            if check_only:
                return
            # Each charged row moves by revision CAS; the caller row always does, as the charge's record.
            if tenant:
                names = sorted(tenant)
                changed = connection.execute(self._sql(
                    "update public.sqag_quote_api_tenants set " + "".join(f"{name}=?, " for name in names) +
                    "counter_revision=counter_revision+1 where tenant_id=? and counter_revision=?"),
                    (*(tenant[name] for name in names), t["tenant_id"], t["counter_revision"]))
                _require(changed.rowcount == 1)
            names = sorted(caller)
            changed = connection.execute(self._sql(
                "update public.sqag_quote_api_callers set " + "".join(f"{name}=?, " for name in names) +
                "counter_revision=counter_revision+1 where tenant_id=? and caller_id=? and counter_revision=?"),
                (*(caller[name] for name in names), c["tenant_id"], c["caller_id"], c["counter_revision"]))
            _require(changed.rowcount == 1)
            # A closed event: registry ids only, never policy, verifier or credential content.
            self._audit.stage(connection, {"kind": "quota.charged", "outcome": "charged",
                                           "workspace_id": t["workspace_id"], "tenant_id": t["tenant_id"],
                                           "caller_id": c["caller_id"], "operation": operation})


class SQLiteCredentialRegistry(PostgresCredentialRegistry):
    """Synthetic fixtures only. Never a deployed fallback or automatic DDL owner."""

    def __init__(self, *, connection_factory, clock, audit_sink=None):
        super().__init__(connection_factory=connection_factory, audit_sink=audit_sink)
        self._clock = clock

    def _identity(self, connection):
        _require(connection.in_transaction)

    def _now(self, connection):
        return _integer(self._clock(), 0, MAX_TIME)

    def _sql(self, sql):
        return sql.replace("public.", "main.").replace(" for update", "").replace(" for share", "")

    def lookup(self, credential_id):
        if type(credential_id) is not str or not CREDENTIAL.fullmatch(credential_id):
            return None
        try:
            with self._connections() as connection:
                self._identity(connection)
                rows = connection.execute(self._sql(FIXTURE_LOOKUP), (credential_id,)).fetchall()
                _require(len(rows) <= 1)
                if not rows:
                    return None
                r = _projection(rows[0], LOOKUP_COLUMNS)
                return _record(rows[0], _grant(connection, self._sql(GRANT_LOOKUP), r["tenant_id"], r["caller_id"]))
        except Exception:
            raise RegistryError() from None
