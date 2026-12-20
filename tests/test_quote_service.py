"""Quote application service (#306 slice D): closure matrix, receipts, jobs and recovery.

The same cases run on the SQLite fixture and, when the disposable PostgreSQL 17 service is
configured, on PostgreSQL connected as sqag_runtime. Service contexts come from the real
registry lookup; the steps are fakes that count calls. Names state the failure each test
prevents. All data is synthetic.
"""
import contextlib
from decimal import Decimal
import importlib.util
import itertools
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock

from tests.quote_api_route_support import RouteCalls
from webapp import quote_api_registry as registry
from webapp.api_catalogue import CATALOGUE
from webapp import quote_service as qs
from webapp.quote_service_spend import ServiceEvents
from webapp.quote_api_auth import secret_verifier
from webapp.quote_context import QuoteContext
from webapp.quote_states import POLICY_TRANSITIONS, REQUEST_STATES

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = (ROOT / "migrations/001_platform_scoped_storage.sql", ROOT / "migrations/012_quote_api_admission.sql", ROOT / "migrations/014_quote_service.sql",
            ROOT / "migrations/018_quote_api_service_custody.sql")
START = 1_000_000
RETRY_WAIT = 4 * qs.RETRY_SECONDS  # Past the longest wait before a failed job's next try.
FAR = 253402300000


def policy(tax="0.09"):
    return json.dumps({"version": 1, "pricing_reference_ids": ["book_test"], "profile_ids": ["profile_test"],
                       "active_pricing_reference_id": "book_test", "active_profile_id": "profile_test",
                       "tax_rate": tax})


# name: (tenant, workspace, credential id, owner subject, scopes, caller policy)
CALLERS = {
    "confirm": ("tenant.a", "ws_a", "C" * 21 + "A", "service:" + "D" * 21 + "A", "quote.read quote.write", "confirm_first"),
    "straight": ("tenant.a", "ws_a", "E" * 21 + "A", "service:" + "F" * 21 + "A", "quote.read quote.write", "straight_through"),
    "readonly": ("tenant.a", "ws_a", "G" * 21 + "A", "service:" + "H" * 21 + "A", "quote.read", "confirm_first"),
    "other_tenant": ("tenant.b", "ws_b", "J" * 21 + "A", "service:" + "K" * 21 + "A", "quote.read quote.write", "confirm_first"),
}
TENANTS = {"tenant.a": ("ws_a", "0.09"), "tenant.b": ("ws_b", None)}
INPUTS = {"designs": [{"name": "render-1.png", "media_type": "image/png", "bytes": 1024, "sha256": "a" * 64}]}


def staff(subject="staff:alice", workspace="ws_a"):
    return QuoteContext("staff", subject, workspace, workspace, subject, "r1", CATALOGUE.names(), "staff_internal",
                        "r1", (("role", "admin"),), "test-reference")


def price_list(reference_id, price=20):
    """One workspace price list as the app stores it."""
    return json.dumps({"id": reference_id, "label": "Synthetic list", "currency": "SGD", "schema_version": 1,
                       "items": [{"id": "panel", "section": "General", "description": "Synthetic panel",
                                  "unit": "sqm", "sale_unit_price": price}]})


EVENT_FIELDS = ("kind", "outcome", "tenant_id", "caller_id", "request_id", "job_id", "operation")


def authority_changes(test, tenant="tenant.a", caller="caller.confirm", workspace="ws_a",
                      caller_policy="confirm_first"):
    """(name, change, undo): each a list of (sql, params) an operator could run between a job's
    admission and its paid step. Every one must stop the job; key rotation (tested apart) must not."""
    t = "update public.sqag_quote_api_tenants set {} where tenant_id=?"
    c = "update public.sqag_quote_api_callers set {} where tenant_id=? and caller_id=?"
    g = "update public.sqag_quote_api_caller_grants set {} where tenant_id=? and caller_id=?"
    w = "update public.sqag_quote_workspaces set {} where workspace_id=?"
    tk, ck, wk = (tenant,), (tenant, caller), (workspace,)
    now = test.registry_now()
    other_policy = {"confirm_first": "straight_through", "straight_through": "confirm_first"}[caller_policy]
    changed = json.dumps({"version": 1, "pricing_reference_ids": ["book_test", "book_new"],
                          "profile_ids": ["profile_test"], "active_pricing_reference_id": "book_new",
                          "active_profile_id": "profile_test", "tax_rate": "0.09"})
    return (
        ("tenant_revoked", [(t.format("state='revoked', revoked_at=1"), tk)],
         [(t.format("state='active', revoked_at=null"), tk)]),
        ("caller_revoked", [(c.format("state='revoked', revoked_at=1"), ck)],
         [(c.format("state='active', revoked_at=null"), ck)]),
        ("tenant_disabled", [(t.format("state='disabled'"), tk)], [(t.format("state='active'"), tk)]),
        ("caller_disabled", [(c.format("state='disabled'"), ck)], [(c.format("state='active'"), ck)]),
        ("tenant_expired", [(t.format("expires_at=?"), (now,) + tk)], [(t.format("expires_at=?"), (FAR,) + tk)]),
        ("caller_expired", [(c.format("expires_at=?"), (now,) + ck)], [(c.format("expires_at=?"), (FAR,) + ck)]),
        ("tenant_revision", [(t.format("authority_revision=authority_revision+1"), tk)],
         [(t.format("authority_revision=authority_revision-1"), tk)]),
        ("caller_revision", [(c.format("authority_revision=authority_revision+1"), ck)],
         [(c.format("authority_revision=authority_revision-1"), ck)]),
        ("scope_lost", [(g.format("scopes='quote.read'"), ck)], [(g.format("scopes='quote.read quote.write'"), ck)]),
        ("read_scope_removed", [(g.format("scopes='quote.write'"), ck)],
         [(g.format("scopes='quote.read quote.write'"), ck)]),
        ("caller_policy", [(g.format("caller_policy=?"), (other_policy,) + ck)],
         [(g.format("caller_policy=?"), (caller_policy,) + ck)]),
        # Owner decision Q2: a settings change stops queued work even if no revision moved.
        ("pricing_reference", [(t.format("policy_json=?"), (changed,) + tk)],
         [(t.format("policy_json=?"), (policy(),) + tk)]),
        ("tax_rate", [(t.format("policy_json=?"), (policy("0.07"),) + tk)],
         [(t.format("policy_json=?"), (policy(),) + tk)]),
        ("workspace_suspended", [(w.format("state='suspended'"), wk)], [(w.format("state='active'"), wk)]),
        ("workspace_not_sandbox", [(w.format("sandbox=0"), wk)], [(w.format("sandbox=1"), wk)]),
    )


def seed_sql(execute):
    for tenant, (workspace, tax) in TENANTS.items():
        execute("insert into sqag_quote_api_tenants (tenant_id, workspace_id, state, policy_json, created_at, "
                "expires_at) values (?,?,?,?,?,?)", (tenant, workspace, "active", policy(tax), 0, FAR))
        execute("insert into sqag_quote_workspaces (workspace_id, state, sandbox, updated_at) values (?,?,?,?)",
                (workspace, "active", 1, 0))
        for book in ("book_test", "book_new"):
            execute("insert into sqag_pricing_references (workspace_id, reference_id, payload_json, created_at, "
                    "updated_at) values (?,?,?,?,?)", (workspace, book, price_list(book), "", ""))
    for name, (tenant, _, credential, subject, scopes, caller_policy) in CALLERS.items():
        execute("insert into sqag_quote_api_callers (tenant_id, caller_id, owner_subject, credential_id, verifier, "
                "state, operations_mask, created_at, expires_at) values (?,?,?,?,?,?,?,?,?)",
                (tenant, "caller." + name, subject, credential, secret_verifier(bytes(range(32))), "active", 0, 0, FAR))
        execute("insert into sqag_quote_api_caller_grants (tenant_id, caller_id, scopes, caller_policy) "
                "values (?,?,?,?)", (tenant, "caller." + name, scopes, caller_policy))


class StaffAuthority:
    """Staff authority stand-in until slice D2 wires the workspace's own settings. check() is the
    runner's staff fence stand-in: the composed service has none, so it refuses staff jobs."""

    def __init__(self):
        self.revoked = False
        self.book = "book_test"

    def fence(self, connection, context, operation):
        if self.revoked:
            raise qs.ServiceError("AUTH_REQUIRED")

    def capture(self, connection, context):
        return qs.CapturedAuthority(self.book, "profile_test", "0.09", context.authority_revision)

    def charge(self, connection, context, operation, *, check_only=False):
        # Staff keep their own limits; the sandbox quotas are for service callers.
        return None

    def check(self, connection, record, job_id, *, lock):
        return qs.JobVerdict(None, self.revoked)


class QuotaAudit:
    """The production event sink behind a switch that makes it fail; counts what it staged."""

    def __init__(self, sink):
        self.sink, self.events, self.fail = sink, [], False

    def stage(self, connection, event):
        connection.execute("select 1")
        if self.fail:
            raise RuntimeError("synthetic-audit-canary")
        self.events.append(dict(event))
        self.sink.stage(connection, event)


class Steps:
    """Counts calls. Each step's behaviour is a callable (request) -> StepOutcome, or raises.
    A service draft gets its job's spend operation (`self.spend`); the default draft makes one
    provider send through it, reserved before and settled after, as the real gateway does. A price
    keeps the live price list's digest with its rows, as the real step does (`live_digest`)."""

    def __init__(self, live_digest):
        self.live_digest = live_digest
        self.reset()
        self.calls = {"draft": 0, "price": 0, "export": 0}
        self.exports = []
        self.spend = None
        self.sent = 0  # sends reserved, so made, through a spend operation

    def reset(self):
        self.on = {"draft": lambda r: (self.send(), qs.StepOutcome("ok", {"lines": [{"description": "Panel"}]}))[1],
                   "price": lambda r: qs.StepOutcome("ok", {"lines": [{"amount": "240.00"}]}),
                   "export": lambda r: qs.StepOutcome("ok", {"artifacts": {"xlsx": {"sha256": "b" * 64}}})}

    def send(self, outcome="answered", *, settle=True, cost="0.0125", usage=None):
        """One provider send on the bound spend operation (none for a staff draft). Returns its ordinal."""
        if self.spend is None:
            return None
        ordinal = self.spend.reserve(operation="draft", model="synthetic/draft-model")
        self.sent += 1
        if settle:
            self.spend.settle(ordinal, Decimal(cost), outcome=outcome,
                              usage=usage or {"input_tokens": 1200, "output_tokens": 300, "total_tokens": 1500})
        return ordinal

    def draft(self, request, *, spend=None):
        self.calls["draft"] += 1
        self.spend = spend
        return self.on["draft"](request)

    def price(self, request):
        self.calls["price"] += 1
        digest = self.live_digest(request)
        outcome = self.on["price"](request)
        if outcome.status != "ok":
            return outcome
        return qs.StepOutcome("ok", {**outcome.data, "price_list": {"digest": digest}})

    def export(self, request, formats, tax_rate):
        self.calls["export"] += 1
        self.exports.append((formats, tax_rate))
        return self.on["export"](request)


def raises(exc=RuntimeError):
    def step(request):
        raise exc("synthetic step failure")
    return step


class Crash(BaseException):
    """A worker process dying mid-step: not an Exception, so nothing in the runner handles it."""


class StoredFixtureQuoteService(qs.QuoteService):
    """Exercise historical stored-metadata requests on the 014 fixture."""

    def create(self, context, *, idempotency_key, inputs, notes=None, client_reference=None):
        return self._create_with_stored_inputs(context, idempotency_key, inputs, notes, client_reference)


class ServiceCases:
    """Shared cases; subclasses supply transaction(), dialect, registry and seeding."""

    def build(self):
        self.now = START
        self.ids = 0
        self.price_lists = qs.StoredPriceLists(dialect=self.dialect)
        self.steps = Steps(self.live_digest)
        self.staff_authority = StaffAuthority()
        authority = qs.AuthorityByMode(service=qs.RegistryAuthority(registry=self.registry, dialect=self.dialect),
                                       staff=self.staff_authority)
        self.jobs = qs.ServiceJobAuthority(connections=self.transaction, registry=self.registry,
                                           dialect=self.dialect, events=self.events)
        self.service = StoredFixtureQuoteService(connections=self.transaction, dialect=self.dialect, authority=authority,
                                       clock=lambda: self.now, new_id=self.new_id, jobs=self.jobs,
                                       price_lists=self.price_lists)
        self.runner = self.make_runner()

    def live_digest(self, request):
        with self.transaction() as connection:
            return self.price_lists.digest(connection, request.workspace_id, request.pricing_reference_id)

    def make_runner(self, lease_seconds=qs.LEASE_SECONDS, **options):
        options.setdefault("jobs", self.jobs)
        options.setdefault("staff_fence", self.staff_authority)
        return qs.QuoteJobRunner(connections=self.transaction, dialect=self.dialect, steps=self.steps,
                                 clock=lambda: self.now, lease_seconds=lease_seconds, **options)

    def new_id(self, prefix):
        with self.id_lock:
            self.ids += 1
            return f"{prefix}{self.ids:06d}"

    def ctx(self, name):
        if name.startswith("staff"):
            return staff("staff:bob") if name == "staff_other" else staff()
        return self.ctx_for(CALLERS[name][2])

    def ctx_for(self, credential):
        record = self.registry.lookup(credential)
        return QuoteContext("service", record.owner_subject, record.tenant_id, record.workspace_id,
                            record.caller_id, record.revision, record.operations, "CustomerEstimateView",
                            record.authority_revision, (("registry_revision", record.authority_revision),),
                            "test-reference", record.caller_policy)

    def key(self):
        self.keys = getattr(self, "keys", 0) + 1
        return f"key-{self.keys}"

    def create(self, name="confirm", **extra):
        return self.service.create(self.ctx(name), idempotency_key=self.key(), inputs=INPUTS, **extra)

    def drain(self):
        self.steps.reset()
        while self.runner.run_once():
            pass
        with self.transaction() as connection:
            waiting = qs._Store(self.dialect).running_jobs(connection, self.now)
        if waiting:  # A failed job is claimed again only after its wait.
            self.now += RETRY_WAIT
            while self.runner.run_once():
                pass

    def request(self, request_id, workspace="ws_a"):
        with self.transaction() as connection:
            return qs._Store(self.dialect).request(connection, workspace, request_id)

    def job(self, job_id, workspace="ws_a"):
        with self.transaction() as connection:
            return qs._Store(self.dialect).job(connection, workspace, job_id)

    def reset_quotas(self):
        """Operator test reset of the stored minute and day buckets (active jobs are derived, not reset)."""
        with self.admin() as connection:
            connection.execute(self.dialect.sql(
                "update public.sqag_quote_api_tenants set create_minute_start=0, create_minute_count=0, "
                "create_day_start=0, create_day_count=0"))
            connection.execute(self.dialect.sql(
                "update public.sqag_quote_api_callers set poll_minute_start=0, poll_minute_count=0"))

    def set_workspace(self, state, workspace="ws_a"):
        with self.admin() as connection:
            connection.execute(self.dialect.sql("update public.sqag_quote_workspaces set state=? where workspace_id=?"),
                               (state, workspace))

    # Bring one request of `owner` to `state`; returns its request id.
    def make(self, owner, state, **extra):
        straight = owner == "straight"
        accepted = self.create(owner, **extra)
        rid = accepted.request_id
        if state == "drafting":
            return rid
        if state in ("needs_input", "failed"):
            self.steps.on["draft"] = lambda r: qs.StepOutcome(state, error_code="NEEDS_INPUT" if state == "needs_input"
                                                              else "ANALYSIS_FAILED")
            self.runner.run_once()
            return rid
        if state == "expired":
            self.now += qs.RESULT_SECONDS
            self.service.expire_due()
            return rid
        if straight:
            if state == "pricing":
                self.steps.on["price"] = raises()
            elif state == "generating":
                self.steps.on["export"] = raises()
            self.runner.run_once()
            return rid
        self.runner.run_once()  # awaiting_confirmation
        if state == "awaiting_confirmation":
            return rid
        record = self.request(rid)
        self.service.price(self.ctx(owner), idempotency_key=self.key(), quote_request_id=rid,
                           basis_revision=record.basis_revision, confirmed_basis_revision=record.basis_revision)
        if state == "pricing":
            return rid
        self.runner.run_once()
        if state == "priced":
            return rid
        self.service.export(self.ctx(owner), rid, idempotency_key=self.key(), basis_revision=record.basis_revision,
                            confirmed_basis_revision=record.basis_revision, formats=["xlsx"])
        if state == "generating":
            return rid
        self.runner.run_once()
        return rid

    def command(self, name, caller, rid):
        """Run one command; returns 'ok' or the error code."""
        context = self.ctx(caller)
        record = self.request(rid)
        revision = record.basis_revision if record else 1
        calls = {
            "draft": lambda: self.service.draft(context, rid, idempotency_key=self.key(), notes="Change the floor"),
            "price": lambda: self.service.price(context, idempotency_key=self.key(), quote_request_id=rid,
                                                basis_revision=revision, confirmed_basis_revision=revision),
            "export": lambda: self.service.export(context, rid, idempotency_key=self.key(), basis_revision=revision,
                                                  confirmed_basis_revision=revision, formats=["xlsx"]),
            "poll": lambda: self.service.poll(context, self.last_job(rid)),
            "basis": lambda: self.service.basis(context, rid),
            "result": lambda: self.service.result(context, rid),
            "artifact": lambda: self.service.artifact(context, rid, "xlsx"),
        }
        try:
            calls[name]()
            return "ok"
        except qs.ServiceError as error:
            return error.code

    def last_job(self, rid):
        with self.transaction() as connection:
            rows = connection.execute(self.dialect.sql(
                "select job_id from public.sqag_quote_jobs where request_id=? order by created_at desc, job_id desc"),
                (rid,)).fetchall()
        return qs._row(rows[0], ("job_id",))["job_id"]

    # The G0 closure matrix (plan section 5, revision 3 section 4.3), written out independently.
    @staticmethod
    def expected(command, owner, state):
        service = owner != "staff"
        if command in ("price", "export") and owner == "straight":
            return "SCOPE_DENIED"  # Confirm-first only (catalogue caller policies, owner E5 Q1 A).
        if state == "expired":
            return "RESULT_EXPIRED"
        if command == "draft":
            return "ok" if state in ("awaiting_confirmation", "priced", "completed", "needs_input", "failed") \
                else "STATE_CONFLICT"
        if command == "price":
            return "ok" if state in ("awaiting_confirmation", "priced") else "STATE_CONFLICT"
        if command == "export":
            return {"priced": "ok", "awaiting_confirmation": "BASIS_STALE"}.get(state, "STATE_CONFLICT")
        if command in ("poll", "basis"):
            return "ok"
        # Historical service completions in this 014 fixture have no verified result manifest.
        return "ok" if state == "completed" and not service else "RESULT_NOT_READY"

    COMMANDS = ("draft", "price", "export", "poll", "basis", "result", "artifact")
    STATES = {
        "staff": ("drafting", "awaiting_confirmation", "priced", "pricing", "generating", "completed",
                  "needs_input", "failed", "expired"),
        "confirm": ("drafting", "awaiting_confirmation", "priced", "pricing", "generating", "completed",
                    "needs_input", "failed", "expired"),
        "straight": ("drafting", "pricing", "generating", "completed", "needs_input", "failed", "expired"),
    }
    # Who else asks: (caller, expected code for a write, expected code for a read).
    OTHERS = {
        "staff": (("staff_other", "NOT_FOUND", "NOT_FOUND"), ("confirm", None, "NOT_FOUND")),
        "confirm": (("straight", None, "NOT_FOUND"), ("other_tenant", None, "NOT_FOUND"),
                    ("readonly", "SCOPE_DENIED", "NOT_FOUND"), ("staff", "NOT_FOUND", "NOT_FOUND")),
        "straight": (("confirm", None, "NOT_FOUND"), ("other_tenant", None, "NOT_FOUND"),
                     ("readonly", "SCOPE_DENIED", "NOT_FOUND")),
    }

    def test_closure_matrix_command_by_state_by_caller(self):
        cells = 0
        for owner, states in self.STATES.items():
            for state in states:
                for command in self.COMMANDS:
                    with self.subTest(owner=owner, state=state, command=command):
                        self.steps.reset()
                        self.reset_quotas()  # The matrix makes far more than 15 requests a minute.
                        rid = self.make(owner, state)
                        before = self.request(rid)
                        got = self.command(command, owner, rid)
                        self.assertEqual(got, self.expected(command, owner, state))
                        if got != "ok" or command in ("poll", "basis", "result", "artifact"):
                            # Refusals and reads never change state.
                            self.assertEqual(self.request(rid), before)
                        for other, write_code, read_code in self.OTHERS[owner]:
                            write = command in ("draft", "price", "export")
                            if write and command != "draft" and other == "straight":
                                code = "SCOPE_DENIED"  # Straight-through keys never call price or export.
                            elif write:
                                code = write_code or "NOT_FOUND"
                            else:
                                code = read_code
                            self.assertEqual(self.command(command, other, rid), code, other)
                        self.set_workspace("suspended")
                        try:
                            self.assertIn(self.command(command, owner, rid), ("AUTH_REQUIRED", "SCOPE_DENIED"))
                            if not (command in ("price", "export") and owner == "straight"):
                                self.assertEqual(self.command(command, owner, rid), "AUTH_REQUIRED")
                        finally:
                            self.set_workspace("active")
                        cells += 1
                        self.drain()
        self.assertEqual(cells, sum(len(s) for s in self.STATES.values()) * len(self.COMMANDS))

    def test_confirm_first_flow_reaches_completed_and_passes_captured_tax(self):
        rid = self.make("staff", "completed")
        record = self.request(rid)
        self.assertEqual(record.state, "completed")
        self.assertEqual(record.confirmed_basis_revision, record.priced_basis_revision)
        self.assertEqual(self.steps.exports, [(("xlsx",), "0.09")])
        self.assertEqual(self.service.artifact(staff(), rid, "xlsx"), {"sha256": "b" * 64})
        self.assertEqual(self.steps.calls, {"draft": 1, "price": 1, "export": 1})

    def test_straight_through_never_waits_for_confirmation_and_blank_tax_stays_blank(self):
        rid = self.make("straight", "completed")
        self.assertEqual(self.request(rid).state, "completed")
        self.assertEqual(self.steps.exports, [(("xlsx",), "0.09")])
        self.assertEqual(self.steps.calls, {"draft": 1, "price": 1, "export": 1})
        # Tenant B's captured tax is blank: it is stored as blank, never replaced by a default.
        accepted = self.service.create(self.ctx("other_tenant"), idempotency_key="b-1", inputs=INPUTS)
        self.runner.run_once()
        record = self.request(accepted.request_id, "ws_b")
        self.assertIsNone(record.tax_rate)
        self.assertEqual(record.state, "awaiting_confirmation")

    def test_blank_tax_reaches_the_exporter_as_none(self):
        with self.admin() as connection:
            connection.execute(self.dialect.sql("update public.sqag_quote_api_tenants set policy_json=? "
                                                "where tenant_id=?"), (policy(None), "tenant.a"))
        rid = self.make("straight", "completed")
        self.assertIsNone(self.request(rid).tax_rate)
        self.assertEqual(self.steps.exports, [(("xlsx",), None)])

    def test_stale_revisions_are_basis_stale(self):
        rid = self.make("staff", "priced")
        for basis, confirmed in ((2, 2), (1, 2), (2, 1)):
            with self.assertRaises(qs.ServiceError) as caught:
                self.service.export(staff(), rid, idempotency_key=self.key(), basis_revision=basis,
                                    confirmed_basis_revision=confirmed, formats=["xlsx"])
            self.assertEqual(caught.exception.code, "BASIS_STALE")
            with self.assertRaises(qs.ServiceError) as caught:
                self.service.price(staff(), idempotency_key=self.key(), quote_request_id=rid, basis_revision=basis,
                                   confirmed_basis_revision=confirmed)
            self.assertEqual(caught.exception.code, "BASIS_STALE")
        # A new draft makes the old revision stale.
        self.service.draft(staff(), rid, idempotency_key=self.key())
        self.drain()
        self.assertEqual(self.request(rid).basis_revision, 2)
        with self.assertRaises(qs.ServiceError) as caught:
            self.service.price(staff(), idempotency_key=self.key(), quote_request_id=rid, basis_revision=1,
                               confirmed_basis_revision=1)
        self.assertEqual(caught.exception.code, "BASIS_STALE")

    def test_replay_returns_the_first_receipt_with_no_second_job_or_paid_call(self):
        context = self.ctx("confirm")
        first = self.service.create(context, idempotency_key="same", inputs=INPUTS, notes="Booth A")
        again = self.service.create(context, idempotency_key="same", inputs=INPUTS, notes="Booth A")
        self.assertEqual((again.request_id, again.job_id, again.replayed), (first.request_id, first.job_id, True))
        self.drain()
        self.service.create(context, idempotency_key="same", inputs=INPUTS, notes="Booth A")
        self.assertEqual(self.steps.calls["draft"], 1)
        with self.assertRaises(qs.ServiceError) as caught:
            self.service.create(context, idempotency_key="same", inputs=INPUTS, notes="Booth B")
        self.assertEqual(caught.exception.code, "IDEMPOTENCY_CONFLICT")
        # The key is scoped to its caller: another caller's same key is its own request.
        other = self.service.create(self.ctx("straight"), idempotency_key="same", inputs=INPUTS, notes="Booth A")
        self.assertNotEqual(other.request_id, first.request_id)
        self.now += qs.RECEIPT_SECONDS
        with self.assertRaises(qs.ServiceError) as caught:
            self.service.create(context, idempotency_key="same", inputs=INPUTS, notes="Booth A")
        self.assertEqual(caught.exception.code, "RESULT_EXPIRED")

    def test_replay_rechecks_authority_and_scope_first(self):
        context = self.ctx("confirm")
        self.service.create(context, idempotency_key="same", inputs=INPUTS)
        with self.admin() as connection:
            connection.execute(self.dialect.sql("update public.sqag_quote_api_callers set state='disabled' "
                                                "where caller_id=?"), ("caller.confirm",))
        with self.assertRaises(qs.ServiceError) as caught:
            self.service.create(context, idempotency_key="same", inputs=INPUTS)
        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
        with self.assertRaises(qs.ServiceError) as caught:
            self.service.create(self.ctx("readonly"), idempotency_key="same", inputs=INPUTS)
        self.assertEqual(caught.exception.code, "SCOPE_DENIED")

    def test_missing_design_is_refused_before_any_work(self):
        for inputs in (None, {}, {"designs": []}):
            with self.assertRaises(qs.ServiceError) as caught:
                self.service.create(self.ctx("confirm"), idempotency_key=self.key(), inputs=inputs)
            self.assertEqual(caught.exception.code, "DESIGN_REQUIRED")
        self.assertFalse(self.runner.run_once())

    def test_same_key_racing_creates_make_one_request(self):
        context = self.ctx("confirm")
        results = self.race(lambda: self.service.create(context, idempotency_key="race", inputs=INPUTS))
        accepted = [r for r in results if isinstance(r, qs.Accepted)]
        self.assertEqual(len(accepted), 2, results)
        self.assertEqual(len({(a.request_id, a.job_id) for a in accepted}), 1)
        self.assertEqual(sorted(a.replayed for a in accepted), [False, True])
        self.assertEqual(self.count("sqag_quote_requests"), 1)
        self.assertEqual(self.count("sqag_quote_jobs"), 1)

    def test_racing_drafts_accept_one_mutation_per_revision(self):
        rid = self.make("staff", "awaiting_confirmation")
        results = self.race(lambda: self.service.draft(staff(), rid, idempotency_key=self.key()))
        codes = sorted("ok" if isinstance(r, qs.Accepted) else r.code for r in results)
        self.assertEqual(codes, ["STATE_CONFLICT", "ok"])
        self.assertEqual(self.request(rid).basis_revision, 2)

    def test_racing_runners_claim_a_job_once(self):
        self.create("staff")
        claims = self.race(self.runner.claim)
        self.assertEqual(sum(1 for c in claims if isinstance(c, qs.JobClaim)), 1, claims)

    def test_drafter_that_raised_is_never_called_again(self):
        rid = self.create("staff").request_id
        self.steps.on["draft"] = raises()
        self.runner.run_once()
        # Ended at once, not left for a later claim to sort out.
        record, job = self.request(rid), self.job(self.last_job(rid))
        self.assertEqual((record.state, job.state, job.error_code), ("failed", "failed", "RECOVERY_REQUIRED"))
        self.drain()
        record, job = self.request(rid), self.job(self.last_job(rid))
        self.assertEqual((record.state, job.state, job.error_code), ("failed", "failed", "RECOVERY_REQUIRED"))
        self.assertEqual(self.steps.calls["draft"], 1)

    def test_worker_dying_in_the_paid_step_leads_to_recovery_not_a_second_call(self):
        # S2-5: the worker dies after reserving a send and before settling it.
        rid = self.create("straight").request_id

        def crash(request):
            self.steps.send(settle=False)
            raise Crash()
        self.steps.on["draft"] = crash
        with self.assertRaises(Crash):
            self.runner.run_once()
        job = self.job(self.last_job(rid))
        self.assertEqual((job.state, job.paid_step), ("running", "draft"))
        self.steps.reset()
        self.assertFalse(self.runner.run_once())  # Lease still held.
        # Even on its last allowed claim, a job with the paid mark ends RECOVERY_REQUIRED (not
        # "claims used up"), so the caller learns the paid outcome is uncertain.
        with self.admin() as connection:
            connection.execute(self.dialect.sql("update public.sqag_quote_jobs set attempts=3 where job_id=?"),
                               (job.job_id,))
        self.now += qs.LEASE_SECONDS
        self.drain()
        record, job = self.request(rid), self.job(job.job_id)
        self.assertEqual((record.state, job.state, job.error_code), ("failed", "failed", "RECOVERY_REQUIRED"))
        self.assertEqual(self.steps.calls["draft"], 1)
        # The reserved send's outcome was never recorded: uncertain, in the reclaim's transaction.
        self.assertEqual(self.attempts(job.job_id), [(1, "uncertain", None)])

    def test_unpaid_steps_rerun_up_to_three_claims(self):
        rid = self.create("straight").request_id
        failures = iter([True, True, False])
        self.steps.on["price"] = lambda r: (_ for _ in ()).throw(RuntimeError()) if next(failures) \
            else qs.StepOutcome("ok", {"lines": []})
        for _ in range(3):
            self.assertTrue(self.runner.run_once())
            self.assertFalse(self.runner.run_once())  # Waiting, or done.
            self.now += RETRY_WAIT
        self.assertEqual(self.request(rid).state, "completed")
        self.assertEqual(self.steps.calls, {"draft": 1, "price": 3, "export": 1})
        rid = self.create("straight").request_id
        self.steps.on["export"] = raises()
        while self.runner.run_once():
            self.now += RETRY_WAIT
        job = self.job(self.last_job(rid))
        self.assertEqual((self.request(rid).state, job.error_code), ("failed", "CAPACITY_UNAVAILABLE"))
        self.assertEqual(self.steps.calls["draft"], 2)

    def test_late_worker_after_reclaim_cannot_publish(self):
        rid = self.create("staff").request_id
        other = self.make_runner()

        def slow(request):
            self.now += qs.LEASE_SECONDS
            self.steps.on["draft"] = lambda r: self.fail("second paid call")
            self.assertTrue(other.run_once())  # Reclaims: paid step marked, so recovery.
            return qs.StepOutcome("ok", {"lines": []})
        self.steps.on["draft"] = slow
        self.runner.run_once()
        record = self.request(rid)
        self.assertEqual((record.state, record.basis_json), ("failed", None))
        self.assertEqual(self.job(self.last_job(rid)).error_code, "RECOVERY_REQUIRED")

    def test_late_unpaid_worker_after_reclaim_publishes_nothing(self):
        # Unpaid steps rerun on reclaim, so only the lease token tells the late worker it lost the job.
        rid = self.make("staff", "pricing")
        other = self.make_runner()
        reclaimed = {}

        def slow(request):
            self.now += qs.LEASE_SECONDS
            reclaimed["claim"] = other.claim()
            return qs.StepOutcome("ok", {"by": "late worker"})
        self.steps.on["price"] = slow
        self.runner.run_once()
        self.assertIsNotNone(reclaimed["claim"])
        record = self.request(rid)
        self.assertEqual((record.state, record.priced_json), ("pricing", None))
        self.steps.on["price"] = lambda r: qs.StepOutcome("ok", {"by": "second worker"})
        other.run(reclaimed["claim"])
        record = self.request(rid)
        self.assertEqual((record.state, record.json("priced_json")["by"]), ("awaiting_confirmation", "second worker"))
        self.assertEqual(self.steps.calls["price"], 2)

    def test_service_callers_need_an_active_sandbox_workspace_row(self):
        with self.admin() as connection:
            connection.execute(self.dialect.sql("update public.sqag_quote_workspaces set sandbox=0 where workspace_id=?"),
                               ("ws_a",))
        with self.assertRaises(qs.ServiceError) as caught:
            self.create("confirm")
        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
        with self.admin() as connection:
            connection.execute(self.dialect.sql("delete from public.sqag_quote_workspaces where workspace_id=?"),
                               ("ws_a",))
        with self.assertRaises(qs.ServiceError) as caught:
            self.create("confirm")
        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
        self.assertEqual(self.count("sqag_quote_requests"), 0)
        self.assertIsInstance(self.create("staff"), qs.Accepted)  # Staff need no workspace row.

    def test_staff_work_in_an_active_non_sandbox_workspace_row(self):
        # The sandbox marker limits service callers only; staff use real (sandbox=0) workspaces.
        with self.admin() as connection:
            connection.execute(self.dialect.sql("update public.sqag_quote_workspaces set sandbox=0 where workspace_id=?"),
                               ("ws_a",))
        rid = self.create("staff").request_id
        self.runner.run_once()
        self.assertEqual(self.request(rid).state, "awaiting_confirmation")
        self.assertIsInstance(self.service.draft(staff(), rid, idempotency_key=self.key()), qs.Accepted)
        self.assertEqual(self.service.basis(staff(), rid).state, "drafting")
        with self.assertRaises(qs.ServiceError) as caught:
            self.create("confirm")
        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
        self.set_workspace("suspended")
        with self.assertRaises(qs.ServiceError) as caught:
            self.create("staff")
        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")
        self.assertEqual(self.count("sqag_quote_requests"), 1)

    def test_staff_same_key_racing_creates_make_one_request(self):
        # The staff fence takes no row lock, so on PostgreSQL both reach the receipt insert.
        results = self.race(lambda: self.service.create(staff(), idempotency_key="race", inputs=INPUTS))
        accepted = [r for r in results if isinstance(r, qs.Accepted)]
        self.assertEqual(len(accepted), 2, results)
        self.assertEqual(len({(a.request_id, a.job_id) for a in accepted}), 1)
        self.assertEqual(sorted(a.replayed for a in accepted), [False, True])
        self.assertEqual((self.count("sqag_quote_requests"), self.count("sqag_quote_jobs")), (1, 1))

    def test_store_refuses_every_request_move_the_policy_table_forbids(self):
        # The commands check states first; the store's own check is the last guard on every write.
        store = qs._Store(self.dialect)
        reachable = {"staff": ("drafting", "awaiting_confirmation", "pricing", "generating", "completed",
                               "needs_input", "failed", "expired"),
                     "straight": ("drafting", "pricing", "generating", "completed", "needs_input", "failed",
                                  "expired")}
        for owner, states in reachable.items():
            for state in states:
                self.steps.reset()
                rid = self.make(owner, state)
                before = self.request(rid)
                self.assertEqual(before.state, state)
                allowed = POLICY_TRANSITIONS[before.caller_policy][state]
                for target in REQUEST_STATES:
                    if target == state or target in allowed:
                        continue
                    with self.subTest(owner=owner, state=state, target=target):
                        with self.assertRaises(qs.ServiceError) as caught:
                            self.service._tx.run(lambda connection: store.update_request(
                                connection, store.request(connection, "ws_a", rid, lock=True), self.now,
                                state=target))
                        self.assertEqual(caught.exception.code, "STATE_CONFLICT")
                        self.assertEqual(self.request(rid), before)
                self.drain()

    def test_same_key_and_body_on_another_request_is_not_a_replay(self):
        first = self.make("staff", "awaiting_confirmation")
        second = self.make("staff", "awaiting_confirmation")
        a = self.service.draft(staff(), first, idempotency_key="shared", notes="Same")
        b = self.service.draft(staff(), second, idempotency_key="shared", notes="Same")
        self.assertEqual((a.request_id, b.request_id, b.replayed), (first, second, False))
        self.assertNotEqual(a.job_id, b.job_id)
        self.assertEqual(self.request(second).state, "drafting")

    def test_late_worker_after_expiry_cannot_revive_the_request(self):
        rid = self.create("staff").request_id

        def slow(request):
            self.now += qs.RESULT_SECONDS
            return qs.StepOutcome("ok", {"lines": []})
        self.steps.on["draft"] = slow
        self.runner.run_once()
        record, job = self.request(rid), self.job(self.last_job(rid))
        self.assertEqual((record.state, record.basis_json, job.error_code), ("expired", None, "RESULT_EXPIRED"))
        with self.assertRaises(qs.ServiceError) as caught:
            self.service.basis(staff(), rid)
        self.assertEqual(caught.exception.code, "RESULT_EXPIRED")
        with self.assertRaises(qs.ServiceError) as caught:
            self.service.basis(staff("staff:bob"), rid)
        self.assertEqual(caught.exception.code, "NOT_FOUND")

    def test_expiry_sweep_stops_queued_work_and_clears_basis_priced_result_and_notes(self):
        rid = self.make("staff", "completed", notes="Synthetic note")
        record = self.request(rid)
        self.assertTrue(all((record.basis_json, record.priced_json, record.result_json, record.notes)))
        queued = self.create("staff").request_id
        self.now += qs.RESULT_SECONDS
        self.assertEqual(self.service.expire_due(), 2)
        self.assertFalse(self.runner.run_once())
        for request_id in (rid, queued):
            record = self.request(request_id)
            self.assertEqual((record.state, record.basis_json, record.priced_json, record.result_json, record.notes,
                              record.confirmed_basis_revision, record.priced_basis_revision, record.active_job_id),
                             ("expired", None, None, None, None, None, None, None))
        self.assertEqual(self.job(self.last_job(queued)).error_code, "RESULT_EXPIRED")

    def test_expiry_sweep_passes_stored_designs_of_any_shape(self):
        # PR 606 G2 L1 and G2d L1: a staff create checks only for a non-empty list and a row may be edited by
        # hand, so a design may be any JSON value. None stops the sweep, and none outlives the request.
        # Each field is kept only in its own shape, so no file name stays in one (PR 666 G2 L1).
        kept = {"media_type": "image/png", "bytes": 1024, "sha256": "a" * 64}
        named, stored = {**kept, "name": "render-1.png"}, {**kept, "version": "b" * 32}
        fields = ("media_type", "bytes", "sha256", "version")
        odd = self.service.create(self.ctx("staff"), idempotency_key="odd-designs", inputs={"designs": [
            "a-string.png", 7, None, ["a-list.png"], named]}).request_id
        edited = {
            "designs is a number": ({"designs": 7}, []),
            "designs is an object": ({"designs": {"name": "hand-edited.png"}}, []),
            "designs is missing": ({"files": ["hand-edited.png"]}, []),
            "the inputs are a list": (["hand-edited.png"], []),
            "an entry keeps its name elsewhere": ({"designs": [
                {**named, "filename": "hand-edited.png", "version": {"name": "hand-edited.png"}}]}, [kept]),
            "every field in its shape": ({"designs": [{**stored, "media_type": "model/gltf-binary"}]},
                                         [{**stored, "media_type": "model/gltf-binary"}]),
            "a name in every field": ({"designs": [dict.fromkeys(fields, "hand-edited.png")]}, [{}]),
            "text that cannot be stored": ({"designs": [dict.fromkeys(fields, "\ud800")]}, [{}]),
            "almost the shape": ({"designs": [{"media_type": "Image/PNG", "bytes": -1, "sha256": "a" * 64 + "\n",
                                               "version": "B" * 32}, {"bytes": True, "sha256": "a" * 63}]}, [{}, {}]),
            "the private mark holds a name": ({"designs": [stored], "private_uploads": "hand-edited.png"}, [stored]),
        }
        rows = {name: self.create("staff").request_id for name in edited}
        with self.admin() as connection:
            for name, (inputs, _) in edited.items():
                connection.execute(self.dialect.sql("update public.sqag_quote_requests set inputs_json=? "
                                                    "where request_id=?"), (json.dumps(inputs), rows[name]))
        fine = self.create("staff").request_id
        self.now += qs.RESULT_SECONDS
        self.assertEqual(self.service.expire_due(), len(edited) + 2)
        for name, request_id, designs in (("odd entries", odd, [kept]), ("a real create", fine, [kept]),
                                          *((name, rows[name], edited[name][1]) for name in edited)):
            with self.subTest(stored=name):
                record = self.request(request_id)
                self.assertEqual((record.state, record.json("inputs_json")), ("expired", {"designs": designs}))

    def test_expiry_sweep_clears_a_request_whose_inputs_cannot_be_read_and_goes_on(self):
        # PR 666 G2 L3: one hand-edited row that is not JSON stopped the sweep for every client.
        texts = ('{"designs": [{"name": "hand-edited.png"', "9" * 5000, "[" * 30000)
        broken = [self.create("staff").request_id for _ in texts]
        self.admin_sql([("update public.sqag_quote_requests set inputs_json=? where request_id=?", pair)
                        for pair in zip(texts, broken)])
        fine = self.create("staff").request_id
        self.now += qs.RESULT_SECONDS
        with mock.patch("webapp.server.write_local_log") as log:
            self.assertEqual(self.service.expire_due(), len(texts) + 1)
        self.assertEqual({rid: (self.request(rid).state, self.request(rid).json("inputs_json")) for rid in broken},
                         dict.fromkeys(broken, ("expired", {"designs": []})))
        self.assertEqual(self.request(fine).state, "expired")
        self.assertEqual(sorted((call.args[0], call.args[1]["request_id"]) for call in log.call_args_list),
                         sorted(("quote_service_inputs_unreadable", rid) for rid in broken))
        self.assertNotIn("hand-edited", str(log.call_args_list))

    # Sandbox quotas and the running-job bound (#306 slice E3) --------------------------------

    def fill(self, *, creates=None, daily=None, reads=None, tenant="tenant.a", caller="caller.confirm"):
        """Set stored buckets as already used this minute/day, by the registry's own clock."""
        now = self.registry_now()
        with self.admin() as connection:
            for column, value, size in (("create_minute", creates, 60), ("create_day", daily, 86400)):
                if value is not None:
                    connection.execute(self.dialect.sql(
                        f"update public.sqag_quote_api_tenants set {column}_start=?, {column}_count=? "
                        "where tenant_id=?"), (now // size * size, value, tenant))
            if reads is not None:
                connection.execute(self.dialect.sql(
                    "update public.sqag_quote_api_callers set poll_minute_start=?, poll_minute_count=? "
                    "where caller_id=?"), (now // 60 * 60, reads, caller))

    def quota_state(self):
        """Stored counters, the service rows and the staged audit events: what a refusal must not change."""
        with self.admin() as connection:
            tenants = [tuple(qs._row(row, ("tenant_id", "create_minute_count", "create_day_count", "active_jobs",
                                           "counter_revision")).values()) for row in connection.execute(
                self.dialect.sql("select tenant_id, create_minute_count, create_day_count, active_jobs, "
                                 "counter_revision from public.sqag_quote_api_tenants order by tenant_id")).fetchall()]
            callers = [tuple(qs._row(row, ("caller_id", "poll_minute_count", "counter_revision")).values())
                       for row in connection.execute(self.dialect.sql(
                           "select caller_id, poll_minute_count, counter_revision "
                           "from public.sqag_quote_api_callers order by caller_id")).fetchall()]
        return (tenants, callers, self.count("sqag_quote_requests"), self.count("sqag_quote_jobs"),
                self.count("sqag_quote_receipts"), len(self.audit.events))

    def reads_charged(self, caller="caller.confirm"):
        with self.admin() as connection:
            row = connection.execute(self.dialect.sql(
                "select poll_minute_count from public.sqag_quote_api_callers where caller_id=?"), (caller,)).fetchone()
        return qs._row(row, ("poll_minute_count",))["poll_minute_count"]

    def active(self, name="confirm"):
        context = self.ctx(name)
        with self.transaction() as connection:
            return qs._Store(self.dialect).active_service_jobs(connection, context)

    def refused(self, call, code, retry=None):
        """Assert the call is refused with `code`. retry: "minute" or "day" (seconds to the next bucket
        by the registry clock) or an exact number of seconds; None: no Retry-After."""
        with self.assertRaises(qs.ServiceError) as caught:
            call()
        error = caught.exception
        self.assertEqual(error.code, code)
        if retry is None:
            self.assertIsNone(error.retry_after)
        elif type(retry) is int:
            self.assertEqual((error.status, error.retry_after), (429, retry))
        else:
            size = {"minute": 60, "day": 86400}[retry]
            self.assertEqual(error.status, 429)
            self.assertLessEqual(abs(error.retry_after - (size - self.registry_now() % size)), self.clock_slack)
        return error

    def test_sixteenth_create_in_a_tenant_minute_is_rate_limited_and_writes_nothing(self):
        self.steady()
        for _ in range(registry.CREATES_PER_MINUTE_PER_TENANT):
            self.create("confirm")
            self.drain()
        self.assertEqual(self.active(), 0)
        before = self.quota_state()
        self.refused(lambda: self.create("confirm"), "RATE_LIMITED", "minute")
        self.refused(lambda: self.create("straight"), "RATE_LIMITED", "minute")  # The minute is the tenant's.
        self.assertEqual(self.quota_state(), before)
        self.assertIsInstance(self.service.create(self.ctx("other_tenant"), idempotency_key=self.key(), inputs=INPUTS),
                              qs.Accepted)

    def test_a_create_or_redraft_past_100_accepted_in_a_utc_day_is_refused_for_the_whole_tenant(self):
        self.steady()
        ready = self.make("straight", "completed")
        self.reset_quotas()
        self.fill(daily=registry.ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT - 1)
        self.create("confirm")  # The 100th.
        self.drain()
        before = self.quota_state()
        self.refused(lambda: self.create("straight"), "QUOTA_EXCEEDED", "day")
        self.refused(lambda: self.service.draft(self.ctx("straight"), ready, idempotency_key=self.key()),
                     "QUOTA_EXCEEDED", "day")
        self.assertEqual(self.quota_state(), before)
        self.assertEqual(self.request(ready).state, "completed")
        self.assertIsInstance(self.service.create(self.ctx("other_tenant"), idempotency_key=self.key(), inputs=INPUTS),
                              qs.Accepted)

    def test_a_redraft_counts_toward_the_day_and_not_the_create_minute(self):
        rid = self.make("confirm", "awaiting_confirmation")
        self.reset_quotas()
        self.service.draft(self.ctx("confirm"), rid, idempotency_key=self.key())
        tenant = next(row for row in self.quota_state()[0] if row[0] == "tenant.a")
        self.assertEqual(tenant[1:4], (0, 1, 0))  # minute, day, and 012's stored active_jobs never written

    def test_third_active_service_job_of_a_tenant_is_refused_until_one_ends(self):
        ready = self.make("confirm", "awaiting_confirmation")
        self.create("confirm")
        self.create("straight")  # Another caller of the same tenant: the cap is the tenant's.
        self.assertEqual(self.active(), 2)
        before = self.quota_state()
        self.refused(lambda: self.create("confirm"), "QUOTA_EXCEEDED", registry.ACTIVE_JOB_RETRY_SECONDS)
        self.refused(lambda: self.service.draft(self.ctx("confirm"), ready, idempotency_key=self.key()),
                     "QUOTA_EXCEEDED", registry.ACTIVE_JOB_RETRY_SECONDS)
        self.assertEqual(self.quota_state(), before)
        self.assertEqual(self.request(ready).state, "awaiting_confirmation")
        # Staff jobs and another tenant's jobs are not this tenant's.
        self.assertIsInstance(self.create("staff"), qs.Accepted)
        self.assertIsInstance(self.service.create(self.ctx("other_tenant"), idempotency_key=self.key(), inputs=INPUTS),
                              qs.Accepted)
        self.assertEqual(self.active(), 2)
        self.runner.run_once()  # The oldest service job ends: one slot returns.
        self.assertEqual(self.active(), 1)
        self.assertIsInstance(self.create("confirm"), qs.Accepted)
        self.refused(lambda: self.create("confirm"), "QUOTA_EXCEEDED", registry.ACTIVE_JOB_RETRY_SECONDS)

    def test_every_terminal_path_returns_exactly_one_slot_and_a_late_finisher_returns_none(self):
        def outcome(state, code):
            return lambda r: qs.StepOutcome(state, error_code=code)

        def run(rid):
            self.runner.run_once()
            return rid

        def admin(sql, rid):
            with self.admin() as connection:
                connection.execute(self.dialect.sql(sql), (rid,))

        def slow_expiry(request):
            self.now += qs.RESULT_SECONDS
            return qs.StepOutcome("ok", {"lines": []})

        def sent_then_raises(request):
            self.steps.send()
            raise RuntimeError("synthetic step failure after a send")

        def drive(name):
            owner = "straight" if name in ("completed", "claims_used_up") else "confirm"
            rid = self.create(owner).request_id
            if name in ("completed", "awaiting_confirmation"):
                return run(rid)
            if name in ("needs_input", "failed_step", "recovery_required", "expired_while_held"):
                self.steps.on["draft"] = {"needs_input": outcome("needs_input", "NEEDS_INPUT"),
                                          "failed_step": outcome("failed", "ANALYSIS_FAILED"),
                                          "recovery_required": sent_then_raises,
                                          "expired_while_held": slow_expiry}[name]
                return run(rid)
            if name == "claims_used_up":
                self.steps.on["price"] = raises()
                for _ in range(qs.MAX_ATTEMPTS + 1):
                    self.runner.run_once()
                    self.now += RETRY_WAIT
                return rid
            if name == "expiry_sweep":
                self.now += qs.RESULT_SECONDS
                self.service.expire_due()
                return rid
            if name == "claim_state_conflict":
                admin("update public.sqag_quote_requests set state='failed', active_job_id=null where request_id=?", rid)
                return run(rid)
            if name == "prepare_state_conflict":
                admin("update public.sqag_quote_requests set state='pricing' where request_id=?", rid)
                return run(rid)
            # late_finisher: the sweep ends the job while a worker holds its claim.
            claim = self.runner.claim()
            self.now += qs.RESULT_SECONDS
            self.service.expire_due()
            self.runner.run(claim)
            return rid

        paths = ("completed", "awaiting_confirmation", "needs_input", "failed_step", "recovery_required",
                 "claims_used_up", "expired_while_held", "expiry_sweep", "claim_state_conflict",
                 "prepare_state_conflict", "late_finisher")
        for name in paths:
            with self.subTest(path=name):
                self.steps.reset()
                self.reset_quotas()
                self.assertEqual(self.active(), 0)
                rid = drive(name)
                job = self.job(self.last_job(rid))
                self.assertEqual((job.state, job.active), ("failed" if job.error_code else "completed", 0))
                self.assertEqual(self.active(), 0)
                self.reset_quotas()
                self.create("confirm")
                self.create("confirm")
                self.refused(lambda: self.create("confirm"), "QUOTA_EXCEEDED", registry.ACTIVE_JOB_RETRY_SECONDS)
                self.drain()
                self.assertEqual(self.active(), 0)

    def test_replay_at_every_cap_returns_the_receipt_and_charges_nothing(self):
        ready = self.make("confirm", "awaiting_confirmation")
        self.steady()
        self.reset_quotas()
        context = self.ctx("confirm")
        first = self.service.create(context, idempotency_key="same", inputs=INPUTS)
        redraft = self.service.draft(context, ready, idempotency_key="redraft")
        self.fill(creates=registry.CREATES_PER_MINUTE_PER_TENANT,
                  daily=registry.ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT)
        before = self.quota_state()
        again = self.service.create(context, idempotency_key="same", inputs=INPUTS)
        self.assertEqual((again.request_id, again.job_id, again.replayed), (first.request_id, first.job_id, True))
        again = self.service.draft(context, ready, idempotency_key="redraft")
        self.assertEqual((again.job_id, again.replayed), (redraft.job_id, True))
        self.assertEqual(self.quota_state(), before)

    # The per-address limit (owner E3 Q4-A and E5 Q3-A, PR 510 G2 L6) ---------------------------

    def test_replays_are_bounded_by_the_address_limit_and_served_calls_are_not(self):
        rid = self.make("confirm", "awaiting_confirmation")
        self.reset_quotas()
        mine, route = CALLERS["confirm"][2], RouteCalls(self, limit=3)

        def redraft(context):
            return self.service.draft(context, rid, idempotency_key="same", notes="Change the floor")
        answers = [route.call(mine, "draft", redraft)]
        answers += [route.call(mine, "basis", lambda context: self.service.basis(context, rid)) for _ in range(6)]
        self.assertEqual(answers, ["ok"] * 7, "a served call used up the address's limit")
        self.assertEqual([route.call(mine, "draft", redraft) for _ in range(3)], ["replayed"] * 3)
        with mock.patch.object(self.registry, "lookup", side_effect=AssertionError("key looked up")):
            self.assertEqual([route.call(mine, "draft", redraft), route.call(mine, "basis", redraft)],
                             ["admission 429"] * 2)

    def test_what_counts_against_the_address_limit(self):
        rid = self.make("confirm", "awaiting_confirmation")
        self.reset_quotas()
        route, revision = RouteCalls(self, limit=100), {"basis_revision": 1, "confirmed_basis_revision": 1}

        def draft(context, key="draft", request_id=rid, notes=None):
            return self.service.draft(context, request_id, idempotency_key=key, notes=notes)

        def price(context, key="price"):
            return self.service.price(context, idempotency_key=key, quote_request_id=rid, **revision)

        def export(context):
            return self.service.export(context, rid, idempotency_key="export", formats=["xlsx"], **revision)

        def poll(context, job_id=None):
            return self.service.poll(context, job_id or self.last_job(rid))

        def unavailable(call):
            def run(context):
                with mock.patch.object(self.registry, "_audit", None):  # No event sink: 503.
                    return call(context)
            return run

        def capped(context):
            self.fill(reads=registry.POLLS_PER_MINUTE_PER_CALLER)
            return poll(context)
        free, counted = 0, 1
        # Only what the caller's own quota charged or capped comes off: a 503 charged nothing (PR 666 G2 M1).
        steps = (
            ("price", unavailable(price), "CAPACITY_UNAVAILABLE", counted),
            ("price", price, "ok", free), ("price", price, "replayed", counted),
            ("price", lambda c: price(c, "again"), "STATE_CONFLICT", counted),
            (None, self.runner.run_once, None, None),
            ("export", unavailable(export), "CAPACITY_UNAVAILABLE", counted),
            ("export", export, "ok", free), ("export", export, "replayed", counted),
            ("draft", draft, "STATE_CONFLICT", counted),
            (None, self.drain, None, None),
            ("draft", unavailable(draft), "CAPACITY_UNAVAILABLE", counted),
            ("draft", draft, "ok", free), ("draft", draft, "replayed", counted),
            ("draft", lambda c: draft(c, notes="Other"), "IDEMPOTENCY_CONFLICT", counted),
            ("draft", lambda c: draft(c, "new", "qr_missing"), "NOT_FOUND", counted),
            # A read that found nothing was still charged to the caller's 120 a minute.
            ("poll", poll, "ok", free), ("poll", lambda c: poll(c, "qj_missing"), "NOT_FOUND", free),
            ("poll", lambda c: poll(c, "../x"), "NOT_FOUND", counted),
            ("poll", unavailable(poll), "CAPACITY_UNAVAILABLE", counted),
            ("poll", capped, "RATE_LIMITED", free),
            (None, lambda: self.fill(daily=registry.ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT), None, None),
            (None, self.drain, None, None),
            ("draft", lambda c: draft(c, "over"), "QUOTA_EXCEEDED", free),
            (None, lambda: self.set_workspace("suspended"), None, None),
            ("poll", poll, "AUTH_REQUIRED", counted), ("draft", draft, "AUTH_REQUIRED", counted),
        )
        for number, (operation, work, answer, change) in enumerate(steps):
            if operation is None:
                work()
                continue
            with self.subTest(step=number, operation=operation, answer=answer):
                before = route.counted()
                self.assertEqual(route.call(CALLERS["confirm"][2], operation, work), answer)
                self.assertEqual(route.counted() - before, change)

    def test_reads_past_120_a_minute_are_rate_limited_for_that_caller_only(self):
        mine = self.make("confirm", "awaiting_confirmation")
        theirs = self.make("straight", "completed")
        self.steady()
        self.reset_quotas()
        self.fill(reads=registry.POLLS_PER_MINUTE_PER_CALLER - 2)
        self.assertEqual(self.command("poll", "confirm", mine), "ok")
        self.assertEqual(self.command("basis", "confirm", mine), "ok")
        before = self.quota_state()
        for command in ("poll", "basis", "result", "artifact"):
            self.assertEqual(self.command(command, "confirm", mine), "RATE_LIMITED", command)
        self.refused(lambda: self.service.basis(self.ctx("confirm"), mine), "RATE_LIMITED", "minute")
        self.assertEqual(self.quota_state(), before)
        self.assertEqual(self.reads_charged(), registry.POLLS_PER_MINUTE_PER_CALLER)
        self.assertEqual(self.command("basis", "straight", theirs), "ok")  # Same tenant, its own bucket.
        self.assertEqual(self.reads_charged("caller.straight"), 1)

    def test_every_read_and_command_rechecks_authority_and_a_refusal_charges_nothing(self):
        rid = self.make("confirm", "awaiting_confirmation")
        tenant = "update public.sqag_quote_api_tenants set {} where tenant_id='tenant.a'"
        caller = "update public.sqag_quote_api_callers set {} where caller_id='caller.confirm'"
        grant = "update public.sqag_quote_api_caller_grants set {} where caller_id='caller.confirm'"
        changes = (
            (tenant.format("state='revoked', revoked_at=1"), tenant.format("state='active', revoked_at=null")),
            (caller.format("state='revoked', revoked_at=1"), caller.format("state='active', revoked_at=null")),
            (tenant.format("state='disabled'"), tenant.format("state='active'")),
            (caller.format("state='disabled'"), caller.format("state='active'")),
            (grant.format("scopes='quote.write'"), grant.format("scopes='quote.read quote.write'")),
            (tenant.format(f"expires_at=1"), tenant.format(f"expires_at={FAR}")),
            (caller.format(f"expires_at=1"), caller.format(f"expires_at={FAR}")),
            (tenant.format("authority_revision=authority_revision+1"), None),
            (caller.format("authority_revision=authority_revision+1"), None),
        )
        for change, undo in changes:
            context = self.ctx("confirm")
            job = self.last_job(rid)
            with self.admin() as connection:
                connection.execute(self.dialect.sql(change))
            before = self.quota_state()
            calls = {"poll": lambda: self.service.poll(context, job),
                     "basis": lambda: self.service.basis(context, rid),
                     "result": lambda: self.service.result(context, rid),
                     "artifact": lambda: self.service.artifact(context, rid, "xlsx"),
                     "draft": lambda: self.service.draft(context, rid, idempotency_key=self.key()),
                     "create": lambda: self.service.create(context, idempotency_key=self.key(), inputs=INPUTS)}
            for name, call in calls.items():
                with self.subTest(change=change, call=name):
                    self.refused(call, "AUTH_REQUIRED")
            self.assertEqual(self.quota_state(), before)
            if undo:
                with self.admin() as connection:
                    connection.execute(self.dialect.sql(undo))

    def test_a_read_that_passed_the_fence_is_charged_even_when_it_finds_nothing(self):
        expired = self.make("confirm", "expired")
        mine = self.make("confirm", "awaiting_confirmation")
        theirs = self.make("straight", "completed")
        self.reset_quotas()
        context = self.ctx("confirm")
        charged = (
            (lambda: self.service.poll(context, "qj_missing"), "NOT_FOUND"),
            (lambda: self.service.poll(context, self.last_job(theirs)), "NOT_FOUND"),
            (lambda: self.service.basis(context, "qr_missing"), "NOT_FOUND"),
            (lambda: self.service.basis(context, theirs), "NOT_FOUND"),
            (lambda: self.service.result(context, theirs), "NOT_FOUND"),
            (lambda: self.service.artifact(context, theirs, "xlsx"), "NOT_FOUND"),
            (lambda: self.service.basis(context, expired), "RESULT_EXPIRED"),
            (lambda: self.service.result(context, mine), "RESULT_NOT_READY"),
        )
        for number, (call, code) in enumerate(charged, start=1):
            with self.subTest(case=number):
                self.refused(call, code)
                self.assertEqual(self.reads_charged(), number)
        # PR 510 G2 L5: an id outside the path grammar is refused before the fence and costs no
        # read unit on all four reads: status (poll), basis, result and file download (artifact),
        # and so is a file kind the catalogue does not publish.
        malformed = (
            ("poll", lambda: self.service.poll(context, "../x")),
            ("basis", lambda: self.service.basis(context, "../x")),
            ("result", lambda: self.service.result(context, "../x")),
            ("artifact", lambda: self.service.artifact(context, "../x", "xlsx")),
            ("artifact kind", lambda: self.service.artifact(context, mine, "docx")),
        )
        for name, call in malformed:
            with self.subTest(read=name):
                with mock.patch.object(self.service._authority, "fence",
                                       side_effect=AssertionError("fence reached")):
                    self.refused(call, "NOT_FOUND")
                self.assertEqual(self.reads_charged(), len(charged))

    def test_quota_faults_are_capacity_unavailable_never_429_and_write_nothing(self):
        rid = self.make("confirm", "awaiting_confirmation")
        job = self.last_job(rid)
        original_sql = self.registry._sql
        faults = {
            "no_audit_sink": lambda: mock.patch.object(self.registry, "_audit", None),
            "audit_raises": lambda: mock.patch.object(self.audit, "fail", True),
            "count_fails": lambda: mock.patch.object(qs._Store, "active_service_jobs",
                                                     side_effect=RuntimeError("synthetic-count-canary")),
            # Another writer moved the counter between the locked read and the compare-and-swap.
            "counter_cas_lost": lambda: mock.patch.object(self.registry, "_sql", lambda sql: original_sql(sql).replace(
                "counter_revision=?", "counter_revision=-1")),
        }
        for fault, patch in faults.items():
            context = self.ctx("confirm")
            calls = {"create": lambda: self.service.create(context, idempotency_key=self.key(), inputs=INPUTS),
                     "draft": lambda: self.service.draft(context, rid, idempotency_key=self.key()),
                     "poll": lambda: self.service.poll(context, job),
                     "basis": lambda: self.service.basis(context, rid)}
            for name, call in calls.items():
                with self.subTest(fault=fault, call=name):
                    self.reset_quotas()
                    before = self.quota_state()
                    with patch():
                        if fault == "count_fails" and name in ("poll", "basis"):
                            call()  # Reads never count jobs.
                            continue
                        error = self.refused(call, "CAPACITY_UNAVAILABLE")
                    self.assertEqual(error.status, 503)
                    self.assertEqual(self.quota_state(), before)
                    self.assertEqual(self.request(rid).state, "awaiting_confirmation")

    def test_two_racing_creates_at_one_active_job_accept_exactly_one(self):
        self.create("confirm")
        keys = itertools.count()
        contexts = {"confirm": self.ctx("confirm"), "straight": self.ctx("straight")}
        names = iter(("confirm", "straight"))
        lock = threading.Lock()

        def create():
            with lock:
                context = contexts[next(names)]
            return self.service.create(context, idempotency_key=f"race-{next(keys)}", inputs=INPUTS)
        results = self.race(create)
        codes = sorted("ok" if isinstance(result, qs.Accepted) else result.code for result in results)
        self.assertEqual(codes, ["QUOTA_EXCEEDED", "ok"], results)
        self.assertEqual(self.active(), 2)

    def test_running_jobs_never_exceed_the_runner_bound(self):
        first_job = self.create("staff").job_id
        second_job = self.create("staff").job_id
        first, second = self.make_runner(), self.make_runner()
        claim = first.claim()
        self.assertEqual(claim.job_id, first_job)
        self.assertIsNone(second.claim())  # One job already runs under a live lease.
        self.now += qs.LEASE_SECONDS  # An elapsed lease holds no slot and is reclaimable.
        reclaim = second.claim()
        self.assertEqual((reclaim.job_id, reclaim.generation), (first_job, 2))
        self.assertIsNone(first.claim())
        second.run(reclaim)
        claim = first.claim()
        self.assertEqual(claim.job_id, second_job)
        first.run(claim)
        # Two runners racing over two queued jobs: exactly one claim.
        self.create("staff")
        self.create("staff")
        claims = [c for c in self.race(self.make_runner().claim) if isinstance(c, qs.JobClaim)]
        self.assertEqual(len(claims), 1, claims)
        self.runner.run(claims[0])
        self.drain()
        self.assertEqual(self.count("sqag_quote_jobs") - self.finished_jobs(), 0)
        # A bound of two lets two run at once, never three.
        self.create("staff"), self.create("staff"), self.create("staff")
        wide = self.make_runner(max_running=2)
        self.assertIsNotNone(wide.claim())
        self.assertIsNotNone(wide.claim())
        self.assertIsNone(wide.claim())
        for bound in (0, -1, True, 1.5, None, "1"):
            with self.subTest(bound=bound), self.assertRaises(ValueError):
                self.make_runner(max_running=bound)

    def test_staff_are_not_charged_and_still_get_the_fresh_fence_on_reads(self):
        rid = self.make("staff", "awaiting_confirmation")
        self.create("confirm")
        self.create("straight")
        self.fill(creates=15, daily=100, reads=120)
        before = len(self.audit.events)
        self.assertIsInstance(self.service.draft(staff(), rid, idempotency_key=self.key()), qs.Accepted)
        for _ in range(registry.POLLS_PER_MINUTE_PER_CALLER + 5):
            self.service.basis(staff(), rid)
        self.service.poll(staff(), self.last_job(rid))
        self.assertEqual(len(self.audit.events), before)
        self.staff_authority.revoked = True
        for call in (lambda: self.service.basis(staff(), rid), lambda: self.service.poll(staff(), self.last_job(rid)),
                     lambda: self.service.result(staff(), rid), lambda: self.service.artifact(staff(), rid, "xlsx")):
            self.refused(call, "AUTH_REQUIRED")

    def test_service_error_retry_after_is_bounded_and_only_for_429(self):
        self.assertEqual(qs.ServiceError("RATE_LIMITED", retry_after=1).retry_after, 1)
        self.assertEqual(qs.ServiceError("QUOTA_EXCEEDED", retry_after=86400).retry_after, 86400)
        self.assertIsNone(qs.ServiceError("NOT_FOUND").retry_after)
        for code, value in (("RATE_LIMITED", 0), ("RATE_LIMITED", 86401), ("RATE_LIMITED", True),
                            ("RATE_LIMITED", 1.0), ("AUTH_REQUIRED", 60), ("CAPACITY_UNAVAILABLE", 60)):
            with self.subTest(code=code, value=value), self.assertRaises(ValueError):
                qs.ServiceError(code, retry_after=value)

    # Worker authority and service events (#306 slice E4-S1) ------------------------------------

    def admin_sql(self, statements):
        with self.admin() as connection:
            for sql, params in statements:
                connection.execute(self.dialect.sql(sql), params)

    def event_rows(self, **where):
        with self.admin() as connection:
            rows = connection.execute(self.dialect.sql(
                "select " + ", ".join(EVENT_FIELDS) + ", event_id, occurred_at, attempt_ordinal "
                "from public.sqag_quote_api_events")).fetchall()
        rows = [qs._row(row, (*EVENT_FIELDS, "event_id", "occurred_at", "attempt_ordinal")) for row in rows]
        return [row for row in rows if all(row[key] == value for key, value in where.items())]

    def attempts(self, job_id):
        """(ordinal, state, outcome) of the job's spend attempts."""
        with self.admin() as connection:
            rows = connection.execute(self.dialect.sql(
                "select ordinal, state, outcome from public.sqag_quote_api_spend_attempts where job_id=? "
                "order by ordinal"), (job_id,)).fetchall()
        return [tuple(qs._row(row, ("ordinal", "state", "outcome")).values()) for row in rows]

    def job_events(self, job_id):
        return sorted((row["kind"], row["outcome"], row["operation"]) for row in self.event_rows(job_id=job_id))

    def binding(self, job_id):
        with self.admin() as connection:
            rows = connection.execute(self.dialect.sql(
                "select tenant_id, caller_id, operation, authority_revision, settings_digest "
                "from public.sqag_quote_job_authority where job_id=?"), (job_id,)).fetchall()
        return [qs._row(row, ("tenant_id", "caller_id", "operation", "authority_revision", "settings_digest"))
                for row in rows]

    def assert_refused(self, accepted, draws, *, attempts, claimed, operation="create"):
        job = self.job(accepted.job_id)
        self.assertEqual(self.steps.calls["draft"], draws, "a paid call ran after authority changed")
        self.assertEqual((job.state, job.error_code, job.attempts, job.paid_step, job.active),
                         ("failed", "AUTH_REQUIRED", attempts, None, 0))
        self.assertEqual(self.request(accepted.request_id).state, "failed")
        expected = [("authority.refused", "AUTH_REQUIRED", operation), ("job.ended", "AUTH_REQUIRED", operation)]
        if claimed:
            expected.append(("job.claimed", "claimed", operation))
        self.assertEqual(self.job_events(accepted.job_id), sorted(expected))

    def test_a_queued_job_whose_client_authority_changed_ends_at_claim_with_no_paid_call(self):
        for name, change, undo in authority_changes(self):
            with self.subTest(change=name):
                self.reset_quotas()
                accepted = self.create("confirm")
                self.admin_sql(change)
                draws = self.steps.calls["draft"]
                try:
                    self.runner.run_once()
                finally:
                    self.admin_sql(undo)
                # No claim was counted: the refusal comes before the lease.
                self.assert_refused(accepted, draws, attempts=0, claimed=False)

    def test_authority_lost_after_claim_stops_the_job_before_the_paid_mark(self):
        for owner in ("confirm", "straight"):
            policy_name = CALLERS[owner][5]
            for name, change, undo in authority_changes(self, caller="caller." + owner, caller_policy=policy_name):
                with self.subTest(owner=owner, change=name):
                    self.reset_quotas()
                    accepted = self.create(owner)
                    claim = self.runner.claim()
                    self.assertEqual(claim.job_id, accepted.job_id)
                    self.admin_sql(change)
                    draws = self.steps.calls["draft"]
                    try:
                        self.runner.run(claim)
                    finally:
                        self.admin_sql(undo)
                    self.assert_refused(accepted, draws, attempts=1, claimed=True)

    def test_key_rotation_alone_does_not_stop_queued_or_claimed_work(self):
        rotate = [("update public.sqag_quote_api_callers set credential_revision=credential_revision+1 "
                   "where caller_id='caller.confirm'", ())]
        queued = self.create("confirm")
        self.admin_sql(rotate)
        draws = self.steps.calls["draft"]
        self.assertTrue(self.runner.run_once())
        claimed = self.create("straight")
        claim = self.runner.claim()
        self.admin_sql([(sql.replace("caller.confirm", "caller.straight"), params) for sql, params in rotate])
        self.runner.run(claim)
        self.assertEqual(self.steps.calls["draft"], draws + 2)
        self.assertEqual(self.request(queued.request_id).state, "awaiting_confirmation")
        self.assertEqual(self.request(claimed.request_id).state, "completed")
        self.assertEqual(self.job_events(queued.job_id),
                         [("job.claimed", "claimed", "create"), ("job.ended", "completed", "create"),
                          ("spend.reserved", "reserved", "create"), ("spend.settled", "answered", "create")])

    def test_a_redraft_admitted_under_a_new_authority_records_it_and_runs(self):
        rid = self.make("confirm", "awaiting_confirmation")
        stale = self.ctx("confirm")
        self.admin_sql([("update public.sqag_quote_api_tenants set authority_revision=authority_revision+1 "
                         "where tenant_id='tenant.a'", ())])
        self.refused(lambda: self.service.draft(stale, rid, idempotency_key=self.key()), "AUTH_REQUIRED")
        context = self.ctx("confirm")
        self.assertNotEqual(context.authority_revision, stale.authority_revision)
        accepted = self.service.draft(context, rid, idempotency_key=self.key())
        binding, = self.binding(accepted.job_id)
        self.assertEqual((binding["tenant_id"], binding["caller_id"], binding["operation"],
                          binding["authority_revision"]),
                         ("tenant.a", "caller.confirm", "draft", context.authority_revision))
        draws = self.steps.calls["draft"]
        self.assertTrue(self.runner.run_once())
        self.assertEqual(self.steps.calls["draft"], draws + 1)
        self.assertEqual(self.request(rid).state, "awaiting_confirmation")

    def test_after_a_settings_change_queued_work_stops_and_a_redraft_runs_on_the_new_settings(self):
        # Owner decision Q2 (INT-SQAG-202612130013): an admin's settings change stops queued
        # work before any paid call; the client redrafts and the redraft uses the new settings.
        rid = self.make("confirm", "awaiting_confirmation")
        queued = self.service.draft(self.ctx("confirm"), rid, idempotency_key=self.key())
        changed = json.dumps({"version": 1, "pricing_reference_ids": ["book_new"], "profile_ids": ["profile_new"],
                              "active_pricing_reference_id": "book_new", "active_profile_id": "profile_new",
                              "tax_rate": None})
        # The operator contract also moves the revision; the job must stop either way.
        self.admin_sql([("update public.sqag_quote_api_tenants set policy_json=?, "
                         "authority_revision=authority_revision+1 where tenant_id='tenant.a'", (changed,))])
        draws = self.steps.calls["draft"]
        self.runner.run_once()
        self.assertEqual(self.steps.calls["draft"], draws)
        self.assertEqual(self.job(queued.job_id).error_code, "AUTH_REQUIRED")
        redraft = self.service.draft(self.ctx("confirm"), rid, idempotency_key=self.key())
        record = self.request(rid)
        self.assertEqual((record.pricing_reference_id, record.profile_id, record.tax_rate),
                         ("book_new", "profile_new", None))
        self.assertTrue(self.runner.run_once())
        self.assertEqual(self.steps.calls["draft"], draws + 1)
        self.assertEqual(self.request(rid).state, "awaiting_confirmation")
        self.assertEqual(self.job_events(redraft.job_id),
                         [("job.claimed", "claimed", "draft"), ("job.ended", "completed", "draft"),
                          ("spend.reserved", "reserved", "draft"), ("spend.settled", "answered", "draft")])

    # Service price and export (#306 slice E5-S1) -----------------------------------------------

    def settings_policy(self, book="book_test", profile="profile_test", tax="0.09"):
        return json.dumps({"version": 1, "pricing_reference_ids": ["book_new", "book_test"],
                           "profile_ids": ["profile_new", "profile_test"], "active_pricing_reference_id": book,
                           "active_profile_id": profile, "tax_rate": tax})

    def set_settings(self, policy_json):
        self.admin_sql([("update public.sqag_quote_api_tenants set policy_json=? where tenant_id='tenant.a'",
                         (policy_json,))])

    def current_digest(self, context):
        with self.admin() as connection:
            row = connection.execute(self.dialect.sql(
                "select policy_json from public.sqag_quote_api_tenants where tenant_id='tenant.a'")).fetchone()
        return registry.settings_digest(qs._row(row, ("policy_json",))["policy_json"], context.operations,
                                        context.caller_policy)

    def seen_settings(self):
        """Record the captured settings each price and export step runs on."""
        seen = {"price": [], "export": []}
        default = dict(self.steps.on)

        def step(name):
            def run(request):
                seen[name].append((request.pricing_reference_id, request.profile_id, request.tax_rate))
                return default[name](request)
            return run

        self.steps.on.update(price=step("price"), export=step("export"))
        return seen

    def price_call(self, context, rid):
        record = self.request(rid)
        return self.service.price(context, idempotency_key=self.key(), quote_request_id=rid,
                                  basis_revision=record.basis_revision, confirmed_basis_revision=record.basis_revision)

    def export_call(self, context, rid):
        record = self.request(rid)
        return self.service.export(context, rid, idempotency_key=self.key(), basis_revision=record.basis_revision,
                                   confirmed_basis_revision=record.basis_revision, formats=["xlsx"])

    def test_s1_1_confirm_first_key_prices_then_exports_and_each_is_charged_once(self):
        rid = self.make("confirm", "awaiting_confirmation")
        context = self.ctx("confirm")
        charges = lambda operation: len(self.event_rows(kind="quota.charged", operation=operation))
        before = (charges("price"), charges("export"))
        key = self.key()
        record = self.request(rid)
        priced = self.service.price(context, idempotency_key=key, quote_request_id=rid,
                                    basis_revision=record.basis_revision,
                                    confirmed_basis_revision=record.basis_revision)
        # A replay answers from its receipt: no second job and no second charge.
        again = self.service.price(context, idempotency_key=key, quote_request_id=rid,
                                   basis_revision=record.basis_revision,
                                   confirmed_basis_revision=record.basis_revision)
        self.assertEqual((again.replayed, again.job_id), (True, priced.job_id))
        self.assertTrue(self.runner.run_once())
        self.assertEqual((self.request(rid).state, self.request(rid).priced_basis_revision),
                         ("awaiting_confirmation", record.basis_revision))
        exported = self.export_call(context, rid)
        self.assertTrue(self.runner.run_once())
        self.assertEqual(self.request(rid).state, "completed")
        self.assertEqual(self.steps.calls, {"draft": 1, "price": 1, "export": 1})
        self.assertEqual((charges("price"), charges("export")), (before[0] + 1, before[1] + 1))
        for accepted, operation in ((priced, "price"), (exported, "export")):
            binding, = self.binding(accepted.job_id)
            self.assertEqual((binding["tenant_id"], binding["caller_id"], binding["operation"]),
                             ("tenant.a", "caller.confirm", operation))
            self.assertEqual(self.job_events(accepted.job_id),
                             [("job.claimed", "claimed", operation), ("job.ended", "completed", operation)])

    def test_s1_2_straight_through_key_is_scope_denied_for_price_and_export_and_writes_nothing(self):
        own = self.make("straight", "completed")
        other = self.make("confirm", "awaiting_confirmation")
        context = self.ctx("straight")
        for rid in (own, other):
            for name, call in (("price", lambda: self.price_call(context, rid)),
                               ("export", lambda: self.export_call(context, rid))):
                with self.subTest(request=rid, operation=name):
                    before, state = self.quota_state(), self.request(rid)
                    self.refused(call, "SCOPE_DENIED")
                    self.assertEqual((self.quota_state(), self.request(rid)), (before, state))

    def test_s1_3_price_and_export_run_on_the_current_settings_without_a_redraft(self):
        # Owner E5 Q2 B (INT-SQAG-202612140018): an admin's change after the draft does not refuse
        # price or export. Each recaptures the tenant's current pricing reference, profile and tax in
        # its locked admission, records them with its job, and its step runs on them.
        rid = self.make("confirm", "awaiting_confirmation")
        seen = self.seen_settings()
        self.set_settings(self.settings_policy("book_new", "profile_new", "0.07"))
        context = self.ctx("confirm")
        priced = self.price_call(context, rid)
        record = self.request(rid)
        self.assertEqual((record.pricing_reference_id, record.profile_id, record.tax_rate),
                         ("book_new", "profile_new", "0.07"))
        self.assertEqual(self.binding(priced.job_id)[0]["settings_digest"], self.current_digest(context))
        self.assertTrue(self.runner.run_once())
        self.set_settings(self.settings_policy("book_new", "profile_new", None))
        exported = self.export_call(context, rid)
        self.assertEqual(self.binding(exported.job_id)[0]["settings_digest"], self.current_digest(context))
        self.assertTrue(self.runner.run_once())
        self.assertEqual(self.request(rid).state, "completed")
        self.assertEqual(seen, {"price": [("book_new", "profile_new", "0.07")],
                                "export": [("book_new", "profile_new", None)]})
        self.assertEqual(self.steps.exports[-1], (("xlsx",), None))
        self.assertEqual(self.steps.calls["draft"], 1, "no redraft and no second paid analysis")

    def refused_export(self, context, rid):
        """The export is refused before any work and tells the caller to price again."""
        before, calls = (self.quota_state(), self.request(rid)), dict(self.steps.calls)
        with self.assertRaises(qs.ServiceError) as caught:
            self.export_call(context, rid)
        self.assertEqual((caught.exception.code, caught.exception.status), ("BASIS_STALE", 409))
        self.assertIn("Price it again", caught.exception.message)
        # No charge, job, receipt or state change, so nothing is left for a worker to render.
        self.assertEqual((self.quota_state(), self.request(rid)), before)
        self.assertFalse(self.runner.run_once())
        self.assertEqual(self.steps.calls, calls)

    def test_export_after_a_pricing_reference_switch_is_refused_until_priced_again(self):
        # Owner decision INT-SQAG-202612140024 (PR 543 G2 L1): an export is refused when the active
        # pricing reference is not the one the price job ran on; pricing again, which is unpaid and
        # needs no redraft, makes it work on the new one.
        for owner in ("confirm", "staff"):
            with self.subTest(owner=owner):
                self.reset_quotas()
                self.steps.reset()
                rid = self.make(owner, "priced")
                seen, drafts = self.seen_settings(), self.steps.calls["draft"]
                context = self.ctx(owner)
                self.switch_reference(owner, "book_new")
                try:
                    self.refused_export(context, rid)
                    self.price_call(context, rid)
                    self.assertTrue(self.runner.run_once())
                    self.export_call(context, rid)
                    self.assertTrue(self.runner.run_once())
                finally:
                    self.switch_reference(owner, "book_test")
                self.assertEqual(self.request(rid).state, "completed")
                settings = ("book_new", "profile_test", "0.09")
                self.assertEqual(seen, {"price": [settings], "export": [settings]})
                self.assertEqual(self.steps.calls["draft"], drafts, "no redraft and no second paid analysis")

    def test_export_compares_the_active_reference_with_the_price_jobs_own(self):
        context = self.ctx("confirm")
        # Switched after the worker claimed the price job: its prices are the old reference's.
        rid = self.make("confirm", "pricing")
        claim = self.runner.claim()
        self.switch_reference("confirm", "book_new")
        self.runner.run(claim)
        self.assertEqual((self.request(rid).priced_basis_revision, self.request(rid).pricing_reference_id),
                         (1, "book_test"))
        self.refused_export(context, rid)
        # Switched back: the active reference is the price job's again, so its prices stand, with
        # the current profile and tax (owner E5 Q2 B).
        seen = self.seen_settings()
        self.set_settings(self.settings_policy("book_test", "profile_new", "0.07"))
        self.export_call(context, rid)
        self.assertTrue(self.runner.run_once())
        self.assertEqual(self.request(rid).state, "completed")
        self.assertEqual(seen, {"price": [], "export": [("book_test", "profile_new", "0.07")]})

    def test_export_after_the_rows_are_edited_is_refused_until_priced_again(self):
        # Owner decision INT-SQAG-202612160003: the same rule as a switch, on the registry's own quotas.
        for owner in ("confirm", "staff"):
            with self.subTest(owner=owner):
                self.reset_quotas()
                self.steps.reset()
                rid = self.make(owner, "priced")
                drafts, context = self.steps.calls["draft"], self.ctx(owner)
                self.admin_sql([self.rows_edit(price=977)])
                try:
                    self.refused_export(context, rid)
                    self.price_call(context, rid)
                    self.assertTrue(self.runner.run_once())
                    self.export_call(context, rid)
                    self.assertTrue(self.runner.run_once())
                finally:
                    self.admin_sql([self.rows_edit()])
                self.assertEqual(self.request(rid).state, "completed")
                self.assertEqual(self.steps.calls["draft"], drafts, "no redraft and no second paid analysis")
        # Another workspace's list of the same name is not this one's.
        rid = self.make("confirm", "priced")
        self.admin_sql([self.rows_edit(price=977, workspace="ws_b")])
        self.assertFalse(self.export_call(self.ctx("confirm"), rid).replayed)

    def test_export_without_a_usable_price_list_is_refused_and_charges_nothing(self):
        rid = self.make("confirm", "priced")
        context, before = self.ctx("confirm"), (self.quota_state(), self.request(rid))
        where = " where workspace_id='ws_a' and reference_id='book_test'"
        for name, change in (("deleted", "delete from public.sqag_pricing_references" + where),
                             ("unreadable", "update public.sqag_pricing_references set payload_json='{}'" + where)):
            with self.subTest(reference=name):
                self.admin_sql([(change, ())])
                self.refused(lambda: self.export_call(context, rid), "PRICING_REFERENCE_UNAVAILABLE")
                self.assertEqual((self.quota_state(), self.request(rid)), before)
                self.admin_sql([("delete from public.sqag_pricing_references" + where, ()),
                                ("insert into public.sqag_pricing_references (workspace_id, reference_id, "
                                 "payload_json, created_at, updated_at) values ('ws_a','book_test',?,'','')",
                                 (price_list("book_test"),))])
        # A request priced before its prices carried a copy of the list (PR 574 G2 L3): nothing says which
        # rows it was priced on, so it is priced again, unpaid, before it can be exported.
        priced = self.request(rid).json("priced_json")
        self.assertTrue(priced.pop("price_list"))
        self.admin_sql([("update public.sqag_quote_requests set priced_json=? where request_id=?",
                         (json.dumps(priced), rid))])
        uncopied = (self.quota_state(), self.request(rid))
        self.refused_export(context, rid)
        self.assertEqual((self.quota_state(), self.request(rid)), uncopied)
        self.price_call(context, rid)
        self.assertTrue(self.runner.run_once())
        before = (self.quota_state(), self.request(rid))
        # A service composed without the price lists never exports unchecked.
        with mock.patch.object(self.service, "_price_lists", None):
            self.refused(lambda: self.export_call(context, rid), "CAPACITY_UNAVAILABLE")
        self.assertEqual((self.quota_state(), self.request(rid)), before)
        self.export_call(context, rid)

    def test_after_a_switch_the_old_price_key_prices_nothing_and_a_claimed_export_finishes_once(self):
        # The contract's two promises from the PR 561 review (G2 L2 and L3).
        context, rid = self.ctx("confirm"), self.make("confirm", "awaiting_confirmation")
        key = self.key()

        def price():
            return self.service.price(context, idempotency_key=key, quote_request_id=rid, basis_revision=1,
                                      confirmed_basis_revision=1)
        first = price()
        self.assertTrue(self.runner.run_once())
        self.switch_reference("confirm", "book_new")
        again = price()
        self.assertEqual((again.replayed, again.job_id), (True, first.job_id))
        self.refused_export(context, rid)
        self.switch_reference("confirm", "book_test")

        # Claimed before the switch: the export finishes on the old reference.
        seen = self.seen_settings()
        self.export_call(context, rid)
        claim = self.runner.claim()
        self.switch_reference("confirm", "book_new")
        self.runner.run(claim)
        self.assertEqual((self.request(rid).state, seen["export"]),
                         ("completed", [("book_test", "profile_test", "0.09")]))
        self.switch_reference("confirm", "book_test")

        # A worker that stopped: the next claim sees the switch and renders nothing.
        rid = self.make("confirm", "priced")
        exported = self.export_call(context, rid)
        self.assertEqual(self.runner.claim().job_id, exported.job_id)
        self.switch_reference("confirm", "book_new")
        self.now += qs.LEASE_SECONDS
        self.assertFalse(self.runner.run_once())
        self.assertEqual((self.job(exported.job_id).error_code, len(seen["export"])), ("AUTH_REQUIRED", 1))

    @staticmethod
    def rows_edit(price=20, workspace="ws_a"):
        """An admin's save of the active price list's rows, as one (sql, params) statement."""
        return ("update public.sqag_pricing_references set payload_json=? where workspace_id=? and "
                "reference_id='book_test'", (price_list("book_test", price), workspace))

    def switch_reference(self, owner, book):
        """An admin makes another pricing reference the active one."""
        if owner == "staff":
            self.staff_authority.book = book
        else:
            self.set_settings(self.settings_policy(book))

    def m3_changes(self):
        """Model M3 rows: (name, kind, change, undo); every change an operator could make to the
        confirm-first caller between its draft and its price or export."""
        t = "update public.sqag_quote_api_tenants set {} where tenant_id='tenant.a'"
        g = "update public.sqag_quote_api_caller_grants set {} where caller_id='caller.confirm'"
        c = "update public.sqag_quote_api_callers set {} where caller_id='caller.confirm'"
        restore = [(t.format("policy_json=?"), (policy(),))]
        return (
            ("none", "none", [], []),
            ("pricing_reference", "settings", [(t.format("policy_json=?"), (self.settings_policy("book_new"),))],
             restore),
            ("price_list_rows", "rows", [self.rows_edit(price=977)], [self.rows_edit()]),
            ("profile", "settings",
             [(t.format("policy_json=?"), (self.settings_policy(profile="profile_new"),))], restore),
            ("tax", "settings", [(t.format("policy_json=?"), (self.settings_policy(tax="0.07"),))], restore),
            ("caller_policy", "policy", [(g.format("caller_policy='straight_through'"), ())],
             [(g.format("caller_policy='confirm_first'"), ())]),
            ("operations", "operations", [(g.format("scopes='quote.read'"), ())],
             [(g.format("scopes='quote.read quote.write'"), ())]),
            ("authority_revision", "revision", [(t.format("authority_revision=authority_revision+1"), ())],
             [(t.format("authority_revision=authority_revision-1"), ())]),
            ("key_rotation", "rotation", [(c.format("credential_revision=credential_revision+1"), ())],
             [(c.format("credential_revision=credential_revision-1"), ())]),
        )

    M3_TIMINGS = ("before_lookup", "between_lookup_and_fence", "after_admission", "after_claim")
    M3_SETTINGS = {"pricing_reference": ("book_new", "profile_test", "0.09"),
                   "profile": ("book_test", "profile_new", "0.09"), "tax": ("book_test", "profile_test", "0.07")}

    @staticmethod
    def m3_expected(operation, timing, name, kind):
        """The G0 model M3 under owner Q2 B, with the owner's rules for a pricing-reference switch
        (INT-SQAG-202612140024) and an edit to its rows (INT-SQAG-202612160003), written out
        independently of the service."""
        if (operation == "export" and name in ("pricing_reference", "price_list_rows")
                and timing in ("before_lookup", "between_lookup_and_fence")):
            return "BASIS_STALE"  # The price job ran on another reference or other rows: price again first.
        if timing == "before_lookup":
            # A fresh lookup carries the caller's current operations and caller policy.
            return "SCOPE_DENIED" if kind in ("policy", "operations") else "ran_current"
        if timing == "between_lookup_and_fence":
            # The locked fence compares the looked-up authority with the registry's.
            return "ran_current" if kind in ("none", "settings", "rows") else "AUTH_REQUIRED"
        if timing == "after_admission":
            # The job's recorded authority and settings digest are checked again at claim; the rows are
            # in neither, so an admitted job runs.
            return "ran_admitted" if kind in ("none", "rotation", "rows") else "refused_at_claim"
        # After the claim an unpaid step finishes on the settings recorded with its job.
        return "ran_admitted"

    def test_m3_price_and_export_authority_by_change_by_timing(self):
        original = ("book_test", "profile_test", "0.09")
        cells = 0
        for operation in ("price", "export"):
            for name, kind, change, undo in self.m3_changes():
                for timing in self.M3_TIMINGS:
                    with self.subTest(operation=operation, change=name, timing=timing):
                        cells += 1
                        self.reset_quotas()
                        self.steps.reset()
                        rid = self.make("confirm", "awaiting_confirmation" if operation == "price" else "priced")
                        seen = self.seen_settings()
                        call = self.price_call if operation == "price" else self.export_call
                        expected = self.m3_expected(operation, timing, name, kind)
                        before, jobs = self.request(rid), self.count("sqag_quote_jobs")
                        try:
                            if timing == "before_lookup":
                                self.admin_sql(change)
                            context = self.ctx("confirm")
                            if timing == "between_lookup_and_fence":
                                self.admin_sql(change)
                            if expected in ("SCOPE_DENIED", "AUTH_REQUIRED", "BASIS_STALE"):
                                self.refused(lambda: call(context, rid), expected)
                                self.assertEqual((self.request(rid), self.count("sqag_quote_jobs")), (before, jobs))
                                self.assertEqual(seen[operation], [])
                                continue
                            accepted = call(context, rid)
                            admitted = self.request(rid)
                            self.assertEqual(self.binding(accepted.job_id)[0]["settings_digest"],
                                             self.current_digest(context))
                            if timing == "after_admission":
                                self.admin_sql(change)
                                self.runner.run_once()
                            elif timing == "after_claim":
                                claim = self.runner.claim()
                                self.assertEqual(claim.job_id, accepted.job_id)
                                self.admin_sql(change)
                                self.runner.run(claim)
                            else:
                                self.runner.run_once()
                        finally:
                            self.admin_sql(undo)
                        job, record = self.job(accepted.job_id), self.request(rid)
                        if expected == "refused_at_claim":
                            self.assertEqual((job.state, job.error_code, job.attempts), ("failed", "AUTH_REQUIRED", 0))
                            self.assertEqual((record.state, seen[operation]), ("failed", []))
                            continue
                        self.assertEqual(job.state, "completed")
                        settings = (self.M3_SETTINGS.get(name, original) if expected == "ran_current"
                                    else original)
                        self.assertEqual((admitted.pricing_reference_id, admitted.profile_id, admitted.tax_rate),
                                         settings)
                        self.assertEqual(seen[operation], [settings])
        self.assertEqual(cells, 2 * len(self.m3_changes()) * len(self.M3_TIMINGS))

    def test_s1_7_the_runner_refuses_staff_jobs_when_it_has_no_staff_fence(self):
        # E5 staff-mode row (controller decision C2): the composed service has no staff fence, so a
        # staff job on its runner ends AUTH_REQUIRED at claim with no step call and no event.
        queued = self.create("staff")
        runner = self.make_runner(staff_fence=None)
        self.assertFalse(runner.run_once())
        job, record = self.job(queued.job_id), self.request(queued.request_id)
        self.assertEqual((job.state, job.error_code, job.attempts, job.active), ("failed", "AUTH_REQUIRED", 0, 0))
        self.assertEqual(record.state, "failed")
        self.assertEqual(self.steps.calls, {"draft": 0, "price": 0, "export": 0})
        self.assertEqual(self.event_rows(request_id=queued.request_id), [])
        # A staff fence that refuses stops the job at claim and, after a claim, before the paid mark.
        refused = self.create("staff")
        self.staff_authority.revoked = True
        try:
            self.assertFalse(self.runner.run_once())
        finally:
            self.staff_authority.revoked = False
        self.assertEqual((self.job(refused.job_id).error_code, self.job(refused.job_id).attempts),
                         ("AUTH_REQUIRED", 0))
        held = self.create("staff")
        claim = self.runner.claim()
        self.assertEqual(claim.job_id, held.job_id)
        self.staff_authority.revoked = True
        try:
            self.runner.run(claim)
        finally:
            self.staff_authority.revoked = False
        self.assertEqual((self.job(held.job_id).error_code, self.job(held.job_id).paid_step), ("AUTH_REQUIRED", None))
        self.assertEqual(self.steps.calls["draft"], 0)
        # Control: with a staff fence that admits, staff work runs.
        control = self.create("staff")
        self.assertTrue(self.runner.run_once())
        self.assertEqual(self.request(control.request_id).state, "awaiting_confirmation")
        self.assertEqual(self.steps.calls["draft"], 1)

    def test_the_service_job_authority_is_never_the_staff_fence(self):
        # PR 543 G2 L2: given as the staff fence it would have admitted every staff job unchecked.
        with self.assertRaises(ValueError):
            self.make_runner(staff_fence=self.jobs)
        queued = self.create("staff")
        record = self.request(queued.request_id)
        with self.transaction() as connection:
            verdict = self.jobs.check(connection, record, queued.job_id, lock=False)
        self.assertEqual(verdict, qs.JobVerdict(None, True))

    def test_job_authority_refuses_to_start_without_migration_018(self):
        self.admin_sql([("drop table public.sqag_quote_api_events", ())])
        with self.assertRaises(qs.ServiceError) as caught:
            qs.ServiceJobAuthority(connections=self.transaction, registry=self.registry, dialect=self.dialect,
                                   events=self.events)
        self.assertEqual(caught.exception.code, "CAPACITY_UNAVAILABLE")

    def test_a_service_job_without_its_authority_row_is_refused(self):
        accepted = self.create("confirm")
        self.admin_sql([("delete from public.sqag_quote_job_authority where job_id=?", (accepted.job_id,))])
        draws = self.steps.calls["draft"]
        self.runner.run_once()
        job = self.job(accepted.job_id)
        self.assertEqual((job.state, job.error_code, job.attempts), ("failed", "AUTH_REQUIRED", 0))
        self.assertEqual(self.steps.calls["draft"], draws)
        self.assertEqual(self.job_events(accepted.job_id),
                         [("authority.refused", "AUTH_REQUIRED", None), ("job.ended", "AUTH_REQUIRED", None)])

    def test_without_a_job_authority_service_work_is_refused_and_staff_work_runs(self):
        bare = StoredFixtureQuoteService(connections=self.transaction, dialect=self.dialect,
                                         authority=self.service._authority, clock=lambda: self.now,
                                         new_id=self.new_id)
        before = (self.quota_state()[:5], len(self.event_rows()))
        self.refused(lambda: bare.create(self.ctx("confirm"), idempotency_key=self.key(), inputs=INPUTS),
                     "CAPACITY_UNAVAILABLE")
        self.assertEqual((self.quota_state()[:5], len(self.event_rows())), before)
        service_job = self.create("confirm")
        staff_job = self.create("staff")
        runner = self.make_runner(jobs=None)
        draws = self.steps.calls["draft"]
        while runner.run_once():
            pass
        self.assertEqual(self.job(service_job.job_id).error_code, "AUTH_REQUIRED")
        self.assertEqual(self.request(staff_job.request_id).state, "awaiting_confirmation")
        self.assertEqual(self.steps.calls["draft"], draws + 1)

    def test_staff_jobs_have_no_authority_row_and_write_no_events(self):
        rid = self.make("staff", "completed")
        with self.admin() as connection:
            jobs = [qs._row(row, ("job_id",))["job_id"] for row in connection.execute(self.dialect.sql(
                "select job_id from public.sqag_quote_jobs where request_id=?"), (rid,)).fetchall()]
        self.assertEqual(len(jobs), 3)  # draft, price, export
        self.assertEqual(self.request(rid).state, "completed")
        for job_id in jobs:
            self.assertEqual(self.binding(job_id), [])
            self.assertEqual(self.event_rows(job_id=job_id), [])
        self.assertEqual(self.event_rows(request_id=rid), [])

    def test_charges_claims_and_job_ends_write_one_content_free_event_each(self):
        canary = "CANARY-NOTE-7f3a"
        self.reset_quotas()
        before = len(self.event_rows(kind="quota.charged"))
        accepted = self.create("straight", notes=canary, client_reference=canary)
        self.service.basis(self.ctx("straight"), accepted.request_id)
        self.assertTrue(self.runner.run_once())
        charged = self.event_rows(kind="quota.charged")
        self.assertEqual(len(charged), before + 2)
        self.assertEqual(sorted(row["operation"] for row in charged if row["caller_id"] == "caller.straight"),
                         ["basis", "create"])
        self.assertTrue(all(row["tenant_id"] == "tenant.a" and row["request_id"] is None and row["job_id"] is None
                            for row in charged))
        self.assertEqual(self.job_events(accepted.job_id),
                         [("job.claimed", "claimed", "create"), ("job.ended", "completed", "create"),
                          ("spend.reserved", "reserved", "create"), ("spend.settled", "answered", "create")])
        for row in self.event_rows():
            self.assertRegex(row["event_id"], r"\A[0-9a-f]{32}\Z")
            self.assertNotIn(canary, json.dumps(row))
        # A replay admits nothing new and writes no event.
        context = self.ctx("straight")
        count = len(self.event_rows())
        first = self.service.create(context, idempotency_key="replay-events", inputs=INPUTS)
        self.assertEqual(len(self.event_rows()), count + 1)  # its charge
        again = self.service.create(context, idempotency_key="replay-events", inputs=INPUTS)
        self.assertEqual((again.replayed, again.job_id), (True, first.job_id))
        self.assertEqual(len(self.event_rows()), count + 1)

    def test_another_tenants_active_jobs_in_the_workspace_never_use_this_tenants_slots(self):
        # PR 510 G2 L3: the active-job count is per tenant, even inside one workspace.
        credential, subject = "L" * 21 + "A", "service:" + "M" * 21 + "A"
        with self.admin() as connection:
            connection.execute(self.dialect.sql(
                "insert into public.sqag_quote_api_tenants (tenant_id, workspace_id, state, policy_json, "
                "created_at, expires_at) values (?,?,?,?,?,?)"), ("tenant.c", "ws_a", "active", policy(), 0, FAR))
            connection.execute(self.dialect.sql(
                "insert into public.sqag_quote_api_callers (tenant_id, caller_id, owner_subject, credential_id, "
                "verifier, state, operations_mask, created_at, expires_at) values (?,?,?,?,?,?,?,?,?)"),
                ("tenant.c", "caller.c", subject, credential, secret_verifier(bytes(range(32))), "active", 0, 0, FAR))
            connection.execute(self.dialect.sql(
                "insert into public.sqag_quote_api_caller_grants (tenant_id, caller_id, scopes, caller_policy) "
                "values (?,?,?,?)"), ("tenant.c", "caller.c", "quote.read quote.write", "confirm_first"))
        neighbour = self.ctx_for(credential)
        for number in range(registry.ACTIVE_JOBS_PER_TENANT):
            self.service.create(neighbour, idempotency_key=f"neighbour-{number}", inputs=INPUTS)
        self.assertEqual(self.active(), 0)

        def without_tenant_filter(store, connection, context):
            row = store.x(connection, "select count(*) as n from public.sqag_quote_jobs j "
                          "join public.sqag_quote_requests r on r.workspace_id=j.workspace_id "
                          "and r.request_id=j.request_id where j.workspace_id=? and j.active=1 "
                          "and r.auth_mode='service'", (context.workspace_id,)).fetchone()
            return int(qs._row(row, ("n",))["n"])

        # The check has teeth: a count without the tenant filter refuses this tenant's first job.
        with mock.patch.object(qs._Store, "active_service_jobs", without_tenant_filter):
            self.refused(lambda: self.create("confirm"), "QUOTA_EXCEEDED", registry.ACTIVE_JOB_RETRY_SECONDS)
        for _ in range(registry.ACTIVE_JOBS_PER_TENANT):
            self.assertIsInstance(self.create("confirm"), qs.Accepted)
        self.refused(lambda: self.create("confirm"), "QUOTA_EXCEEDED", registry.ACTIVE_JOB_RETRY_SECONDS)

    def finished_jobs(self):
        with self.transaction() as connection:
            row = connection.execute(self.dialect.sql(
                "select count(*) as n from public.sqag_quote_jobs where active=0")).fetchone()
        return qs._row(row, ("n",))["n"]

    def count(self, table):
        with self.transaction() as connection:
            row = connection.execute(self.dialect.sql(f"select count(*) as n from public.{table}")).fetchone()
        return qs._row(row, ("n",))["n"]

    def race(self, call, threads=2):
        barrier = threading.Barrier(threads)
        results = [None] * threads

        def run(index):
            barrier.wait()
            try:
                results[index] = call()
            except qs.ServiceError as error:
                results[index] = error
        workers = [threading.Thread(target=run, args=(index,)) for index in range(threads)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(30)
        return results


class SQLiteQuoteServiceTest(ServiceCases, unittest.TestCase):
    clock_slack = 0

    def registry_now(self):
        return self.now

    def steady(self):
        """The fixture clock only moves when a test moves it."""

    def admin(self):
        """Test-only changes to registry, workspace and job rows (an operator's, not the app's)."""
        return self.transaction()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "service.sqlite3"
        self.id_lock = threading.Lock()
        self.local, self.connections = threading.local(), []
        self.addCleanup(lambda: [connection.close() for connection in self.connections])
        with contextlib.closing(sqlite3.connect(self.path)) as connection:
            connection.execute("pragma journal_mode=wal")
            for source in FIXTURES:
                connection.executescript(source.read_text(encoding="utf-8"))
            seed_sql(connection.execute)
            connection.commit()
        self.dialect = qs.SQLiteDialect()
        self.events = ServiceEvents(dialect=self.dialect, clock=lambda: self.now)
        self.audit = QuotaAudit(self.events)
        self.registry = registry.SQLiteCredentialRegistry(connection_factory=self.transaction, clock=lambda: self.now,
                                                          audit_sink=self.audit)
        self.build()

    @contextlib.contextmanager
    def transaction(self):
        # One connection per thread, reused: each transaction still begins immediate and commits.
        connection = getattr(self.local, "connection", None)
        if connection is None:
            connection = sqlite3.connect(self.path, timeout=10, check_same_thread=False, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute("pragma foreign_keys=on")
            connection.execute("pragma synchronous=off")  # Disposable fixture: skip fsync, keep locking.
            self.local.connection = connection
            with self.id_lock:
                self.connections.append(connection)
        connection.execute("begin immediate")
        try:
            yield connection
            connection.execute("commit")
        except BaseException:
            connection.execute("rollback")
            raise


def postgres_enabled():
    from tests.disposable_database_mode import bootstrap_settings, DisposableDatabaseError
    try:
        bootstrap_settings()
    except DisposableDatabaseError:
        return False
    return importlib.util.find_spec("psycopg") is not None


@unittest.skipUnless(postgres_enabled(), "disposable PostgreSQL 17 service is not configured")
class PostgresQuoteServiceTest(ServiceCases, unittest.TestCase):
    """Runs as sqag_runtime with only the grants migration 014 and the privilege contract give."""

    migration_head = "019_quote_generation_admission_postgres.sql"
    clock_slack = 2  # The registry's buckets follow the database clock, which keeps moving.

    def registry_now(self):
        with self.admin() as connection:
            row = connection.execute("select floor(extract(epoch from clock_timestamp()))::bigint as now").fetchone()
        return int(row["now"])

    def steady(self):
        """Start a bucket-sensitive case well inside a minute (and a UTC day), so no edge passes mid-case."""
        now = self.registry_now()
        wait = max(0, now % 60 - 44) and 61 - now % 60
        if now % 86400 >= 86400 - 60:
            wait = 86401 - now % 86400
        if wait:
            time.sleep(wait)

    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        from tests.disposable_database_mode import DisposableDatabase, bootstrap_settings, role_url
        from webapp.server import PostgresConnectionAdapter

        self.psycopg, self.dict_row, self.adapter = psycopg, dict_row, PostgresConnectionAdapter
        settings = bootstrap_settings()
        self.database = DisposableDatabase(settings, migration_head=self.migration_head)
        self.addCleanup(self.database.drop)
        self.database.create()
        self.id_lock = threading.Lock()
        self.local, self.connections = threading.local(), []
        self.addCleanup(lambda: [connection.close() for connection in self.connections])
        self.admin_url = role_url(settings, settings["user"], self.database.name)
        with psycopg.connect(self.admin_url) as connection:
            seed_sql(lambda sql, params: connection.execute(sql.replace("?", "%s"), params))
            connection.commit()
        self.dialect = qs.PostgresDialect()
        self.events = ServiceEvents(dialect=self.dialect, clock=lambda: self.now)
        self.audit = QuotaAudit(self.events)
        self.registry = registry.PostgresCredentialRegistry(connection_factory=self.transaction, audit_sink=self.audit)
        self.build()

    def test_receipt_a_racing_staff_twin_committed_first_is_replayed_after_the_unique_retry(self):
        # PostgreSQL only: SQLite's `begin immediate` holds the write lock from the receipt read to
        # the commit, so no twin can commit in between there. Here the twin commits after this
        # create found no receipt and before it inserts its own, so the insert hits the unique key.
        twin = {}
        capture = self.staff_authority.capture

        def capture_while_a_twin_commits(connection, context):
            if not twin:
                twin["started"] = True

                def run():
                    try:
                        twin["accepted"] = self.service.create(staff(), idempotency_key="twin", inputs=INPUTS)
                    except BaseException as error:  # Reported by the assertion below.
                        twin["error"] = error
                worker = threading.Thread(target=run)
                worker.start()
                worker.join(30)
            return capture(connection, context)
        self.staff_authority.capture = capture_while_a_twin_commits
        accepted = self.service.create(staff(), idempotency_key="twin", inputs=INPUTS)
        self.assertNotIn("error", twin)
        first = twin["accepted"]
        self.assertEqual((accepted.request_id, accepted.job_id, accepted.replayed, first.replayed),
                         (first.request_id, first.job_id, True, False))
        self.assertEqual((self.count("sqag_quote_requests"), self.count("sqag_quote_jobs"),
                          self.count("sqag_quote_receipts")), (1, 1, 1))

    def test_an_export_waits_for_a_save_of_the_price_list_already_under_way_then_refuses(self):
        # The other order of the race: the save holds the list's row first, so the export may not read
        # the old rows past it. tests.test_quote_steps covers an edit that arrives after the check.
        rid = self.make("confirm", "priced")
        context, before, outcome = self.ctx("confirm"), (self.quota_state(), self.request(rid)), []

        def export():
            try:
                outcome.append(self.export_call(context, rid))
            except BaseException as error:  # A deadlock or lock timeout lands here too.
                outcome.append(error)

        sql, params = self.rows_edit(price=977)
        editor = self.psycopg.connect(self.admin_url)
        try:
            editor.execute(sql.replace("?", "%s"), params)
            worker = threading.Thread(target=export)
            worker.start()
            worker.join(2)
            self.assertTrue(worker.is_alive(), "the export did not wait for the save")
            editor.commit()
        finally:
            editor.close()
        worker.join(30)
        self.assertFalse(worker.is_alive())
        self.assertEqual([getattr(error, "code", error) for error in outcome], ["BASIS_STALE"])
        self.assertEqual((self.quota_state(), self.request(rid)), before)

    def test_create_at_the_cap_blocks_neither_claim_nor_sweep_and_the_paid_mark_waits_its_turn(self):
        # Lock order (#306 D1 L4, changed by E4-S1 as planned): the create holds tenant then caller
        # FOR UPDATE while it counts active jobs. A claim (lock-free authority read) and the expiry
        # sweep (request then job) finish while the create still holds them. The paid mark takes
        # tenant then caller FOR SHARE first, so it waits for the create, then completes: same
        # order, no cycle, no deadlock, whichever way the count lands.
        for order, expected in (("counted_before", "QUOTA_EXCEEDED"), ("counted_after", "ok")):
            with self.subTest(order=order):
                self.drain()
                self.reset_quotas()
                first = self.create("confirm")
                second = self.create("straight")
                # The schema needs created_at < uploads_expire_at <= expires_at, so expire the second
                # request one second after it was made and move the clock there.
                with self.admin() as connection:
                    connection.execute("update public.sqag_quote_requests set uploads_expire_at=?, expires_at=? "
                                       "where request_id=?", (self.now + 1, self.now + 1, second.request_id))
                self.now += 1
                self.assertEqual(self.active(), 2)
                context = self.ctx("confirm")
                counted, go, outcome = threading.Event(), threading.Event(), {}
                original = qs._Store.active_service_jobs

                def paused(store, connection, ctx):
                    if order == "counted_before":
                        number = original(store, connection, ctx)
                        counted.set()
                        go.wait(30)
                        return number
                    counted.set()
                    go.wait(30)
                    return original(store, connection, ctx)

                def run(name, call):
                    try:
                        outcome[name] = call()
                    except qs.ServiceError as error:
                        outcome[name] = error.code
                    except BaseException as error:  # A deadlock (40P01) or lock timeout lands here.
                        outcome[name] = error

                draws = self.steps.calls["draft"]
                with mock.patch.object(qs._Store, "active_service_jobs", paused):
                    create = threading.Thread(target=run, args=("create", lambda: self.service.create(
                        context, idempotency_key=f"cap-{order}", inputs=INPUTS)))
                    create.start()
                    self.assertTrue(counted.wait(30))
                    others = [threading.Thread(target=run, args=("claim", self.runner.claim)),
                              threading.Thread(target=run, args=("sweep", self.service.expire_due))]
                    for worker in others:
                        worker.start()
                    for worker in others:
                        worker.join(30)
                    self.assertFalse(any(worker.is_alive() for worker in others), "waited on the create's locks")
                    self.assertIsInstance(outcome["claim"], qs.JobClaim, outcome)
                    self.assertEqual(outcome["claim"].job_id, first.job_id)
                    mark = threading.Thread(target=run, args=("runner", lambda: self.runner.run(outcome["claim"])))
                    mark.start()
                    mark.join(2)
                    self.assertTrue(mark.is_alive(), "the paid mark did not wait for the create's tenant lock")
                    self.assertEqual(self.steps.calls["draft"], draws)
                    go.set()
                    create.join(30)
                    mark.join(30)
                    self.assertFalse(create.is_alive() or mark.is_alive())
                self.assertEqual((outcome["runner"], outcome["sweep"]), (None, 1), outcome)
                self.assertEqual(self.steps.calls["draft"], draws + 1)
                self.assertEqual(self.request(first.request_id).state, "awaiting_confirmation")
                got = "ok" if isinstance(outcome["create"], qs.Accepted) else outcome["create"]
                self.assertEqual(got, expected, outcome)
                self.assertEqual(self.request(second.request_id).state, "expired")
                self.assertLessEqual(self.active(), registry.ACTIVE_JOBS_PER_TENANT)

    def test_an_operator_revoke_and_the_paid_mark_are_strictly_ordered_without_deadlock(self):
        revoke = ("update public.sqag_quote_api_tenants set state='revoked', revoked_at=1, "
                  "authority_revision=authority_revision+1 where tenant_id='tenant.a'")
        restore = [("update public.sqag_quote_api_tenants set state='active', revoked_at=null "
                    "where tenant_id='tenant.a'", ())]
        outcome = {}

        def run(name, call):
            try:
                outcome[name] = call()
            except BaseException as error:  # A deadlock (40P01) or lock timeout lands here.
                outcome[name] = error

        # The revoke commits first: the mark waits on the operator's tenant lock, then refuses.
        accepted = self.create("confirm")
        claim = self.runner.claim()
        operator = self.psycopg.connect(self.admin_url)
        try:
            operator.execute("select tenant_id from public.sqag_quote_api_tenants where tenant_id='tenant.a' "
                             "for update")
            operator.execute(revoke)
            worker = threading.Thread(target=run, args=("first", lambda: self.runner.run(claim)))
            draws = self.steps.calls["draft"]
            worker.start()
            worker.join(2)
            self.assertTrue(worker.is_alive(), "the paid mark did not wait for the operator's lock")
            operator.commit()
        finally:
            operator.close()
        worker.join(30)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(outcome["first"])
        self.assertEqual(self.steps.calls["draft"], draws)
        self.assertEqual(self.job(accepted.job_id).error_code, "AUTH_REQUIRED")
        self.admin_sql(restore)

        # The mark commits first: the operator waits for the mark's shared lock, then revokes; the
        # one paid call that follows is an already dispatched operation, never a second one.
        accepted = self.create("confirm")
        claim = self.runner.claim()
        marking, go = threading.Event(), threading.Event()
        original = qs._Store.update_job

        def paused(store, connection, job, now, **changes):
            if changes.get("paid_step") == "draft":
                marking.set()
                go.wait(30)
            return original(store, connection, job, now, **changes)

        def operator_revoke():
            with self.admin() as connection:
                connection.execute(revoke)

        draws = self.steps.calls["draft"]
        with mock.patch.object(qs._Store, "update_job", paused):
            worker = threading.Thread(target=run, args=("second", lambda: self.runner.run(claim)))
            worker.start()
            self.assertTrue(marking.wait(30))
            revoker = threading.Thread(target=run, args=("revoke", operator_revoke))
            revoker.start()
            revoker.join(2)
            self.assertTrue(revoker.is_alive(), "the revoke did not wait for the paid mark's shared lock")
            go.set()
            worker.join(30)
            revoker.join(30)
        self.assertFalse(worker.is_alive() or revoker.is_alive())
        self.assertEqual((outcome["second"], outcome["revoke"]), (None, None), outcome)
        self.assertEqual(self.steps.calls["draft"], draws + 1)
        self.admin_sql(restore)

    def test_claims_are_serialised_so_the_running_bound_holds_across_runners(self):
        # PR 510 G2 L2: a claim paused after its running count holds the claim lock; a second
        # runner's claim waits for it, then sees the job running and gets none.
        def scenario(serialised):
            self.drain()
            jobs = {self.create("staff").job_id, self.create("staff").job_id}
            counted, go, claims, calls = threading.Event(), threading.Event(), {}, itertools.count()
            original = qs._Store.running_jobs

            def paused(store, connection, now):
                number = original(store, connection, now)
                if next(calls) == 0:
                    counted.set()
                    go.wait(30)
                return number

            def claim(name, runner):
                try:
                    claims[name] = runner.claim()
                except BaseException as error:
                    claims[name] = error

            patches = [mock.patch.object(qs._Store, "running_jobs", paused)]
            if not serialised:
                patches.append(mock.patch.object(qs.PostgresDialect, "lock_claims", lambda dialect, connection: None))
            with contextlib.ExitStack() as stack:
                for patch in patches:
                    stack.enter_context(patch)
                first = threading.Thread(target=claim, args=("first", self.make_runner()))
                first.start()
                self.assertTrue(counted.wait(30))
                second = threading.Thread(target=claim, args=("second", self.make_runner()))
                second.start()
                second.join(2)
                waited = second.is_alive()
                go.set()
                first.join(30)
                second.join(30)
            got = [value for value in claims.values() if value is not None]
            self.assertTrue(all(isinstance(value, qs.JobClaim) for value in got), claims)
            for value in got:
                self.runner.run(value)
            self.drain()
            self.assertTrue({value.job_id for value in got} <= jobs)
            return waited, len(got)

        self.assertEqual(scenario(True), (True, 1))
        # The check has teeth: without the claim lock both runners claim and the bound of one breaks.
        self.assertEqual(scenario(False), (False, 2))

    @contextlib.contextmanager
    def admin(self):
        """Test-only changes to registry, workspace and job rows, as the bootstrap superuser."""
        raw = self.psycopg.connect(self.admin_url, row_factory=self.dict_row)
        try:
            yield self.adapter(raw)
            raw.commit()
        finally:
            raw.close()

    @contextlib.contextmanager
    def transaction(self):
        # One runtime connection per thread, reused like a pool; each use is one transaction.
        connection = getattr(self.local, "connection", None)
        if connection is None:
            connection = self.adapter(self.psycopg.connect(self.database.runtime_url, row_factory=self.dict_row))
            self.local.connection = connection
            with self.id_lock:
                self.connections.append(connection)
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise


if __name__ == "__main__":
    unittest.main()
