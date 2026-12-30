"""The quote list and one quote's proofs are read once, and answer what reading each quote alone answers (#429).

Counts (`ListCounts`, `ProfileListTest`; they fail on the code before #429): the list asks the database the same
number of questions for 12 and for 500 saved quotes, reads every PDF it offers, several at once, and no question twice.
Answers (`SameAnswers`; guards, the code before #429 already answered so): after each change to what is stored, the list
and an opened quote are compared three ways: with what the process remembers, with nothing remembered, and with every
quote read alone by the plain storage. Everything goes through the HTTP routes. All data is synthetic.
"""
from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

from tests import test_runtime_privilege_contract as runtime
from tests.publication_storage_support import s
from tests.test_request_work_budget import Meter, publication_fixture
from webapp.forensics import PUBLICATION_AUTHORITY_EVIDENCE_TYPE
from webapp.internal_password_auth import InternalAuthPolicy
from webapp import stored_quote_reads
from webapp.stored_quote_reads import (
    NOT_READ, FilesAhead, PublicationWanted, ReadOnlyConnection, ReadOnlyViolation, text_fingerprint, text_fingerprint_sql,
)

LIST = "/api/quote-sessions"


def fields(row) -> dict:
    """A stored row by column name, as either engine's driver hands it over."""
    return {key: row[key] for key in row.keys()}


class SavedQuotes:
    """One really published quote, and copies of its rows under ids of their own: a real publication takes a second."""

    ROWS = {"sqag_quote_sessions": "session_id", "sqag_quote_publication_versions": "run_id", "sqag_generation_runs": "run_id",
            "sqag_generation_evidence": "run_id", "sqag_object_artifacts": "owner_id"}

    def __init__(self, fixture) -> None:
        self.fixture = fixture
        self.storage = fixture.storage
        _, result, _ = fixture.attempt("source")
        if result["status"] != "completed":
            raise AssertionError(result)
        publication = fixture.metadata()["publication"]
        self.source = {"session": fixture.session_id, "run": publication["run_id"], "job": publication["job_id"]}
        self.runs = {fixture.session_id: publication["run_id"]}
        with self.storage.connection() as connection:
            self.rows = {table: [fields(row) for row in connection.execute(
                f"select * from {table} where workspace_id = ? and {column} = ?",
                (self.storage.workspace_id, self.source["session" if column == "session_id" else "run"])).fetchall()]
                for table, column in self.ROWS.items()}

    def add(self, count: int, *, saved_profile: bool = True, owner: str = "") -> list[str]:
        """More finished quotes, each with its own records, evidence and stored files. Without a saved profile they are
        as quotes made before runs kept one: the profile of now has to prove them."""
        made = []
        with self.storage.connection() as connection:
            for _ in range(count):
                number = len(self.runs)
                session, run, job = f"quote-copy-{number}", "run-" + hashlib.sha256(str(number).encode()).hexdigest()[:24], f"job-copy-{number}"
                for table, rows in self.rows.items():
                    for row in rows:
                        if not saved_profile and row.get("evidence_type") == PUBLICATION_AUTHORITY_EVIDENCE_TYPE:
                            continue
                        if not saved_profile and row.get("evidence_type") == "generation_manifest":
                            manifest = json.loads(row["evidence_json"])
                            manifest["profile"]["snapshot"] = {"snapshot_compacted": True}
                            row = {**row, "evidence_json": json.dumps(manifest)}
                        self._insert(connection, table, row, session, run, job, owner)
                self.runs[session] = run
                made.append(session)
            connection.commit()
        return made

    def _insert(self, connection, table, source, session, run, job, owner) -> None:
        row = {key: self._renamed(value, session, run, job) for key, value in source.items()}
        if owner:
            row = {key: value.replace(self.storage.user_id, owner) if isinstance(value, str) else value for key, value in row.items()}
        unique = hashlib.sha256(f"{table}{session}{source.get('artifact_id') or source.get('evidence_id')}".encode()).hexdigest()[:24]
        if table == "sqag_generation_evidence":
            row.update(evidence_id="evidence-" + unique, evidence_sha256=text_fingerprint(row["evidence_json"]))
        if table == "sqag_object_artifacts":
            backend = self.fixture.backend
            stored = backend.store_artifact(
                workspace_id=self.storage.workspace_id, owner_type=row["owner_type"], owner_id=run, artifact_kind=row["artifact_kind"],
                filename=row["filename"], content_type=row["content_type"], content=backend._objects[source["object_key_ref"]])
            row.update(artifact_id="obj-" + unique, object_key_ref=stored.storage_key)
        connection.execute(f"insert into {table} ({', '.join(row)}) values ({', '.join('?' * len(row))})", tuple(row.values()))

    def _renamed(self, value, session, run, job):
        if not isinstance(value, str):
            return value
        return value.replace(self.source["session"], session).replace(self.source["run"], run).replace(self.source["job"], job)

    def older(self, session: str) -> None:
        """As a quote published before versions had records: its files are kept under the quote itself."""
        run, backend = self.runs[session], self.fixture.backend
        with self.storage.connection() as connection:
            rows = connection.execute("select * from sqag_object_artifacts where workspace_id = ? and owner_id = ?",
                                      (self.storage.workspace_id, run)).fetchall()
            for row in rows:
                stored = backend.store_artifact(
                    workspace_id=self.storage.workspace_id, owner_type="generated_quote", owner_id=session, artifact_kind=row["artifact_kind"],
                    filename=row["filename"], content_type=row["content_type"], content=backend._objects[row["object_key_ref"]])
                connection.execute("update sqag_object_artifacts set owner_type = ?, owner_id = ?, session_id = ?, object_key_ref = ? "
                                   "where workspace_id = ? and artifact_id = ?",
                                   ("generated_quote", session, session, stored.storage_key, self.storage.workspace_id, row["artifact_id"]))
            connection.execute("delete from sqag_quote_publication_versions where workspace_id = ? and run_id = ?",
                               (self.storage.workspace_id, run))
            connection.commit()

    def text(self, session: str) -> dict:
        with self.storage.connection() as connection:
            return json.loads(connection.execute("select metadata_json from sqag_quote_sessions where workspace_id = ? and session_id = ?",
                                                 (self.storage.workspace_id, session)).fetchone()["metadata_json"])

    def store_text(self, session: str, metadata: dict) -> None:
        self.change("update sqag_quote_sessions set metadata_json = ? where workspace_id = ? and session_id = ?",
                    json.dumps(metadata), self.storage.workspace_id, session)

    def change(self, sql: str, *params) -> None:
        with self.storage.connection() as connection:
            changed = connection.execute(sql, params).rowcount
            connection.commit()
        if not changed:
            raise AssertionError("The change touched no row")

    def file_key(self, session: str, kind: str) -> str:
        with self.storage.connection() as connection:
            return connection.execute(
                "select object_key_ref from sqag_object_artifacts where workspace_id = ? and owner_id in (?, ?) and artifact_kind = ?",
                (self.storage.workspace_id, session, self.runs[session], kind)).fetchone()["object_key_ref"]


class StoredQuoteCases:
    database_url = None

    @contextlib.contextmanager
    def saved_quotes(self, count):
        """`count` finished quotes, the first of them really published."""
        fixture = publication_fixture(self.database_url)
        with fixture.case("memory"), contextlib.ExitStack() as stack:
            quotes = SavedQuotes(fixture)
            quotes.add(count - 1)
            s.CONTENT_FACTS.clear()
            stack.callback(s.CONTENT_FACTS.clear)
            yield fixture, quotes, Meter(fixture.backend, stack)

    def get(self, fixture, path, auth=True):
        status, body = fixture.request(path, auth)
        self.assertEqual(status, 200, body[:400])
        return json.loads(body)

    def listed(self, fixture, auth=True):
        return self.get(fixture, LIST, auth)["quote_sessions"]

    def measured(self, meter, action):
        meter.settled()
        meter.reset()
        answer = action()
        return answer, meter.settled()

    @staticmethod
    def offered(sessions):
        return sorted(session["session_id"] for session in sessions if session["exports"]["pdf"]["url"])

    @contextlib.contextmanager
    def staff_dashboard(self, fixture):
        """The list as a signed-in staff member gets it: an admin also has short rows of other people's drafts."""
        server = fixture.runner.server
        policy = InternalAuthPolicy(fixture.storage.workspace_id, (SimpleNamespace(user_id="platform-user-123", email="owner@example.test"),),
                                    "synthetic", {})
        with mock.patch.object(server, "internal_policy", policy, create=True), \
                mock.patch.object(server.RequestHandlerClass, "current_staff_identity", lambda *_args: object()):
            yield


class ListCounts(StoredQuoteCases):
    """A list's work does not grow with its quotes, apart from the PDFs, which are all read and checked."""

    # questions with nothing new stored: quotes, versions, runs, evidence, files, price lists
    AGAIN = 6
    # Also the older place's records once more, after the files arrived. These quotes have no saved profile, so theirs is
    # read as it is now: its row, and its layout file's record before and after the file.
    AGAIN_WITH_OLDER_PLACE = 10
    AGAIN_WITH_LIVE_PROFILE = 9
    SIZES = (12, 50, 500)

    @staticmethod
    def first(finished):
        """After a restart also the texts, in groups: quotes and versions 50 at a time, evidence 8 at a time, the price list."""
        return 6 + 2 * -(-finished // 50) + -(-finished // 8) + 1

    def test_the_list_asks_the_same_questions_for_any_number_of_quotes(self):
        with self.saved_quotes(2) as (fixture, quotes, meter):
            self.listed(fixture)
            counts = {}
            for size in (2, 3, *self.SIZES):
                quotes.add(size - len(quotes.runs))
                with self.subTest(quotes=size):
                    s.CONTENT_FACTS.clear()
                    first, count = self.measured(meter, lambda: self.listed(fixture))
                    self.assertEqual(self.offered(first), sorted(quotes.runs), "a finished quote's PDF is not offered")
                    self.assertEqual((count["statements"], count["opened"], count["object_reads"], meter.repeated()),
                                     (self.first(size), 1, size, []))
                    first_bytes = meter.bytes_read
                    again, count = self.measured(meter, lambda: self.listed(fixture))
                    self.assertEqual(again, first)
                    self.assertEqual((count["opened"], count["object_reads"], meter.repeated()), (1, size, []))
                    self.assertLessEqual(count["transaction_ends"], 1)
                    counts[size] = count["statements"]
                    print(f"[stored-quote-reads] {type(self).__name__} {size} quotes: first {self.first(size)} statements {first_bytes} bytes, "
                          f"again {count['statements']} statements {meter.bytes_read} bytes, {len(s.CONTENT_FACTS)} results kept in "
                          f"{s.CONTENT_FACTS.size_bytes} bytes")
                    if size == 12 and meter.bytes_read:
                        self.assertLess(meter.bytes_read, 50_000, "the second list of 12 quotes moves stored texts again")
            self.assertEqual(set(counts.values()), {self.AGAIN}, counts)

    def test_every_pdf_is_read_several_at_once_and_never_more_than_eight(self):
        with self.saved_quotes(12) as (fixture, _quotes, meter):
            meter.file_seconds = 0.03
            _, count = self.measured(meter, lambda: self.listed(fixture))
            self.assertEqual(count["object_reads"], 12)
            self.assertGreater(meter.files_at_once, 1)
            self.assertLessEqual(meter.files_at_once, 8)

    def test_files_in_the_older_place_are_checked_again_in_one_question(self):
        with self.saved_quotes(5) as (fixture, quotes, meter):
            sessions = list(quotes.runs)
            for older in (sessions[:1], sessions[1:4]):
                for session in older:
                    quotes.older(session)
                with self.subTest(older=len(older)):
                    first = self.listed(fixture)
                    self.assertEqual(self.offered(first), sorted(quotes.runs))
                    again, count = self.measured(meter, lambda: self.listed(fixture))
                    self.assertEqual((again, count["statements"], count["object_reads"], meter.repeated()[1:]),
                                     (first, self.AGAIN_WITH_OLDER_PLACE, 5 + 1, []))

    def test_quotes_without_a_saved_profile_ask_the_same_questions_for_any_number_of_them(self):
        """Most real finished quotes are such ones. Besides the PDFs only the layout file is read, in every list again."""
        with self.saved_quotes(3) as (fixture, quotes, meter):
            counts, older = {}, 0
            for size in (6, 25):
                quotes.add(size - older, saved_profile=False)
                older = size
                with self.subTest(older=size):
                    s.CONTENT_FACTS.clear()
                    first, count = self.measured(meter, lambda: self.listed(fixture))
                    self.assertEqual((self.offered(first), count["object_reads"], meter.repeated()[1:]), (sorted(quotes.runs), 3 + size + 1, []))
                    again, count = self.measured(meter, lambda: self.listed(fixture))
                    self.assertEqual((again, count["object_reads"], meter.repeated()[1:]), (first, 3 + size + 1, []))
                    counts[size] = count["statements"]
            self.assertEqual(counts, {6: self.AGAIN_WITH_LIVE_PROFILE, 25: self.AGAIN_WITH_LIVE_PROFILE})

    def test_after_a_quiet_half_hour_only_texts_with_customer_words_are_read_again(self):
        now = [1000.0]
        with self.saved_quotes(12) as (fixture, _quotes, meter), mock.patch.object(s.CONTENT_FACTS, "_clock", lambda: now[0]):
            first = self.listed(fixture)
            now[0] += 31 * 60
            again, count = self.measured(meter, lambda: self.listed(fixture))
            # The texts of the quotes and of their versions; not the evidence, the largest of all, nor the price list.
            self.assertEqual((again, count["statements"], sum("evidence_json, evidence" in question for question in meter.questions)),
                             (first, self.AGAIN + 2, 0))

    def test_after_a_quiet_half_hour_customer_words_are_gone_without_another_request(self):
        now = [1000.0]
        with self.saved_quotes(2) as (fixture, _quotes, _meter), mock.patch.object(s.CONTENT_FACTS, "_clock", lambda: now[0]):
            self.listed(fixture)
            kinds = lambda: {key[0] for key in list(s.CONTENT_FACTS._entries)}
            self.assertEqual(kinds(), {"quote", "version", "run-profile", "price-list"})
            now[0] += 31 * 60
            deadline = time.monotonic() + 10
            while "quote" in kinds() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(kinds(), {"run-profile", "price-list"})

    def test_pdfs_are_read_ahead_within_a_number_of_bytes(self):
        with self.saved_quotes(8) as (fixture, quotes, meter):
            meter.file_seconds = 0.03
            size = len(fixture.backend._objects[quotes.file_key(fixture.session_id, "pdf")])
            for name, limit, most in (("room for three", 3 * size, 3), ("each larger than the limit", size - 1, 1)):
                with self.subTest(name), mock.patch.object(stored_quote_reads, "FILES_AHEAD_BYTES", limit):
                    listed, count = self.measured(meter, lambda: self.listed(fixture))
                    self.assertEqual((self.offered(listed), count["object_reads"]), (sorted(quotes.runs), 8))
                    self.assertEqual(meter.files_at_once, most)

    def test_opening_a_finished_quote_reads_each_record_once(self):
        with self.saved_quotes(3) as (fixture, quotes, meter):
            for name, statements in {"after a restart": 9, "again": 6}.items():
                with self.subTest(name):
                    opened, count = self.measured(meter, lambda: self.get(fixture, f"{LIST}/{fixture.session_id}"))
                    self.assertTrue(opened["quote_session"]["exports"]["pdf"]["url"])
                    # and what the AI cost, which only an opened quote shows
                    self.assertEqual((count["statements"], count["object_reads"], meter.repeated()), (statements + 1, 1, []))


class SameAnswers(StoredQuoteCases):
    """What is remembered never changes an answer. Each row changes one stored thing under a list already asked for."""

    def alone(self, fixture, auth=None, staff_policy=None, only=None):
        """The list with every quote read by itself through the plain storage, as before quotes were read together."""
        storage = s.app_storage_for_auth_session(auth or fixture.auth)
        creators = {s.privacy_safe_tracking_id(item.user_id): item.email for item in staff_policy.identities} if staff_policy else {}
        sessions = []
        with storage.connection() as connection:
            texts = [row["metadata_json"] for row in connection.execute(
                "select metadata_json from sqag_quote_sessions where workspace_id = ?", (storage.workspace_id,)).fetchall()]
        for text in texts:
            try:
                metadata = json.loads(text)
            except ValueError:
                continue
            if only is not None and metadata["session_id"] not in only:
                continue
            if storage._quote_session_visible_to_current_user(metadata):
                session = s.QuotePublicationReadView(storage, metadata=metadata).project_saved()
            elif staff_policy and storage.can_view_other_user_quote_sessions():
                normalized = s.normalized_quote_session_metadata(metadata)
                session = {**{key: normalized[key] for key in ("session_id", "created_at", "updated_at", "customer_summary",
                                                               "quote_company_profile", "pricing_reference", "commercials")},
                           "draft_progress": s.quote_session_draft_progress(metadata.get("draft_state")), "dashboard_summary_only": True}
            else:
                continue
            if staff_policy:
                session["created_by"] = creators.get(storage._quote_session_owner_id(metadata), "")
            sessions.append(json.loads(json.dumps(session)))
        return sorted(sessions, key=lambda item: item["session_id"])

    def assert_same_everywhere(self, fixture, auth=True, staff_policy=None, only=None):
        by_id = lambda sessions: sorted(sessions, key=lambda item: item["session_id"])
        remembered = by_id(self.listed(fixture, auth))
        alone = self.alone(fixture, None if auth is True else auth, staff_policy, only)
        s.CONTENT_FACTS.clear()
        self.assertEqual(remembered, by_id(self.listed(fixture, auth)), "what was remembered changed the answer")
        self.assertEqual([item for item in remembered if only is None or item["session_id"] in only], alone, "reading the quotes together changed the answer")
        return remembered

    # What changes under the list, one quote each and each on top of the last: whether that quote's PDF is still offered.
    # With a changed version text or a run not completed the saved profile proves nothing, and the live check passes.
    CHANGES = {
        "nothing": True, "a stored PDF changed": False, "a stored PDF is gone": False, "a file record gone": False,
        "a file record replaced": False, "a version superseded": False, "a version being deleted": False, "a version text changed": True,
        "a run not completed": True, "a finished quote edited": False, "a quote's owner changed": False, "a quote's text unreadable": False,
        "a quote's file list unreadable": False, "a quote deleted": False, "a quote without a date": True, "the profile changed": True,
        "the price list changed": False, "the price list deleted": False,
    }

    def apply(self, name, fixture, quotes, session):
        run, workspace = quotes.runs[session], quotes.storage.workspace_id
        versions, runs = "sqag_quote_publication_versions", "sqag_generation_runs"
        metadata = quotes.text(session)
        if name == "a stored PDF changed":
            key = quotes.file_key(session, "pdf")
            fixture.backend._objects[key] = b"!" * len(fixture.backend._objects[key])
        elif name == "a stored PDF is gone":
            del fixture.backend._objects[quotes.file_key(session, "pdf")]
        elif name == "a file record gone":
            quotes.change("delete from sqag_object_artifacts where workspace_id = ? and owner_id = ? and artifact_kind = 'pdf'", workspace, run)
        elif name == "a file record replaced":
            quotes.change("update sqag_object_artifacts set checksum_sha256 = ? where workspace_id = ? and owner_id = ? and artifact_kind = 'pdf'",
                          "0" * 64, workspace, run)
        elif name == "a version superseded":
            quotes.change(f"update {versions} set state = 'superseded' where workspace_id = ? and run_id = ?", workspace, run)
        elif name == "a version being deleted":
            quotes.change(f"update {versions} set deletion_state = 'deleting' where workspace_id = ? and run_id = ?", workspace, run)
        elif name == "a version text changed":
            with quotes.storage.connection() as connection:
                text = json.loads(connection.execute(f"select metadata_json from {versions} where workspace_id = ? and run_id = ?",
                                                     (workspace, run)).fetchone()["metadata_json"])
            text["exports"]["pdf"]["sha256"] = text["publication"]["proof"]["output_revision"] = "0" * 64
            quotes.change(f"update {versions} set metadata_json = ? where workspace_id = ? and run_id = ?", json.dumps(text), workspace, run)
        elif name == "a run not completed":
            quotes.change(f"update {runs} set completed_at = null where workspace_id = ? and run_id = ?", workspace, run)
        elif name == "a finished quote edited":
            metadata["draft_state"]["outputRows"][0]["description"] = "Synthetic changed row"
            quotes.store_text(session, metadata)
        elif name == "a quote's owner changed":
            metadata["owner"] = {**metadata["owner"], "user_id": "platform-user-other"}
            quotes.store_text(session, metadata)
        elif name == "a quote's text unreadable":
            quotes.change("update sqag_quote_sessions set metadata_json = '{' where workspace_id = ? and session_id = ?", workspace, session)
        elif name == "a quote's file list unreadable":
            quotes.change("update sqag_quote_sessions set draft_files_json = '{' where workspace_id = ? and session_id = ?", workspace, session)
        elif name == "a quote deleted":
            fixture.reopen().delete_quote_session(session)
        elif name == "a quote without a date":
            metadata.pop("created_at")
            quotes.store_text(session, metadata)
        elif name == "the price list changed":
            reference = quotes.storage.pricing_reference_detail(fixture.payload["pricing_reference_id"], source="company")
            reference["items"][0]["internal_cost"] += 1
            quotes.storage.save_pricing_reference(reference)
        elif name == "the price list deleted":
            quotes.change("delete from sqag_pricing_references where workspace_id = ?", workspace)
        elif name == "the profile changed":
            with quotes.storage.connection() as connection:
                payload = json.loads(connection.execute("select payload_json from sqag_profiles where workspace_id = ?", (workspace,)).fetchone()["payload_json"])
            payload["defaults"]["company"]["name"] = "Synthetic Renamed Pte Ltd"
            quotes.change("update sqag_profiles set payload_json = ? where workspace_id = ?", json.dumps(payload), workspace)
        elif name != "nothing":
            raise AssertionError(name)

    def test_each_change_shows_in_the_next_list_and_the_next_opening(self):
        with self.saved_quotes(len(self.CHANGES)) as (fixture, quotes, _meter):
            self.assertEqual(self.offered(self.listed(fixture)), sorted(quotes.runs))
            sessions = list(quotes.runs)
            for (name, offered), session, untouched in zip(self.CHANGES.items(), sessions, [*sessions[1:], sessions[0]]):
                with self.subTest(change=name):
                    self.apply(name, fixture, quotes, session)
                    undated = name == "a quote without a date"  # it shows the time of the answer
                    with mock.patch.object(s, "utc_timestamp", return_value="2026-01-01T00:00:00Z") if undated else contextlib.nullcontext():
                        # Reading each quote alone is slow: the changed one and one more here, all of them at the end.
                        listed = self.assert_same_everywhere(fixture, only=(session, untouched))
                    self.assertEqual(session in self.offered(listed), offered)
                    shown = {item["session_id"]: item for item in listed}.get(session)
                    if shown is not None and name != "a quote's file list unreadable":  # which no longer opens
                        opened = self.get(fixture, f"{LIST}/{session}")["quote_session"]
                        self.assertEqual((opened["exports"], opened["status"]), (shown["exports"], shown["status"]))
                    if undated:
                        quotes.store_text(session, {**quotes.text(session), "created_at": "2026-01-01T00:00:00Z"})
            self.assert_same_everywhere(fixture)

    def test_a_quote_whose_text_carries_another_quotes_id_changes_nothing_for_that_quote(self):
        with self.saved_quotes(3) as (fixture, quotes, _meter):
            first, middle, last = quotes.runs
            real = {**quotes.text(middle), "draft_state": {}, "exports": {}, "publication": {}}
            for damaged in (first, last):  # stored before and after the quote it names
                kept = quotes.text(damaged)
                with self.subTest(damaged=damaged):
                    quotes.store_text(damaged, real)
                    listed = self.assert_same_everywhere(fixture)
                    self.assertEqual(self.offered(listed), sorted(set(quotes.runs) - {damaged}))
                    opened = self.get(fixture, f"{LIST}/{middle}")["quote_session"]
                    self.assertTrue(opened["exports"])
                quotes.store_text(damaged, kept)

    def test_a_damaged_version_text_never_offers_a_link(self):
        """A `publication` that is no object is refused as the storage refuses it: the list and the quote do not open.
        A text that is no object at all proves nothing, so that quote alone has no link."""
        with self.saved_quotes(2) as (fixture, quotes, _meter):
            session, other = quotes.runs
            versions, key = "sqag_quote_publication_versions", (quotes.storage.workspace_id, quotes.runs[session])
            with quotes.storage.connection() as connection:
                whole = connection.execute(f"select metadata_json from {versions} where workspace_id = ? and run_id = ?", key).fetchone()["metadata_json"]
            for name, text in {**{f"publication {value!r}": json.dumps({**json.loads(whole), "publication": value}) for value in ("word", None, [], 0)},
                               "a list": json.dumps([json.loads(whole)]), "a word": '"word"'}.items():
                quotes.change(f"update {versions} set metadata_json = ? where workspace_id = ? and run_id = ?", text, *key)
                for remembered in (False, True):
                    with self.subTest(name, remembered=remembered):
                        listed, opened = fixture.request(LIST), fixture.request(f"{LIST}/{session}")
                        if name.startswith("publication"):
                            self.assertEqual((listed[0], opened[0]), (500, 503))
                            with self.assertRaises(AttributeError):
                                self.alone(fixture, only=(session,))
                        else:
                            self.assertEqual((listed[0], opened[0]), (200, 200))
                            self.assertEqual(self.offered(json.loads(listed[1])["quote_sessions"]), [other])
                            self.assertEqual({kind: export["url"] for kind, export in json.loads(opened[1])["quote_session"]["exports"].items()},
                                             {"xlsx": None, "pdf": None})
            quotes.change(f"update {versions} set metadata_json = ? where workspace_id = ? and run_id = ?", whole, *key)
            self.assertEqual(self.offered(self.listed(fixture)), sorted(quotes.runs))

    def test_the_same_ids_in_another_workspace_change_nothing(self):
        """Rows with this workspace's own ids in workspaces before and after it, each saying something else."""
        def differing(table, row):
            if table == "sqag_quote_publication_versions":
                return {**row, "state": "superseded", "metadata_json": "{}"}
            if table == "sqag_object_artifacts":
                return {**row, "checksum_sha256": "0" * 64}
            if table == "sqag_pricing_references":
                return {**row, "payload_json": json.dumps({**json.loads(row["payload_json"]), "name": "Synthetic other list"})}
            return {**row, "metadata_json": "{"}
        with self.saved_quotes(2) as (fixture, quotes, _meter):
            alone = self.alone(fixture)
            self.assertEqual(self.offered(alone), sorted(quotes.runs))
            with quotes.storage.connection() as connection:
                for table in ("sqag_quote_sessions", "sqag_quote_publication_versions", "sqag_object_artifacts", "sqag_pricing_references"):
                    rows = [fields(row) for row in connection.execute(f"select * from {table} where workspace_id = ?", (quotes.storage.workspace_id,)).fetchall()]
                    for number, row in enumerate(rows):
                        for workspace in ("a-workspace-before", "z-workspace-after"):
                            foreign = {**differing(table, row), "workspace_id": workspace}
                            if table == "sqag_object_artifacts":
                                foreign["artifact_id"] = f"obj-{workspace}-{number}"
                            connection.execute(f"insert into {table} ({', '.join(foreign)}) values ({', '.join('?' * len(foreign))})", tuple(foreign.values()))
                connection.commit()
            for remembered in (False, True):
                with self.subTest(remembered=remembered):
                    if not remembered:
                        s.CONTENT_FACTS.clear()
                    self.assertEqual(sorted(self.listed(fixture), key=lambda item: item["session_id"]), alone)
                    for session in quotes.runs:
                        opened = self.get(fixture, f"{LIST}/{session}")["quote_session"]
                        self.assertTrue(opened["exports"]["xlsx"]["url"] and opened["exports"]["pdf"]["url"])

    def test_a_quotes_own_proof_is_judged_from_its_own_text(self):
        """Other checks refuse these quotes as well; this one alone must too, as the storage's own reading does."""
        with self.saved_quotes(4) as (fixture, quotes, _meter):
            whole, row, revision, owner = quotes.runs
            damaged = {row: quotes.text(row), revision: quotes.text(revision), owner: quotes.text(owner)}
            damaged[row]["draft_state"]["outputRows"][0]["description"] = "Synthetic changed row"
            damaged[revision]["publication"]["proof"]["output_revision"] = "0" * 64
            damaged[owner]["publication"]["proof"]["subject"]["owner_id"] = "platform-user-other"
            for session, text in damaged.items():
                quotes.store_text(session, text)
            storage = fixture.reopen()
            reads = storage.one_answer_reads()
            for quote in reads.listed_quotes():
                session = quote["metadata"]["session_id"]
                with self.subTest(session=session):
                    proof = reads._current_publication_proof(quote["metadata"])
                    self.assertEqual(proof, storage._current_publication_proof(quotes.text(session)))
                    self.assertEqual(proof is not None, session == whole)

    def test_a_run_given_another_job_keeps_no_result_of_the_job_before(self):
        """The rule compares the evidence to the run's job, so the job is a part of what a kept result is found with."""
        with self.saved_quotes(1) as (fixture, quotes, _meter):
            run, storage = quotes.runs[fixture.session_id], fixture.storage

            def recorded(job):
                reads = storage.one_answer_reads()
                reads._stored.read_publications([PublicationWanted(session_id=fixture.session_id, run_id=run, price_list_id="")])
                self.assertIsNot(reads._stored.profile_authority(run), NOT_READ)
                self.assertEqual(reads._recorded_profile_authority(run, job), storage._recorded_profile_authority(run, job))
                return reads._recorded_profile_authority(run, job)
            for _ in range(2):  # read, then remembered
                self.assertTrue(recorded(quotes.source["job"]))
            quotes.change("update sqag_generation_runs set job_id = 'job-other' where workspace_id = ? and run_id = ?", storage.workspace_id, run)
            self.assertEqual(recorded("job-other"), {})

    def test_evidence_that_is_no_longer_the_recorded_one_proves_nothing_and_the_live_check_decides(self):
        """Evidence rows cannot be changed in place, so the changed text is given to the reads as the database's answer."""
        with self.saved_quotes(3) as (fixture, quotes, _meter):
            self.assertEqual(len(self.offered(self.listed(fixture))), 3)
            middle = list(quotes.runs)[1]
            run, workspace = quotes.runs[middle], quotes.storage.workspace_id
            live = []
            real = s.DatabaseSqagStorage._live_authority_as_owner
            execute = ReadOnlyConnection.execute
            asked = mock.patch.object(s.DatabaseSqagStorage, "_live_authority_as_owner", lambda storage, *args: live.append(args) or real(storage, *args))

            changed_part = ""

            def answered(connection, sql, params=()):
                cursor = execute(connection, sql, params)
                if "from sqag_generation_evidence" not in sql:
                    return cursor
                rows = [fields(row) for row in cursor.fetchall()]
                for row in rows:
                    if row.get("run_id", params[-1]) == run and row["evidence_type"] == "generation_manifest":
                        if changed_part == "recorded fingerprint":
                            row["evidence_sha256"] = "f" * 64
                        elif "current_sha256" in row:
                            row["current_sha256"] = "f" * 64
                        else:
                            row["evidence_json"] += " "
                return SimpleNamespace(fetchall=lambda: rows)
            def listed_with_the_live_check():
                live.clear()
                with asked:
                    self.assertEqual(len(self.offered(self.listed(fixture))), 3, "the live profile and price list still prove the quote")
                    self.assertTrue(live, "the live check was not asked")
                    self.assert_same_everywhere(fixture)
            with asked:
                self.listed(fixture)
                self.assertEqual(live, [], "a saved profile that proves the quote needs no live check")
            for changed_part in ("text", "recorded fingerprint"):
                self.listed(fixture)  # so that the unchanged evidence's result is remembered
                with self.subTest(evidence=changed_part), mock.patch.object(ReadOnlyConnection, "execute", answered):
                    listed_with_the_live_check()
            for table, column, value in (("sqag_generation_runs", "completed_at", lambda old: None), ("sqag_generation_runs", "job_id", lambda old: "job-other"),
                                         ("sqag_quote_publication_versions", "metadata_json", lambda old: old.replace('"output_revision"', '"other_revision"'))):
                with self.subTest(f"another {column}"):
                    if self.database_url and table == "sqag_generation_runs":
                        continue  # the runtime role may not change a finished run
                    with quotes.storage.connection() as connection:
                        old = connection.execute(f"select {column} as value from {table} where workspace_id = ? and run_id = ?", (workspace, run)).fetchone()["value"]
                    quotes.change(f"update {table} set {column} = ? where workspace_id = ? and run_id = ?", value(old), workspace, run)
                    listed_with_the_live_check()
                    quotes.change(f"update {table} set {column} = ? where workspace_id = ? and run_id = ?", old, workspace, run)

    def test_a_text_that_changes_between_its_fingerprint_and_its_reading_is_never_mistaken_for_the_old_one(self):
        """The list asks for fingerprints, then for the texts it does not know. The row changes in between, then back."""
        def renamed(text):
            metadata = json.loads(text)
            metadata["updated_at"] = "2030-01-01T00:00:00Z"
            return json.dumps(metadata)

        def repriced(text):
            reference = json.loads(text)
            reference["items"][0]["description"] = "Synthetic changed item"
            return json.dumps(reference)

        def without_pdf(text):
            version = json.loads(text)
            del version["exports"]["pdf"]
            return json.dumps(version)
        with self.saved_quotes(1) as (fixture, quotes, _meter):
            workspace, execute = quotes.storage.workspace_id, ReadOnlyConnection.execute
            before = self.listed(fixture)
            for table, column, change in (("sqag_quote_sessions", "metadata_json", renamed), ("sqag_pricing_references", "payload_json", repriced),
                                          ("sqag_quote_publication_versions", "metadata_json", without_pdf)):
                with self.subTest(table=table):
                    with quotes.storage.connection() as connection:
                        old = connection.execute(f"select {column} as text from {table} where workspace_id = ?", (workspace,)).fetchone()["text"]
                    new, changed = change(old), []

                    def meanwhile(connection, sql, params=()):
                        cursor = execute(connection, sql, params)
                        if changed or f"from {table}" not in sql or "sha256" not in sql:
                            return cursor
                        rows = cursor.fetchall()
                        changed.append(True)
                        quotes.change(f"update {table} set {column} = ? where workspace_id = ?", new, workspace)
                        return SimpleNamespace(fetchall=lambda: rows)
                    s.CONTENT_FACTS.clear()
                    with mock.patch.object(ReadOnlyConnection, "execute", meanwhile):
                        during = self.listed(fixture)
                    self.assertTrue(changed)
                    quotes.change(f"update {table} set {column} = ? where workspace_id = ?", old, workspace)
                    self.assertEqual(self.listed(fixture), before, "the new text's result was kept as the old text's")
                    quotes.change(f"update {table} set {column} = ? where workspace_id = ?", new, workspace)
                    s.CONTENT_FACTS.clear()
                    self.assertEqual(during, self.listed(fixture), "the list did not use the new text")
                    quotes.change(f"update {table} set {column} = ? where workspace_id = ?", old, workspace)

    def test_a_quote_without_a_saved_profile_is_judged_with_its_owners_rights(self):
        """Two owners, one profile, seen by an admin: the profile's text is read once, who may use it is asked per quote."""
        with self.saved_quotes(1) as (fixture, quotes, _meter):
            owner = quotes.storage.user_id
            quotes.add(1, saved_profile=False, owner="platform-user-other")
            [mine] = quotes.add(1, saved_profile=False)
            quotes.add(1, saved_profile=False, owner="platform-user-other")
            admin = fixture.fixture.platform_auth_session(quotes.storage.workspace_id, "admin", "platform-user-admin")
            every = sorted(quotes.runs)
            for visibility, offered in (("shared", every), ("user", sorted([fixture.session_id, mine])), ("shared", every)):
                with self.subTest(visibility=visibility):
                    fixture.set_profile_access({"version": 1, "owner_user_id": owner, "visibility": visibility})
                    listed = self.assert_same_everywhere(fixture, admin)
                    self.assertEqual((len(listed), self.offered(listed)), (4, offered))

    def test_an_admin_on_the_staff_dashboard_gets_the_row_each_quote_is_due_now(self):
        early, basis = {"activeSidePanel": "customer", "workflowStage": "customer_review"}, {"activeSidePanel": "basis", "workflowStage": "basis_review"}
        with self.saved_quotes(4) as (fixture, quotes, _meter):
            workspace = quotes.storage.workspace_id
            admin = fixture.fixture.platform_auth_session(workspace, "admin", "platform-user-admin")
            policy = InternalAuthPolicy(workspace, (SimpleNamespace(user_id="platform-user-123", email="owner@example.test"),), "synthetic", {})
            _generated, draft, ownerless, ownerless_draft = quotes.runs
            finished = {session: quotes.text(session) for session in quotes.runs}
            at = lambda session, step, generated: {
                **finished[session], "draft_state": step, "status": {**finished[session]["status"], "quote_generated": generated}}
            quotes.store_text(ownerless, {**finished[ownerless], "owner": {}})
            quotes.store_text(ownerless_draft, {**at(ownerless_draft, early, False), "owner": {}})
            for step, generated in ((early, False), (basis, False), (early, True), (early, False)):
                draft_is_short = step is early and not generated
                with self.subTest(step=step["activeSidePanel"], generated=generated), self.staff_dashboard(fixture):
                    quotes.store_text(draft, at(draft, step, generated))
                    listed = {item["session_id"]: item for item in self.assert_same_everywhere(fixture, admin, policy)}
                    self.assertEqual({session for session, item in listed.items() if item.get("dashboard_summary_only")},
                                     {ownerless_draft, draft} if draft_is_short else {ownerless_draft})
                    self.assertEqual({session: item["created_by"] for session, item in listed.items()},
                                     {session: "" if session in (ownerless, ownerless_draft) else "owner@example.test" for session in quotes.runs})

    @staticmethod
    def kept():
        """The records something is kept about: quotes, runs and price lists."""
        return {key[2] for key in s.CONTENT_FACTS._entries}

    def test_a_deleted_quotes_facts_go_with_it(self):
        with self.saved_quotes(3) as (fixture, quotes, _meter):
            self.listed(fixture)
            storage = fixture.reopen()
            storage.role = "admin"  # the retention delete runs as one
            for name, delete, session in zip(("a person's", "the retention's"),
                                             (storage.delete_quote_session, storage.delete_quote_session_for_retention), list(quotes.runs)[1:]):
                with self.subTest(name):
                    before = self.kept()
                    self.assertLessEqual({session, quotes.runs[session]}, before)
                    self.assertTrue(delete(session))
                    self.assertEqual(self.kept(), before - {session, quotes.runs[session]})

    def assert_a_list_right_before_the_delete_leaves_nothing(self, delete_named):
        """Another request lists the quotes right before this one's rows go: what it kept goes with them. Told of the
        delete first, the memory would keep the deleted quote's words, for no later delete names it."""
        with self.saved_quotes(2) as (fixture, quotes, _meter):
            session, listed = list(quotes.runs)[1], []
            delete_rows = s.DatabaseSqagStorage._delete_quote_session_with_publications

            def list_first(storage, *args, **kwargs):
                listed.extend(self.listed(fixture))
                self.assertLessEqual({session, quotes.runs[session]}, self.kept())
                return delete_rows(storage, *args, **kwargs)
            storage = fixture.reopen()
            storage.role = "admin"  # the retention delete runs as one
            with mock.patch.object(s.DatabaseSqagStorage, "_delete_quote_session_with_publications", list_first):
                self.assertTrue(getattr(storage, delete_named)(session))
            self.assertIn(session, [item["session_id"] for item in listed])
            self.assertEqual(self.kept() & {session, quotes.runs[session]}, set())
            self.assertLessEqual({fixture.session_id, quotes.runs[fixture.session_id]}, self.kept(), "the other quote is still kept")

    def test_a_persons_delete_forgets_the_quote_after_its_rows_are_gone(self):
        self.assert_a_list_right_before_the_delete_leaves_nothing("delete_quote_session")

    def test_the_retentions_delete_forgets_the_quote_after_its_rows_are_gone(self):
        self.assert_a_list_right_before_the_delete_leaves_nothing("delete_quote_session_for_retention")

    def test_a_quote_deleted_while_another_request_reads_it_is_not_kept_again(self):
        """The list has a text in hand, the quote is deleted, then the list works out its result."""
        with self.saved_quotes(4) as (fixture, quotes, _meter):
            execute = ReadOnlyConnection.execute
            for session, question in zip(list(quotes.runs)[1:], (
                    "select session_id, metadata_json", "select run_id, metadata_json", "select run_id, evidence_type, evidence_json")):
                deleted = []

                def meanwhile(connection, sql, params=()):
                    cursor = execute(connection, sql, params)
                    if deleted or not sql.startswith(question):
                        return cursor
                    rows = cursor.fetchall()
                    deleted.append(fixture.reopen().delete_quote_session(session))
                    return SimpleNamespace(fetchall=lambda: rows)
                with self.subTest(question):
                    s.CONTENT_FACTS.clear()
                    with mock.patch.object(ReadOnlyConnection, "execute", meanwhile):
                        self.listed(fixture)
                    self.assertEqual(deleted, [True])
                    self.assertEqual(self.kept() & {session, quotes.runs[session]}, set())
                    self.assertNotIn(session, [item["session_id"] for item in self.listed(fixture)])
                    self.assertLessEqual({fixture.session_id, quotes.runs[fixture.session_id]}, self.kept(), "the quotes left are kept again")

    def test_a_failed_save_after_a_read_block_leaves_nothing_written(self):
        """Whatever became of the read block, and also when the driver could not be set back."""
        real = s.PostgresConnectionAdapter.statements_stand_alone

        def stuck(raises):
            def statements_stand_alone(adapter, alone):
                if alone:
                    return real(adapter, True)
                if raises:
                    raise OSError("synthetic driver fault")
            return statements_stand_alone
        with self.saved_quotes(1) as (fixture, _quotes, _meter):
            storage = fixture.storage
            for name, sql, setting in (("a read that failed", "select missing_column from sqag_quote_sessions", real),
                                       ("a read that worked", "select 1", real), ("not set back, with an error", "select 1", stuck(True)),
                                       ("not set back, silently", "select 1", stuck(False))):
                with self.subTest(name), mock.patch.object(s.PostgresConnectionAdapter, "statements_stand_alone", setting):
                    with s.RequestWork.scope():
                        with contextlib.suppress(Exception), storage.read_connection() as connection:
                            connection.execute(sql).fetchall()
                        with self.assertRaisesRegex(ValueError, "synthetic failed save"), storage.connection() as connection:
                            for number in range(2):
                                connection.execute(
                                    "insert into sqag_quote_sessions (workspace_id, session_id, metadata_json, draft_files_json, created_at, updated_at) "
                                    "values (?, ?, ?, '[]', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                                    (storage.workspace_id, f"quote-half-{number}", "null"))
                            raise ValueError("synthetic failed save")
                    with storage.connection() as connection:
                        self.assertEqual(len(connection.execute("select session_id from sqag_quote_sessions where workspace_id = ?",
                                                                (storage.workspace_id,)).fetchall()), 1)

    def test_another_person_gets_only_what_they_may_see(self):
        with self.saved_quotes(3) as (fixture, quotes, _meter):
            draft = copy.deepcopy(fixture.payload)
            draft["quote_session"]["session_id"] = "quote-unfinished"
            draft["quote_session"]["draft_state"] = {"activeSidePanel": "customer", "workflowStage": "customer_review"}
            fixture.storage.create_or_update_quote_session(draft)
            workspace = quotes.storage.workspace_id
            person = lambda role, workspace=workspace: fixture.fixture.platform_auth_session(workspace, role, f"platform-user-{role}")
            policy = InternalAuthPolicy(workspace, (SimpleNamespace(user_id="platform-user-123", email="owner@example.test"),), "synthetic", {})
            self.assertEqual(len(self.listed(fixture)), 4)
            for name, auth, visible, offered in (
                ("an operator", person("operator"), 0, 0), ("a viewer", person("viewer"), 0, 0),
                ("an admin", person("admin"), 3, 3), ("an admin of another workspace", person("admin", "workspace-publication-other"), 0, 0),
                ("the owner again", True, 4, 3),
            ):
                with self.subTest(person=name):
                    listed = self.assert_same_everywhere(fixture, auth)
                    self.assertEqual((len(listed), len(self.offered(listed))), (visible, offered))
            with self.staff_dashboard(fixture):
                for name, auth, rows, short in (("an admin", person("admin"), 4, 1), ("an operator", person("operator"), 0, 0),
                                                ("the owner", True, 4, 0)):
                    with self.subTest(staff_dashboard=name):
                        listed = self.assert_same_everywhere(fixture, auth, policy)
                        summaries = [item for item in listed if item.get("dashboard_summary_only")]
                        self.assertEqual((len(listed), len(summaries)), (rows, short))
                        for item in listed:
                            self.assertEqual(item["created_by"], "owner@example.test")
                        for item in summaries:
                            self.assertEqual(set(item), {"session_id", "created_at", "updated_at", "customer_summary", "quote_company_profile",
                                                         "pricing_reference", "commercials", "draft_progress", "dashboard_summary_only", "created_by"})

    def test_no_file_or_record_is_read_for_an_admins_short_rows(self):
        with self.saved_quotes(1) as (fixture, quotes, meter):
            metadata = quotes.text(fixture.session_id)
            metadata["status"]["quote_generated"] = False
            metadata["draft_state"] = {"activeSidePanel": "customer", "workflowStage": "customer_review"}
            quotes.store_text(fixture.session_id, metadata)
            admin = fixture.fixture.platform_auth_session(quotes.storage.workspace_id, "admin", "platform-user-admin")
            with self.staff_dashboard(fixture):
                listed, count = self.measured(meter, lambda: self.listed(fixture, admin))
            self.assertEqual([item.get("dashboard_summary_only") for item in listed], [True])
            self.assertEqual((count["statements"], count["object_reads"]), (2, 0))

    @contextlib.contextmanager
    def changed_while_read(self, fixture, quotes, key, change, *params):
        """The stored file's record changes once, when its bytes are on their way."""
        retrieve, changed = fixture.backend.retrieve_artifact, []

        def meanwhile(metadata, **kwargs):
            content = retrieve(metadata, **kwargs)
            if metadata.storage_key == key and not changed:
                changed.append(True)
                quotes.change(f"{change} where object_key_ref = ?", *params, key)
            return content
        with mock.patch.object(fixture.backend, "retrieve_artifact", meanwhile):
            yield
        self.assertTrue(changed)

    FILE_CHANGES = {"replaced": ("update sqag_object_artifacts set artifact_id = 'replaced-' || artifact_id, checksum_sha256 = ?", "0" * 64),
                    "deleted": ("update sqag_object_artifacts set status = ?", "deleted"), "gone": ("delete from sqag_object_artifacts",)}

    def test_an_older_file_changed_while_it_is_read_is_checked_again(self):
        with self.saved_quotes(1 + 2 * len(self.FILE_CHANGES)) as (fixture, quotes, _meter):
            sessions, gone = iter(list(quotes.runs)[1:]), set()
            for name, change in self.FILE_CHANGES.items():
                for shown in ("in the list", "opened"):
                    session = next(sessions)
                    quotes.older(session)
                    with self.subTest(name, shown=shown):
                        with self.changed_while_read(fixture, quotes, quotes.file_key(session, "pdf"), *change):
                            if shown == "opened":
                                exports = self.get(fixture, f"{LIST}/{session}")["quote_session"]["exports"]
                                self.assertIsNone(exports["pdf"]["url"])
                            else:
                                self.assertEqual(self.offered(self.listed(fixture)), sorted(set(quotes.runs) - gone - {session}))
                        gone.add(session)

    def test_a_drafts_picture_changed_while_the_draft_opens_is_not_shown(self):
        with self.saved_quotes(1) as (fixture, quotes, _meter):
            pictures = [b"synthetic picture " + bytes([65 + number]) for number in range(3)]
            for name, change in {"nothing": None, **self.FILE_CHANGES}.items():
                session = f"quote-pictures-{name}"
                fixture.storage.create_or_update_quote_session({"quote_session": {"session_id": session, "draft_files": [
                    {"session_file_key": f"picture-{number}", "name": f"picture-{number}.png", "type": "image/png", "size": len(content),
                     "data_url": "data:image/png;base64," + base64.b64encode(content).decode("ascii")} for number, content in enumerate(pictures)]}})
                with quotes.storage.connection() as connection:
                    keys = [row["object_key_ref"] for row in connection.execute(
                        "select object_key_ref from sqag_object_artifacts where workspace_id = ? and owner_type = 'uploaded_reference' and owner_id = ? "
                        "order by artifact_kind", (quotes.storage.workspace_id, session)).fetchall()]
                self.assertEqual(len(keys), len(pictures))
                with self.subTest(name), contextlib.ExitStack() as stack:
                    if change:
                        stack.enter_context(self.changed_while_read(fixture, quotes, keys[1], *change))
                    status, body = fixture.request(f"{LIST}/{session}")
                    self.assertEqual(status, 503 if change else 200, body[:400])
                    for content in pictures if not change else ():
                        self.assertIn(base64.b64encode(content), body)

    def test_a_kept_result_reads_no_clock_setting_or_other_row(self):
        """The facts of a quote follow from its text, its workspace and its id alone."""
        with self.saved_quotes(1) as (fixture, quotes, _meter):
            reads = fixture.storage.one_answer_reads()
            text = json.dumps(quotes.text(fixture.session_id))
            expected = reads._listed_quote(fixture.session_id, text, "[]")
            self.assertTrue(expected[1])
            forbidden = AssertionError("a kept result read something besides its text")
            other = s.DatabaseSqagStorage(fixture.storage.database_url, fixture.storage.workspace_id, role="viewer", user_id="somebody-else",
                                          expected_session_role=fixture.storage.expected_session_role).one_answer_reads()
            with mock.patch.object(s, "utc_timestamp", side_effect=forbidden), mock.patch.object(s, "read_dotenv_value", side_effect=forbidden), \
                    mock.patch.object(s.DatabaseSqagStorage, "connection", side_effect=forbidden):
                self.assertEqual(other._listed_quote(fixture.session_id, text, "[]"), expected)
            undated = {key: value for key, value in json.loads(text).items() if key != "created_at"}
            self.assertFalse(reads._listed_quote(fixture.session_id, json.dumps(undated), "[]")[1])


class ProfileListTest(StoredQuoteCases, unittest.TestCase):
    def test_the_profile_table_is_read_once_and_each_logo_travels_once(self):
        with self.saved_quotes(1) as (fixture, quotes, meter):
            logo = "data:image/png;base64," + "QUJD" * 500
            with quotes.storage.connection() as connection:
                profile = json.loads(connection.execute("select payload_json from sqag_profiles where workspace_id = ?",
                                                        (quotes.storage.workspace_id,)).fetchone()["payload_json"])
            profile["defaults"]["company"]["logo_data_url"] = logo
            quotes.change("update sqag_profiles set payload_json = ? where workspace_id = ?", json.dumps(profile), quotes.storage.workspace_id)
            answer, count = self.measured(meter, lambda: self.get(fixture, "/api/profiles"))
            self.assertEqual(sum("from sqag_profiles" in question for question in meter.questions), 1)
            self.assertEqual((count["statements"], json.dumps(answer).count(logo)), (2, 1))
            [listed], [company] = answer["profiles"], answer["company_profiles"]
            self.assertEqual(company["defaults"]["company"]["logo_data_url"], logo)
            self.assertEqual(company["quote_detail_presets"], [{"id": "default", "name": company["label"]}])
            # What the page's profile rows are read for, and no details in a second place.
            self.assertEqual({**company, **listed}, company)
            self.assertEqual(set(company) - set(listed), {"defaults", "quote_detail_presets"})
            self.assertLessEqual({"id", "label", "source", "description", "default_quote_detail_preset", "default_pricing_reference",
                                  "permissions", "revision"}, set(listed))


    def test_a_person_who_may_not_make_quotes_gets_their_profiles_as_before(self):
        with self.saved_quotes(1) as (fixture, _quotes, _meter):
            viewer = fixture.fixture.platform_auth_session(fixture.storage.workspace_id, "viewer", "platform-user-viewer")
            fixture.set_profile_access({"version": 1, "owner_user_id": fixture.storage.user_id, "visibility": "shared"})
            answer = self.get(fixture, "/api/profiles", viewer)
            self.assertEqual((answer["company_profiles"], answer["profiles"]),
                             ([], json.loads(json.dumps(s.app_storage_for_auth_session(viewer).list_profiles()))))
            self.assertIn("defaults", answer["profiles"][0])


class SqliteListCountsTest(ListCounts, unittest.TestCase):
    pass


class SqliteSameAnswersTest(SameAnswers, unittest.TestCase):
    pass


class PostgresCases:
    @classmethod
    def setUpClass(cls):
        runtime.RuntimePrivilegeContractPostgresIntegrationTest.setUpClass()

    def setUp(self):
        self.runtime = runtime.RuntimePrivilegeContractPostgresIntegrationTest("runTest")
        self.addCleanup(self.runtime.doCleanups)
        self.runtime.setUp()
        self.database_url = runtime.safe_postgres_url("sqag_runtime", self.runtime.database_name)


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class PostgresListCountsTest(PostgresCases, ListCounts, unittest.TestCase):
    SIZES = (12, 50)
    # Nothing in these depends on the database engine.
    test_every_pdf_is_read_several_at_once_and_never_more_than_eight = None
    test_after_a_quiet_half_hour_only_texts_with_customer_words_are_read_again = None
    test_after_a_quiet_half_hour_customer_words_are_gone_without_another_request = None
    test_pdfs_are_read_ahead_within_a_number_of_bytes = None

    def test_the_database_works_out_the_same_fingerprint_and_how_long_it_takes_for_large_texts(self):
        """Printed, not asserted: the plan's limit is 0.3 s for a list of 50 quotes. A real one has 9.1 MB of text at 12
        quotes and 37.6 MB at 50 (18 finished ones of over 1 MB); the last row is 50 finished ones."""
        with self.saved_quotes(1) as (_fixture, quotes, _meter):
            column = text_fingerprint_sql("postgres_compatible", "metadata_json")
            for texts, megabytes in ((12, 9.1), (50, 37.6), (50, 68.0)):
                workspace, length = f"workspace-large-{texts}-{int(megabytes)}", int(megabytes * 1e6 / texts)
                # Text of its own in every row, which the database can compress about as far as real evidence.
                stored = {f"quote-large-{number}": "Caf\u00e9 \u5c55\u793a " + "".join(
                    f'{{"line":{line},"note":"{hashlib.sha256(f"{number}-{line}".encode()).hexdigest()}","unit":"sqm","included":true}},'
                    for line in range(length // 116)) for number in range(texts)}
                with quotes.storage.connection() as connection:
                    for session, text in stored.items():
                        connection.execute(
                            "insert into sqag_quote_sessions (workspace_id, session_id, metadata_json, draft_files_json, created_at, updated_at) "
                            "values (?, ?, ?, '[]', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')", (workspace, session, text))
                    connection.commit()
                seconds = []
                for _ in range(5):
                    with quotes.storage.read_connection() as connection:
                        started = time.perf_counter()
                        rows = connection.execute(f"select session_id, {column} as sha from sqag_quote_sessions where workspace_id = ?", (workspace,)).fetchall()
                        seconds.append(time.perf_counter() - started)
                self.assertEqual({row["session_id"]: row["sha"] for row in rows}, {session: text_fingerprint(text) for session, text in stored.items()})
                print(f"[stored-quote-reads] PostgreSQL fingerprints of {texts} texts, {sum(len(text.encode()) for text in stored.values()) / 1e6:.1f} MB: "
                      f"{min(seconds):.3f} s fastest, {sorted(seconds)[2]:.3f} s middle, {max(seconds):.3f} s slowest of 5")


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class PostgresSameAnswersTest(PostgresCases, SameAnswers, unittest.TestCase):
    # The runtime role may not delete price lists or versions by hand; the changes the engines could answer differently.
    CHANGES = {name: SameAnswers.CHANGES[name] for name in (
        "nothing", "a stored PDF changed", "a finished quote edited", "a version superseded", "a file record replaced", "the price list changed")}
    # Nothing in these depends on the database engine.
    test_a_kept_result_reads_no_clock_setting_or_other_row = None
    test_a_quote_whose_text_carries_another_quotes_id_changes_nothing_for_that_quote = None
    test_a_damaged_version_text_never_offers_a_link = None
    test_a_deleted_quotes_facts_go_with_it = None
    test_a_persons_delete_forgets_the_quote_after_its_rows_are_gone = None
    test_the_retentions_delete_forgets_the_quote_after_its_rows_are_gone = None
    test_a_quote_deleted_while_another_request_reads_it_is_not_kept_again = None
    test_a_quotes_own_proof_is_judged_from_its_own_text = None
    test_a_run_given_another_job_keeps_no_result_of_the_job_before = None
    test_an_older_file_changed_while_it_is_read_is_checked_again = None
    test_a_drafts_picture_changed_while_the_draft_opens_is_not_shown = None
    test_the_same_ids_in_another_workspace_change_nothing = None
    test_no_file_or_record_is_read_for_an_admins_short_rows = None


class ReadOnlyConnectionTest(unittest.TestCase):
    def test_only_plain_selects_run(self):
        ran = []
        connection = ReadOnlyConnection(SimpleNamespace(execute=lambda sql, params=(): ran.append(sql)))
        for sql in ("select 1", "  SELECT payload_json from sqag_profiles where workspace_id = ? order by profile_id",
                    "select updated_at, deleted_at, status from sqag_object_artifacts where status = ?"):
            connection.execute(sql, ())
        self.assertEqual(len(ran), 3)
        for sql in ("update sqag_profiles set payload_json = ''", "insert into sqag_profiles values (1)", "delete from sqag_profiles",
                    "select payload_json from sqag_profiles for update", "select 1 from sqag_profiles FOR NO KEY UPDATE",
                    "select 1 from sqag_profiles for share", "select 1 from sqag_profiles for key share", "select pg_advisory_xact_lock(1)",
                    "select pg_try_advisory_xact_lock(1)", "select pg_catalog.pg_advisory_lock(1)", "select set_config('role', 'x', false)",
                    "select 1; delete from sqag_profiles", "select * into copy from sqag_profiles", "select nextval('numbers')",
                    "with gone as (delete from sqag_profiles returning 1) select * from gone",
                    "commit", "rollback", "begin", "savepoint a", "set role x", "pragma foreign_keys = off", "selected"):
            with self.subTest(sql), self.assertRaises(ReadOnlyViolation):
                connection.execute(sql)
        self.assertEqual(len(ran), 3)
        for name in ("commit", "rollback", "close", "cursor"):
            self.assertFalse(hasattr(connection, name), name)


class FilesAheadTest(unittest.TestCase):
    def read(self, file):
        with self.lock:
            self.started.append(file)
            self.now += 1
            self.most = max(self.most, self.now)
        time.sleep(0.01)
        with self.lock:
            self.now -= 1
        if file == "broken":
            raise s.ObjectStorageContractError("Synthetic")
        return f"bytes of {file}".encode()

    def setUp(self):
        self.lock, self.started, self.now, self.most = threading.Lock(), [], 0, 0

    def test_files_come_in_order_each_read_once_and_at_most_the_limit_wait(self):
        files = [f"file-{number}" for number in range(20)]
        with FilesAhead(self.read, files, size=len, limit=4) as ahead:
            for index, file in enumerate(files):
                self.assertEqual(ahead.take(file), f"bytes of {file}".encode())
                self.assertLessEqual(len(self.started), index + 1 + 4)
        self.assertEqual((sorted(self.started), 1 < self.most <= 4), (sorted(files), True))

    def test_a_failed_read_fails_where_it_is_taken_and_the_others_still_come_side_by_side(self):
        files = ["first", "broken", *(f"file-{number}" for number in range(6))]
        with FilesAhead(self.read, files, size=len, limit=3) as ahead:
            self.assertEqual(ahead.take("first"), b"bytes of first")
            with self.assertRaises(s.ObjectStorageContractError):
                ahead.take("broken")
            for file in files[2:]:
                self.assertEqual(ahead.take(file), f"bytes of {file}".encode())
        self.assertEqual(sorted(self.started), sorted(files))

    def test_a_file_not_named_is_read_when_taken_and_one_left_out_holds_nothing_up(self):
        files = [f"file-{number}" for number in range(6)]
        with FilesAhead(self.read, files, size=len, limit=2) as ahead:
            self.assertEqual(ahead.take("another"), b"bytes of another")
            for file in files[:5]:
                ahead.leave(file)
            ahead.leave(None)
            self.assertEqual(ahead.take("file-5"), b"bytes of file-5")

    def test_files_held_together_stay_within_the_bytes_and_a_larger_one_is_held_alone(self):
        sizes = {"a": 4, "b": 4, "c": 2, "large": 25, "d": 6, "e": 4, "f": 1, "last": 10, "g": 0}
        held, now, most = {}, [0], {}

        def read(file):
            with self.lock:
                held[file] = sizes[file]
                most[file] = sum(held.values())
                now[0] = max(now[0], len(held))
            time.sleep(0.01)
            return file.encode()
        for leaves in (True, False):  # the list says when it is past a file; the pictures of a draft are only taken
            most.clear()
            with self.subTest(leaves=leaves), FilesAhead(read, sizes, size=sizes.get, limit=4, max_bytes=10) as ahead:
                for file in sizes:
                    self.assertEqual(ahead.take(file), file.encode())
                    time.sleep(0.02)  # whatever may start beside it has
                    with self.lock:
                        self.assertLessEqual(sum(held.values()), max(10, sizes[file]), file)
                        self.assertEqual(file == "large" and len(held) > 1, False, held)
                        del held[file]
                    if leaves:
                        ahead.leave(file)
            self.assertEqual((set(most), most["large"], max(size for file, size in most.items() if file != "large") <= 10), (set(sizes), 25, True))
        self.assertGreater(now[0], 1, "nothing was read side by side")

    def test_leaving_early_starts_no_more_reads(self):
        with self.assertRaises(RuntimeError), FilesAhead(self.read, [f"file-{number}" for number in range(30)], size=len, limit=2) as ahead:
            ahead.take("file-0")
            raise RuntimeError("synthetic")
        self.assertLess(len(self.started), 8)


class SharedStorageClientTest(unittest.TestCase):
    def test_one_client_is_made_until_a_setting_changes(self):
        made = []

        def make(service, **options):
            made.append(options["endpoint_url"])
            return object()
        shared = s.SharedObjectStorageClient()
        options = {"endpoint_url": "https://storage.example.test", "aws_secret_access_key": "synthetic"}
        first = shared.client(make, dict(options))
        self.assertIs(shared.client(make, dict(options)), first)
        self.assertIsNot(shared.client(make, {**options, "aws_secret_access_key": "synthetic-changed"}), first)
        self.assertEqual(len(made), 2)

    def test_eight_lists_at_once_reuse_its_connections_and_log_no_full_pool(self):
        import boto3
        connections, lock = set(), threading.Lock()

        class Store(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                with lock:
                    connections.add(self.client_address)
                time.sleep(0.02)
                self.send_response(200)
                self.send_header("Content-Length", "4")
                self.end_headers()
                self.wfile.write(b"file")

            def log_message(self, *_args):
                pass
        store = ThreadingHTTPServer(("127.0.0.1", 0), Store)
        store.daemon_threads = True
        self.addCleanup(store.server_close)
        self.addCleanup(store.shutdown)
        threading.Thread(target=store.serve_forever, daemon=True).start()
        client = s.SharedObjectStorageClient().client(boto3.client, {
            "endpoint_url": f"http://127.0.0.1:{store.server_port}", "region_name": "auto",
            "aws_access_key_id": "synthetic", "aws_secret_access_key": "synthetic"})
        self.addCleanup(client.close)
        everyone, whole = threading.Barrier(8), []

        def one_list():
            files = [f"file-{number}" for number in range(24)]
            everyone.wait(10)
            with FilesAhead(lambda key: client.get_object(Bucket="synthetic", Key=key)["Body"].read(), files, size=len) as ahead:
                whole.append(all(ahead.take(file) == b"file" for file in files))
        with self.assertNoLogs("urllib3.connectionpool", "WARNING"):
            lists = [threading.Thread(target=one_list) for _ in range(8)]
            for thread in lists:
                thread.start()
            for thread in lists:
                thread.join(30)
        self.assertEqual(whole, [True] * 8)
        self.assertLessEqual(len(connections), 64)


if __name__ == "__main__":
    unittest.main()
