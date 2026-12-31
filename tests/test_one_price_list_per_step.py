"""One step reads its price list once and answers as it did when every check read it again (#429).

Counts (`StepWorkTest`, and the builder's compiled copy) fail on the code before; so does a list edited right before a
run's rows are made, which failed the run, and one changed after a check or a pick had read it. The other tests are guards, the code before answered so: a price pick is judged by
the list there is once the quote is locked, refusals come in the same order, a copy a browser sends is never used, a run
keeps no copy in its record. Real routes, real stored rows, made-up data only.
"""
import contextlib
import copy
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from scripts import quote_template_preview
from tests import test_long_quotes as long_quotes
from tests import test_quote_line_decisions as line_decisions
from tests import test_runtime_privilege_contract as runtime
from tests.publication_storage_support import existing, s
from tests.test_provider_response_admission import synthetic_image
from tests.test_request_work_budget import Meter, RouteBudget, publication_fixture
from tests.test_stored_quote_reads import PostgresCases

SAVE, CHECK, SELECT = "/api/quote-sessions", "/api/line-items/normalize", "/api/quote-sessions/pricing-selections"
REAL_RUN = subprocess.run
STORED_LIST = "sqag_pricing_references"


class LongQuote:
    """A saved quote whose every line asks for its item of a made-up price list, and the requests its page sends."""

    def __init__(self, fixture, rows, session="quote-one-list"):
        self.fixture, self.rows, self.session = fixture, rows, session
        backend = mock.Mock(fixture=fixture, bound=None)
        backend.name = "database"
        self.saved = line_decisions.QuoteLineDecisionsTest().base_payload(backend, session)
        self.bound = {key: value for key, value in backend.bound.items() if key != "basis"}
        self.items = fixture.storage.pricing_reference_detail(self.bound["pricing_reference_id"], source="company")["items"]
        self.draft = long_quotes.long_draft(self.saved["draft_state"], rows)
        for number, (row, line) in enumerate(zip(self.draft["lineItems"], self.draft["quoteBasisSections"][0]["lines"])):
            item = self.item(number)
            for each in (row, self.draft["outputRows"][number], self.draft["originalOutputRows"][number]):
                each.update(section=item["section"], unit=item["unit_hint"], description=item["description"])
            line.update(pricing_keyword=item["id"], text=item["description"], unit=item["unit_hint"])
        self.version, self.revisions = "", {}
        self.keep(self.call("POST", SAVE, {**copy.deepcopy(self.saved), "expected_draft_version": ""})["quote_session"])

    def item(self, number):
        return self.items[number % len(self.items)]

    def ask(self, method, path, body=None, **options):
        s.RATE_LIMIT_BUCKETS.clear()
        status, raw = RouteBudget().call(self.fixture, method, path, body, **options)
        return status, json.loads(raw)

    def fetch(self, link):
        """A file link's status and bytes."""
        return RouteBudget().call(self.fixture, "GET", link)

    def call(self, method, path, body=None):
        status, answer = self.ask(method, path, body)
        if status not in (200, 202):
            raise AssertionError((status, str(answer)[:600]))
        return answer

    def keep(self, session):
        self.version, self.revisions = session["draft_version"], dict(session["pricing_ledger"]["rows"])

    def request(self, **changes):
        details = self.draft["quoteDetails"]
        return copy.deepcopy({
            **self.bound, "quote_session": self.saved, "line_items": self.draft["lineItems"], "quote_basis_sections": self.draft["quoteBasisSections"],
            "expected_draft_version": self.version, "confirmed": True, "quote_currency": details["currency"],
            "quote_exchange_rate": details["exchange_rate"], "images": [{
                "name": "render.png", "type": "image/png", "size": 68, "session_file_key": "render-1",
                "data_url": synthetic_image()}],
            **{key: details[key] for key in ("client", "project", "company", "tax", "quote_text", "signature", "quote_date", "project_number")
               if key in details}, **changes})

    def pick(self, count, **changes):
        rows = [row["source_basis_line_id"] for row in self.draft["lineItems"][:count]]
        return self.request(pricing_selections=[{
            "source_basis_line_id": row, "catalog_item_id": self.item(number)["id"], "expected_revision": self.revisions.get(row, 0)}
            for number, row in enumerate(rows)], **changes)

    # The stored price list, changed under the app as another admin's save in another process changes it.
    def stored_list(self):
        with self.fixture.storage.connection() as connection:
            return connection.execute(f"select payload_json from {STORED_LIST} where reference_id = ?",
                                      (self.bound["pricing_reference_id"],)).fetchone()["payload_json"]

    def store_list(self, text):
        self.change_stored(f"insert into {STORED_LIST} (payload_json, workspace_id, reference_id, created_at, updated_at) "
                           "values (?, ?, ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z') "
                           "on conflict (workspace_id, reference_id) do update set payload_json = excluded.payload_json", text)

    def delete_list(self):
        self.change_stored(f"delete from {STORED_LIST} where workspace_id = ? and reference_id = ?")

    def change_stored(self, sql, *values):
        with self.fixture.storage._open_connection() as connection:  # never the one a running request holds
            connection.execute(sql, (*values, self.fixture.storage.workspace_id, self.bound["pricing_reference_id"]))
            connection.commit()

    def granted_from(self):
        """The digests of the price lists the saved quote's grants came from."""
        saved, _editable = s.read_pricing_ledger_record(self.fixture.storage, self.session)
        return {entry["grant"]["catalog_digest"] for entry in saved["pricing_ledger"]["rows"].values() if entry.get("grant")}

    def list_digest(self):
        return s.pricing_authority_reference_identity(s.exact_pricing_reference_authority(self.request(), auth_session=self.fixture.auth))[2]

    def dearer_list(self):
        stored = json.loads(self.stored_list())
        for item in stored["items"]:
            item.update({key: value + 7 for key, value in item.items() if key.endswith("price") and isinstance(value, (int, float))})
        return json.dumps(stored)


class OneListCases:
    ITEMS = 12
    database_url = None  # SQLite; a PostgreSQL twin sets its own

    @contextlib.contextmanager
    def quote(self, rows=4):
        made = existing.workspace_pricing_reference

        def longer_list(reference_id="workspace-pricing"):
            reference = made(reference_id)
            first = reference["items"][0]
            words = "amber birch cedar dune ember fjord grove heath inlet knoll loft maple".split()
            reference["items"] = [first] + [{**copy.deepcopy(first), "id": f"{first['id']}-{word}", "description": f"{word.title()} {word[::-1]} sheet",
                                            "keyword": f"{word} {word[::-1]}", "order": number}
                                           for number, word in enumerate(words[:self.ITEMS - 1], 2)]
            return reference
        fixture = publication_fixture(self.database_url)
        with mock.patch.object(existing, "workspace_pricing_reference", longer_list), fixture.case("memory"), contextlib.ExitStack() as stack:
            self.stack = stack
            yield LongQuote(fixture, rows)

    def refused(self, quote, path, body):
        status, answer = quote.ask("POST", path, body)
        return status, answer["errors"][0]


class StepWorkTest(OneListCases, unittest.TestCase):
    def test_a_step_reads_the_list_once_and_holds_each_line_against_the_rows_once(self):
        """The list was read 26 times for a check of 60 rows, and every line's ids were worked out again for every row in
        eleven places: 670,994 times for 240 rows. One place still does (which line comes first for a row): under 2 for each
        row and line."""
        work = {}
        for rows in (60, 240):
            with self.quote(rows) as quote:
                meter = Meter(quote.fixture.backend, self.stack)
                reads, compared = [], []
                detail, resource_id = s.DatabaseSqagStorage.pricing_reference_detail, s.safe_resource_id
                self.stack.enter_context(mock.patch.object(s.DatabaseSqagStorage, "pricing_reference_detail",
                                                           lambda *args, **named: reads.append(1) or detail(*args, **named)))
                self.stack.enter_context(mock.patch.object(s, "safe_resource_id", lambda *args: compared.append(1) or resource_id(*args)))
                for name, path, body in (("check", CHECK, quote.request()), ("pick", SELECT, quote.pick(20))):
                    meter.settled(), meter.reset(), reads.clear(), compared.clear()
                    answer = quote.call("POST", path, body)
                    work[name, rows] = (meter.settled()["statements"], len(reads)), len(compared)
                self.assertEqual({choice["status"] for choice in answer["selections"]}, {"selected"})
                if rows == 60:
                    quote.keep(answer["quote_session"])
                    later, new = quote.pick(1), quote.request()
                    later["line_items"][1]["deferred_pricing"] = "synthetic-offer"
                    new.pop("quote_session")
                    for name, path, body in (("check, a row to price later", CHECK, later), ("pick, a row to price later", SELECT, later),
                                             ("check of a quote not saved yet", CHECK, new)):
                        meter.settled(), meter.reset(), reads.clear()
                        quote.call("POST", path, body)
                        work[name, rows] = (meter.settled()["statements"], len(reads)), 0
        # A row to price later reads the live list once more, on purpose. A pick: once for its checks and once under the quote's lock.
        self.assertEqual({key: counts for key, (counts, _compared) in work.items()},
                         {("check", 60): (2, 1), ("check", 240): (2, 1), ("pick", 60): (7, 2), ("pick", 240): (7, 2),
                          ("check, a row to price later", 60): (3, 2), ("pick, a row to price later", 60): (8, 3),
                          ("check of a quote not saved yet", 60): (1, 1)})
        for name in ("check", "pick"):
            self.assertLess(work[name, 240][1], 2 * 240 * 240, work)

    def test_the_webapp_starts_the_excel_builder_from_its_compiled_copy(self):
        with tempfile.TemporaryDirectory() as compiled:
            # As in the app's image, which tells Python to keep no compiled copy.
            environment = {**os.environ, "PYTHONPYCACHEPREFIX": compiled, "PYTHONDONTWRITEBYTECODE": "1"}
            subprocess.run([sys.executable, str(s.GENERATOR_PATH), "--help"], env=environment, check=True, capture_output=True)
            self.assertEqual(len(list(Path(compiled).rglob("generate_quote.*.pyc"))), 1)


class PickAtTheWorstMoment(OneListCases):
    def delete_list(self, quote):
        quote.delete_list()

    def pick_after(self, quote, changed):
        """Two picks; the list changes once the quote is locked, after the first checks. None deletes it."""
        locked = s.pricing_ledger_mutation

        @contextlib.contextmanager
        def then_changed(*args):
            with locked(*args):
                if changed is None:
                    self.delete_list(quote)
                else:
                    quote.store_list(changed)
                yield
        with mock.patch.object(s, "pricing_ledger_mutation", then_changed):
            return quote.ask("POST", SELECT, quote.pick(2))

    def test_a_pick_is_judged_by_the_list_there_is_when_the_quote_is_locked(self):
        with self.quote() as quote:
            good, dearer = quote.stored_list(), quote.dearer_list()
            without = json.loads(good)
            without["items"] = [item for item in without["items"] if item["id"] != quote.item(1)["id"]]
            before = quote.call("GET", f"{SAVE}/{quote.session}")["quote_session"]
            for name, changed, status, said in (("deleted", None, 400, "Selected pricing reference is not available."),
                                                ("damaged", "{not json", 503, "SQAG storage is not available for this workspace.")):
                with self.subTest(name):
                    answered, answer = self.pick_after(quote, changed)
                    self.assertEqual((answered, answer["errors"][0]), (status, said))
                    quote.store_list(good)
                    self.assertEqual(quote.call("GET", f"{SAVE}/{quote.session}")["quote_session"], before, "nothing was saved")
            with self.subTest("an item gone"):
                answered, answer = self.pick_after(quote, json.dumps(without))
                self.assertEqual([(choice["status"], choice.get("reason")) for choice in answer["selections"]],
                                 [("selected", None), ("refused", "not_in_catalogue")])
                quote.keep(answer["quote_session"])
            with self.subTest("prices edited"):
                quote.store_list(good)
                quote.keep(quote.call("POST", SELECT, quote.pick(2))["quote_session"])
                was = quote.granted_from()
                answered, new = self.pick_after(quote, dearer)
                self.assertEqual([choice["status"] for choice in new["selections"]], ["selected"] * 2)
                self.assertEqual((len(was), len(quote.granted_from())), (1, 1))
                self.assertEqual(quote.granted_from(), {quote.list_digest()}, "granted from the list there was under the lock")
                self.assertNotEqual(quote.granted_from(), was)
                self.assertEqual(new["line_items"], [], "a changed list prices no row until its review is answered")


class PickAtTheWorstMomentTest(PickAtTheWorstMoment, unittest.TestCase):
    pass


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class PostgresPickAtTheWorstMomentTest(PostgresCases, PickAtTheWorstMoment, unittest.TestCase):
    def setUp(self):
        super().setUp()
        # Opened here: a quote's fixture empties the environment, which says where the test database is.
        self.admin = self.enterContext(self.runtime._admin_connection())

    def delete_list(self, quote):
        """The app's own role may not delete a price list by hand."""
        deleted = self.admin.execute(f"delete from public.{STORED_LIST} where workspace_id = %s and reference_id = %s",
                                     (quote.fixture.storage.workspace_id, quote.bound["pricing_reference_id"]))
        assert deleted.rowcount == 1, "the list was there"


class RunAtTheWorstMomentTest(OneListCases, unittest.TestCase):
    def test_a_file_its_rows_and_its_proof_name_one_list_and_a_run_whose_list_changed_gives_its_file(self):
        for moment in ("right before the rows are made", "while the file is built"):
            with self.subTest(moment), self.quote() as quote:
                quote.keep(quote.call("POST", SELECT, quote.pick(4))["quote_session"])
                began_with, dearer, built, handed = quote.stored_list(), quote.dearer_list(), {}, []
                priced = quote.call("POST", CHECK, quote.request())["line_items"]
                job, render, worker = "job-one-list-worker", s.render_quote_files, s.run_job_worker
                quote.fixture.outputs[job] = (b"PK-synthetic-workbook", None)
                build = quote.fixture.generator.side_effect

                def builder(command, **named):
                    given = [str(part) for part in command]
                    built.update({flag: Path(given[given.index(flag) + 1]).read_text(encoding="utf-8") for flag in ("--template", "--brief")})
                    if moment.startswith("while"):
                        quote.store_list(dearer)
                    return build(command, **named)

                def rows_made(*args, **named):
                    if moment.startswith("right"):
                        quote.store_list(dearer)
                    return render(*args, **named)
                quote.fixture.generator.side_effect = builder
                with mock.patch.object(s, "run_job_worker", lambda *args: handed.append(args)), mock.patch.object(
                        s, "render_quote_files", rows_made), mock.patch.object(
                        s.DatabaseSqagStorage, "create_or_update_quote_session", autospec=True,
                        side_effect=s.DatabaseSqagStorage.create_or_update_quote_session) as saves:
                    # What a browser puts under the server's own key is dropped, and the server's own copy never leaves the start.
                    quote.call("POST", "/api/jobs", {"type": "generate", "job_id": job, "payload": quote.request(
                        _pricing_reference_snapshot={"reference_id": "from-a-browser", "detail_json": dearer})})
                    deadline = time.monotonic() + 10
                    while not handed and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertNotIn("_pricing_reference_snapshot", handed[0][2])
                    worker(*handed[0])
                done = s.get_job(job, quote.fixture.auth)
                self.assertEqual(done["status"], "completed", done.get("errors"))
                self.assertEqual({"_pricing_reference_snapshot" in saved.args[1] for saved in saves.call_args_list}, {False})
                first = json.loads(began_with)["items"][0]
                listed = {item["id"]: item for item in json.loads(built["--template"])["items"]}
                self.assertEqual(listed[first["id"]]["sale_unit_price"], first["sale_unit_price"])
                self.assertEqual([row["effective_unit_price"] for row in json.loads(built["--brief"])["line_items"]],
                                 [row["effective_unit_price"] for row in priced])
                with quote.fixture.storage.connection() as connection:
                    run = connection.execute("select * from sqag_generation_runs where job_id = ?", (job,)).fetchone()
                    texts = {row["evidence_type"]: json.loads(row["evidence_json"]) for row in connection.execute(
                        "select evidence_type, evidence_json from sqag_generation_evidence where run_id = ?", (run["run_id"],)).fetchall()}
                self.assertEqual({"sha256:" + texts["generation_manifest"]["input_binding"]["pricing_reference"]["digest"]},
                                 {row["pricing_authority"]["catalog_digest"] for row in priced})
                asked = next(text for text in texts.values() if text.get("schema") == "swooshz.sqag.generation-request-evidence.v2")
                self.assertEqual((asked["pricing_reference_source"], asked["pricing_reference_digest"], asked["catalogue_row_count"]), ("", "", 0))
                exports = quote.call("GET", f"{SAVE}/{quote.session}")["quote_session"]["exports"]["xlsx"]
                self.assertEqual((exports["verified"], quote.fetch(exports["url"])), (True, (200, b"PK-synthetic-workbook")))
                self.assertEqual(quote.fetch(exports["url"] + "&only=as-made-now"), (204, b""), "never given as new")


class ListChangedAfterItWasReadTest(OneListCases, unittest.TestCase):
    """The step answers from the list it was judged by; before, its rows were read from the changed one: none for an edited or
    deleted list, a storage failure for a damaged one, which a pick then answered although its choice was saved."""

    def quote_as_stored(self, quote):
        """The saved quote with its grants, without its times."""
        saved, _editable = s.read_pricing_ledger_record(quote.fixture.storage, quote.session)
        for entry in saved["pricing_ledger"]["rows"].values():
            entry.pop("changed_at")
        return {key: value for key, value in saved.items() if key not in ("created_at", "updated_at", "workspace_id")}

    def test_no_price_of_the_list_before_gets_further_and_the_quote_is_stored_as_it_was(self):
        review, storage_failed = "Pricing review required: saved quote commercial state requires review before generation.", \
            "SQAG storage is not available for this workspace."
        with self.quote() as quote:
            quote.keep(quote.call("POST", SELECT, quote.pick(2))["quote_session"])
            checked = quote.call("POST", CHECK, quote.request())["line_items"]
            picked = quote.call("POST", SELECT, quote.pick(4))["line_items"]
            stored = self.quote_as_stored(quote)
        self.assertEqual([row["effective_unit_price"] for row in picked], [20.0] * 4)
        changes = {"edited": (lambda quote: quote.store_list(quote.dearer_list()), (400, review)),
                   "deleted": (lambda quote: quote.delete_list(), (400, review)),
                   "damaged": (lambda quote: quote.store_list("{not json"), (503, storage_failed))}
        for path, holder, moment, unchanged in ((CHECK, s, "normalize_line_items_for_quote_basis_review", checked),
                                                (SELECT, s.DatabaseSqagStorage, "create_or_update_quote_session", picked),
                                                (SELECT, s, "normalize_line_items_for_quote_basis_review", picked)):
            for name, (change, refusal) in changes.items():
                with self.subTest(name, path=path, right_before=moment), self.quote() as quote:
                    quote.keep(quote.call("POST", SELECT, quote.pick(2))["quote_session"])
                    body, step = quote.pick(4) if path == SELECT else quote.request(), getattr(holder, moment)

                    def after_the_change(*args, **named):
                        change(quote)
                        return step(*args, **named)
                    with mock.patch.object(holder, moment, after_the_change):
                        answer = quote.call("POST", path, body)
                    self.assertEqual(answer["line_items"], unchanged)
                    if path == SELECT:
                        self.assertEqual(self.quote_as_stored(quote), stored)
                        quote.keep(answer["quote_session"])
                    priced = quote.request(line_items=answer["line_items"])
                    self.assertEqual(self.refused(quote, CHECK, priced), refusal)
                    for kind in ("generate", "generate_pdf"):
                        self.assertEqual(self.refused(quote, "/api/jobs", {"type": kind, "job_id": f"job-late-{kind}", "payload": priced}), refusal)


class ListChangedWhileAJobIsCheckedTest(OneListCases, unittest.TestCase):
    def test_an_excel_is_refused_by_its_run_and_a_re_before_it_asks_the_ai(self):
        """The start of an Excel goes on with the list it began with, and its run finds the change: the start was refused
        before. A Re is still refused at its start: right after the checks it pays for an answer."""
        review = "Pricing review required: saved quote commercial state requires review before generation."
        for name, change, refused, run_ends in (
                ("edited", lambda quote: quote.store_list(quote.dearer_list()), (400, review), ("blocked", review)),
                ("deleted", lambda quote: quote.delete_list(), (400, review), ("blocked", review)),
                ("damaged", lambda quote: quote.store_list("{not json"), (503, "SQAG storage is not available for this workspace."),
                 ("failed", "Failed. Please try again."))):
            for kind in ("generate", "generate_pdf", "basis_chat"):
                with self.subTest(name, kind=kind), self.quote() as quote:
                    quote.keep(quote.call("POST", SELECT, quote.pick(4))["quote_session"])
                    section, handed, checks, check, worker = quote.draft["quoteBasisSections"][0], [], [], s.pricing_reference_authority_error, s.run_job_worker
                    body = {"type": kind, "job_id": f"job-changed-{kind}", "payload": quote.request(
                        company={**quote.draft["quoteDetails"].get("company", {}), "logo_data_url": synthetic_image()},
                        basis_chat={"question": "Make it larger", "field": section["id"], "line_index": 0, "line": section["lines"][0]["text"]})}

                    def changed_before_the_second(*args, **named):
                        checks.append(kind)
                        if len(checks) == 2:
                            change(quote)
                        return check(*args, **named)
                    with mock.patch.object(s, "pricing_reference_authority_error", changed_before_the_second), mock.patch.object(
                            s, "run_job_worker", lambda *args: handed.append(args)), mock.patch.object(
                            s, "claim_quote_spend", wraps=s.claim_quote_spend) as claims:
                        if kind == "basis_chat":
                            self.assertEqual(self.refused(quote, "/api/jobs", body), refused)
                            self.assertEqual((handed, claims.call_count), ([], 0))
                            continue
                        self.assertEqual(quote.ask("POST", "/api/jobs", body)[0], 202)
                        deadline = time.monotonic() + 10
                        while not handed and time.monotonic() < deadline:
                            time.sleep(0.01)
                    worker(*handed[0])
                    done = s.get_job(body["job_id"], quote.fixture.auth)
                    self.assertEqual((done["status"], done["errors"][0][:len(run_ends[1])]), run_ends)
                    quote.fixture.generator.assert_not_called()


class RowsAndLinesTest(OneListCases, unittest.TestCase):
    """Which row belongs to which line, and so which row gets a price. Each case goes wrong when its one rule is left out."""
    PANEL = {"id": "panel", "description": "Panel", "keyword": "panel", "section": "Walls", "unit_hint": "nos",
             "sale_unit_price": 10.0, "order": 1, "match_terms": ["panel"]}

    def matched(self, rows, line=None, **how):
        """((the line's item, its tag), each row's item) for a line of the panel and rows whose words say carpet."""
        line = {"text": "Panel white", "tag": "Include", "quantity": 2, "unit": "nos", "pricing_keyword": "panel", **(line or {})}
        rows = [{"section": "Walls", "description": "Carpet timber", "quantity": 2, "unit": "sqm", "pricing_keyword": "panel", **row} for row in rows]
        sections = s.quote_basis_sections_with_catalog_exact_lines([{"id": "walls", "title": "Walls", "lines": [line]}], rows, [self.PANEL], **how)
        found = sections[0]["lines"][0]
        priced = s.line_items_with_resolved_basis_catalog(rows, sections, {"panel": self.PANEL}, **how)
        return (found.get("pricing_keyword"), found["tag"]), [row.get("pricing_keyword") for row in priced]

    def test_a_row_speaks_for_a_line_only_when_it_is_clearly_its_row(self):
        """A carpet row that is the panel line's row takes the item off the line. Any other row leaves the line alone, and
        is itself refused the item its words contradict."""
        theirs, not_theirs = ((None, "Custom"), ["panel"]), (("panel", "Include"), [""])
        another, one_of_two = {"description": "Carpet white"}, (theirs[0], ["panel", "panel"])
        for name, rows, line, expected in (
                ("the only row of the item, no ids", [{}], {}, theirs),
                ("two rows of the item", [{}, another], {}, (not_theirs[0], ["", ""])),
                ("line and row each have another id", [{"source_basis_line_id": "b"}], {"id": "a"}, not_theirs),
                ("a row that names the line", [{"source_basis_line_id": "a"}, another], {"id": "a"}, one_of_two),
                ("a row with the line's id as its own", [{"id": "a"}, another], {"id": "a"}, one_of_two),
                ("a row with the line's id as its source", [{"source_line_item_id": "a"}, another], {"id": "a"}, one_of_two)):
            with self.subTest(name):
                self.assertEqual(self.matched(rows, line, reviewed_selection=True), expected)

    def test_a_granted_price_goes_only_to_a_row_with_one_line_and_one_name(self):
        with self.quote() as quote:
            quote.keep(quote.call("POST", SELECT, quote.pick(1))["quote_session"])
            granted = quote.draft["lineItems"][0]["source_basis_line_id"]
            for name, second_line, second_row, price in (
                    ("one line and one row", None, None, 20.0),
                    ("two lines with the id", {"id": granted}, None, None),
                    ("a line that names the id as its source", {"id": "line-new", "source_line_item_id": granted}, None, None),
                    ("two rows that name the line", None, {"description": "Another made-up row"}, None)):
                with self.subTest(name):
                    sent = quote.request()
                    lines, rows = sent["quote_basis_sections"][0]["lines"], sent["line_items"]
                    if second_line:
                        lines.append({**copy.deepcopy(lines[0]), "text": "Another made-up line", **second_line})
                    if second_row:
                        rows.append({**copy.deepcopy(rows[0]), **second_row})
                    for row in rows:
                        row["pricing_authority"] = {"variant": "none"}
                    view = s.pricing_ledger_view_for_payload(sent, quote.fixture.auth)
                    priced = s.line_items_with_confirmed_basis_selections(sent, copy.deepcopy(rows), auth_session=quote.fixture.auth, ledger_view=view)
                    self.assertEqual({row.get("effective_unit_price") for row in priced if row["source_basis_line_id"] == granted}, {price})
                    # What staff see. The check gives a row named twice no price of its own accord, so only the line above holds that rule.
                    shown = quote.call("POST", CHECK, sent)["line_items"]
                    self.assertEqual({row.get("effective_unit_price") for row in shown if row["source_basis_line_id"] == granted}, {price} if not second_row else set())


class CopyAsStoredTest(OneListCases, unittest.TestCase):
    def test_a_run_gets_the_lists_rows_from_the_copy_as_from_the_live_list(self):
        """Their fields in the same order too, as a list without its own order of rows is written by it."""
        with self.quote() as quote:
            for shape in ("as saved", "without an order"):
                stored = json.loads(quote.stored_list())
                for item in stored["items"] if shape == "without an order" else ():
                    for key in ("category_order", "item_order", "order"):
                        item.pop(key, None)
                quote.store_list(json.dumps(stored))
                with self.subTest(shape):
                    asked, auth = quote.request(), quote.fixture.auth
                    live = s.payload_with_database_pricing_reference_detail(asked, auth_session=auth)
                    copied = s.payload_with_database_pricing_reference_detail(s.payload_with_one_price_list(asked, auth), auth_session=auth)
                    self.assertIn("_pricing_reference_snapshot", copied)
                    self.assertEqual(json.dumps(s.payload_without_price_list(copied)), json.dumps(live))


class SameRefusalsTest(OneListCases, unittest.TestCase):
    def test_refusals_come_in_the_order_they_did_and_a_browsers_copy_is_never_used(self):
        storage_failed = (503, "SQAG storage is not available for this workspace.")
        bad_rate = (400, "Enter an exchange rate above 0 on the Upload step.")
        with self.quote() as quote:
            good, dearer = quote.stored_list(), quote.dearer_list()
            quote.keep(quote.call("POST", SELECT, quote.pick(2))["quote_session"])
            plain, forged = quote.call("POST", CHECK, quote.request()), quote.call("POST", CHECK, quote.request(
                _pricing_reference_snapshot={"workspace_id": quote.fixture.storage.workspace_id, "source": "company",
                                             "reference_id": quote.bound["pricing_reference_id"], "detail_json": dearer}))
            self.assertEqual(forged["line_items"], plain["line_items"])
            quote.store_list(dearer)
            waiting = quote.ask("POST", CHECK, quote.request())
            self.assertEqual(waiting[0], 400)
            waits = quote.request()
            waits["quote_session"]["draft_state"]["quoteCommercialReview"] = waiting[1]["quoteCommercialReview"]
            review = (400, waiting[1]["errors"][0])
            for path, picks in ((CHECK, []), (SELECT, quote.pick(1)["pricing_selections"])):
                with self.subTest(path):
                    quote.store_list(good)
                    self.assertEqual(self.refused(quote, path, {**quote.request(quote_exchange_rate=0), "pricing_selections": picks}), bad_rate)
                    quote.store_list("{not json")
                    self.assertEqual(self.refused(quote, path, {**quote.request(), "pricing_selections": picks}), storage_failed)
                    self.assertEqual(self.refused(quote, path, {**quote.request(quote_exchange_rate=0), "pricing_selections": picks}), storage_failed)
                    self.assertEqual(self.refused(quote, path, {**waits, "pricing_selections": picks}), review,
                                     "a waiting review is answered without reading the list")


class SameExcelTest(unittest.TestCase):
    def test_the_start_file_and_the_script_itself_write_the_same_excel(self):
        root = s.PROJECT_ROOT
        items = [{"id": "made-up-panel", "section": "Floors", "description": "Made-up panel", "keyword": "made-up panel", "unit_hint": "nos",
                  "sale_unit_price": 10, "internal_cost": 5, "markup_multiplier": 2}]
        brief = {**quote_template_preview.sample_brief(), "confirmed": True, "company_identity": "made-up-company", "line_items": [
            {"section": "Floors", "description": "Made-up panel", "pricing_keyword": "made-up panel", "quantity": 2, "unit": "nos"}]}
        with tempfile.TemporaryDirectory() as folder:
            for name, value in (("brief.json", brief), ("prices.json", {"schema_version": 1, "currency": "SGD", "items": items})):
                (Path(folder) / name).write_text(json.dumps(value), encoding="utf-8")
            written = []
            for script in (s.GENERATOR_PATH, root / "scripts" / "generate_quote.py"):
                out = Path(folder) / script.stem
                done = REAL_RUN([sys.executable, str(script), "--brief", str(Path(folder) / "brief.json"), "--out", str(out),
                                 "--template", str(Path(folder) / "prices.json"), "--pdf-mode", "none",
                                 "--layout-template", str(root / "templates" / "quote-layout" / "quotation-layout.xlsx")],
                                capture_output=True, text=True, cwd=root)
                self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
                with zipfile.ZipFile(out / "quotation.xlsx") as book:
                    written.append((done.stdout.replace(str(out), ""), {name: book.read(name) for name in book.namelist()}))
        self.assertEqual(written[0], written[1])


if __name__ == "__main__":
    unittest.main()
