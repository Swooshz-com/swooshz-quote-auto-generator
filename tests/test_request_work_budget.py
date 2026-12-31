"""Request budget: database work per HTTP route and job stage (#429).

Drives the real routes on the shared publication fixture (SQLite always, the disposable
PostgreSQL-17 service when CI provides it) and counts, per request: physical database
connections, connections still open when it ends, schema checks, application statements
(transaction control, pragmas and catalogue reads left out), transaction ends and object
reads. It also keeps every question with its values, to name the ones sent twice, the bytes the
database handed over, the questions about the schema and how many files were read at one time.
A transaction end is a commit or rollback that closes an open transaction: one round
trip on PostgreSQL, where RequestWork's rollback on return replaces a close that did not wait.
On PostgreSQL it is read from the connection's real state, with the one that ends a new
connection's role check; on SQLite it is modelled the same way (any statement since the last end
opens one, except a read-only block's and a question about the schema). Connections, schema
checks, object reads and statements are asserted exactly on both engines; transaction ends
exactly on SQLite and as a limit on PostgreSQL. The modelled time at the copy-of-live latencies (connect 65 ms plus the
role query, statement or transaction end 23 ms, object read 210 ms) and the wall time are
printed, never asserted.
"""
from __future__ import annotations

import collections
import contextlib
import copy
import http.client
import json
import re
import sqlite3
import threading
import time
import unittest
from unittest import mock

from tests import quote_steps_support
from tests import test_runtime_privilege_contract as runtime
from tests.publication_storage_support import PublicationStorageCases, s

CONNECT_SECONDS, STATEMENT_SECONDS, OBJECT_SECONDS = 0.065, 0.023, 0.21
SKIPPED_STATEMENTS = ("pragma", "begin", "commit", "rollback", "savepoint", "release", "--")
SCHEMA_QUESTION = re.compile(r"\b(?:from|join) (?:pg_catalog\.|information_schema\.|sqlite_(?:temp_)?master\b)")


def publication_fixture(database_url):
    """The publication fixture alone; its own journeys run in their modules, not from here."""

    class Publication(PublicationStorageCases, unittest.TestCase):
        pass

    fixture = Publication("reopen")
    fixture.database_url = database_url
    return fixture


class Meter:
    """Counts the database and object work of each request through the real openers."""

    def __init__(self, backend, stack: contextlib.ExitStack) -> None:
        self.lock = threading.Lock()
        self.read_only = threading.local()
        self.file_seconds = 0.0  # how long a stored file's read is held, so that reads made side by side overlap
        self.reset()
        real_sqlite, real_postgres = s.sqlite_storage_connection, s.postgres_storage_connection
        meter = self

        class MeteredCursor(sqlite3.Cursor):
            """A real sqlite3.Cursor that reports the bytes of the stored rows it hands over."""

            def execute(self, sql, params=()):
                low = " ".join(sql.split()).lower()
                self.stored_rows = not low.startswith("pragma") and not SCHEMA_QUESTION.search(low)
                return super().execute(sql, params)

            def fetchall(self):
                rows = super().fetchall()
                return [meter.row(row) for row in rows] if self.stored_rows else rows

            def fetchone(self):
                row = super().fetchone()
                return meter.row(row) if self.stored_rows else row

        class MeteredSqlite(sqlite3.Connection):
            """A real sqlite3.Connection that reports commits and rollbacks closing a transaction."""

            def execute(self, sql, params=()):
                return self.cursor(MeteredCursor).execute(sql, params)

            dirty = False

            def commit(self):
                meter.transaction_end(self)
                return super().commit()

            def rollback(self):
                meter.transaction_end(self)
                return super().rollback()

            def close(self):
                self.dirty = False
                return super().close()

        MeteredSqlite.__module__ = "sqlite3"  # the forensic store picks its dialect by class module
        real_connect = sqlite3.connect

        @contextlib.contextmanager
        def sqlite_counted(url):
            with real_sqlite(url) as connection:
                meter.add("opened")
                connection.set_trace_callback(lambda sql, c=connection: meter.statement(sql, c))
                try:
                    yield connection
                finally:
                    connection.set_trace_callback(None)
                    meter.add("closed")

        @contextlib.contextmanager
        def postgres_counted(url, **kwargs):
            with real_postgres(url, **kwargs) as connection:
                meter.add("opened")
                execute = connection.execute

                def counted(sql, params=()):
                    meter.statement(sql, params=params)
                    return execute(sql, params)
                connection.execute = counted
                for name in ("commit", "rollback"):
                    def ended(_end=getattr(connection, name)):
                        if connection.in_transaction:
                            meter.add("transaction_ends")
                        return _end()
                    setattr(connection, name, ended)
                try:
                    yield connection
                finally:
                    meter.add("closed")

        real_check = s.DatabaseSqagStorage._check_schema

        def schema_counted(storage, *args, **kwargs):
            meter.add("schema_checks")
            return real_check(storage, *args, **kwargs)

        retrieve = backend.retrieve_artifact

        def retrieve_counted(*args, **kwargs):
            meter.add("object_reads")
            with meter.reading_a_file():
                return retrieve(*args, **kwargs)

        read_only = s.ReadOnlyConnection.execute

        def read_only_counted(connection, sql, params=()):
            meter.read_only.active = True
            try:
                return read_only(connection, sql, params)
            finally:
                meter.read_only.active = False

        stack.enter_context(mock.patch.object(sqlite3, "connect",
                                              lambda *args, **kwargs: real_connect(*args, **{**kwargs, "factory": MeteredSqlite})))
        stack.enter_context(mock.patch.object(s, "sqlite_storage_connection", sqlite_counted))
        stack.enter_context(mock.patch.object(s, "postgres_storage_connection", postgres_counted))
        stack.enter_context(mock.patch.object(s.DatabaseSqagStorage, "_check_schema", schema_counted))
        stack.enter_context(mock.patch.object(backend, "retrieve_artifact", retrieve_counted))
        stack.enter_context(mock.patch.object(s.ReadOnlyConnection, "execute", read_only_counted))

    def reset(self) -> None:
        with self.lock:
            self.questions: list[str] = []
            self.schema_questions = 0
            self.bytes_read = 0
            self.files_now = self.files_at_once = 0
            self.counts = {"opened": 0, "closed": 0, "schema_checks": 0, "statements": 0, "transaction_ends": 0,
                           "object_reads": 0}

    def add(self, name: str) -> None:
        with self.lock:
            self.counts[name] += 1

    def transaction_end(self, connection) -> None:
        if connection.dirty:
            connection.dirty = False
            self.add("transaction_ends")

    def statement(self, sql, connection=None, params=()) -> None:
        text = " ".join(str(sql).split())
        low = text.lower()
        about_schema = bool(SCHEMA_QUESTION.search(low))
        if (connection is not None and not low.startswith(("pragma", "commit", "rollback", "release"))
                and not about_schema and not getattr(self.read_only, "active", False)):
            connection.dirty = True
        if low.startswith(SKIPPED_STATEMENTS):
            return
        with self.lock:
            if about_schema:
                self.schema_questions += 1
                return
            self.counts["statements"] += 1
            self.questions.append(f"{text} {params!r}")

    def row(self, row):
        if row is not None:
            with self.lock:
                self.bytes_read += sum(len(value.encode("utf-8")) if isinstance(value, str) else len(value)
                                       if isinstance(value, bytes) else 8 for value in tuple(row))
        return row

    @contextlib.contextmanager
    def reading_a_file(self):
        with self.lock:
            self.files_now += 1
            self.files_at_once = max(self.files_at_once, self.files_now)
        try:
            time.sleep(self.file_seconds)
            yield
        finally:
            with self.lock:
                self.files_now -= 1

    def repeated(self) -> list[str]:
        """Every question sent more than once with the same values."""
        return [question for question, count in collections.Counter(self.questions).items() if count > 1]

    def settled(self) -> dict[str, int]:
        """The request's scope closes after its answer is sent; wait for that, then read."""
        deadline = time.monotonic() + 10
        while True:
            with self.lock:
                counts = dict(self.counts)
            if counts["opened"] == counts["closed"] or time.monotonic() > deadline:
                return counts
            time.sleep(0.01)


class RouteBudget:
    """Each row: what the request does, its status and its exact counts."""

    database_url = None

    # name: (status, connections, schema checks, statements, transaction ends on SQLite, object reads)
    # The numbers in the notes below are from before the list, a quote and each proof were read once (#429). Those
    # counts had one catalogue read of each schema check in them on SQLite, left out since, and an end for every read:
    # the list of 3 exported quotes was 49 statements and 39 ends, a reopened quote 18 and 16, a save 17 and 13.
    # Since #167 row 12 no finished file is checked against the price list or the company profile of now. That took one
    # statement off every list, reopened quote, download and job poll, and four statements, a second connection and an
    # object read (the profile's layout file) off every save.
    EXPECTED = {
        "list signed out": (401, 0, 0, 0, 0, 0),
        "profiles": (200, 1, 2, 2, 1, 0),
        # The same work for 2 exported quotes and for 3. One quote's text is new in each of them; a list with nothing
        # new asks one question less (tests.test_stored_quote_reads has every size and a restart).
        "list, 2 exported and 1 draft": (200, 1, 2, 6, 0, 2),
        "list, 3 exported and 1 draft": (200, 1, 2, 6, 0, 3),
        "reopen exported quote": (200, 1, 2, 6, 0, 1),
        "download xlsx": (200, 1, 3, 13, 1, 1),
        "download pdf": (200, 1, 3, 13, 1, 1),
        "view pdf": (200, 1, 3, 13, 1, 1),
        "download with a wrong publication binding": (404, 1, 2, 1, 0, 0),
        "save draft": (200, 1, 3, 12, 2, 0),
        "confirm on a stale draft version": (409, 1, 2, 2, 0, 0),
        # The price list is read once for a whole step (#429): once for a price check (20 statements before), and for a
        # start once before its run record and once after (33 before).
        "normalize line items": (200, 1, 2, 2, 0, 0),
        "start Excel and PDF job": (202, 1, 3, 29, 2, 1),
        # Once for its checks and once under the quote's lock, the copy that decides (36 before).
        "pick a price": (200, 1, 2, 7, 1, 0),
        # 114 statements, was 113: since #435 the worker reads the pricing ledger record of any named
        # quote before a file is built, so a quote the user may not edit is refused first.
        # 116 statements and 60 ends, was 114 and 58 before #167 S7a: every quote uses a template, so the
        # workspace default is read once (S7a), and since S7b the quote's company pricing reference's tag is
        # read once from its live row (one statement, one end).
        # 117 statements and 61 ends, was 116 and 60 before #334 R2: the brief reads the pricing reference
        # once more when a row with no catalogue grant still names a keyword (this fixture's row does), to
        # clear one the reference cannot resolve (PR 516 G2 L1). Briefs without such a row read nothing more.
        # 123 statements and 62 ends, was 117 and 61 before #209 row 6: the worker admits its run on the saved quote
        # in one new transaction (draft version check, admission upsert and read back), and staging and promotion
        # read the admission inside the transactions they already run. One statement and one end more since #445 row 25:
        # the request's rows are kept once it has passed every check, not with the run's first record.
        # 96 statements, was 118: the checks, the rows and the catalogue file come from one reading of the price list (#429);
        # publishing looks once more whether that list is still the one the files were made with.
        "job worker, both stages": (None, 3, 5, 96, 8, 4),
        "job poll": (200, 1, 2, 5, 0, 1),
        # A tick or X (#429) sends a few hundred bytes, not the whole quote; the server reads the saved draft under the
        # version check and saves it as "save draft" does, with the same database work.
        "save tick or X lines": (200, 1, 3, 12, 2, 0),
        "list that fails after reading": (500, 1, 2, 6, 0, 4),
        # An admin changed the pricing reference of 3 exported quotes: their files stay as issued (#167 row 12), and the list
        # costs what it cost before the change.
        "list, 3 exported and 2 drafts, reference changed": (200, 1, 2, 6, 0, 3),
        # The staff release notes come from a repository file (#198): no database or object read.
        "what's new": (200, 0, 0, 0, 0, 0),
    }
    # Routes that only read: no question is asked twice with the same values, and on PostgreSQL nothing but a new
    # connection's role check, and what SQLite counts, needs a transaction end.
    READ_ONCE = ("profiles", "list, 2 exported and 1 draft", "list, 3 exported and 1 draft", "reopen exported quote", "job poll",
                 "list, 3 exported and 2 drafts, reference changed")
    # On PostgreSQL: the columns of every table once per request, and the forensic objects' three catalogue reads for
    # a request that writes a usage row. It was one of each per check: 6 for a save.
    SCHEMA_QUESTIONS = {"list, 3 exported and 1 draft": 1, "reopen exported quote": 1, "job poll": 1, "download pdf": 4,
                        "save draft": 4, "save tick or X lines": 4}

    def setUp(self):
        self.observed: dict[str, tuple] = {}
        self.repeated: dict[str, list[str]] = {}
        self.schema_questions: dict[str, int] = {}

    def call(self, fixture, method, path, body=None, *, auth=True, headers=None):
        headers = dict(headers or {})
        if auth:
            headers["Cookie"] = f"{s.SESSION_COOKIE_NAME}={s.signed_cookie_value(fixture.auth)}"
        if body is not None:
            headers.update({"Content-Type": "application/json", "Origin": fixture.runner.base_url,
                            s.configured_csrf_header_name(): s.csrf_token_for_cookie_header(headers.get("Cookie", ""))})
        host, port = fixture.runner.server.server_address[:2]
        connection = http.client.HTTPConnection(host, port, timeout=60)
        try:
            connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def measure(self, meter, name, action):
        meter.settled()
        meter.reset()
        started = time.perf_counter()
        status = action()
        wall = time.perf_counter() - started
        counts = meter.settled()
        modelled = (counts["opened"] * (CONNECT_SECONDS + STATEMENT_SECONDS) + counts["schema_checks"] * STATEMENT_SECONDS
                    + (counts["statements"] + counts["transaction_ends"]) * STATEMENT_SECONDS
                    + counts["object_reads"] * OBJECT_SECONDS)
        print(f"[request-work-budget] {self.engine_name:8} {name}: status {status} connections {counts['opened']} "
              f"left open {counts['opened'] - counts['closed']} schema checks {counts['schema_checks']} statements "
              f"{counts['statements']} transaction ends {counts['transaction_ends']} object reads {counts['object_reads']} "
              f"schema questions {meter.schema_questions} sent twice {len(meter.repeated())} bytes read {meter.bytes_read} | modelled {modelled:.2f}s wall {wall:.2f}s")
        self.repeated[name] = meter.repeated()
        self.schema_questions[name] = meter.schema_questions
        self.observed[name] = (status, counts["opened"], counts["schema_checks"], counts["statements"],
                               counts["transaction_ends"], counts["object_reads"], counts["opened"] - counts["closed"])
        return status

    def add_quote(self, fixture, suffix, *, exported):
        fixture.session_id = "quote-budget-" + suffix
        fixture.payload = copy.deepcopy(fixture.payload)
        fixture.payload["quote_session"]["session_id"] = fixture.session_id
        fixture.storage.create_or_update_quote_session(copy.deepcopy(fixture.payload))
        if exported:
            _, result, _ = fixture.attempt("budget-" + suffix)
            self.assertEqual(result["status"], "completed", result)
        return fixture.session_id, copy.deepcopy(fixture.payload)

    def test_route_budgets(self):
        fixture = publication_fixture(self.database_url)
        if self.database_url:
            fixture.database_url = self.database_url
        with fixture.case("memory"), contextlib.ExitStack() as stack:
            first, _ = self.add_quote(fixture, "a", exported=True)
            self.add_quote(fixture, "b", exported=True)
            draft, draft_payload = self.add_quote(fixture, "c", exported=False)
            meter = Meter(fixture.backend, stack)
            get = lambda path, **kw: lambda: self.call(fixture, "GET", path, **kw)[0]

            self.measure(meter, "list signed out", get("/api/quote-sessions", auth=False))
            self.measure(meter, "profiles", get("/api/profiles"))
            self.measure(meter, "what's new", get("/api/whats-new"))
            self.measure(meter, "list, 2 exported and 1 draft", get("/api/quote-sessions"))
            meter.settled()
            self.add_quote(fixture, "d", exported=True)
            self.measure(meter, "list, 3 exported and 1 draft", get("/api/quote-sessions"))

            reopened = {}

            def reopen():
                status, body = self.call(fixture, "GET", f"/api/quote-sessions/{first}")
                reopened.update(json.loads(body)["quote_session"])
                return status
            self.measure(meter, "reopen exported quote", reopen)
            exports = reopened["exports"]
            self.measure(meter, "download xlsx", get(exports["xlsx"]["url"]))
            self.measure(meter, "download pdf", get(exports["pdf"]["url"]))
            self.measure(meter, "view pdf", get(exports["pdf"]["view_url"]))
            wrong = exports["xlsx"]["url"].split("?publication=")[0] + "?publication=" + "0" * 64
            self.measure(meter, "download with a wrong publication binding", get(wrong))

            status, body = self.call(fixture, "GET", f"/api/quote-sessions/{draft}")
            self.assertEqual(status, 200, body)
            version = json.loads(body)["quote_session"]["draft_version"]
            save = {**copy.deepcopy(draft_payload), "expected_draft_version": version}
            self.measure(meter, "save draft", lambda: self.call(fixture, "POST", "/api/quote-sessions", save)[0])
            status, body = self.call(fixture, "GET", f"/api/quote-sessions/{draft}")
            version = json.loads(body)["quote_session"]["draft_version"]
            stale = {**copy.deepcopy(draft_payload), "expected_draft_version": "stale-draft-version",
                     "pricing_selections": [{"source_basis_line_id": "line-0", "catalog_item_id": "item-0", "expected_revision": 0}]}
            self.measure(meter, "confirm on a stale draft version",
                         lambda: self.call(fixture, "POST", "/api/quote-sessions/pricing-selections", stale)[0])
            normalize = {**copy.deepcopy(draft_payload), "expected_draft_version": version}
            self.measure(meter, "normalize line items",
                         lambda: self.call(fixture, "POST", "/api/line-items/normalize", normalize)[0])

            job_id = "job-budget-worker"
            fixture.outputs[job_id] = (b"PK-synthetic-budget-workbook", b"%PDF-1.4\n% Synthetic budget PDF\n%%EOF\n")
            dispatched = []
            real_worker = s.run_job_worker
            with mock.patch.object(s, "run_job_worker", side_effect=lambda *args: dispatched.append(args)):
                self.measure(meter, "start Excel and PDF job", lambda: self.call(
                    fixture, "POST", "/api/jobs", {"type": "generate_pdf", "payload": copy.deepcopy(draft_payload), "job_id": job_id})[0])
                deadline = time.monotonic() + 10
                while not dispatched and time.monotonic() < deadline:
                    time.sleep(0.01)
            self.assertEqual(len(dispatched), 1)
            open_at_generator = []
            generate = fixture.generator.side_effect

            def generator(command, **kwargs):
                with meter.lock:
                    open_at_generator.append(meter.counts["opened"] - meter.counts["closed"])
                return generate(command, **kwargs)
            fixture.generator.side_effect = generator
            self.measure(meter, "job worker, both stages", lambda: real_worker(*dispatched[0]))
            self.assertEqual(open_at_generator, [0], "a database connection stayed open while the generator ran")
            self.assertEqual(s.get_job(job_id, fixture.auth)["status"], "completed")
            self.measure(meter, "job poll", get(f"/api/jobs/{job_id}"))

            with mock.patch.object(s, "iso_timestamp_sort_value", side_effect=RuntimeError("synthetic failure")):
                self.measure(meter, "list that fails after reading", get("/api/quote-sessions"))

            # A tick or X sends only its lines (#429). The draft is first saved as a browser saves it: the logo
            # as a saved file, basis lines and their rows.
            lines = copy.deepcopy(draft_payload)
            draft_state = lines["quote_session"]["draft_state"]
            company = draft_state["quoteDetails"]["company"]
            company.pop("logo_data_url", None)
            company["logo_session_file_key"] = "logo-budget-synthetic"
            draft_state["quoteBasisSections"] = [{"id": "budget-floors", "title": "Floors", "lines": [
                {"id": "budget-carpet", "tag": "Include", "text": "Synthetic carpet across the booth floor"},
                {"id": "budget-sculpture", "tag": "Include", "text": "Synthetic kinetic sculpture for the corner"}]}]
            draft_state["lineItems"] = [
                {"source_basis_line_id": "budget-carpet", "description": "Synthetic carpet", "quantity": 36, "unit": "sqm"},
                {"source_basis_line_id": "budget-sculpture", "description": "Synthetic kinetic sculpture", "quantity": 1,
                 "unit": "nos", "unmatched_pricing_offer": "synthetic-budget-offer"}]
            status, body = self.call(fixture, "GET", f"/api/quote-sessions/{draft}")
            self.assertEqual(status, 200, body)
            current = json.loads(body)["quote_session"]["draft_version"]
            status, body = self.call(fixture, "POST", "/api/quote-sessions", {**lines, "expected_draft_version": current})
            self.assertEqual(status, 200, body)
            tick = {"session_id": draft, "expected_draft_version": json.loads(body)["quote_session"]["draft_version"],
                    "lines": [{"section_id": "budget-floors", "id": "budget-sculpture", "source_line_item_id": "", "tag": "Custom",
                               "custom_pricing": True, "custom_confirmed": True}],
                    "line_items": [{"source_basis_line_id": "budget-sculpture", "deferred_pricing": "synthetic-budget-offer",
                                    "unmatched_pricing_offer": "synthetic-budget-offer", "reincluded_catalog_selection": None}],
                    "draft": {"basisConfirmed": False, "outputRevision": 1}}
            self.measure(meter, "save tick or X lines",
                         lambda: self.call(fixture, "POST", "/api/quote-sessions/line-decisions", tick)[0])

            # A price picked in Output: the carpet line asks for the price list's first item.
            item = fixture.storage.pricing_reference_detail(lines["pricing_reference_id"], source="company")["items"][0]
            draft_state["quoteBasisSections"][0]["lines"][0].update(pricing_keyword=item["id"], text=item["description"], unit=item["unit_hint"], quantity=36)
            draft_state["lineItems"][0].update(section=item["section"], description=item["description"], unit=item["unit_hint"])
            status, body = self.call(fixture, "GET", f"/api/quote-sessions/{draft}")
            status, body = self.call(fixture, "POST", "/api/quote-sessions", {
                **lines, "expected_draft_version": json.loads(body)["quote_session"]["draft_version"]})
            self.assertEqual(status, 200, body)
            pick = {**copy.deepcopy(lines), "expected_draft_version": json.loads(body)["quote_session"]["draft_version"],
                    "line_items": draft_state["lineItems"], "quote_basis_sections": draft_state["quoteBasisSections"],
                    "pricing_selections": [{"source_basis_line_id": "budget-carpet", "catalog_item_id": item["id"], "expected_revision":
                                            json.loads(body)["quote_session"]["pricing_ledger"]["rows"].get("budget-carpet", 0)}]}
            picked = {}

            def pick_a_price():
                status, body = self.call(fixture, "POST", "/api/quote-sessions/pricing-selections", pick)
                picked.update(json.loads(body))
                return status
            self.measure(meter, "pick a price", pick_a_price)
            self.assertEqual([selection["status"] for selection in picked["selections"]], ["selected"], picked["selections"])

            selection = s.explicit_pricing_reference_selection(s.quote_session_authority_payload(fixture.storage._read_quote_session_metadata(first)[0]))
            reference = copy.deepcopy(fixture.storage.pricing_reference_detail(selection["id"], source=selection["source"]))
            for derived in ("digest_sha256", "source"):
                reference.pop(derived)
            reference["items"][0]["description"] += " changed"
            fixture.storage.save_pricing_reference(reference)
            meter.settled()
            listed = []

            def list_again():
                status, body = self.call(fixture, "GET", "/api/quote-sessions")
                listed.extend(json.loads(body)["quote_sessions"])
                return status
            self.measure(meter, "list, 3 exported and 2 drafts, reference changed", list_again)
            self.assertEqual(sorted((quote["status"]["quote_generated"], bool(quote["exports"]["xlsx"]["url"])) for quote in listed),
                             [(False, False)] * 2 + [(True, True)] * 3)

        for name, expected in self.EXPECTED.items():
            with self.subTest(route=name):
                status, connections, schema_checks, statements, transaction_ends, object_reads, left_open = self.observed[name]
                self.assertEqual(left_open, 0, "connections left open when the request ended")
                want_status, want_connections, want_schema, want_statements, want_ends, want_objects = expected
                self.assertEqual((status, connections, schema_checks, object_reads),
                                 (want_status if want_status is not None else status, want_connections, want_schema, want_objects))
                self.assert_statements(name, statements, transaction_ends, want_statements, want_ends)
                if name in self.READ_ONCE:
                    self.assertEqual(self.repeated[name], [], "a question was sent twice with the same values")
                if name in self.SCHEMA_QUESTIONS and self.engine_name == "postgres":
                    self.assertEqual(self.schema_questions[name], self.SCHEMA_QUESTIONS[name])

    def assert_statements(self, name, statements, transaction_ends, want_statements, want_ends):
        self.assertEqual((statements, transaction_ends), (want_statements, want_ends))

    # The quote service's feature steps (#306 D2b-2), called directly so only the cores' own work is
    # counted, not the service's request and job transactions. Status is the step outcome. Each step
    # runs in one RequestWork scope (without it: 21, 42 and 81 connections).
    # Draft: the staff draft guards and the analysis's own reads, the stage ended right before the
    # paid call (no connection open there), then a second connection for the drafted result; no
    # job, spend claim or forensic run. Price: the normalize route's chain without the
    # route's session reads, on one copy of the price list read at its start (1 statement against
    # 2). Export: the generate job's checks and render on the request's own copy of the price list,
    # one read of the live one, and no quote-session publication or forensic run (12 statements
    # against the worker's 95).
    SERVICE_EXPECTED = {
        "service draft step": ("ok", 2, 4, 4, 0, 0),
        "service price step": ("ok", 1, 2, 1, 0, 0),
        # The renderer reads the selected company pricing reference's current template tag once.
        "service export step": ("ok", 1, 2, 12, 2, 2),
    }

    def admin_opener(self):
        return None

    def test_service_step_budgets(self):
        with quote_steps_support.composed_world(self.database_url, self.admin_opener()) as world, \
                contextlib.ExitStack() as stack:
            meter = Meter(world.fixture.backend, stack)
            rid = world.create().request_id
            step = lambda call: lambda: call().status
            open_at_analysis = []
            analysis = world.provider.side_effect

            def provider(*args, **kwargs):
                with meter.lock:
                    open_at_analysis.append(meter.counts["opened"] - meter.counts["closed"])
                return analysis(*args, **kwargs)
            world.provider.side_effect = provider
            self.measure(meter, "service draft step", step(lambda: world.steps.draft(world.request(rid))))
            self.assertEqual(open_at_analysis, [0], "a database connection stayed open through the paid analysis")
            world.provider.side_effect = analysis
            world.runner.run_once()
            world.price(rid)
            world.runner.run_once()
            self.measure(meter, "service price step", step(lambda: world.steps.price(world.request(rid))))
            open_at_generator = []
            generate = world.fixture.generator.side_effect

            def generator(command, **kwargs):
                with meter.lock:
                    open_at_generator.append(meter.counts["opened"] - meter.counts["closed"])
                return generate(command, **kwargs)
            world.fixture.generator.side_effect = generator
            record = world.request(rid)
            self.measure(meter, "service export step",
                         step(lambda: world.steps.export(record, ("xlsx", "pdf"), record.tax_rate)))
            self.assertEqual(open_at_generator, [0], "a database connection stayed open while the generator ran")
        for name, expected in self.SERVICE_EXPECTED.items():
            with self.subTest(step=name):
                status, connections, schema_checks, statements, transaction_ends, object_reads, left_open = self.observed[name]
                self.assertEqual(left_open, 0, "connections left open when the step ended")
                want_status, want_connections, want_schema, want_statements, want_ends, want_objects = expected
                self.assertEqual((status, connections, schema_checks, object_reads),
                                 (want_status, want_connections, want_schema, want_objects))
                self.assert_statements(name, statements, transaction_ends, want_statements, want_ends)


class SqliteRequestWorkBudgetTest(RouteBudget, unittest.TestCase):
    engine_name = "sqlite"


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class PostgresRequestWorkBudgetTest(RouteBudget, unittest.TestCase):
    engine_name = "postgres"

    def assert_statements(self, name, statements, transaction_ends, want_statements, want_ends):
        # A new connection's role check ends one transaction more. Routes that write lock differently here.
        if name in self.READ_ONCE:
            self.assertEqual((statements, transaction_ends), (want_statements, want_ends + 1))

    @classmethod
    def setUpClass(cls):
        runtime.RuntimePrivilegeContractPostgresIntegrationTest.setUpClass()

    def setUp(self):
        super().setUp()
        self.runtime = runtime.RuntimePrivilegeContractPostgresIntegrationTest("runTest")
        self.addCleanup(self.runtime.doCleanups)
        self.runtime.setUp()
        self.database_url = runtime.safe_postgres_url("sqag_runtime", self.runtime.database_name)

    def admin_opener(self):
        return quote_steps_support.postgres_admin_opener(
            runtime.safe_postgres_url(self.runtime.bootstrap_role, self.runtime.database_name))


if __name__ == "__main__":
    unittest.main()
