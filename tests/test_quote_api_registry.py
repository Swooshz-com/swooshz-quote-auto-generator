"""Synthetic registry controls. Names state the failure each test prevents."""

import contextlib
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

from webapp import quote_api_registry as registry
from webapp.quote_api_auth import QuoteApiAdmission, AdmissionError, secret_verifier
from webapp.quote_context import QuoteContext

ROOT = Path(__file__).resolve().parents[1]
SQLITE_SOURCE = ROOT / "migrations/012_quote_api_admission.sql"
# Caller grants (named scopes, caller policy) come with the quote service fixture.
SERVICE_SOURCE = ROOT / "migrations/014_quote_service.sql"
POLICY = json.dumps({"version": 1, "pricing_reference_ids": ["book_test"],
    "profile_ids": ["profile_test"], "active_pricing_reference_id": "book_test",
    "active_profile_id": "profile_test", "tax_rate": "0.09"})
CID = "A" * 22
SUBJECT = "service:" + "B" * 21 + "Q"
VERIFIER = secret_verifier(bytes(range(32)))


def assert_fixture_schema(test, connection):
    """Do not trust IF NOT EXISTS to hide a pre-existing different schema."""
    from webapp.postgres_migrations import MIGRATION_OBJECTS
    admission = next(item for item in MIGRATION_OBJECTS if item.migration_id == "012_quote_api_admission_postgres.sql")
    for table in admission.tables:
        rows=connection.execute('pragma table_info('+table.name+')').fetchall()
        observed=tuple((r[1],r[2].lower(),not bool(r[3]),r[4]) for r in rows)
        expected=tuple((c.name,{'bigint':'integer','smallint':'integer','bytea':'blob'}.get(c.type_name,c.type_name),
                        c.nullable,c.default_sql) for c in table.columns)
        test.assertEqual(observed,expected)
    expected_triggers={t.name for t in admission.triggers}
    test.assertEqual({r[0] for r in connection.execute("select name from sqlite_master where type='trigger'")},expected_triggers)
    for index in admission.indexes:
        rows=connection.execute('pragma index_info('+index.name+')').fetchall()
        test.assertEqual(tuple(r[2] for r in rows),index.key_semantics)
        flags={r[1]:r[2] for r in connection.execute('pragma index_list('+index.table_name+')')}
        test.assertEqual(bool(flags[index.name]),index.unique)


def seed(connection, sql=lambda s: s):
    """Test-only provisioning with reserved deterministic synthetic verifier bytes."""
    connection.execute(sql("insert into sqag_quote_api_tenants "
        "(tenant_id,workspace_id,state,policy_json,created_at,expires_at) values (?,?,?,?,?,?)"),
        ("tenant.test", "workspace_test", "active", POLICY, 0, 200000))
    connection.execute(sql("insert into sqag_quote_api_callers "
        "(tenant_id,caller_id,owner_subject,credential_id,verifier,state,operations_mask,created_at,expires_at) "
        "values (?,?,?,?,?,?,?,?,?)"), ("tenant.test", "caller.test", SUBJECT, CID, VERIFIER, "active", 255, 0, 200000))


def operator_change(connection, *, kind, expected=1, now=120, verifier=b"v" * 32, postgres=False):
    """Test-only locked CAS model. No operator helper is shipped in application code."""
    suffix = " for update" if postgres else ""
    connection.execute("select tenant_id from sqag_quote_api_tenants where tenant_id=?" + suffix,
                       ("tenant.test",)).fetchone()
    row = connection.execute("select state,credential_revision,authority_revision from sqag_quote_api_callers "
                             "where tenant_id=? and caller_id=?" + suffix,
                             ("tenant.test", "caller.test")).fetchone()
    state, revision, authority = tuple(row.values()) if isinstance(row, dict) else tuple(row)
    parent = connection.execute("select state from sqag_quote_api_tenants where tenant_id=?", ("tenant.test",)).fetchone()
    parent_state = parent["state"] if isinstance(parent, dict) else parent[0]
    if state == "revoked" and kind == "revoke":
        return False
    if (state == "revoked" or parent_state == "revoked" or revision != expected
            or revision >= registry.MAX_REVISION or (kind == "revoke" and authority >= registry.MAX_REVISION)):
        raise registry.RegistryDenied()
    if kind == "rotate":
        changed = connection.execute("update sqag_quote_api_callers set verifier=?,credential_revision=credential_revision+1 "
            "where tenant_id=? and caller_id=? and credential_revision=?", (verifier,"tenant.test","caller.test",expected))
    else:
        changed = connection.execute("update sqag_quote_api_callers set state='revoked',revoked_at=?,"
            "credential_revision=credential_revision+1,authority_revision=authority_revision+1 "
            "where tenant_id=? and caller_id=? and credential_revision=?", (now,"tenant.test","caller.test",expected))
    if changed.rowcount != 1:
        raise registry.RegistryDenied()
    return True


def context(record):
    return QuoteContext("service", record.owner_subject, record.tenant_id, record.workspace_id,
        record.caller_id, record.revision, record.operations, "CustomerEstimateView",
        record.authority_revision, (("registry_revision", record.authority_revision),), "test-reference",
        record.caller_policy)


class Audit:
    def stage(self, connection, event):
        # This fixture evidence shares the operation's transaction/savepoint.
        connection.execute("insert into fixture_audit values (?,?)", (event["operation"],event["outcome"]))


def active_jobs(connection):
    """The fixture's durable active jobs (the quote service counts sqag_quote_jobs the same way)."""
    return connection.execute("select count(*) from fixture_jobs").fetchone()[0]


class RegistryFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "registry.sqlite3"
        self.now = 120
        with contextlib.closing(sqlite3.connect(self.path)) as c:
            c.executescript(SQLITE_SOURCE.read_text(encoding="utf-8"))
            c.executescript(SERVICE_SOURCE.read_text(encoding="utf-8"))
            assert_fixture_schema(self,c)
            c.execute("create table fixture_audit (operation text,state text)")
            c.execute("create table fixture_jobs (job integer)")
            seed(c)
            c.commit()
        self.adapter = registry.SQLiteCredentialRegistry(connection_factory=self.transaction,
            clock=lambda: self.now, audit_sink=Audit())

    @contextlib.contextmanager
    def transaction(self):
        c = sqlite3.connect(self.path, timeout=5)
        c.row_factory = sqlite3.Row
        try:
            c.execute("pragma foreign_keys=on")
            c.execute("begin immediate")
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    def snapshot(self):
        with self.transaction() as c:
            return tuple(tuple(tuple(r) for r in c.execute("select * from " + table).fetchall())
                         for table in ("sqag_quote_api_tenants", "sqag_quote_api_callers", "fixture_audit"))

    def ctx(self):
        return context(self.adapter.lookup(CID))

    def reserve(self, c, ctx, op, **options):
        if op in registry.JOB_OPERATIONS:
            options.setdefault("active_jobs", active_jobs)
        self.adapter.reserve(c, ctx, op, **options)

    def set_jobs(self, n):
        with self.transaction() as c:
            c.execute("delete from fixture_jobs")
            c.executemany("insert into fixture_jobs values (?)", [(i,) for i in range(n)])

    def limited(self, c, ctx, op, code, retry_after, **options):
        with self.assertRaises(registry.RegistryLimited) as caught:
            self.reserve(c, ctx, op, **options)
        self.assertNotIsInstance(caught.exception, registry.RegistryError)
        self.assertEqual((caught.exception.code, caught.exception.retry_after), (code, retry_after))

    def test_named_scopes_and_caller_policy_come_from_the_grant_and_a_changed_grant_is_refused(self):
        # Migration 014: a grant row replaces the 012 mask (which must then be 0); the fence rechecks
        # both the operations and the caller policy the context was admitted with.
        with self.transaction() as c:
            c.execute("update sqag_quote_api_callers set operations_mask=0")
            c.execute("insert into sqag_quote_api_caller_grants (tenant_id,caller_id,scopes,caller_policy) "
                      "values ('tenant.test','caller.test','quote.read quote.write','straight_through')")
        record = self.adapter.lookup(CID)
        self.assertEqual((record.operations, record.caller_policy),
                         (registry.CATALOGUE.names(), "straight_through"))
        ctx = context(record)
        with self.transaction() as c:
            self.reserve(c, ctx, "create")
        for change in ("update sqag_quote_api_caller_grants set caller_policy='confirm_first'",
                       "update sqag_quote_api_caller_grants set scopes='quote.read'"):
            with self.transaction() as c:
                c.execute(change)
            with self.subTest(change=change), self.transaction() as c, self.assertRaises(registry.RegistryDenied):
                self.reserve(c, ctx, "create")
        with self.transaction() as c:
            c.execute("update sqag_quote_api_callers set operations_mask=255")
        with self.assertRaises(registry.RegistryError):  # Grant and mask together: ambiguous, fails closed.
            self.adapter.lookup(CID)

    def test_lookup_does_not_cache_rotated_or_revoked_verifiers_or_reset_counters(self):
        before = self.adapter.lookup(CID)
        ctx=self.ctx()
        with self.transaction() as c:
            self.reserve(c, ctx, "create")
        counters = self.snapshot()[0][0][-6:]
        with self.transaction() as c:
            operator_change(c, kind="rotate")
        after = self.adapter.lookup(CID)
        self.assertEqual((after.caller_id, after.owner_subject, after.authority_revision),
                         (before.caller_id, before.owner_subject, before.authority_revision))
        self.assertNotEqual(after.verifier, before.verifier)
        self.assertEqual(after.revision, "2")
        with self.transaction() as c:
            operator_change(c,kind="revoke",expected=2)
        self.assertTrue(self.adapter.lookup(CID).revoked)
        self.assertEqual(counters, self.snapshot()[0][0][-6:])
        before = self.snapshot()
        with self.transaction() as c:
            self.assertFalse(operator_change(c,kind="revoke",expected=3))
            with self.assertRaises(registry.RegistryDenied): operator_change(c,kind="rotate",expected=3)
        self.assertEqual(before,self.snapshot())

    def test_same_revision_rotations_have_one_winner_without_lost_update(self):
        results=[]; errors=[]; barrier=threading.Barrier(2)
        def worker():
            try:
                barrier.wait(timeout=5)
                with self.transaction() as c: operator_change(c,kind="rotate")
                results.append("rotated")
            except registry.RegistryDenied: results.append("conflict")
            except BaseException as e: errors.append(type(e).__name__)
        workers=[threading.Thread(target=worker) for _ in range(2)]
        for w in workers: w.start()
        for w in workers: w.join(10); self.assertFalse(w.is_alive())
        self.assertEqual(errors,[]); self.assertCountEqual(results,["rotated","conflict"])
        self.assertEqual(self.adapter.lookup(CID).revision,"2")

    def test_two_workers_cannot_overrun_shared_active_job_cap(self):
        # Each worker admits then inserts its job in one transaction, as the quote service does; the
        # count runs after the tenant lock, so the second sees the first's committed job.
        ctx=self.ctx(); results=[]; errors=[]; barrier=threading.Barrier(2)
        self.set_jobs(1)
        def worker():
            try:
                barrier.wait(timeout=5)
                with self.transaction() as c:
                    self.reserve(c,ctx,"create"); c.execute("insert into fixture_jobs values (9)")
                results.append("reserved")
            except registry.RegistryLimited as e: results.append(e.code)
            except BaseException as e: errors.append(type(e).__name__)
        workers=[threading.Thread(target=worker) for _ in range(2)]
        for w in workers: w.start()
        for w in workers: w.join(10); self.assertFalse(w.is_alive())
        self.assertEqual(errors,[]); self.assertCountEqual(results,["reserved","QUOTA_EXCEEDED"])
        with self.transaction() as c: self.assertEqual(active_jobs(c),2)
        self.assertEqual(self.snapshot()[0][0][-2],0)  # Migration 012's stored counter is never written.
        self.assertEqual(len(self.snapshot()[2]),1)

    def test_shared_tenant_and_foreign_tenant_counters_do_not_mutate_other_callers(self):
        cid2='C'*21+'A'; cid3='D'*21+'A'
        with self.transaction() as c:
            c.execute("insert into sqag_quote_api_tenants (tenant_id,workspace_id,state,policy_json,created_at,expires_at) values ('other.test','other_workspace','active',?,0,200000)",(POLICY,))
            for tenant,caller,cid in (('tenant.test','second.test',cid2),('other.test','third.test',cid3)):
                c.execute("insert into sqag_quote_api_callers (tenant_id,caller_id,owner_subject,credential_id,verifier,state,operations_mask,created_at,expires_at) values (?,?,?,?,?,'active',255,0,200000)",
                          (tenant,caller,'service:'+cid,cid,VERIFIER))
        contexts=[self.ctx(),context(self.adapter.lookup(cid2)),context(self.adapter.lookup(cid3))]
        for ctx in contexts:
            with self.transaction() as c: self.reserve(c,ctx,'create')
        for ctx in contexts:
            with self.transaction() as c: self.reserve(c,ctx,'poll')
        with self.transaction() as c:
            self.assertEqual([tuple(r) for r in c.execute('select tenant_id,create_minute_count,create_day_count,active_jobs '
                                                          'from sqag_quote_api_tenants order by tenant_id')],
                             [('other.test',1,1,0),('tenant.test',2,2,0)])
            self.assertEqual([tuple(r) for r in c.execute('select caller_id,poll_minute_count,counter_revision '
                                                          'from sqag_quote_api_callers order by caller_id')],
                             [('caller.test',1,2),('second.test',1,2),('third.test',1,2)])
        before=self.snapshot()
        with self.transaction() as c:
            with self.assertRaises(registry.RegistryDenied): self.reserve(c,replace(contexts[2],tenant_id='tenant.test'),'create')
        self.assertEqual(before,self.snapshot())

    def test_foreign_stale_state_expiry_scope_matrix_has_zero_counter_or_audit_writes(self):
        ctx=self.ctx()
        for changes in ({"tenant_id":"foreign"}, {"workspace_id":"foreign"}, {"caller_id":"foreign"},
                        {"owner_subject":"service:foreign"}, {"auth_revision":"0"},
                        {"authority_revision":"t0:c1"}, {"authority_snapshot":(("foreign","claim"),)},
                        {"operations":frozenset({"poll"})}):
            for op in registry.OPERATIONS:
                before=self.snapshot()
                with self.subTest(changes=changes,operation=op), self.transaction() as c:
                    with self.assertRaises(registry.RegistryError): self.adapter.revalidate(c,replace(ctx,**changes),op)
                self.assertEqual(before,self.snapshot())
        for table in ("sqag_quote_api_tenants","sqag_quote_api_callers"):
            for state in ("disabled","revoked"):
                with self.transaction() as c:
                    c.execute("update "+table+" set state=?, revoked_at=?",(state,120 if state=="revoked" else None))
                before=self.snapshot()
                for op in registry.OPERATIONS:
                    with self.transaction() as c:
                        with self.assertRaises(registry.RegistryError): self.adapter.revalidate(c,ctx,op)
                self.assertEqual(before,self.snapshot())
                with self.transaction() as c: c.execute("update "+table+" set state='active',revoked_at=null")
        for now in (199999,200000,200001):
            self.now=now; before=self.snapshot()
            with self.transaction() as c:
                if now<200000: self.adapter.revalidate(c,ctx,"create")
                else:
                    with self.assertRaises(registry.RegistryError): self.adapter.revalidate(c,ctx,"create")
            self.assertEqual(before,self.snapshot())

    def test_failed_audit_and_second_update_roll_back_both_counter_rows_even_if_caller_commits(self):
        ctx=self.ctx()
        class BrokenAudit:
            def stage(self,connection,event):
                Audit().stage(connection,event)
                raise RuntimeError("synthetic-private-canary")
        self.adapter._audit=BrokenAudit(); before=self.snapshot()
        with self.transaction() as c:
            with self.assertRaisesRegex(registry.RegistryError,"^Quote registry unavailable$"):
                self.reserve(c,ctx,"create")
        self.assertEqual(before,self.snapshot())
        self.adapter._audit=Audit()
        with self.transaction() as c:
            c.execute("create trigger fail_second before update on sqag_quote_api_callers begin select raise(abort,'synthetic-private-canary'); end")
        with self.transaction() as c:
            with self.assertRaises(registry.RegistryError): self.reserve(c,ctx,"create")
        self.assertEqual(before,self.snapshot())

    def test_each_counter_cap_and_revision_ceiling_prevents_overflow_without_partial_writes(self):
        # (stored column, cap, operations charged by it, refusal code, retry after at the bucket start)
        ctx=self.ctx()
        cases=(("create_minute_count",15,("create",),"RATE_LIMITED",60),
               ("create_day_count",100,("create","draft"),"QUOTA_EXCEEDED",86400),
               ("poll_minute_count",120,sorted(registry.READ_OPERATIONS),"RATE_LIMITED",60))
        for column,cap,ops,code,retry in cases:
            table="sqag_quote_api_tenants" if column.startswith("create") else "sqag_quote_api_callers"
            for op in ops:
                for n in (cap-1,cap,cap+1):
                    with self.subTest(column=column,operation=op,n=n):
                        self.now=86400
                        with self.transaction() as c:
                            c.execute("update sqag_quote_api_tenants set create_minute_start=86400,create_day_start=86400,create_minute_count=0,create_day_count=0")
                            c.execute("update sqag_quote_api_callers set poll_minute_start=86400,poll_minute_count=0")
                            if n>cap:
                                with self.assertRaises(sqlite3.IntegrityError): c.execute("update "+table+" set "+column+"=?",(n,))
                                continue
                            c.execute("update "+table+" set "+column+"=?",(n,))
                        before=self.snapshot()
                        with self.transaction() as c:
                            if n<cap: self.reserve(c,ctx,op)
                            else: self.limited(c,ctx,op,code,retry)
                        after=self.snapshot()
                        if n==cap: self.assertEqual(before,after)
                        else: self.assertEqual(len(after[2]),len(before[2])+1)
        for n in (1,2,3):
            self.set_jobs(n)
            for op in sorted(registry.JOB_OPERATIONS):
                with self.subTest(active_jobs=n,operation=op), self.transaction() as c:
                    if n<2: self.reserve(c,ctx,op)
                    else: self.limited(c,ctx,op,"QUOTA_EXCEEDED",registry.ACTIVE_JOB_RETRY_SECONDS)
        self.set_jobs(0)
        for table in ("sqag_quote_api_tenants","sqag_quote_api_callers"):
            with self.transaction() as c: c.execute("update "+table+" set counter_revision=?",(registry.MAX_REVISION,))
            before=self.snapshot()
            with self.transaction() as c:
                with self.assertRaises(registry.RegistryError): self.reserve(c,ctx,"create")
            self.assertEqual(before,self.snapshot())

    def test_each_operation_charges_only_its_own_buckets(self):
        # Creates: minute and day. Redrafts: the day (they rerun the paid analysis). Price and export:
        # the active-job cap only. Every read: the caller's read bucket. No operation touches active_jobs.
        ctx=self.ctx(); self.now=86400
        expected={"create":(1,1,0),"draft":(0,1,0),"price":(0,0,0),"export":(0,0,0),
                  "poll":(0,0,1),"basis":(0,0,1),"result":(0,0,1),"artifact":(0,0,1)}
        for op,counts in expected.items():
            with self.subTest(operation=op):
                with self.transaction() as c:
                    c.execute("update sqag_quote_api_tenants set create_minute_start=86400,create_day_start=86400,create_minute_count=0,create_day_count=0")
                    c.execute("update sqag_quote_api_callers set poll_minute_start=86400,poll_minute_count=0")
                with self.transaction() as c: self.reserve(c,ctx,op)
                with self.transaction() as c:
                    row=c.execute("select t.create_minute_count,t.create_day_count,c.poll_minute_count,t.active_jobs "
                                  "from sqag_quote_api_tenants t join sqag_quote_api_callers c using (tenant_id)").fetchone()
                    self.assertEqual(tuple(row),(*counts,0))
                    self.assertEqual(tuple(c.execute("select operation,state from fixture_audit order by rowid desc").fetchone()),
                                     (op,"charged"))

    def test_retry_after_counts_down_to_the_next_bucket_by_the_registry_clock(self):
        ctx=self.ctx()
        for offset,minute_retry,day_retry in ((0,60,86400),(1,59,86399),(59,1,86341)):
            self.now=86400+offset
            with self.subTest(offset=offset):
                with self.transaction() as c:
                    c.execute("update sqag_quote_api_tenants set create_minute_start=86400,create_day_start=86400,create_minute_count=15,create_day_count=0")
                    c.execute("update sqag_quote_api_callers set poll_minute_start=86400,poll_minute_count=120")
                with self.transaction() as c: self.limited(c,ctx,"create","RATE_LIMITED",minute_retry)
                with self.transaction() as c: self.limited(c,ctx,"poll","RATE_LIMITED",minute_retry)
                with self.transaction() as c:
                    c.execute("update sqag_quote_api_tenants set create_minute_count=0,create_day_count=100")
                with self.transaction() as c: self.limited(c,ctx,"draft","QUOTA_EXCEEDED",day_retry)
        # The next minute is a fresh bucket.
        self.now=86460
        with self.transaction() as c:
            c.execute("update sqag_quote_api_tenants set create_minute_count=15,create_day_count=0")
        with self.transaction() as c: self.reserve(c,ctx,"create"); self.reserve(c,ctx,"poll")

    def test_longest_wait_wins_when_several_caps_are_reached(self):
        ctx=self.ctx(); self.now=86400+30
        with self.transaction() as c:
            c.execute("update sqag_quote_api_tenants set create_minute_start=86400,create_day_start=86400,create_minute_count=15,create_day_count=100")
        self.set_jobs(2)
        with self.transaction() as c: self.limited(c,ctx,"create","QUOTA_EXCEEDED",86400-30)
        with self.transaction() as c: c.execute("update sqag_quote_api_tenants set create_day_count=0")
        with self.transaction() as c: self.limited(c,ctx,"create","QUOTA_EXCEEDED",registry.ACTIVE_JOB_RETRY_SECONDS)
        self.set_jobs(0)
        with self.transaction() as c: self.limited(c,ctx,"create","RATE_LIMITED",30)

    def test_lost_authority_is_denied_before_any_cap_and_a_cap_is_never_denial(self):
        ctx=self.ctx(); self.now=86400; self.set_jobs(2)
        with self.transaction() as c:
            c.execute("update sqag_quote_api_tenants set create_minute_start=86400,create_day_start=86400,create_minute_count=15,create_day_count=100")
            c.execute("update sqag_quote_api_callers set poll_minute_start=86400,poll_minute_count=120")
        for op in sorted(registry.JOB_OPERATIONS|registry.READ_OPERATIONS):
            with self.subTest(operation=op), self.transaction() as c:
                with self.assertRaises(registry.RegistryLimited): self.reserve(c,ctx,op)
        for table in ("sqag_quote_api_tenants","sqag_quote_api_callers"):
            with self.transaction() as c: c.execute("update "+table+" set state='revoked',revoked_at=120")
            before=self.snapshot()
            for op in sorted(registry.JOB_OPERATIONS|registry.READ_OPERATIONS):
                with self.subTest(table=table,operation=op), self.transaction() as c:
                    with self.assertRaises(registry.RegistryDenied): self.reserve(c,ctx,op)
            self.assertEqual(before,self.snapshot())
            with self.transaction() as c: c.execute("update "+table+" set state='active',revoked_at=null")

    def test_check_only_refuses_at_a_cap_and_never_writes(self):
        ctx=self.ctx(); self.now=86400
        before=self.snapshot()
        with self.transaction() as c: self.reserve(c,ctx,"create",check_only=True)
        self.assertEqual(before,self.snapshot())
        self.set_jobs(2)
        with self.transaction() as c: self.limited(c,ctx,"create","QUOTA_EXCEEDED",60,check_only=True)
        self.assertEqual(before,self.snapshot())
        self.adapter._audit=None
        self.set_jobs(0)
        with self.transaction() as c:
            with self.assertRaises(registry.RegistryError): self.reserve(c,ctx,"create",check_only=True)

    def test_active_job_count_is_required_for_job_operations_only_and_its_failure_is_a_fault(self):
        ctx=self.ctx(); before=self.snapshot()
        for op,options in (("create",{"active_jobs":None}),("poll",{"active_jobs":active_jobs}),
                           ("create",{"active_jobs":lambda c: -1}),("create",{"active_jobs":lambda c: True}),
                           ("create",{"active_jobs":lambda c: c.execute("select * from missing_table")}),
                           ("create",{"check_only":1})):
            with self.subTest(operation=op,options=options), self.transaction() as c:
                with self.assertRaisesRegex(registry.RegistryError,'^Quote registry unavailable$') as caught:
                    self.reserve(c,ctx,op,**options)
                self.assertNotIsInstance(caught.exception,registry.RegistryDenied)
        self.assertEqual(before,self.snapshot())

    def test_utc_rollover_resets_only_elapsed_buckets_and_never_active_jobs(self):
        ctx=self.ctx(); self.set_jobs(1)
        with self.transaction() as c:
            c.execute("update sqag_quote_api_tenants set create_minute_start=86340,create_day_start=0,create_minute_count=15,create_day_count=100")
        self.now=86400
        with self.transaction() as c: self.reserve(c,ctx,"create")
        row=self.snapshot()[0][0]
        self.assertEqual(row[8:13],(86400,1,86400,1,0))
        self.set_jobs(2)
        self.now=86400+86400  # A new UTC day does not free an active job's slot.
        with self.transaction() as c: self.limited(c,ctx,"create","QUOTA_EXCEEDED",60)
        self.now=86399; before=self.snapshot()
        with self.transaction() as c:
            with self.assertRaises(registry.RegistryError): self.reserve(c,ctx,"create")
        self.assertEqual(before,self.snapshot())

    def test_immutable_bindings_fk_verifier_and_unique_ids_prevent_authority_reassignment(self):
        for table,columns in (("sqag_quote_api_tenants",("tenant_id","workspace_id")),
                              ("sqag_quote_api_callers",("tenant_id","caller_id","owner_subject","credential_id"))):
            for column in columns:
                before=self.snapshot()
                with self.transaction() as c:
                    with self.assertRaises(sqlite3.IntegrityError): c.execute("update "+table+" set "+column+"="+column)
                self.assertEqual(before,self.snapshot())
        for size in (31,32,33):
            with self.transaction() as c:
                if size==32: c.execute("update sqag_quote_api_callers set verifier=?",(bytes(size),))
                else:
                    with self.assertRaises(sqlite3.IntegrityError): c.execute("update sqag_quote_api_callers set verifier=?",(bytes(size),))
        with self.transaction() as c:
            for changes in (("foreign","other",SUBJECT,CID), ("tenant.test","other",SUBJECT,"C"*21+"A"),
                            ("tenant.test","other","service:"+"C"*21+"A",CID)):
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute("insert into sqag_quote_api_callers (tenant_id,caller_id,owner_subject,credential_id,verifier,created_at,expires_at) values (?,?,?,?,?,0,200000)",(*changes,VERIFIER))
        for column,value in (("operations_mask",256),("credential_revision",0),("credential_revision",registry.MAX_REVISION+1),
                             ("poll_minute_count",1.5),("poll_minute_start",61),("expires_at",0),("credential_id","x")):
            with self.transaction() as c:
                with self.assertRaises(sqlite3.IntegrityError): c.execute("update sqag_quote_api_callers set "+column+"=?",(value,))

    def test_malformed_policy_and_storage_failures_do_not_leak_canaries_or_gain_default_policy(self):
        for text in ('{}','[]',POLICY.replace('"version": 1','"version": 1, "version": 1'),
                     POLICY.replace('"0.09"','NaN'),POLICY.replace('"0.09"','"1e-2"'),
                     POLICY.replace('"profile_test"','null',1),POLICY.replace('"version": 1','"version": true')):
            with self.transaction() as c: c.execute("update sqag_quote_api_tenants set policy_json=?",(text,))
            before=self.snapshot()
            with self.assertRaisesRegex(registry.RegistryError,'^Quote registry unavailable$'): self.adapter.lookup(CID)
            self.assertEqual(before,self.snapshot())
        def broken(): raise RuntimeError('synthetic-verifier-policy-canary')
        adapter=registry.PostgresCredentialRegistry(connection_factory=broken)
        with self.assertRaisesRegex(registry.RegistryError,'^Quote registry unavailable$'): adapter.lookup(CID)

    def test_production_event_sink_records_each_charge_with_registry_ids_and_rolls_back_with_it(self):
        # #306 E4-S1 (S1-8): ServiceEvents is the registry's audit sink. A charge stages one
        # quota.charged event with tenant and caller ids in the same transaction; a failed event
        # insert rolls the charge back; a refusal or a cap stages nothing.
        from webapp.quote_service import SQLiteDialect
        from webapp.quote_service_spend import ServiceEvents
        with self.transaction() as c:
            c.executescript((ROOT / "migrations/018_quote_api_service_custody.sql").read_text(encoding="utf-8"))

        def events():
            with self.transaction() as c:
                return [tuple(r) for r in c.execute(
                    "select kind, outcome, workspace_id, tenant_id, caller_id, request_id, job_id, attempt_ordinal, "
                    "operation from sqag_quote_api_events order by operation").fetchall()]

        self.adapter._audit = ServiceEvents(dialect=SQLiteDialect(), clock=lambda: self.now)
        ctx = self.ctx()
        with self.transaction() as c:
            self.reserve(c, ctx, "create")
            self.reserve(c, ctx, "poll")
        self.assertEqual(events(), [
            ("quota.charged", "charged", "workspace_test", "tenant.test", "caller.test", None, None, None, op)
            for op in ("create", "poll")])
        before = self.snapshot()
        with self.transaction() as c:
            c.execute("create trigger fail_event before insert on sqag_quote_api_events "
                      "begin select raise(abort,'synthetic-private-canary'); end")
        with self.transaction() as c:
            with self.assertRaisesRegex(registry.RegistryError, "^Quote registry unavailable$"):
                self.reserve(c, ctx, "create")
        self.assertEqual((self.snapshot(), len(events())), (before, 2))
        with self.transaction() as c:
            c.execute("drop trigger fail_event")
        self.set_jobs(registry.ACTIVE_JOBS_PER_TENANT)
        with self.transaction() as c:
            self.limited(c, ctx, "create", "QUOTA_EXCEEDED", registry.ACTIVE_JOB_RETRY_SECONDS)
        with self.transaction() as c:
            c.execute("update sqag_quote_api_callers set state='revoked', revoked_at=1")
        with self.transaction() as c:
            with self.assertRaises(registry.RegistryDenied):
                self.reserve(c, ctx, "poll")
        # Tenant counters untouched by the cap and the denial; no event for either.
        self.assertEqual((self.snapshot()[0], len(events())), (before[0], 2))

    def test_missing_audit_sink_cannot_report_success(self):
        self.adapter._audit=None; before=self.snapshot(); ctx=self.ctx()
        with self.transaction() as c:
            with self.assertRaisesRegex(registry.RegistryError,'^Quote registry unavailable$'): self.reserve(c,ctx,"create")
            with self.assertRaisesRegex(registry.RegistryError,'^Quote registry unavailable$'): self.reserve(c,ctx,"poll")
        self.assertEqual(before,self.snapshot())

    def test_lookup_and_revalidation_are_read_only_and_context_contains_no_verifier_or_policy(self):
        before=self.snapshot(); ctx=self.ctx()
        with self.transaction() as c: self.adapter.revalidate(c,ctx,"create")
        self.assertEqual(before,self.snapshot())
        self.assertNotIn('verifier',repr(ctx)); self.assertNotIn(POLICY,repr(ctx))
        self.assertIsNone(self.adapter.lookup("C"*21+"A"))


class RegistrySourceControls(unittest.TestCase):
    def test_fixture_if_not_exists_cannot_hide_changed_column_default(self):
        changed=SQLITE_SOURCE.read_text(encoding='utf-8').replace("default 'disabled'","default 'active'",1)
        with contextlib.closing(sqlite3.connect(':memory:')) as c:
            c.executescript(changed)
            c.executescript(SQLITE_SOURCE.read_text(encoding='utf-8'))
            with self.assertRaises(AssertionError): assert_fixture_schema(self,c)

    def test_manifest_addition_does_not_move_011_index_or_seed_authority(self):
        from webapp import postgres_migrations as m
        self.assertEqual(m.MIGRATION_OBJECTS[9].indexes[0].name,"sqag_quote_ai_spend_session_idx")
        admission = next(item for item in m.MIGRATION_OBJECTS if item.migration_id == "012_quote_api_admission_postgres.sql")
        self.assertEqual({x.migration_id: x.sequence_no for x in m.migration_manifest(ROOT/'migrations')}[admission.migration_id],11)
        pg=(ROOT/'migrations/012_quote_api_admission_postgres.sql').read_text()
        self.assertEqual(len(m._split_sql_statements(pg)),21)
        self.assertEqual(len(admission.tables),2)
        self.assertEqual(len(admission.indexes),3)
        self.assertEqual(len(admission.triggers),2)
        self.assertEqual({spec.name for spec in admission.routines},
                         {"sqag_quote_api_admission_lookup", "sqag_quote_api_reject_binding_change"})
        self.assertNotIn("sqag_reject_immutable_change", pg)
        self.assertNotRegex(pg.lower(),r'\b(?:insert|delete|truncate|drop)\s+(?:into|from|table)')

    def test_startup_flags_off_cannot_connect_or_auto_apply_registry(self):
        source=(ROOT/'webapp/server.py').read_text()
        self.assertNotIn('012_quote_api_admission.sql',source)
        self.assertNotIn('PostgresCredentialRegistry(',source)
        self.assertNotIn('SQLiteCredentialRegistry(',source)
        a=QuoteApiAdmission(registry=mock.Mock())
        with self.assertRaises(AdmissionError):
            a.admit(operation='create',headers=mock.Mock(),service_enabled=False,staff_enabled=False,
                reference='test',singleton_header=mock.Mock(),rate_limited=mock.Mock(),
                staff_context=mock.Mock(),staff_mutation_guard=mock.Mock())
        a._registry.lookup.assert_not_called()

    def test_wrong_postgres_session_cannot_issue_registry_sql(self):
        roles={}
        class Cursor:
            def fetchone(self): return roles
        class Connection:
            def __init__(self): self.calls=[]
            def execute(self,sql,*args): self.calls.append(sql); return Cursor()
        @contextlib.contextmanager
        def factory(): yield c
        adapter=registry.PostgresCredentialRegistry(connection_factory=factory)
        for session,active in ((role,role) for role in ('sqag_migrator','sqag_maintenance','PUBLIC','provider','bootstrap')):
            roles.update(session_role=session,active_role=active); c=Connection()
            with self.assertRaises(registry.RegistryError): adapter.lookup(CID)
            self.assertEqual(c.calls,['select session_user as session_role, current_user as active_role'])
        roles.update(session_role='sqag_migrator',active_role='sqag_runtime'); c=Connection()
        with self.assertRaises(registry.RegistryError): adapter.lookup(CID)
        self.assertEqual(len(c.calls),1)

    def test_postgres_lookup_projection_identity_and_snapshot_fail_closed_without_logging_verifier(self):
        class Cursor:
            def __init__(self,rows): self.rows=rows
            def fetchone(self): return self.rows[0]
            def fetchall(self): return self.rows
        rows=[]; grants=[]; isolation='read committed'; calls=[]
        class Connection:
            def execute(self,sql,params=()):
                calls.append(sql)
                if 'session_user' in sql: return Cursor([dict(session_role='sqag_runtime',active_role='sqag_runtime')])
                if 'transaction_isolation' in sql: return Cursor([dict(transaction_isolation=isolation)])
                if 'sqag_quote_api_caller_grants' in sql: return Cursor(grants)
                return Cursor(rows)
        @contextlib.contextmanager
        def factory(): yield Connection()
        adapter=registry.PostgresCredentialRegistry(connection_factory=factory)
        self.assertIsNone(adapter.lookup(CID))
        good=dict(zip(registry.LOOKUP_COLUMNS,(CID,memoryview(VERIFIER),'tenant.test','workspace_test',
            'caller.test',SUBJECT,1,1,1,255,200000,'active','active',POLICY)))
        rows[:]=[good]; record=adapter.lookup(CID)
        self.assertIs(type(record.verifier),bytes)
        for change in ({'verifier':b'private-canary'}, {'credential_revision':True},
                       {'credential_id':'C'*21+'A'}, {'policy_json':'private-canary'}, {'unexpected':'private-canary'}):
            rows[:]=[{**good,**change}]
            with self.assertRaisesRegex(registry.RegistryError,'^Quote registry unavailable$'): adapter.lookup(CID)
        rows[:]=[good,good]
        with self.assertRaises(registry.RegistryError): adapter.lookup(CID)
        # Named scopes and caller policy from a grant row (migration 014); a grant beside a stored
        # mask, an unknown scope or policy, or two grant rows fail closed.
        rows[:]=[{**good,'operations_mask':0}]; grants[:]=[dict(scopes='quote.read',caller_policy='straight_through')]
        record=adapter.lookup(CID)
        self.assertEqual((record.operations,record.caller_policy),
                         (registry.CATALOGUE.names(scope='quote.read'),'straight_through'))
        for bad_rows,bad_grants in (([good],[dict(scopes='quote.read',caller_policy='straight_through')]),
                                    ([{**good,'operations_mask':0}],[dict(scopes='quote.admin',caller_policy='confirm_first')]),
                                    ([{**good,'operations_mask':0}],[dict(scopes='quote.write quote.read',caller_policy='confirm_first')]),
                                    ([{**good,'operations_mask':0}],[dict(scopes='quote.read',caller_policy='skip_checks')]),
                                    ([{**good,'operations_mask':0}],[dict(scopes='quote.read',caller_policy='confirm_first')]*2)):
            rows[:]=bad_rows; grants[:]=bad_grants
            with self.subTest(grants=bad_grants), self.assertRaises(registry.RegistryError): adapter.lookup(CID)
        grants[:]=[]
        rows[:]=[good]; isolation='repeatable read'; calls.clear()
        with self.assertRaises(registry.RegistryError): adapter.lookup(CID)
        self.assertEqual(len(calls),2)


if __name__ == '__main__':
    unittest.main()
