"""What staff get when the database refuses an activity record (#306).

A change that is stored is answered as stored, and the missing record is logged for operators. An AI step whose record
the database would refuse is refused before the AI is called, in the ordinary form. Driven over HTTP on database
storage (SQLite) with made-up data and canned AI answers; every outside connection is refused.
"""
from __future__ import annotations

import base64
import contextlib
import copy
import datetime as dt
import io
import json
import os
import sqlite3
import sys
import time
import unittest
from unittest import mock

from tests import test_ai_basis_chat_stress as chat
from tests import test_quote_line_decisions as lines
from tests import test_quote_template_storage as templates
from tests import test_webapp as existing
from tests.gateway_test_support import install_mock_responses_transport, json_response, revise_line_reply
from tests.test_pricing_reference_storage import REFERENCE_ID, pricing_reference
from webapp import forensics, server as s

UNAVAILABLE = "SQAG storage is not available for this workspace."
REFERENCE_ROUTE = "/api/settings/pricing-references"
IMPORT_ROUTE = REFERENCE_ROUTE + "/import-preview"
TEMPLATE_ROUTE = f"{REFERENCE_ROUTE}/{REFERENCE_ID}/quote-template"
PROFILE_ROUTE = "/api/settings/profiles"
QUOTE_TEMPLATES_ROUTE = "/api/settings/quote-templates"
IMPORTED_ROW = {
    "section": "Synthetic structures", "description": "Synthetic panel", "unit_hint": "sqm", "internal_cost": 50,
    "markup_multiplier": 1.7, "remarks": [], "aliases": [], "category_order": 1, "item_order": 1,
    "source_row_index": None, "warning": None, "status": None,
}
MATCHED_ROW = {"id": "panel", "match_terms": ["synthetic wall"], "object_families": ["synthetic_wall"]}
AI_REFERENCE = "synthetic-ai-reference"
PRIVATE = "synthetic private words"
# Two ways the database refuses a record while it still stores everything else: a guard that is gone, and a record
# counter that is not sound. The second passes every guard check.
GUARD = "sqag_audit_events_no_update"
REFUSALS = {
    "a guard is gone": (f"drop trigger {GUARD}", "storage_runtime_forensics_not_migrated"),
    "the record is refused": ("update sqag_telemetry_source_state set reconciliation_state = 'inconsistent'",
                              "telemetry_persistence_unavailable"),
}


class ActivityRecordRefusalTest(unittest.TestCase):
    def setUp(self):
        existing.own_request_counts(self)
        install_mock_responses_transport(self)

    @contextlib.contextmanager
    def app(self, *, ai=False):
        backend = lines.DatabaseBackend(self)
        with (backend.running(), mock.patch.object(s, "write_local_log", wraps=s.write_local_log) as self.log,
              mock.patch.object(s.urllib.request, "urlopen", side_effect=self.answer_as_ai) as self.sends,
              mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "synthetic-key" if ai else ""})):
            self.backend, self.while_ai_works, self.while_analysis_starts = backend, None, None
            [[self.guard_sql]] = self.sql(f"select sql from sqlite_master where name = '{GUARD}'")
            yield backend

    def answer_as_ai(self, request, **_kwargs):
        model = json.loads(request.data)["model"]
        if self.while_ai_works:
            self.while_ai_works()
        answers = {
            "synthetic/pricing_import": {"currency": "SGD", "items": [IMPORTED_ROW]},
            "synthetic/pricing_metadata": {"items": [MATCHED_ROW]},
            "synthetic/basis_line": revise_line_reply(text="150mm raised platform with needle punch carpet.", message="Apply this?"),
        }
        return json_response(model, answers.get(model, {}))

    def sql(self, statement):
        with contextlib.closing(sqlite3.connect(self.backend.fixture.root / "db.sqlite3")) as connection:
            rows = connection.execute(statement).fetchall()
            connection.commit()
        return rows

    def records(self, event_type=None):
        where = f" where event_type = '{event_type}'" if event_type else ""
        return self.sql("select count(*) from sqag_telemetry_events" + where)[0][0]

    def logged(self, event):
        return [call.args[1] for call in self.log.call_args_list if call.args[0] == event]

    def first_record(self):
        """The workspace's record counter exists from its first record on."""
        s.append_runtime_telemetry(self.backend.fixture.auth, "configuration", "completed")

    def refuse_records(self, how):
        statement, cause = REFUSALS[how]
        self.sql(statement)
        self.kept = self.records()
        return cause

    def accept_records(self):
        self.sql("update sqag_telemetry_source_state set reconciliation_state = 'healthy'")
        if not self.sql(f"select 1 from sqlite_master where name = '{GUARD}'"):
            self.sql(self.guard_sql)

    def assert_stored(self, answer, cause, *purposes):
        """Answered as saved; operators see each missing record with its cause, and none was written."""
        status, body = answer
        self.assertEqual((status, body["status"]), (200, "saved"), body)
        self.assertEqual(self.records(), self.kept)
        missed = self.logged("forensic_persistence_failed")
        self.assertEqual([(entry["purpose"], entry["cause"]) for entry in missed], [(purpose, cause) for purpose in purposes])
        for entry in missed:
            self.assertRegex(entry["error_reference"], r"^ERR-[0-9A-F]{8}$")
            self.assertTrue(entry["action_reference"], entry)
            # The fault itself, not the refusal around it.
            self.assertEqual(entry["error_type"], "TelemetryUnavailableError" if cause == "telemetry_persistence_unavailable"
                             else "SqagStorageAccessError", entry)
            self.assertIn("its activity record was not stored", s.log_meaning("forensic_persistence_failed", entry, "real"))
        self.log.reset_mock()
        return body

    def assert_ordinary_refusal(self, answer, cause):
        status, body = answer
        self.assertEqual((status, body.get("status"), body.get("errors"), body.get("error_code")),
                         (503, "failed", [UNAVAILABLE], "CAPACITY_UNAVAILABLE"), body)
        [entry] = [entry for entry in self.logged("server_error") if entry["error_reference"] == body["error_reference"]]
        self.assertEqual(entry["reason"], cause)
        return entry

    # A stored change is answered as stored.

    def test_a_stored_quote_save_is_answered_saved_and_the_next_save_goes_on(self):
        for how in REFUSALS:
            with self.subTest(how=how), self.app() as backend:
                payload, version = lines.QuoteLineDecisionsTest("setUp").create(backend, "quote-record-refused")
                cause = self.refuse_records(how)
                for project in ("SYN-2", "SYN-3"):
                    payload["customer_summary"]["project_name"] = project
                    answer = backend.call("POST", "/api/quote-sessions", {**payload, "expected_draft_version": version})
                    session = self.assert_stored(answer, cause, "quote_session_saved")["quote_session"]
                    self.assertNotEqual(session["draft_version"], version)
                    version = session["draft_version"]
                    stored = backend.call("GET", "/api/quote-sessions/quote-record-refused")[1]["quote_session"]
                    self.assertEqual((stored["customer_summary"]["project_name"], stored["draft_version"]), (project, version))
                # A tick or X goes the same way, from the version the last save answered.
                answer = backend.call("POST", lines.ROUTE, lines.decisions(version, "quote-record-refused"))
                session = self.assert_stored(answer, cause, "quote_session_saved")["quote_session"]
                self.assertNotEqual(session["draft_version"], version)

    def test_a_stored_settings_change_is_answered_saved(self):
        for how in REFUSALS:
            with self.subTest(how=how), self.app() as backend:
                status, body = backend.call("POST", REFERENCE_ROUTE, {**pricing_reference(10), "source": "company"})
                self.assertEqual((status, body["status"], self.records()), (200, "saved", 2), body)
                cause = self.refuse_records(how)
                answer = backend.call("POST", TEMPLATE_ROUTE, {"source": "company", "quote_template_id": "standard"})
                self.assertEqual(self.assert_stored(answer, cause, "settings_update")["quote_template_id"], "standard")
                [[stored]] = self.sql(f"select payload_json from sqag_pricing_references where reference_id = '{REFERENCE_ID}'")
                self.assertEqual(json.loads(stored)["quote_template_id"], "standard")
                opened = backend.call("GET", f"{REFERENCE_ROUTE}/{REFERENCE_ID}?source=company")[1]
                answer = backend.call("POST", REFERENCE_ROUTE, {
                    **pricing_reference(20), "source": "company", "update_existing": True, "editing_reference_id": REFERENCE_ID,
                    "save_revision": opened["save_revision"]})
                self.assert_stored(answer, cause, "pricing_reference_saved", "settings_update")
                profile = {"id": "synthetic-profile", "display_name": "Synthetic profile", "company": {"name": "Synthetic company"}}
                self.assert_stored(backend.call("POST", PROFILE_ROUTE, {**profile, "operation": "create"}),
                                   cause, "profile_saved", "settings_update")

    def test_a_change_that_was_not_stored_is_still_refused(self):
        with self.app() as backend:
            self.first_record()
            self.refuse_records("a guard is gone")
            fault = s.SqagStorageAccessError("Synthetic fault.", status=503, reason="synthetic_storage_fault")
            for method, route, body in (
                ("set_pricing_reference_quote_template", TEMPLATE_ROUTE, {"source": "company", "quote_template_id": "standard"}),
                ("save_profile", PROFILE_ROUTE, {"operation": "create", "id": "synthetic-profile", "company": {"name": "Synthetic company"}}),
            ):
                with self.subTest(route=route), mock.patch.object(s.DatabaseSqagStorage, method, side_effect=fault):
                    self.assert_ordinary_refusal(backend.call("POST", route, body), "synthetic_storage_fault")
                    self.assertEqual(self.logged("forensic_persistence_failed"), [])

    def test_a_file_is_not_made_or_handed_over_without_its_record(self):
        """These records come before the work, so a refused one still stops it. The same on main: this keeps it so."""
        saved_file = {"content": b"{}", "filename": "quotation.xlsx", "content_type": "application/octet-stream"}
        with self.app() as backend, \
                mock.patch.object(s.DatabaseSqagStorage, "quote_session_export_artifact", return_value=saved_file):
            route = "/api/quote-sessions/quote-synthetic/download/xlsx"
            self.assertEqual(backend.call("GET", route), (200, {}))
            # The records stop while the Excel job is already under way; a new job is refused as it starts.
            validate = s.validate_generation_payload
            with mock.patch.object(s, "validate_generation_payload",
                                   side_effect=lambda *a, **k: (self.refuse_records("the record is refused"), validate(*a, **k))[1]):
                job = backend.fixture.attempt("refused", pdf=False)[1]
            self.assertEqual(job["status"], "failed", job)
            backend.fixture.generator.assert_not_called()
            self.assert_ordinary_refusal(backend.call("GET", route), REFUSALS["the record is refused"][1])

    # An AI step is refused before the AI is called.

    def ai_import(self):
        raw = b"Item,Price\nSynthetic panel,50\n"
        return self.backend.call("POST", IMPORT_ROUTE, {
            "filename": "synthetic.csv", "data_url": "data:text/csv;base64," + base64.b64encode(raw).decode("ascii"),
            "currency": "SGD", "tax": {"label": "GST", "rate": 0.09}})

    def ai_matching(self):
        return self.backend.call("POST", REFERENCE_ROUTE, {
            **pricing_reference(20), "id": AI_REFERENCE, "label": "Synthetic AI reference", "source": "company"})

    def job(self, kind, payload):
        """One job as the page runs it: POST /api/jobs, then its status until it ends. Its result in the shape of an answer."""
        status, job = self.backend.call("POST", "/api/jobs", {"type": kind, "payload": payload})
        self.assertEqual(status, 202, job)
        self.job_id = job["job_id"]
        deadline = time.monotonic() + 60
        while job["status"] in {"queued", "running"}:
            self.assertLess(time.monotonic(), deadline, job)
            time.sleep(0.1)
            status, job = self.backend.call("GET", "/api/jobs/" + job["job_id"])
            self.assertEqual(status, 200, job)
        if job["status"] == "failed":
            self.assertEqual((job["errors"], job["error_reference"]), (job["result"]["errors"], job["result"]["error_reference"]))
            self.assertEqual("generation_run_id" in job["result"], kind == "draft", job)
        return (503 if job["status"] == "failed" else 200), job["result"]

    def ai_revise(self):
        # The chat's quote, on the workspace's own profile and pricing reference.
        return self.job("basis_chat", {**copy.deepcopy(self.backend.fixture.payload), "basis_chat": dict(chat.PLATFORM_CHAT), **{
            key: value for key, value in chat.stress_payload().items() if key.startswith("quote_basis") or key == "images"}})

    def ai_draft(self):
        prepare = s.prepare_draft_media

        def under_way(references):
            if self.while_analysis_starts:
                self.while_analysis_starts()
            return prepare(references)

        with mock.patch.object(s, "prepare_draft_media", side_effect=under_way):
            return self.job("draft", {**copy.deepcopy(self.backend.fixture.payload), "images": existing.valid_payload()["images"]})

    def ai_steps(self):
        return {"import": self.ai_import, "matching": self.ai_matching, "revise": self.ai_revise, "draft": self.ai_draft}.items()

    def stored_ai_references(self):
        return self.sql(f"select count(*) from sqag_pricing_references where reference_id = '{AI_REFERENCE}'")[0][0]

    def test_an_ai_step_whose_record_would_be_refused_never_reaches_the_ai(self):
        """An analysis is one already under way when the records stop: POST /api/jobs refuses a new one earlier."""
        for how, (_statement, cause) in REFUSALS.items():
            with self.app(ai=True):
                self.first_record()
                for step, take in self.ai_steps():
                    for attempt in (1, 2):
                        with self.subTest(how=how, step=step, attempt=attempt):
                            self.accept_records()
                            if step == "draft":
                                self.while_analysis_starts = lambda: self.refuse_records(how)
                            else:
                                self.refuse_records(how)
                            self.sends.reset_mock()
                            self.assert_ordinary_refusal(take(), cause)
                            self.sends.assert_not_called()
                            self.assertEqual((self.stored_ai_references(), self.records()), (0, self.kept))
                self.assertEqual(self.logged("ai_call_attempt"), [])
                # Closing an analysis's run needs the refused record too: the next start closes it.
                self.assertEqual(self.sql("select status from sqag_generation_runs"), [("queued",)] * 2)

    def test_a_record_refused_after_the_ai_answered_still_refuses_the_step(self):
        """The later check stays: the guards are read again after the call, and nothing unrecorded is used or stored."""
        for how in REFUSALS:
            with self.app(ai=True):
                self.first_record()
                for step, take in self.ai_steps():
                    with self.subTest(how=how, step=step):
                        self.sends.reset_mock()
                        self.while_ai_works = lambda: self.refuse_records(how)
                        self.assert_ordinary_refusal(take(), REFUSALS[how][1])
                        self.sends.assert_called_once()
                        self.assertEqual((self.stored_ai_references(), self.records("ai_provider_attempt")), (0, 0))
                    self.accept_records()

    def test_a_sound_database_stores_one_record_for_each_ai_call(self):
        """The check before the call leaves nothing behind and takes no number from the record counter."""
        with self.app(ai=True):
            for number, (step, take) in enumerate(self.ai_steps(), start=1):
                with self.subTest(step=step):
                    status, body = take()
                    self.assertEqual(status, 200, body)
                    if step != "draft":  # The canned analysis is empty; it only has to be sent and recorded.
                        self.assertNotIn(body.get("status"), {"blocked", "failed"}, body)
                    self.assertEqual((self.sends.call_count, self.records("ai_provider_attempt")), (number, number))
                    self.assertEqual(self.sql("select provider from sqag_telemetry_events where event_type = 'ai_provider_attempt' "
                                              "order by source_sequence desc limit 1"), [("openrouter",)])
            # The reference save adds its own two records, and the analysis the three of its run.
            self.assertEqual(self.records(), 9)
            self.assertEqual(self.sql("select next_source_sequence, high_watermark from sqag_telemetry_source_state"), [(10, 9)])

    def test_a_database_fault_while_recording_an_ai_call_is_the_ordinary_refusal(self):
        """The database's own error, not only the app's refusal, still gets an answer."""
        append = s.ForensicStore._append_telemetry_event_impl

        def fault(store, event_type, *args, **kwargs):
            if event_type == "ai_provider_attempt":
                raise sqlite3.OperationalError("synthetic disk fault")
            return append(store, event_type, *args, **kwargs)

        with self.app(ai=True), mock.patch.object(s.ForensicStore, "_append_telemetry_event_impl", fault):
            for step, take in self.ai_steps():
                with self.subTest(step=step):
                    self.assert_ordinary_refusal(take(), "telemetry_persistence_failed")
            self.assertEqual((self.stored_ai_references(), self.records("ai_provider_attempt")), (0, 0))

    def test_the_log_says_why_an_ai_step_was_refused(self):
        """The line staff's reference leads to tells the faults apart, and holds no words of the fault (#306, row 71)."""
        lock = s.ForensicStore._acquire_transaction_locks

        def lost_connection(store):
            store.connection.close()

        def right_taken_away(store):
            store.connection.set_authorizer(lambda action, table, *_names: sqlite3.SQLITE_DENY if (
                action, table) == (sqlite3.SQLITE_INSERT, "sqag_telemetry_events") else sqlite3.SQLITE_OK)

        def fault_in_our_code(_store):
            return {PRIVATE: 1}["missing " + PRIVATE]

        faults = {
            "a lost connection": (lost_connection, "ProgrammingError", "webapp/forensics.py:"),
            "a right taken away": (right_taken_away, "DatabaseError", "webapp/forensics.py:_append_telemetry_event_impl:"),
            "a fault in our own code": (fault_in_our_code, "KeyError", "webapp/forensics.py:_append_telemetry_event_impl:"),
        }
        for fault, (strike, kind, place) in faults.items():
            with self.app(ai=True):
                self.first_record()
                broken = []

                def locks(store, *args, **kwargs):
                    if broken:
                        strike(store)
                    return lock(store, *args, **kwargs)

                with mock.patch.object(s.ForensicStore, "_acquire_transaction_locks", locks):
                    for step, take in self.ai_steps():
                        with self.subTest(fault=fault, step=step):
                            broken.clear()
                            self.while_analysis_starts = lambda: broken.append(True)
                            if step != "draft":
                                broken.append(True)
                            self.log.reset_mock()
                            self.sends.reset_mock()
                            answer = take()
                            entry = self.assert_ordinary_refusal(answer, "telemetry_persistence_failed")
                            self.sends.assert_not_called()
                            self.assertEqual((entry.get("error_type"), entry.get("error_chain", [None])[0]), (kind, kind), entry)
                            self.assertTrue(entry.get("failure_site", [""])[0].startswith(place), entry)
                            self.assertEqual(entry.get("job_id"), self.job_id if step in {"revise", "draft"} else None, entry)
                            self.assertNotIn(PRIVATE, json.dumps([call.args for call in self.log.call_args_list], default=str))
                            self.assertNotIn(PRIVATE, json.dumps(answer))
                broken.clear()

    # A save the database takes back at its commit, and a start that is refused.

    @contextlib.contextmanager
    def failing_commit(self, table, *, stored=False):
        """The database itself refuses the first commit after a write to the table. With `stored` it takes that commit
        and is lost right after it: the open connection does nothing more and no new one is made."""
        connect, wrote, commits = s.sqlite_storage_connection, [], []

        def decide(action, name, *_names):
            if commits and stored:
                return sqlite3.SQLITE_DENY
            if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE) and name == table:
                wrote.append(name)
            if action == sqlite3.SQLITE_TRANSACTION and name == "COMMIT" and wrote and not commits:
                commits.append(name)
                return sqlite3.SQLITE_OK if stored else sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        @contextlib.contextmanager
        def watched(url):
            if commits and stored:
                raise sqlite3.OperationalError(PRIVATE)
            with connect(url) as connection:
                connection.set_authorizer(decide)
                yield connection

        with mock.patch.object(s, "sqlite_storage_connection", watched):
            yield
        self.assertEqual(commits, ["COMMIT"])

    def assert_logged_as(self, save, error_reference):
        """The line in the log file for this reference names the save and the kind of fault."""
        lines = [json.loads(line) for file in s.configured_log_root().rglob("*.jsonl")
                 for line in file.read_text(encoding="utf-8").splitlines()]
        [entry] = [line["details"] for line in lines if line["event"] == "server_error"
                   and line["details"]["error_reference"] == error_reference]
        self.assertEqual(entry["error_type"], "DatabaseError")
        self.assertIn(save, [place.split(":")[1] for place in entry["failure_site"]])

    def settings_saves(self):
        """Saves of profiles, pricing references and quote templates by name: the table, the method the log names, and a
        request made from what is stored now."""
        call = self.backend.call
        profile = {"id": "synthetic-profile", "display_name": "Synthetic profile", "company": {"name": "Synthetic company"}}
        self.assertEqual(call("POST", REFERENCE_ROUTE, {**pricing_reference(10), "source": "company"})[0], 200)
        status, body = call("POST", PROFILE_ROUTE, {**profile, "operation": "create"})
        self.assertEqual(status, 200, body)
        self.profile_id = profile["id"] = body["profile"]["id"]
        status, body = call("POST", QUOTE_TEMPLATES_ROUTE, {"definition": templates.definition("Synthetic template")})
        self.assertEqual(status, 200, body)
        self.template_id = body["template"]["id"]

        def change_profile(**change):
            [[stored]] = self.sql(f"select payload_json from sqag_profiles where profile_id = '{profile['id']}'")
            return PROFILE_ROUTE, {**profile, "revision": json.loads(stored)["_revision"], **change}

        def reference():
            opened = call("GET", f"{REFERENCE_ROUTE}/{REFERENCE_ID}?source=company")[1]
            return REFERENCE_ROUTE, {**pricing_reference(20), "source": "company", "update_existing": True,
                                     "editing_reference_id": REFERENCE_ID, "save_revision": opened["save_revision"]}

        def changed_template():
            [[save_number]] = self.sql(f"select save_number from sqag_quote_templates where template_id = '{self.template_id}'")
            return f"{QUOTE_TEMPLATES_ROUTE}/{self.template_id}", {
                "definition": templates.definition(f"Synthetic change {save_number}"), "save_number": save_number}

        return {
            "profile": ("sqag_profiles", "_write_profile", lambda: change_profile(operation="update", display_name="Synthetic new name")),
            "profile access": ("sqag_profiles", "change_profile_access", lambda: change_profile(operation="access", access={
                "version": 1, "owner_user_id": "synthetic-owner", "visibility": "shared"})),
            "pricing reference": ("sqag_pricing_references", "save_pricing_reference", reference),
            "template choice": ("sqag_pricing_references", "set_pricing_reference_quote_template", lambda: (
                TEMPLATE_ROUTE, {"source": "company", "quote_template_id": "standard"})),
            "new template": ("sqag_quote_templates", "create", lambda: (
                QUOTE_TEMPLATES_ROUTE, {"definition": templates.definition("Synthetic new template")})),
            "changed template": ("sqag_quote_templates", "update", changed_template),
            "default template": ("sqag_quote_templates", "set_default", lambda: (
                QUOTE_TEMPLATES_ROUTE + "/default", {"template_id": self.template_id})),
        }

    def test_a_profile_pricing_reference_or_template_save_that_fails_at_its_commit_is_answered_and_not_stored(self):
        """The saves of profiles, pricing references and quote templates say so in the same words (#306, rows 73 and
        76), and the log says which save it was. Two of them store in their own way for each place the files can be kept."""
        for files, saves in (("object", None), ("database", ("profile", "pricing reference"))):
            with self.app() as backend, mock.patch.dict(os.environ, {"SQAG_ARTIFACT_STORAGE_MODE": files}):
                requests = self.settings_saves()
                for save in saves or requests:
                    with self.subTest(files=files, save=save):
                        table, method, request = requests[save]
                        route, body = request()
                        stored = self.sql(f"select * from {table}")
                        with self.failing_commit(table):
                            status, answer = backend.call("POST", route, body)
                        self.assertEqual(
                            (status, answer["status"], answer["errors"], answer["error_code"]),
                            (503, "failed", [s.QUOTE_ARTIFACT_STORAGE_UNAVAILABLE_MESSAGE], "CAPACITY_UNAVAILABLE"), answer)
                        self.assertEqual(self.sql(f"select * from {table}"), stored)
                        self.assert_logged_as(method, answer["error_reference"])
                        # The same request goes through once the database takes it.
                        status, answer = backend.call("POST", route, body)
                        self.assertEqual((status, answer["status"]), (200, "saved"), answer)

    def test_a_template_stored_just_before_the_database_is_lost_is_answered_saved(self):
        """Nothing is read between the commit and the answer (#306, row 75)."""
        with self.app() as backend:
            requests = self.settings_saves()
            for save, is_default in (("new template", False), ("changed template", False), ("changed template", True)):
                with self.subTest(save=save, is_default=is_default):
                    if is_default:
                        self.assertEqual(backend.call("POST", *requests["default template"][2]())[0], 200)
                    table, _method, request = requests[save]
                    route, body = request()
                    with self.failing_commit(table, stored=True):
                        status, answer = backend.call("POST", route, body)
                    self.assertEqual((status, answer["status"]), (200, "saved"), answer)
                    self.assertIs(answer["template"]["is_default"], is_default)
                    # Once the database is back, the list has it once, exactly as answered.
                    listed = [{key: template[key] for key in answer["template"]}
                              for template in backend.call("GET", QUOTE_TEMPLATES_ROUTE)[1]["templates"]
                              if template["name"] == body["definition"]["name"]]
                    self.assertEqual(listed, [answer["template"]])

    def test_a_profile_save_that_fails_at_its_commit_without_a_file_store_is_the_same_refusal(self):
        """The storage itself: a hosted app without a file store refuses a settings save before it gets here."""
        with self.app() as backend, mock.patch.dict(os.environ, {"SQAG_ARTIFACT_STORAGE_MODE": "local"}):
            with self.failing_commit("sqag_profiles"), self.assertRaises(s.SqagStorageAccessError) as refused:
                backend.fixture.storage.save_profile({"id": "synthetic-profile", "label": "Synthetic profile"})
            self.assertEqual((refused.exception.status, refused.exception.reason), (503, "object_artifact_storage_unavailable"))
            self.assert_logged_as("_write_profile", s.storage_access_error_payload(refused.exception)["error_reference"])
            self.assertEqual(self.sql("select count(*) from sqag_profiles where profile_id = 'synthetic-profile'"), [(0,)])

    def test_a_fault_in_our_own_code_is_not_called_a_storage_fault(self):
        with self.app() as backend:
            requests = self.settings_saves()
            with mock.patch.object(s.DatabaseSqagStorage, "_execute_upsert_payload", side_effect=KeyError(PRIVATE)), \
                    self.assertRaises(KeyError):
                backend.fixture.storage.change_profile_access(
                    self.profile_id, {"version": 1, "owner_user_id": None, "visibility": "shared"}, revision=1)
            for save in ("new template", "changed template", "default template"):
                with self.subTest(save=save):
                    table, _method, request = requests[save]
                    route, body = request()
                    stored = self.sql(f"select * from {table}")
                    self.log.reset_mock()
                    with mock.patch.object(s.QuoteTemplateStore, "_lock_workspace", side_effect=RuntimeError(PRIVATE)):
                        status, answer = backend.call("POST", route, body)
                    self.assertEqual((status, answer["status"]), (500, "failed"), answer)
                    [entry] = self.logged("server_error")
                    self.assertEqual((entry["reason"], entry["error_type"], entry["error_reference"]),
                                     ("quote_template_request_failed", "RuntimeError", answer["error_reference"]))
                    self.assertNotIn(PRIVATE, json.dumps([answer, entry]))
                    self.assertEqual(self.sql(f"select * from {table}"), stored)

    def start_an_hour_later(self):
        """What main() of a deployed app does, and its words on screen. Nothing listens."""
        class Started(Exception):
            pass

        now, screen = forensics.utc_now, io.StringIO()
        with (mock.patch.dict(s.JOBS, {}, clear=True), contextlib.redirect_stderr(screen),
              mock.patch.object(forensics, "utc_now", lambda: now() + dt.timedelta(hours=1)),
              mock.patch.object(s, "deploy_requires_storage_guard", return_value=False),  # It refuses SQLite.
              mock.patch.object(s, "ThreadingHTTPServer", side_effect=Started),
              mock.patch.object(sys, "argv", ["server.py", "--port", "0"])):
            try:
                return s.main(), screen.getvalue()
            except Started:
                return "started", screen.getvalue()

    def test_a_start_that_cannot_close_an_unfinished_run_says_why(self):
        """The screen gives the reference of the log line (#306, row 72). The first start after records work closes the run."""
        with self.app(ai=True):
            self.first_record()
            self.while_analysis_starts = lambda: self.refuse_records("the record is refused")
            self.assert_ordinary_refusal(self.ai_draft(), REFUSALS["the record is refused"][1])
            code, screen = self.start_an_hour_later()
            [entry] = self.logged("forensic_reconciliation_failed")
            self.assertEqual((code, screen), (2, (
                "Refusing deploy mode because runs left unfinished before this start could not be checked and closed. Check the "
                "database connection and that it stores new records, then start again. "
                f"Reference {entry['error_reference']}.\n")))
            self.assertEqual(self.sql("select status from sqag_generation_runs"), [("queued",)])
            self.accept_records()
            self.assertEqual(self.start_an_hour_later(), ("started", ""))
            self.assertEqual(self.sql("select status from sqag_generation_runs"), [("abandoned",)])


if __name__ == "__main__":
    unittest.main()
