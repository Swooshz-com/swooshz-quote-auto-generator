"""Quotation API service custody: the content-free event log (#306 slice E4, migration 018).

ServiceEvents stages one event in the caller's transaction, so an event commits with the effect
it records and a failed event write rolls that effect back. It is the registry's production audit
sink (every quota charge) and the job runner's event writer (claim, authority refusal, job end).

An event holds ids, a closed kind, a closed outcome code and the admitting operation: never
notes, prompts, file names, model output, verifiers, policy bodies or provider diagnostics.
Every event is checked against its kind's exact field set before anything is written.
"""
from __future__ import annotations

import re
import secrets
import time
from typing import Any, Callable

from webapp.api_catalogue import CATALOGUE, PATH_ID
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

# kind: (exact fields, allowed outcomes, allowed operations; None in operations: the field may be null)
_KINDS: dict[str, tuple[frozenset, frozenset, frozenset]] = {
    "quota.charged": (frozenset({"kind", "outcome", "workspace_id", "tenant_id", "caller_id", "operation"}),
                      frozenset({"charged"}), _API_OPERATIONS),
    "job.claimed": (_JOB_FIELDS, frozenset({"claimed"}), _JOB_OPERATIONS),
    # A job whose authority row is missing still records who it belonged to, with no operation.
    "authority.refused": (_JOB_FIELDS, frozenset({"AUTH_REQUIRED"}), _JOB_OPERATIONS | {None}),
    "job.ended": (_JOB_FIELDS, frozenset({"completed"}) | _ERROR_CODES, _JOB_OPERATIONS | {None}),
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
