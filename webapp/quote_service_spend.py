"""Quotation API service custody: the content-free event log and the per-send spend ledger (#306 E4).

ServiceEvents stages one event in the caller's transaction, so an event commits with the effect
it records and a failed event write rolls that effect back. It is the registry's production audit
sink (every quota charge) and the job runner's event writer (claim, authority refusal, job end,
and each spend reservation, settlement and uncertain outcome).

An event holds ids, a closed kind, a closed outcome code, an attempt ordinal and the admitting
operation: never notes, prompts, file names, model output, verifiers, policy bodies or provider
diagnostics. Every event is checked against its kind's exact field set before anything is written.

ServiceSpendLedger owns sqag_quote_api_spend_attempts (migration 018). Before every provider send a
service job makes, ServiceSpendOperation.reserve commits one `reserved` row in a transaction that
first passed the runner's locked fence (workspace, tenant, caller, request, job; current authority,
the exact lease and generation, the paid mark). A refused or failed reservation raises before the
send, so it causes zero sends. No reservation is made while any attempt of the job is `uncertain`,
and none past MAX_SENDS_PER_JOB. settle() records the outcome on that row only: `answered` (a
complete HTTP response) -> `settled` with the reported cost and token counts, `no_answer` ->
`uncertain`. quarantine() moves a job's remaining `reserved` rows to `uncertain` in the transaction
that ends the job or clears its paid mark, so no job leaves `running` with a `reserved` row.
Rows hold ids, the gateway operation, model, ordinal, generation, cost and token numbers only.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import re
import secrets
import threading
import time
from typing import Any, Callable

from webapp.api_catalogue import CATALOGUE, PATH_ID
from webapp.quote_ai_spend import settle_cost
from webapp.quote_api_auth import ERROR_STATUS

_TENANT_OR_CALLER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)
_WORKSPACE = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)
_RECORD_ID = re.compile(PATH_ID, re.ASCII)
_EVENT_ID = re.compile(r"[0-9a-f]{32}", re.ASCII)
_MAX_TIME = 253402300799
_API_OPERATIONS = frozenset(CATALOGUE.stored_operations())
_JOB_OPERATIONS = frozenset(CATALOGUE.names(scope="quote.write"))
_ERROR_CODES = frozenset(ERROR_STATUS)
_JOB_FIELDS = frozenset({"kind", "outcome", "workspace_id", "tenant_id", "caller_id", "request_id", "job_id",
                         "operation"})
_SPEND_FIELDS = _JOB_FIELDS | {"attempt_ordinal"}
# Sends one service job may make: pinned to the draft's send budget (server.MAX_DRAFT_BATCH_CALLS) by a test.
MAX_SENDS_PER_JOB = 18

# kind: (exact fields, allowed outcomes, allowed operations; None in operations: the field may be null)
_KINDS: dict[str, tuple[frozenset, frozenset, frozenset]] = {
    "quota.charged": (frozenset({"kind", "outcome", "workspace_id", "tenant_id", "caller_id", "operation"}),
                      frozenset({"charged"}), _API_OPERATIONS),
    "job.claimed": (_JOB_FIELDS, frozenset({"claimed"}), _JOB_OPERATIONS),
    # A job whose authority row is missing still records who it belonged to, with no operation.
    "authority.refused": (_JOB_FIELDS, frozenset({"AUTH_REQUIRED"}), _JOB_OPERATIONS | {None}),
    "job.ended": (_JOB_FIELDS, frozenset({"completed"}) | _ERROR_CODES, _JOB_OPERATIONS | {None}),
    "spend.reserved": (_SPEND_FIELDS, frozenset({"reserved"}), _JOB_OPERATIONS | {None}),
    "spend.settled": (_SPEND_FIELDS, frozenset({"answered"}), _JOB_OPERATIONS | {None}),
    # no_answer: the gateway saw no complete response. RECOVERY_REQUIRED: the job stopped before
    # the send's outcome was recorded.
    "spend.uncertain": (_SPEND_FIELDS, frozenset({"no_answer", "RECOVERY_REQUIRED"}), _JOB_OPERATIONS | {None}),
}
_COLUMNS = ("event_id", "occurred_at", "kind", "outcome", "workspace_id", "tenant_id", "caller_id", "request_id",
            "job_id", "attempt_ordinal", "operation")


class EventRejected(ValueError):
    """An event outside its kind's closed schema. Nothing was written."""

    def __init__(self):
        super().__init__("Service event rejected")


def _text(value, grammar) -> bool:
    return type(value) is str and grammar.fullmatch(value) is not None


class ServiceEvents:
    """Append content-free service events to sqag_quote_api_events in the caller's transaction."""

    def __init__(self, *, dialect, clock: Callable[[], float] = time.time,
                 new_id: Callable[[], str] | None = None):
        self._dialect = dialect
        self._clock = clock
        self._new_id = new_id or (lambda: secrets.token_hex(16))

    @staticmethod
    def validate(event: Any) -> dict[str, Any]:
        """The event's row values, or EventRejected. Checks every field against its closed grammar."""
        if type(event) is not dict or event.get("kind") not in _KINDS:
            raise EventRejected()
        fields, outcomes, operations = _KINDS[event["kind"]]
        if set(event) != fields or event["outcome"] not in outcomes:
            raise EventRejected()
        if not _text(event["workspace_id"], _WORKSPACE):
            raise EventRejected()
        for key in ("tenant_id", "caller_id"):
            if key in event and not _text(event[key], _TENANT_OR_CALLER):
                raise EventRejected()
        for key in ("request_id", "job_id"):
            if key in event and not _text(event[key], _RECORD_ID):
                raise EventRejected()
        if event["operation"] not in operations:
            raise EventRejected()
        if "attempt_ordinal" in event and not (type(event["attempt_ordinal"]) is int
                                               and 1 <= event["attempt_ordinal"] <= MAX_SENDS_PER_JOB):
            raise EventRejected()
        return {name: event.get(name) for name in _COLUMNS[2:]}

    def stage(self, connection, event: Any) -> None:
        row = self.validate(event)
        event_id = self._new_id()
        occurred_at = int(self._clock())
        if not _text(event_id, _EVENT_ID) or not 0 <= occurred_at <= _MAX_TIME:
            raise EventRejected()
        values = {**row, "event_id": event_id, "occurred_at": occurred_at}
        connection.execute(self._dialect.sql(
            "insert into public.sqag_quote_api_events (" + ", ".join(_COLUMNS) + ") values (" +
            ",".join("?" for _ in _COLUMNS) + ")"), tuple(values[name] for name in _COLUMNS))


# Spend ledger --------------------------------------------------------------------------------------

_GATEWAY_OPERATION = re.compile(r"[a-z][a-z0-9_]{0,63}", re.ASCII)
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}", re.ASCII)
_COST = re.compile(r"(0|[1-9][0-9]{0,8})([.][0-9]{1,12})?", re.ASCII)
_COST_STEP = Decimal(1).scaleb(-12)
_MAX_TOKENS = 10 ** 12
_ATTEMPT_COLUMNS = ("workspace_id", "job_id", "ordinal", "request_id", "tenant_id", "generation", "operation",
                    "model", "state", "reserved_at")
OUTCOMES = ("answered", "no_answer")


class SpendRefused(RuntimeError):
    """A send was not reserved (authority, lease, paid mark, an uncertain attempt or the send
    budget), or a settlement could not be recorded. Raised before the send: nothing was sent."""

    def __init__(self):
        super().__init__("Service send not reserved")


def spend_cost(value) -> str | None:
    """The reported USD cost as the 018 column stores it: at most 9 whole and 12 decimal digits.
    A finer cost is rounded half-up to 12 decimals; anything unadmitted or larger is unreported (None)."""
    text = settle_cost(value)
    if text is None:
        return None
    cost = Decimal(text).quantize(_COST_STEP, rounding=ROUND_HALF_UP)
    text = format(cost, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text if _COST.fullmatch(text) else None


def _tokens(usage, key) -> int | None:
    value = usage.get(key) if isinstance(usage, dict) else None
    return value if type(value) is int and 0 <= value <= _MAX_TOKENS else None


class ServiceSpendLedger:
    """Owner of the service spend attempts (sqag_quote_api_spend_attempts). Every method runs in
    the caller's transaction; the caller holds the request and job locks (reserve) or nothing
    (settle touches the attempt row only)."""

    def __init__(self, *, dialect, events: ServiceEvents):
        self._dialect = dialect
        self._events = events

    def _x(self, connection, text, params=()):
        return connection.execute(self._dialect.sql(text), tuple(params))

    def attempts(self, connection, workspace_id: str, job_id: str, *, lock: bool = False) -> dict[int, str]:
        """Ordinal -> state for every attempt of the job; lock=True holds the rows until the
        transaction ends (a settle in flight commits first or waits)."""
        rows = self._x(connection, "select ordinal, state from public.sqag_quote_api_spend_attempts "
                       "where workspace_id=? and job_id=?" + (" for update" if lock else ""),
                       (workspace_id, job_id)).fetchall()
        pairs = ((row["ordinal"], row["state"]) if hasattr(row, "keys") else (row[0], row[1]) for row in rows)
        return {int(ordinal): state for ordinal, state in pairs}

    @staticmethod
    def _event(kind, outcome, record, job_id, binding, ordinal):
        return {"kind": kind, "outcome": outcome, "workspace_id": record.workspace_id,
                "tenant_id": record.tenant_id, "caller_id": record.caller_id, "request_id": record.request_id,
                "job_id": job_id, "operation": None if binding is None else binding.operation,
                "attempt_ordinal": ordinal}

    def reserve(self, connection, *, record, job_id: str, generation: int, binding, operation: str, model: str,
                now: int) -> int:
        """Insert the next `reserved` attempt and its event. The caller has passed the locked fence
        and holds the job lock, so ordinals are allocated one at a time."""
        if (type(operation) is not str or not _GATEWAY_OPERATION.fullmatch(operation)
                or type(model) is not str or not _MODEL.fullmatch(model)):
            raise SpendRefused()
        states = self.attempts(connection, record.workspace_id, job_id)
        ordinal = max(states, default=0) + 1
        if "uncertain" in states.values() or ordinal > MAX_SENDS_PER_JOB:
            raise SpendRefused()
        self._x(connection, "insert into public.sqag_quote_api_spend_attempts (" + ", ".join(_ATTEMPT_COLUMNS) +
                ") values (" + ",".join("?" for _ in _ATTEMPT_COLUMNS) + ")",
                (record.workspace_id, job_id, ordinal, record.request_id, record.tenant_id, generation, operation,
                 model, "reserved", now))
        self._events.stage(connection, self._event("spend.reserved", "reserved", record, job_id, binding, ordinal))
        return ordinal

    def settle(self, connection, *, record, job_id: str, binding, ordinal: int, outcome: str, cost, usage,
               now: int) -> None:
        """Record one send's outcome on its own row (compare-and-swap). `answered` settles a
        `reserved` or `uncertain` row with the admitted cost and tokens; `no_answer` makes a
        `reserved` row `uncertain`. `settled` is terminal. Raises SpendRefused when no row moved."""
        settled_at = "settled_at=case when reserved_at > ? then reserved_at else ? end"
        if outcome == "answered":
            cursor = self._x(connection, "update public.sqag_quote_api_spend_attempts set state='settled', "
                             "outcome='answered', cost_usd=?, input_tokens=?, output_tokens=?, " + settled_at +
                             " where workspace_id=? and job_id=? and ordinal=? and state in ('reserved','uncertain')"
                             " and outcome is null",
                             (spend_cost(cost), _tokens(usage, "input_tokens"), _tokens(usage, "output_tokens"),
                              now, now, record.workspace_id, job_id, ordinal))
            kind = "spend.settled"
        elif outcome == "no_answer":
            cursor = self._x(connection, "update public.sqag_quote_api_spend_attempts set state='uncertain', "
                             "outcome='no_answer', " + settled_at + " where workspace_id=? and job_id=? and "
                             "ordinal=? and state in ('reserved','uncertain') and outcome is null",
                             (now, now, record.workspace_id, job_id, ordinal))
            kind = "spend.uncertain"
        else:
            raise SpendRefused()
        if cursor.rowcount != 1:
            raise SpendRefused()
        self._events.stage(connection, self._event(kind, outcome, record, job_id, binding, ordinal))

    def quarantine(self, connection, *, record, job_id: str, binding) -> None:
        """Move the job's `reserved` attempts to `uncertain` (their sends' outcomes were never
        recorded), with one event each, in the transaction that ends the job or clears its mark.
        The read locks the job's attempt rows (lock order: job, then attempt), so an old worker's
        settle cannot move a row between this read and the update; it lands after this commits."""
        found = self.attempts(connection, record.workspace_id, job_id, lock=True)
        reserved = sorted(ordinal for ordinal, state in found.items() if state == "reserved")
        if not reserved:
            return
        cursor = self._x(connection, "update public.sqag_quote_api_spend_attempts set state='uncertain' "
                         "where workspace_id=? and job_id=? and state='reserved'", (record.workspace_id, job_id))
        if cursor.rowcount != len(reserved):
            raise SpendRefused()
        for ordinal in reserved:
            self._events.stage(connection, self._event("spend.uncertain", "RECOVERY_REQUIRED", record, job_id,
                                                       binding, ordinal))


class ServiceSpendOperation:
    """One claim's send accounting, handed to the AI gateway (its duck-typed seam: tracks,
    reserve, settle). Shared by the draft's page-batch threads.

    transactions(work) runs work in one committed transaction. fence(connection) is the runner's
    locked check for this claim: it returns (record, job, binding) when a send may be reserved, or
    None when it may not (its own writes, such as a refusal event, still commit). `failed` is true
    once any reservation or settlement failed, any send got no answer, or while a reserved send is
    still unsettled; the runner reads it after the draft returns (every send thread has finished)
    and then treats the draft as raised, whatever the draft core returned."""

    def __init__(self, *, ledger: ServiceSpendLedger, transactions, fence, clock: Callable[[], float]):
        self._ledger = ledger
        self._run = transactions
        self._fence = fence
        self._clock = clock
        self._lock = threading.Lock()
        self._failed = False
        self._reserved: dict[int, tuple[Any, str, Any]] = {}

    @property
    def failed(self) -> bool:
        with self._lock:
            return self._failed or bool(self._reserved)

    def _fail(self):
        with self._lock:
            self._failed = True

    def tracks(self, operation) -> bool:
        # Every send a service job makes is reserved, whatever its gateway operation.
        return True

    def reserve(self, *, operation=None, model=None) -> int:
        with self._lock:
            refused = self._failed
        if refused:
            raise SpendRefused()

        def work(connection):
            held = self._fence(connection)
            if held is None:
                return None
            record, job, binding = held
            ordinal = self._ledger.reserve(connection, record=record, job_id=job.job_id, generation=job.attempts,
                                           binding=binding, operation=operation, model=model,
                                           now=int(self._clock()))
            return ordinal, (record, job.job_id, binding)

        try:
            reserved = self._run(work)
        except BaseException:
            self._fail()
            raise
        if reserved is None:
            self._fail()
            raise SpendRefused()
        ordinal, held = reserved
        with self._lock:
            self._reserved[ordinal] = held
        return ordinal

    def settle(self, ordinal, cost, *, outcome=None, usage=None) -> None:
        with self._lock:
            held = self._reserved.pop(ordinal, None) if type(ordinal) is int else None
        if outcome != "answered":
            # No complete response (or no outcome given): the send's effect is unknown.
            self._fail()
        if held is None:
            self._fail()
            raise SpendRefused()
        record, job_id, binding = held
        try:
            self._run(lambda connection: self._ledger.settle(
                connection, record=record, job_id=job_id, binding=binding, ordinal=ordinal,
                outcome=outcome if outcome in OUTCOMES else "no_answer", cost=cost, usage=usage,
                now=int(self._clock())))
        except BaseException:
            self._fail()
            raise
