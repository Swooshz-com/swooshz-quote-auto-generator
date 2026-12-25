"""A page's own save is not another person's change (#209): the X-SQAG-Page-Saves header of a quote save.

A page whose save reached the server, but whose answer was lost (a refresh, a closed tab, a cut connection), still names
the version it sent that save from. The server goes on from it only while one of the saves the page names is the last thing
written to the quote. Driven over HTTP on local file storage and on database storage (SQLite), with synthetic quotes only.
"""
from __future__ import annotations

import copy
import functools
import time
import unittest
from unittest import mock

from tests import test_quote_line_decisions as lines
from tests.publication_storage_support import s

SAVE = "/api/quote-sessions"
HEADER = "X-SQAG-Page-Saves"
PAGE, RELOADED, OTHER = "a" * 32, "b" * 32, "c" * 32


def on_each_storage(test):
    @functools.wraps(test)
    def run(self):
        for backend_class in self.backends:
            with self.subTest(storage=backend_class.name), backend_class(self).running() as backend:
                test(self, backend)
    return run


class QuotePageSavesTest(unittest.TestCase):
    backends = (lines.LocalBackend, lines.DatabaseBackend)
    setUp = lines.QuoteLineDecisionsTest.setUp
    base_payload = lines.QuoteLineDecisionsTest.base_payload
    create = lines.QuoteLineDecisionsTest.create

    def save(self, backend, payload, version, project, saves=None):
        body = {**copy.deepcopy(payload), "customer_summary": {"project_name": project}, "expected_draft_version": version}
        return backend.call("POST", SAVE, body, {HEADER: saves} if saves else None)

    def tick(self, backend, session_id, version, saves):
        return backend.call("POST", lines.ROUTE, lines.decisions(version, session_id, line_items=[]), {HEADER: saves})

    def saved(self, answer):
        self.assertEqual(answer[0], 200, answer)
        return answer[1]["quote_session"]["draft_version"]

    def refused(self, backend, session_id, send, checked=True):
        before = backend.raw(session_id)
        answer = send()
        self.assertEqual((answer[0], answer[1].get("reason_code")), (409, "quote_draft_stale"), answer)
        # The page may say "another tab" only when the server looked for the saves it named.
        self.assertIs(answer[1].get("page_saves_checked", False), checked, answer)
        self.assertEqual(backend.raw(session_id), before, "a refused save changed the quote")

    def project(self, backend, session_id):
        return backend.metadata(session_id)["customer_summary"]["project_name"]

    def told(self, backend, session_id, saves):
        status, body = backend.call("GET", f"{SAVE}/{session_id}", extra={HEADER: saves} if saves else None)
        self.assertEqual(status, 200, body)
        return body.get("page_saves")

    def arrived(self, backend, session_id, saves):
        return self.told(backend, session_id, saves)["arrived"]

    @on_each_storage
    def test_a_page_goes_on_from_its_own_save_whose_answer_was_lost(self, backend):
        payload, opened = self.create(backend, "quote-own-save")
        first = self.saved(self.save(backend, payload, opened, "Synthetic own save", f"{PAGE}:1-1"))
        # The page never got that answer: it still names the version it opened, and both saves.
        second = self.saved(self.save(backend, payload, opened, "Synthetic next save", f"{PAGE}:1-2"))
        self.assertNotEqual(second, first)
        self.assertEqual(self.project(backend, "quote-own-save"), "Synthetic next save")
        # The lost save delivered late is older than what the server holds now.
        self.refused(backend, "quote-own-save",
                     lambda: self.save(backend, payload, opened, "Synthetic own save", f"{PAGE}:1-1"))
        self.assertEqual(self.told(backend, "quote-own-save", f"{PAGE}:1-3"), {"arrived": False, "wrote_last": True})
        # After a refresh the new page names the closed page's saves as well as its own.
        self.saved(self.save(backend, payload, opened, "Synthetic after a refresh", f"{PAGE}:1-2,{RELOADED}:1-1"))
        self.assertEqual(self.project(backend, "quote-own-save"), "Synthetic after a refresh")

    @on_each_storage
    def test_ticks_and_whole_saves_go_on_from_each_other(self, backend):
        payload, opened = self.create(backend, "quote-own-tick")
        self.saved(self.tick(backend, "quote-own-tick", opened, f"{PAGE}:1-1"))
        self.saved(self.save(backend, payload, opened, "Synthetic after the tick", f"{PAGE}:1-2"))
        self.saved(self.tick(backend, "quote-own-tick", opened, f"{PAGE}:1-3"))
        self.assertEqual(self.project(backend, "quote-own-tick"), "Synthetic after the tick")

    @on_each_storage
    def test_someone_elses_change_is_never_overwritten(self, backend):
        for name, saves in (("this build", f"{OTHER}:1-1"), ("an earlier page without the header", None)):
            with self.subTest(other=name):
                session_id = "quote-other-" + ("new" if saves else "old")
                payload, opened = self.create(backend, session_id)
                own = self.saved(self.save(backend, payload, opened, "Synthetic own save", f"{PAGE}:1-1"))
                self.saved(self.save(backend, payload, own, "Synthetic other person", saves))
                self.refused(backend, session_id,
                             lambda: self.save(backend, payload, opened, "Synthetic late save", f"{PAGE}:1-2"))
                self.refused(backend, session_id, lambda: self.tick(backend, session_id, opened, f"{PAGE}:1-2"))
                self.assertEqual(self.told(backend, session_id, f"{PAGE}:1-1"), {"arrived": True, "wrote_last": False},
                                 "it did arrive, whoever saved since")
                self.assertIs(self.arrived(backend, session_id, f"{PAGE}:1-2"), False, "a refused save counts as arrived")

    @on_each_storage
    def test_any_write_that_is_not_a_page_save_ends_it(self, backend):
        storage = backend.fixture.reopen() if backend.name == "database" else s.LocalSqagStorage()
        payload, opened = self.create(backend, "quote-own-ledger")
        self.saved(self.save(backend, payload, opened, "Synthetic own save", f"{PAGE}:1-1"))
        metadata = s.read_pricing_ledger_record(storage, "quote-own-ledger")[0]
        ledger = copy.deepcopy(s.effective_pricing_ledger(metadata))
        ledger["revision"] += 1
        s.write_quote_session_pricing_ledger(storage, "quote-own-ledger", s.normalized_quote_session_metadata(metadata), ledger)
        self.refused(backend, "quote-own-ledger",
                     lambda: self.save(backend, payload, opened, "Synthetic late save", f"{PAGE}:1-2"))
        self.assertTrue(self.arrived(backend, "quote-own-ledger", f"{PAGE}:1-1"))
        # A write that only moves the quote's time on (a publication being started) ends it as well.
        payload, opened = self.create(backend, "quote-own-time")
        self.saved(self.save(backend, payload, opened, "Synthetic own save", f"{PAGE}:1-1"))
        metadata = s.normalized_quote_session_metadata(s.read_pricing_ledger_record(storage, "quote-own-time")[0])
        self.assertTrue(s.PAGE_SAVES.wrote_last(metadata, f"{PAGE}:1-1"))
        self.assertFalse(s.PAGE_SAVES.wrote_last({**metadata, "updated_at": s.utc_timestamp()}, f"{PAGE}:1-1"))

    @on_each_storage
    def test_a_new_quote_saved_twice_from_the_start_is_one_quote(self, backend):
        payload = self.base_payload(backend, "quote-own-new")
        self.saved(self.save(backend, payload, "", "Synthetic first save", f"{PAGE}:1-1"))
        self.refused(backend, "quote-own-new", lambda: self.save(backend, payload, "", "Synthetic other page", f"{OTHER}:1-1"))
        self.refused(backend, "quote-own-new", lambda: self.save(backend, payload, "", "Synthetic earlier page"), checked=False)
        self.saved(self.save(backend, payload, "", "Synthetic second save", f"{PAGE}:1-2"))
        self.assertEqual(self.project(backend, "quote-own-new"), "Synthetic second save")

    @on_each_storage
    def test_a_header_that_is_not_a_list_of_saves_counts_as_none(self, backend):
        payload, opened = self.create(backend, "quote-own-bad")
        self.saved(self.save(backend, payload, opened, "Synthetic own save", f"{PAGE}:1-1"))
        for header in (PAGE, f"{PAGE.upper()}:1-1", f"{PAGE}:1-1;{OTHER}:1-1", f"{PAGE}:1-1,", f"{PAGE}:2-1", f"{PAGE}:0-1",
                       f"{PAGE}:1-9999999999", ",".join([f"{PAGE}:1-1"] * 51), "x" * 9):
            with self.subTest(header=header[:60]):
                self.refused(backend, "quote-own-bad", lambda: self.save(backend, payload, opened, "Synthetic late save", header), checked=False)
        # Only the header is read: the same words in the request's body name nothing.
        body = {**copy.deepcopy(payload), "expected_draft_version": opened, "_page_saves": f"{PAGE}:1-2"}
        self.refused(backend, "quote-own-bad", lambda: backend.call("POST", SAVE, body), checked=False)

    @on_each_storage
    def test_the_saves_change_no_version_and_are_in_no_answer(self, backend):
        payload, opened = self.create(backend, "quote-own-answer")
        saved = self.save(backend, payload, opened, "Synthetic own save", f"{PAGE}:1-1")
        self.saved(saved)
        metadata = backend.metadata("quote-own-answer")
        self.assertIn(PAGE, str(metadata), "the quote does not keep the save")
        # A server from before these saves drops the field and must give the same version, both ways round a deploy.
        without = {key: value for key, value in metadata.items() if PAGE not in str(value)}
        self.assertEqual(s.quote_session_draft_version(metadata, "synthetic"), s.quote_session_draft_version(without, "synthetic"))
        detail = backend.call("GET", f"{SAVE}/quote-own-answer", extra={HEADER: f"{PAGE}:1-1"})
        for answer in (saved, detail, backend.call("GET", SAVE)):
            self.assertEqual(answer[0], 200, answer)
            self.assertNotIn(PAGE, str(answer))
            self.assertNotIn("page_saves", str(answer[1].get("quote_session", answer[1])))
        self.assertEqual(detail[1]["page_saves"], {"arrived": True, "wrote_last": True})
        self.assertIsNone(self.told(backend, "quote-own-answer", None), "a page that asks nothing is told nothing")

    def test_a_quote_remembers_a_bounded_number_of_pages(self):
        metadata = {}
        for number in range(60):
            s.PAGE_SAVES.stamp(metadata, f"synthetic-{number}", {s.PAGE_SAVES.PAYLOAD_KEY: f"{number:032x}:1-1"})
        self.assertEqual(len(s.PAGE_SAVES.kept(metadata)["pages"]), 50)
        self.assertTrue(s.PAGE_SAVES.arrived(metadata, f"{59:032x}:1-1"))
        self.assertFalse(s.PAGE_SAVES.arrived(metadata, f"{0:032x}:1-1"))

    def test_the_next_save_goes_on_from_an_excel_run_whose_end_the_page_never_heard(self):
        # Row 65: a failed run saves the quote too. When the page never hears how it ended, that is still its own work.
        for fails in (True, False):
            with self.subTest(fails=fails), lines.DatabaseBackend(self).running() as backend:
                fixture, job_id = backend.fixture, "job-synthetic-page-saves"
                session_id = fixture.session_id
                submitted = backend.call("GET", f"{SAVE}/{session_id}")[1]["quote_session"]["draft_version"]
                fixture.outputs[job_id] = (b"PK-synthetic-workbook", None)
                if fails:
                    fixture.generator.side_effect = lambda command, **_: s.subprocess.CompletedProcess(command, 1, stdout="", stderr="synthetic")
                payload = {**copy.deepcopy(fixture.payload), "expected_draft_version": submitted}
                status, job = backend.call("POST", "/api/jobs", {"type": "generate", "payload": payload, "job_id": job_id}, {HEADER: f"{PAGE}:1-1"})
                self.assertEqual(status, 202, job)
                deadline = time.monotonic() + 30
                while job["status"] in {"queued", "running"} and time.monotonic() < deadline:
                    time.sleep(0.1)
                    job = backend.call("GET", f"/api/jobs/{job_id}")[1]
                self.assertEqual(job["status"], "failed" if fails else "completed", job)
                self.assertNotIn(PAGE, str(job))
                self.assertTrue(self.arrived(backend, session_id, f"{PAGE}:1-1"), "the run did not save the quote as the page's own")
                body = {**copy.deepcopy(fixture.payload), "expected_draft_version": submitted}
                self.refused(backend, session_id, lambda: backend.call("POST", SAVE, body, {HEADER: f"{OTHER}:1-1"}))
                self.saved(backend.call("POST", SAVE, body, {HEADER: f"{PAGE}:1-2"}))


if __name__ == "__main__":
    unittest.main()
