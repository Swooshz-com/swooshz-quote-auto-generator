"""Whose email an error log line carries (#250).

A failure with a reference records the signed-in person's staff email, so support can tell who hit it. The email is a
field of the log file line only: it is never part of a message, a page, an API answer, an AI usage record or an AI log
summary. Lines without a reference stay anonymous.
"""
from __future__ import annotations

import contextlib
import contextvars
import re
from typing import Any, Callable, Iterator, Mapping

STAFF_EMAIL_FIELD = "staff_email"
ERROR_REFERENCE_PATTERN = re.compile(r"ERR-[0-9A-F]{8}")
# Usage records keep the coded ID they already use, even for a failed call; that failure has its own error line.
USAGE_RECORD_EVENTS = frozenset({"ai_call_attempt"})


class StaffOnErrorLogs:
    """Holds how to find the person behind the work now running, and puts their email on its error lines."""

    def __init__(self) -> None:
        self._read_email: contextvars.ContextVar[Callable[[], str] | None] = contextvars.ContextVar(
            "staff_on_error_logs", default=None)

    @contextlib.contextmanager
    def person(self, read_email: Callable[[], str]) -> Iterator[None]:
        """Use `read_email` for the error lines written inside; it runs only when such a line is written."""
        token = self._read_email.set(read_email)
        try:
            yield
        finally:
            self._read_email.reset(token)

    def email(self) -> str:
        read_email = self._read_email.get()
        return read_email() if read_email is not None else ""

    def fields(self, event: str, details: Mapping[str, Any]) -> dict[str, str]:
        """The extra fields of one log line: the person's email on a failure with a reference, else nothing."""
        reference = details.get("error_reference")
        if event in USAGE_RECORD_EVENTS or not isinstance(reference, str) or not ERROR_REFERENCE_PATTERN.fullmatch(reference):
            return {}
        email = self.email()
        return {STAFF_EMAIL_FIELD: email} if email else {}
