"""Service spend reservation and settlement (#306 slice E4-S2): every provider send a service job
makes is reserved before it and settled after it, and an unclear outcome is never sent again.

The service, runner, registry, job authority and spend ledger are the real ones on the SQLite
fixture and, when the disposable PostgreSQL 17 service is configured, on PostgreSQL as
sqag_runtime. The draft step is the counting fake from test_quote_service: each "send" goes
through the job's bound spend operation exactly as the AI gateway calls it (reserve, then settle).
The real gateway path is covered in test_quote_steps. Names state the failure each test prevents.
All data is synthetic.
"""
import contextlib
import json
import threading
import unittest
from decimal import Decimal
from unittest import mock

from tests import test_quote_service as fixture
from webapp import quote_service as qs
from webapp import quote_service_spend as spend_module
from webapp.quote_service_spend import MAX_SENDS_PER_JOB, ServiceSpendLedger, SpendRefused


class SpendCases:
    build = fixture.ServiceCases.build
    live_digest = fixture.ServiceCases.live_digest
    make_runner = fixture.ServiceCases.make_runner
    new_id = fixture.ServiceCases.new_id
    ctx = fixture.ServiceCases.ctx
    ctx_for = fixture.ServiceCases.ctx_for
    key = fixture.ServiceCases.key
    create = fixture.ServiceCases.create
    drain = fixture.ServiceCases.drain
    request = fixture.ServiceCases.request
    job = fixture.ServiceCases.job
    reset_quotas = fixture.ServiceCases.reset_quotas
    admin_sql = fixture.ServiceCases.admin_sql
    last_job = fixture.ServiceCases.last_job
    event_rows = fixture.ServiceCases.event_rows
    job_events = fixture.ServiceCases.job_events
    attempts = fixture.ServiceCases.attempts

    def rows(self, job_id):
        """Every column of the job's attempt rows, as dictionaries."""
        columns = ("ordinal", "request_id", "tenant_id", "generation", "operation", "model", "state", "outcome",
                   "cost_usd", "input_tokens", "output_tokens", "reserved_at", "settled_at")
        with self.admin() as connection:
            found = connection.execute(self.dialect.sql(
                "select " + ", ".join(columns) + " from public.sqag_quote_api_spend_attempts where job_id=? "
                "order by ordinal"), (job_id,)).fetchall()
        return [qs._row(row, columns) for row in found]

    def spend_events(self, job_id):
        return [(row["kind"], row["outcome"], row["attempt_ordinal"])
                for row in sorted(self.event_rows(job_id=job_id), key=lambda row: (row["attempt_ordinal"] or 0,
                                                                                    row["kind"]))
                if row["kind"].startswith("spend.")]

    def sends(self, count, *, after=None):
        """A draft that makes `count` sends, then runs `after(ordinals)` (default: returns ok)."""
        def draft(request):
            ordinals = [self.steps.send() for _ in range(count)]
            if after is not None:
                return after(ordinals)
            return qs.StepOutcome("ok", {"lines": [{"description": "Panel"}]})
        return draft

    def failing(self, method, *, on_call, error=RuntimeError):
        """Patch the ledger's `method` to raise on its `on_call`-th call (1-based); others run normally."""
        original = getattr(self.jobs.spend, method)
        calls = {"n": 0}

        def wrapper(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == on_call:
                raise error("synthetic database failure")
            return original(*args, **kwargs)
        return mock.patch.object(self.jobs.spend, method, side_effect=wrapper)

    # S2-1 ------------------------------------------------------------------------------------

    def test_each_send_is_reserved_and_committed_before_it_and_settled_after(self):
        for count in (1, 5):
            with self.subTest(sends=count):
                seen = []

                def draft(request):
                    for _ in range(count):
                        ordinal = self.steps.spend.reserve(operation="draft", model="synthetic/draft-model")
                        # The "send": the reservation is already committed, as a separate reader sees it.
                        seen.append(self.attempts(self.last_job(request.request_id))[-1])
                        self.steps.spend.settle(ordinal, Decimal("0.0125"), outcome="answered",
                                                usage={"input_tokens": 1200, "output_tokens": 300})
                    return qs.StepOutcome("ok", {"lines": []})

                self.steps.on["draft"] = draft
                accepted = self.create("confirm")
                self.runner.run_once()
                self.assertEqual(seen, [(n, "reserved", None) for n in range(1, count + 1)])
                rows = self.rows(accepted.job_id)
                self.assertEqual([row["ordinal"] for row in rows], list(range(1, count + 1)))
                for row in rows:
                    self.assertEqual((row["state"], row["outcome"], row["cost_usd"], row["input_tokens"],
                                      row["output_tokens"], row["generation"], row["operation"], row["model"],
                                      row["request_id"], row["tenant_id"]),
                                     ("settled", "answered", "0.0125", 1200, 300, 1, "draft",
                                      "synthetic/draft-model", accepted.request_id, "tenant.a"))
                    self.assertGreaterEqual(row["settled_at"], row["reserved_at"])
                self.assertEqual(self.spend_events(accepted.job_id),
                                 [(kind, outcome, n) for n in range(1, count + 1)
                                  for kind, outcome in (("spend.reserved", "reserved"), ("spend.settled", "answered"))])
                self.assertEqual(self.request(accepted.request_id).state, "awaiting_confirmation")

    def test_staff_drafts_get_no_spend_operation_and_write_no_attempt(self):
        rid = self.create("staff").request_id
        self.runner.run_once()
        self.assertEqual(self.request(rid).state, "awaiting_confirmation")
        self.assertIsNone(self.steps.spend)
        self.assertEqual(self.attempts(self.last_job(rid)), [])

    # S2-2 ------------------------------------------------------------------------------------

    def test_a_reservation_that_fails_on_the_first_send_sends_nothing_and_the_job_reruns_unpaid(self):
        accepted = self.create("confirm")
        with self.failing("reserve", on_call=1):
            self.runner.run_once()
        job = self.job(accepted.job_id)
        self.assertEqual(self.attempts(accepted.job_id), [])
        self.assertEqual((job.state, job.paid_step, job.lease_expires_at, job.attempts),
                         ("running", None, self.now + 1 + qs.RETRY_SECONDS, 1))
        self.assertEqual(self.steps.sent, 0)
        self.drain()
        self.assertEqual(self.request(accepted.request_id).state, "awaiting_confirmation")
        self.assertEqual([row[:2] for row in self.attempts(accepted.job_id)], [(1, "settled")])
        self.assertEqual((self.steps.calls["draft"], self.steps.sent), (2, 1))

    def test_a_reservation_that_fails_on_a_later_send_stops_there_and_needs_recovery(self):
        for name, swallow in (("raised", False), ("draft core went on", True)):
            with self.subTest(draft=name):
                self.reset_quotas()

                def after(ordinals):
                    self.assertEqual(ordinals, [1, 2])
                    try:
                        self.steps.send()
                    except RuntimeError:
                        if not swallow:
                            raise
                    # A draft core that swallowed the failure still cannot report a usable draft.
                    return qs.StepOutcome("ok", {"lines": []})

                self.steps.on["draft"] = self.sends(2, after=after)
                accepted = self.create("confirm")
                sent = self.steps.sent
                with self.failing("reserve", on_call=3):
                    self.runner.run_once()
                self.assertEqual(self.steps.sent - sent, 2)
                self.assertEqual(self.attempts(accepted.job_id), [(1, "settled", "answered"),
                                                                  (2, "settled", "answered")])
                job = self.job(accepted.job_id)
                self.assertEqual((job.state, job.error_code), ("failed", "RECOVERY_REQUIRED"))
                self.drain()
                self.assertEqual(self.steps.sent - sent, 2)

    # S2-3 ------------------------------------------------------------------------------------

    def test_a_send_with_no_answer_is_uncertain_and_nothing_is_sent_after_it(self):
        refused = []

        def draft(request):
            self.steps.send(outcome="no_answer")
            try:
                self.steps.send()
            except SpendRefused:
                refused.append(True)
                raise
            return qs.StepOutcome("ok", {"lines": []})

        self.steps.on["draft"] = draft
        accepted = self.create("straight")
        self.runner.run_once()
        self.assertEqual(refused, [True])
        self.assertEqual(self.attempts(accepted.job_id), [(1, "uncertain", "no_answer")])
        self.assertEqual(self.rows(accepted.job_id)[0]["cost_usd"], None)
        job = self.job(accepted.job_id)
        self.assertEqual((job.state, job.error_code), ("failed", "RECOVERY_REQUIRED"))
        self.assertEqual(self.spend_events(accepted.job_id),
                         [("spend.reserved", "reserved", 1), ("spend.uncertain", "no_answer", 1)])
        self.now += qs.LEASE_SECONDS
        self.drain()
        self.assertEqual((self.steps.calls["draft"], self.steps.sent), (1, 1))

    def test_the_ledger_refuses_any_reservation_while_an_attempt_is_uncertain(self):
        accepted = self.create("confirm")
        claim = self.runner.claim()
        operation = self.mark_paid(claim)
        ordinal = operation.reserve(operation="draft", model="synthetic/draft-model")
        operation.settle(ordinal, None, outcome="no_answer")
        fresh = self.runner._spend_for(claim, self.request(accepted.request_id))
        with self.assertRaises(SpendRefused):
            fresh.reserve(operation="draft", model="synthetic/draft-model")
        self.assertEqual(self.attempts(accepted.job_id), [(1, "uncertain", "no_answer")])

    # S2-4 ------------------------------------------------------------------------------------

    def test_a_settlement_that_cannot_be_written_needs_recovery_and_is_never_sent_again(self):
        accepted = self.create("confirm")
        with self.failing("settle", on_call=1):
            self.runner.run_once()
        job = self.job(accepted.job_id)
        self.assertEqual((job.state, job.error_code), ("failed", "RECOVERY_REQUIRED"))
        # The answer arrived but its settlement did not commit: uncertain at the job's close.
        self.assertEqual(self.attempts(accepted.job_id), [(1, "uncertain", None)])
        self.assertEqual(self.spend_events(accepted.job_id),
                         [("spend.reserved", "reserved", 1), ("spend.uncertain", "RECOVERY_REQUIRED", 1)])
        self.drain()
        self.assertEqual((self.steps.calls["draft"], self.steps.sent), (1, 1))

    def test_a_late_answer_settles_an_attempt_the_close_made_uncertain(self):
        accepted = self.create("confirm")
        claim = self.runner.claim()
        operation = self.mark_paid(claim)
        ordinal = operation.reserve(operation="draft", model="synthetic/draft-model")
        self.now += qs.LEASE_SECONDS
        self.drain()  # reclaimed: the send's outcome is unknown
        self.assertEqual(self.attempts(accepted.job_id), [(1, "uncertain", None)])
        self.assertEqual(self.job(accepted.job_id).error_code, "RECOVERY_REQUIRED")
        operation.settle(ordinal, Decimal("0.5"), outcome="answered", usage=None)
        self.assertEqual(self.attempts(accepted.job_id), [(1, "settled", "answered")])
        with self.assertRaises(SpendRefused):  # settled is terminal
            operation.settle(ordinal, Decimal("0.5"), outcome="answered", usage=None)

    # S2-6 ------------------------------------------------------------------------------------

    def test_a_raised_draft_with_no_attempt_reruns_unpaid_three_claims_at_most(self):
        accepted = self.create("confirm")
        self.steps.on["draft"] = fixture.raises()
        for claim_number in range(1, qs.MAX_ATTEMPTS + 1):
            self.assertTrue(self.runner.run_once())
            job = self.job(accepted.job_id)
            self.assertEqual((job.attempts, job.paid_step), (claim_number, None))
            self.now += fixture.RETRY_WAIT
        self.runner.run_once()  # the claim closes it: claims used up
        job = self.job(accepted.job_id)
        self.assertEqual((job.state, job.error_code), ("failed", "CAPACITY_UNAVAILABLE"))
        self.assertEqual((self.steps.calls["draft"], self.attempts(accepted.job_id)), (3, []))

    def test_a_reclaim_with_no_attempt_reruns_and_the_old_worker_cannot_reserve(self):
        accepted = self.create("straight")
        claim = self.runner.claim()
        old = self.mark_paid(claim)  # the old worker dies after the mark, before any send
        self.now += qs.LEASE_SECONDS
        self.assertTrue(self.runner.run_once())
        self.assertEqual(self.request(accepted.request_id).state, "completed")
        self.assertEqual(self.job(accepted.job_id).attempts, 2)
        before = self.attempts(accepted.job_id)
        with self.assertRaises(SpendRefused):
            old.reserve(operation="draft", model="synthetic/draft-model")
        self.assertEqual(self.attempts(accepted.job_id), before)

    def test_staff_jobs_keep_recovery_after_a_raised_draft(self):
        # No ledger for staff: their sends cannot be proved absent.
        rid = self.create("staff").request_id
        self.steps.on["draft"] = fixture.raises()
        self.runner.run_once()
        self.assertEqual(self.job(self.last_job(rid)).error_code, "RECOVERY_REQUIRED")

    # S2-7 ------------------------------------------------------------------------------------

    def test_authority_lost_between_two_sends_refuses_the_next_reservation(self):
        for name, change, undo in fixture.authority_changes(self):
            with self.subTest(change=name):
                self.reset_quotas()

                def after(ordinals):
                    self.admin_sql(change)
                    self.steps.send()
                    self.fail("a send was reserved after authority changed")

                self.steps.on["draft"] = self.sends(1, after=after)
                accepted = self.create("confirm")
                sent = self.steps.sent
                try:
                    self.runner.run_once()
                finally:
                    self.admin_sql(undo)
                self.assertEqual(self.steps.sent - sent, 1)
                self.assertEqual(self.attempts(accepted.job_id), [(1, "settled", "answered")])
                job = self.job(accepted.job_id)
                self.assertEqual((job.state, job.error_code), ("failed", "RECOVERY_REQUIRED"))
                kinds = [row["kind"] for row in self.event_rows(job_id=accepted.job_id)]
                self.assertEqual(kinds.count("authority.refused"), 1)

    def test_authority_lost_after_the_mark_and_before_the_first_send_ends_auth_required(self):
        def draft(request):
            self.admin_sql(change)
            self.steps.send()
            self.fail("a send was reserved after authority changed")

        change = [("update public.sqag_quote_api_tenants set state='revoked', revoked_at=1 "
                   "where tenant_id='tenant.a'", ())]
        self.steps.on["draft"] = draft
        accepted = self.create("confirm")
        self.runner.run_once()
        # No send was reserved: the mark is cleared and the rerun's claim refuses.
        self.assertEqual(self.job(accepted.job_id).paid_step, None)
        self.now += fixture.RETRY_WAIT
        self.runner.run_once()
        job = self.job(accepted.job_id)
        self.assertEqual((job.state, job.error_code, self.attempts(accepted.job_id)), ("failed", "AUTH_REQUIRED", []))

    def test_key_rotation_between_sends_does_not_stop_the_draft(self):
        def after(ordinals):
            self.admin_sql([("update public.sqag_quote_api_callers set credential_revision=credential_revision+1 "
                             "where caller_id='caller.confirm'", ())])
            self.steps.send()
            return qs.StepOutcome("ok", {"lines": []})

        self.steps.on["draft"] = self.sends(1, after=after)
        accepted = self.create("confirm")
        self.runner.run_once()
        self.assertEqual(self.attempts(accepted.job_id), [(1, "settled", "answered"), (2, "settled", "answered")])
        self.assertEqual(self.request(accepted.request_id).state, "awaiting_confirmation")

    def test_a_send_after_the_lease_elapsed_is_refused(self):
        def after(ordinals):
            self.now += qs.LEASE_SECONDS
            self.steps.send()
            self.fail("a send was reserved after the lease elapsed")

        self.steps.on["draft"] = self.sends(1, after=after)
        accepted = self.create("confirm")
        self.runner.run_once()
        self.assertEqual(self.attempts(accepted.job_id), [(1, "settled", "answered")])
        self.drain()
        self.assertEqual(self.job(accepted.job_id).error_code, "RECOVERY_REQUIRED")

    # S2-8 ------------------------------------------------------------------------------------

    def test_no_job_reserves_past_the_draft_send_budget(self):
        from webapp import server
        self.assertEqual(MAX_SENDS_PER_JOB, server.MAX_DRAFT_BATCH_CALLS)
        refused = []

        def after(ordinals):
            self.assertEqual(ordinals, list(range(1, MAX_SENDS_PER_JOB + 1)))
            try:
                self.steps.send()
            except SpendRefused:
                refused.append(True)
                raise

        self.steps.on["draft"] = self.sends(MAX_SENDS_PER_JOB, after=after)
        accepted = self.create("confirm")
        self.runner.run_once()
        self.assertEqual(refused, [True])
        self.assertEqual(len(self.attempts(accepted.job_id)), MAX_SENDS_PER_JOB)
        self.assertEqual(self.job(accepted.job_id).error_code, "RECOVERY_REQUIRED")

    def test_a_reservation_outside_the_column_grammars_is_refused_before_any_write(self):
        accepted = self.create("confirm")
        claim = self.runner.claim()
        for operation, model in ((None, "synthetic/draft-model"), ("draft", None), ("Draft", "m/x"),
                                 ("draft", "model with spaces"), ("draft", "m/" + "x" * 200)):
            with self.subTest(operation=operation, model=model):
                op = self.mark_paid(claim) if self.job(accepted.job_id).paid_step is None else \
                    self.runner._spend_for(claim, self.request(accepted.request_id))
                with self.assertRaises(SpendRefused):
                    op.reserve(operation=operation, model=model)
        self.assertEqual(self.attempts(accepted.job_id), [])

    # S2-10 -----------------------------------------------------------------------------------

    def test_every_end_of_a_job_with_an_unsettled_send_makes_it_uncertain(self):
        def unsettled(then):
            def draft(request):
                self.steps.send(settle=False)
                return then(request)
            return draft

        def raise_(request):
            raise RuntimeError("synthetic step failure")

        def crash(request):
            raise fixture.Crash()

        def sweep(request):
            self.now += qs.RESULT_SECONDS
            self.service.expire_due()
            return qs.StepOutcome("ok", {"lines": []})

        def expire_held(request):
            self.now += qs.RESULT_SECONDS
            return qs.StepOutcome("ok", {"lines": []})

        def returned(status):
            return lambda request: qs.StepOutcome(status, {"lines": []} if status == "ok" else None,
                                                  error_code=None if status == "ok" else (
                                                      "NEEDS_INPUT" if status == "needs_input" else
                                                      "ANALYSIS_FAILED"))

        paths = {
            "step_raised": ("confirm", raise_, "RECOVERY_REQUIRED"),
            "returned_ok": ("confirm", returned("ok"), "RECOVERY_REQUIRED"),
            "returned_ok_straight_through": ("straight", returned("ok"), "RECOVERY_REQUIRED"),
            "returned_needs_input": ("confirm", returned("needs_input"), "RECOVERY_REQUIRED"),
            "returned_failed": ("confirm", returned("failed"), "RECOVERY_REQUIRED"),
            "worker_died_then_reclaimed": ("confirm", crash, "RECOVERY_REQUIRED"),
            "expiry_sweep_while_running": ("confirm", sweep, "RESULT_EXPIRED"),
            "expired_while_held": ("confirm", expire_held, "RESULT_EXPIRED"),
            "claim_state_conflict": ("confirm", crash, "STATE_CONFLICT"),
        }
        for name, (owner, then, code) in paths.items():
            with self.subTest(path=name):
                self.reset_quotas()
                self.steps.on["draft"] = unsettled(then)
                accepted = self.create(owner)
                try:
                    self.runner.run_once()
                except fixture.Crash:
                    if name == "claim_state_conflict":
                        self.admin_sql([("update public.sqag_quote_requests set state='failed', active_job_id=null "
                                         "where request_id=?", (accepted.request_id,))])
                    self.now += qs.LEASE_SECONDS
                self.steps.on["draft"] = lambda request: self.fail("a second paid call")
                self.drain()
                job = self.job(accepted.job_id)
                self.assertEqual((job.state, job.error_code, job.paid_step), ("failed", code, None))
                self.assertEqual(self.attempts(accepted.job_id), [(1, "uncertain", None)])
                self.assertEqual(self.spend_events(accepted.job_id),
                                 [("spend.reserved", "reserved", 1), ("spend.uncertain", "RECOVERY_REQUIRED", 1)])
        with self.admin() as connection:
            left = connection.execute(self.dialect.sql(
                "select count(*) as n from public.sqag_quote_api_spend_attempts a join public.sqag_quote_jobs j "
                "on j.workspace_id=a.workspace_id and j.job_id=a.job_id "
                "where a.state='reserved' and (j.state <> 'running' or j.paid_step is null)")).fetchone()
        self.assertEqual(qs._row(left, ("n",))["n"], 0)

    # S2-12 -----------------------------------------------------------------------------------

    def test_attempt_rows_events_and_errors_hold_no_request_or_provider_content(self):
        canary = "CANARY-SPEND-5e1d"

        def draft(request):
            ordinal = self.steps.spend.reserve(operation="draft", model="synthetic/draft-model")
            # A provider reply's text, diagnostics and an unknown usage key never reach a row.
            self.steps.spend.settle(ordinal, Decimal("0.01"), outcome="answered",
                                    usage={"input_tokens": 5, "output_tokens": 7, canary: canary,
                                           "output_tokens_details": {"reasoning_tokens": 3}})
            try:
                self.steps.spend.settle(ordinal, canary, outcome="answered")
            except SpendRefused as error:
                errors.append(str(error))
            return qs.StepOutcome("failed", error_code="ANALYSIS_FAILED")

        errors = []
        self.steps.on["draft"] = draft
        accepted = self.create("straight", notes=canary, client_reference=canary)
        self.runner.run_once()
        dumped = json.dumps(self.rows(accepted.job_id)) + json.dumps(self.event_rows())
        self.assertNotIn(canary, dumped)
        self.assertTrue(errors)
        self.assertTrue(all(canary not in error for error in errors))

    # Helpers ----------------------------------------------------------------------------------

    def mark_paid(self, claim):
        """Commit the paid mark for a claim, as the runner does before the draft, and return the
        claim's spend operation (what the gateway would be given)."""
        def mark(connection):
            job, record = self.runner._held(connection, claim, self.now)
            self.runner._store.update_job(connection, job, self.now, paid_step="draft")
            return record
        record = self.runner._tx.run(mark)
        return self.runner._spend_for(claim, record)


class SpendUnits(unittest.TestCase):
    def test_reported_costs_fit_the_column_grammar_or_are_unreported(self):
        cases = ((Decimal("0.0125"), "0.0125"), (0, "0"), (Decimal("3"), "3"), (0.5, "0.5"),
                 (Decimal("0.0000000000004"), "0"), (Decimal("0.0000000000005"), "0.000000000001"),
                 (Decimal("123456789.123"), "123456789.123"), (Decimal("1234567890"), None),
                 (Decimal("-1"), None), (Decimal("NaN"), None), ("0.1", None), (True, None), (None, None))
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(spend_module.spend_cost(value), expected)

    def test_token_counts_outside_the_column_range_are_unreported(self):
        self.assertEqual(spend_module._tokens({"input_tokens": 10 ** 12}, "input_tokens"), 10 ** 12)
        for value in (10 ** 12 + 1, -1, True, 1.0, "5", None):
            with self.subTest(value=value):
                self.assertIsNone(spend_module._tokens({"input_tokens": value}, "input_tokens"))

    def test_an_operation_with_no_outcome_or_an_unknown_ordinal_fails_closed(self):
        calls = []
        operation = spend_module.ServiceSpendOperation(
            ledger=mock.Mock(), transactions=lambda work: calls.append(work) or None, fence=None,
            clock=lambda: 0)
        with self.assertRaises(SpendRefused):
            operation.settle(1, None, outcome="answered")
        self.assertTrue(operation.failed)
        with self.assertRaises(SpendRefused):  # no reservation after a failure
            operation.reserve(operation="draft", model="m/x")
        self.assertEqual(calls, [])


class SQLiteServiceSpendTest(SpendCases, unittest.TestCase):
    setUp = fixture.SQLiteQuoteServiceTest.setUp
    transaction = fixture.SQLiteQuoteServiceTest.transaction
    admin = fixture.SQLiteQuoteServiceTest.admin
    registry_now = fixture.SQLiteQuoteServiceTest.registry_now
    steady = fixture.SQLiteQuoteServiceTest.steady
    clock_slack = 0


@unittest.skipUnless(fixture.postgres_enabled(), "disposable PostgreSQL 17 service is not configured")
class PostgresServiceSpendTest(SpendCases, unittest.TestCase):
    migration_head = "019_quote_generation_admission_postgres.sql"
    setUp = fixture.PostgresQuoteServiceTest.setUp
    transaction = fixture.PostgresQuoteServiceTest.transaction
    admin = fixture.PostgresQuoteServiceTest.admin
    registry_now = fixture.PostgresQuoteServiceTest.registry_now
    steady = fixture.PostgresQuoteServiceTest.steady
    clock_slack = 2

    def ordered(self, *, change, restore, start):
        """Hold an operator change open while `start()` runs in a worker: the worker must wait, then
        see the change. Returns the worker's outcome (None or the exception it raised)."""
        outcome = {}

        def run():
            try:
                outcome["worker"] = start()
            except BaseException as error:  # A deadlock (40P01) or lock timeout lands here.
                outcome["worker"] = error
        operator = self.psycopg.connect(self.admin_url)
        try:
            operator.execute(change)
            worker = threading.Thread(target=run)
            worker.start()
            worker.join(2)
            self.assertTrue(worker.is_alive(), "the worker did not wait for the operator's change")
            operator.commit()
        finally:
            operator.close()
        worker.join(30)
        self.assertFalse(worker.is_alive())
        self.admin_sql(restore)
        return outcome["worker"]

    def test_a_workspace_suspension_and_the_paid_mark_are_strictly_ordered(self):
        # PR 523 G2 L1: the paid mark takes the workspace share lock first.
        suspend = "update public.sqag_quote_workspaces set state='suspended' where workspace_id='ws_a'"
        restore = [("update public.sqag_quote_workspaces set state='active' where workspace_id='ws_a'", ())]
        accepted = self.create("confirm")
        claim = self.runner.claim()
        self.assertIsNone(self.ordered(change=suspend, restore=restore, start=lambda: self.runner.run(claim)))
        job = self.job(accepted.job_id)
        self.assertEqual((self.steps.calls["draft"], job.error_code), (0, "AUTH_REQUIRED"))

    def test_a_workspace_suspension_and_a_send_reservation_are_strictly_ordered(self):
        suspend = "update public.sqag_quote_workspaces set state='suspended' where workspace_id='ws_a'"
        restore = [("update public.sqag_quote_workspaces set state='active' where workspace_id='ws_a'", ())]
        for name, change in (("workspace suspended", suspend),
                             ("tenant revoked", "update public.sqag_quote_api_tenants set state='revoked', "
                                                "revoked_at=1 where tenant_id='tenant.a'")):
            with self.subTest(change=name):
                self.reset_quotas()
                accepted = self.create("confirm")
                claim = self.runner.claim()
                operation = self.mark_paid(claim)
                undo = restore if name == "workspace suspended" else [(
                    "update public.sqag_quote_api_tenants set state='active', revoked_at=null "
                    "where tenant_id='tenant.a'", ())]
                result = self.ordered(change=change, restore=undo, start=lambda: operation.reserve(
                    operation="draft", model="synthetic/draft-model"))
                self.assertIsInstance(result, SpendRefused)
                self.assertEqual(self.attempts(accepted.job_id), [])
                self.assertEqual(self.runner._tx.run(lambda c: self.jobs.spend.attempts(c, "ws_a", accepted.job_id)),
                                 {})
                self.now += qs.LEASE_SECONDS
                self.drain()

    def test_a_reservation_that_commits_first_holds_off_the_operator_until_it_ends(self):
        accepted = self.create("confirm")
        claim = self.runner.claim()
        operation = self.mark_paid(claim)
        reserving, go, outcome = threading.Event(), threading.Event(), {}
        original = ServiceSpendLedger.reserve

        def paused(ledger, *args, **kwargs):
            reserving.set()
            go.wait(30)
            return original(ledger, *args, **kwargs)

        def suspend():
            with self.admin() as connection:
                connection.execute("update public.sqag_quote_workspaces set state='suspended' "
                                   "where workspace_id='ws_a'")

        def run(name, call):
            try:
                outcome[name] = call()
            except BaseException as error:
                outcome[name] = error

        with mock.patch.object(ServiceSpendLedger, "reserve", paused):
            worker = threading.Thread(target=run, args=("reserve", lambda: operation.reserve(
                operation="draft", model="synthetic/draft-model")))
            worker.start()
            self.assertTrue(reserving.wait(30))
            operator = threading.Thread(target=run, args=("suspend", suspend))
            operator.start()
            operator.join(2)
            self.assertTrue(operator.is_alive(), "the suspension did not wait for the reservation's shared lock")
            go.set()
            worker.join(30)
            operator.join(30)
        self.assertEqual((outcome["reserve"], outcome["suspend"]), (1, None), outcome)
        self.assertEqual(self.attempts(accepted.job_id), [(1, "reserved", None)])
        self.admin_sql([("update public.sqag_quote_workspaces set state='active' where workspace_id='ws_a'", ())])

    def test_an_old_workers_answer_landing_while_the_reclaim_closes_the_job_does_not_stop_the_close(self):
        # The close reads the job's reserved attempts and makes them uncertain. An old worker whose
        # send outlived its lease settles that attempt (its own row only) at that very moment. The
        # close must lock the rows it reads, so the answer waits and lands after it, not fail the
        # close (which would leave the job running with its mark until the next claim).
        accepted = self.create("confirm")
        claim = self.runner.claim()
        operation = self.mark_paid(claim)
        ordinal = operation.reserve(operation="draft", model="synthetic/draft-model")
        self.now += qs.LEASE_SECONDS
        closing, answer = threading.local(), {}
        original_quarantine, original_attempts = ServiceSpendLedger.quarantine, ServiceSpendLedger.attempts

        def settle():
            try:
                answer["result"] = operation.settle(ordinal, Decimal("0.5"), outcome="answered", usage=None)
            except BaseException as error:
                answer["result"] = error

        def quarantine(ledger, *args, **kwargs):
            closing.active = True
            try:
                return original_quarantine(ledger, *args, **kwargs)
            finally:
                closing.active = False

        def attempts(ledger, *args, **kwargs):
            found = original_attempts(ledger, *args, **kwargs)
            if getattr(closing, "active", False) and "settler" not in answer:
                # The close has read the attempt: the old worker's answer arrives now.
                answer["settler"] = threading.Thread(target=settle)
                answer["settler"].start()
                answer["settler"].join(1)
                answer["waited"] = answer["settler"].is_alive()
            return found

        with mock.patch.object(ServiceSpendLedger, "quarantine", quarantine), \
                mock.patch.object(ServiceSpendLedger, "attempts", attempts):
            self.runner.run_once()  # the claim closes the job (outcome unknown), then finds nothing to run
        answer["settler"].join(30)
        self.assertFalse(answer["settler"].is_alive())
        self.assertTrue(answer["waited"], "the answer did not wait for the close's row lock")
        self.assertIsNone(answer["result"])
        job = self.job(accepted.job_id)
        self.assertEqual((job.state, job.error_code, job.paid_step), ("failed", "RECOVERY_REQUIRED", None))
        self.assertEqual(self.attempts(accepted.job_id), [(1, "settled", "answered")])
        self.assertEqual(self.spend_events(accepted.job_id),
                         [("spend.reserved", "reserved", 1), ("spend.settled", "answered", 1),
                          ("spend.uncertain", "RECOVERY_REQUIRED", 1)])


if __name__ == "__main__":
    unittest.main()
