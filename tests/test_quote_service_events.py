"""Service event schema (#306 slice E4-S1): a closed, content-free record checked before any write.

Names state the failure each test prevents. All data is synthetic.
"""
import contextlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from webapp.quote_service import SQLiteDialect
from webapp.quote_service_spend import EventRejected, ServiceEvents

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ("012_quote_api_admission.sql", "014_quote_service.sql", "018_quote_api_service_custody.sql")
JOB = {"kind": "job.ended", "outcome": "completed", "workspace_id": "ws_a", "tenant_id": "tenant.a",
       "caller_id": "caller.a", "request_id": "qr_000001", "job_id": "qj_000002", "operation": "create"}
VALID = (
    {"kind": "quota.charged", "outcome": "charged", "workspace_id": "ws_a", "tenant_id": "tenant.a",
     "caller_id": "caller.a", "operation": "poll"},
    {**JOB, "kind": "job.claimed", "outcome": "claimed"},
    {**JOB, "kind": "authority.refused", "outcome": "AUTH_REQUIRED"},
    {**JOB, "kind": "authority.refused", "outcome": "AUTH_REQUIRED", "operation": None},
    JOB,
    {**JOB, "outcome": "RECOVERY_REQUIRED"},
    {**JOB, "outcome": "AUTH_REQUIRED", "operation": None},
)
REJECTED = {
    "free_text_outcome": {**JOB, "outcome": "completed; customer notes here"},
    "unknown_outcome_code": {**JOB, "outcome": "NOT_A_PUBLISHED_CODE"},
    "lowercase_code": {**JOB, "outcome": "auth_required"},
    "unknown_kind": {**JOB, "kind": "job.notes"},
    "spend_kind_before_its_writer": {**JOB, "kind": "spend.reserved", "outcome": "reserved"},
    "extra_key": {**JOB, "notes": "a canary note"},
    "attempt_ordinal_on_a_job_event": {**JOB, "attempt_ordinal": 1},
    "missing_key": {key: value for key, value in JOB.items() if key != "caller_id"},
    "overlong_job_id": {**JOB, "job_id": "q" * 129},
    "path_in_request_id": {**JOB, "request_id": "../qr_1"},
    "space_in_tenant_id": {**JOB, "tenant_id": "tenant a"},
    "integer_tenant_id": {**JOB, "tenant_id": 7},
    "null_workspace": {**JOB, "workspace_id": None},
    "unknown_operation": {**JOB, "operation": "delete"},
    "read_operation_on_a_job": {**JOB, "operation": "poll"},
    "claim_without_operation": {**JOB, "kind": "job.claimed", "outcome": "claimed", "operation": None},
    "refusal_with_another_code": {**JOB, "kind": "authority.refused", "outcome": "RATE_LIMITED"},
    "charge_with_request_id": {"kind": "quota.charged", "outcome": "charged", "workspace_id": "ws_a",
                               "tenant_id": "tenant.a", "caller_id": "caller.a", "operation": "create",
                               "request_id": "qr_1"},
    "not_a_dict": [("kind", "job.ended")],
}


class Recording:
    """A connection that records statements, to prove a rejected event touches nothing."""

    def __init__(self):
        self.statements = []

    def execute(self, sql, params=()):
        self.statements.append(sql)


class ServiceEventSchemaTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "events.sqlite3"
        with contextlib.closing(sqlite3.connect(self.path)) as connection:
            for name in FIXTURES:
                connection.executescript((ROOT / "migrations" / name).read_text(encoding="utf-8"))
            connection.commit()
        self.ids = iter(f"{number:032x}" for number in range(1, 1000))
        self.events = ServiceEvents(dialect=SQLiteDialect(), clock=lambda: 1_000_000, new_id=lambda: next(self.ids))

    def rows(self):
        with contextlib.closing(sqlite3.connect(self.path)) as connection:
            return connection.execute("select * from sqag_quote_api_events order by event_id").fetchall()

    def stage(self, event):
        with contextlib.closing(sqlite3.connect(self.path)) as connection:
            self.events.stage(connection, event)
            connection.commit()

    def test_each_kind_writes_exactly_its_ids_and_codes(self):
        for event in VALID:
            self.stage(event)
        rows = self.rows()
        self.assertEqual(len(rows), len(VALID))
        for row, event in zip(rows, VALID):
            event_id, occurred_at, kind, outcome, workspace, tenant, caller, request, job, ordinal, operation = row
            self.assertRegex(event_id, r"\A[0-9a-f]{32}\Z")
            self.assertEqual((occurred_at, kind, outcome, workspace, tenant, caller, request, job, ordinal, operation),
                             (1_000_000, event["kind"], event["outcome"], event["workspace_id"], event["tenant_id"],
                              event["caller_id"], event.get("request_id"), event.get("job_id"), None,
                              event["operation"]))

    def test_an_event_outside_its_closed_schema_is_rejected_before_any_write(self):
        for name, event in REJECTED.items():
            with self.subTest(case=name):
                connection = Recording()
                with self.assertRaises(EventRejected):
                    self.events.stage(connection, event)
                self.assertEqual(connection.statements, [])
        self.assertEqual(self.rows(), [])

    def test_a_bad_event_id_or_clock_is_rejected_before_any_write(self):
        for new_id, clock in ((lambda: "not-hex", lambda: 1), (lambda: "a" * 31, lambda: 1),
                              (lambda: "a" * 32, lambda: -1), (lambda: "a" * 32, lambda: 253402300800)):
            with self.subTest(new_id=new_id(), clock=clock()):
                connection = Recording()
                with self.assertRaises(EventRejected):
                    ServiceEvents(dialect=SQLiteDialect(), clock=clock, new_id=new_id).stage(connection, JOB)
                self.assertEqual(connection.statements, [])

    def test_the_rejection_message_carries_no_event_content(self):
        with self.assertRaises(EventRejected) as caught:
            self.events.stage(Recording(), {**JOB, "notes": "synthetic-private-canary"})
        self.assertEqual(str(caught.exception), "Service event rejected")


if __name__ == "__main__":
    unittest.main()
