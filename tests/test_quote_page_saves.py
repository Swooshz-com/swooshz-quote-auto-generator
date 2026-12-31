"""A page's own save is not another person's change (#209): the X-SQAG-Page-Saves header of a quote save.

A page whose save reached the server, but whose answer was lost (a refresh, a closed tab, a cut connection), still names
the version it sent that save from. The server goes on from it only while one of the saves the page names is the last thing
written to the quote. Driven over HTTP on local file storage and on database storage (SQLite), with a quote's files in object
storage and in the database itself, with synthetic quotes only.
"""
from __future__ import annotations

import contextlib
import copy
import functools
import os
import time
import unittest
from unittest import mock

from tests import test_quote_line_decisions as lines
from tests.publication_storage_support import s

SAVE, SELECT = "/api/quote-sessions", "/api/quote-sessions/pricing-selections"
HEADER = "X-SQAG-Page-Saves"
PAGE, RELOADED, OTHER = "a" * 32, "b" * 32, "c" * 32


def on_each_storage(test):
    @functools.wraps(test)
    def run(self):
        for backend_class in self.backends:
            with self.subTest(storage=backend_class.__name__), backend_class(self).running() as backend:
                lines.existing.own_request_counts(self)
                test(self, backend)
    return run


class DatabaseFilesBackend(lines.DatabaseBackend):
    """Database storage that keeps a quote's files in the database too: its saves are written by code of their own."""
    @contextlib.contextmanager
    def running(self):
        with super().running(), mock.patch.dict(os.environ, {"SQAG_ARTIFACT_STORAGE_MODE": "database"}):
            self.case.assertEqual(s.configured_artifact_storage_mode(), "database")
            yield self


class QuotePageSavesTest(unittest.TestCase):
    backends = (lines.LocalBackend, lines.DatabaseBackend, DatabaseFilesBackend)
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

    def select(self, backend, session_id, payload, version, saves=None):
        """A page's request for catalogue prices, which saves the quote too."""
        draft = payload["draft_state"]
        body = {"quote_session": {**copy.deepcopy(payload), "session_id": session_id}, "line_items": copy.deepcopy(draft["lineItems"]),
                "expected_draft_version": version, "pricing_reference": copy.deepcopy(payload["pricing_reference"]),
                **{f"pricing_reference_{key}": payload["pricing_reference"][key] for key in ("id", "source")},
                "pricing_selections": [{"source_basis_line_id": "ld-carpet", "catalog_item_id": "synthetic-item", "expected_revision": 0}]}
        return backend.call("POST", SELECT, body, {HEADER: saves} if saves else None)

    def delete(self, backend, session_id):
        # A session that may write, as the page has.
        self.assertEqual(backend.call("DELETE", f"{SAVE}/{session_id}", {})[0], 200)

    @on_each_storage
    def test_a_save_of_a_deleted_quote_says_that_it_is_gone(self, backend):
        payload, opened = self.create(backend, "quote-deleted")
        self.delete(backend, "quote-deleted")
        for name, send in (
            ("whole quote", lambda: self.save(backend, payload, opened, "Synthetic change", f"{PAGE}:1-1")),
            ("an earlier page", lambda: self.save(backend, payload, opened, "Synthetic change")),
            ("a tick", lambda: self.tick(backend, "quote-deleted", opened, f"{PAGE}:1-1")),
            ("prices", lambda: self.select(backend, "quote-deleted", payload, opened, f"{PAGE}:1-1")),
        ):
            with self.subTest(save=name):
                status, body = send()
                # Still refused as before for a page opened before this, which reads only the first two.
                self.assertEqual((status, body["status"], body.get("quote_gone")), (409, "conflict", True), body)
                self.assertEqual(backend.call("GET", f"{SAVE}/quote-deleted")[0], 404, "a refused save brought the quote back")

    @on_each_storage
    def test_a_quote_that_changed_is_not_called_gone(self, backend):
        payload, opened = self.create(backend, "quote-changed")
        self.saved(self.save(backend, payload, opened, "Synthetic other person", f"{OTHER}:1-1"))
        for send in (lambda: self.save(backend, payload, opened, "Synthetic late save", f"{PAGE}:1-1"),
                     lambda: self.save(backend, payload, "", "Synthetic new quote", f"{PAGE}:1-1"),
                     lambda: self.tick(backend, "quote-changed", opened, f"{PAGE}:1-1")):
            status, body = send()
            self.assertEqual((status, body["reason_code"]), (409, "quote_draft_stale"))
            self.assertNotIn("quote_gone", body)

    def test_a_deleted_quote_is_named_before_its_changed_price_list(self):
        # Only database storage checks a save against the price list; local files have no signed-in user.
        with lines.DatabaseBackend(self).running() as backend:
            payload, opened = self.create(backend, "quote-priced-deleted")
            kept, kept_version = self.create(backend, "quote-priced-kept")
            storage, reference_id = backend.fixture.storage, payload["pricing_reference"]["id"]
            changed = lines.existing.workspace_pricing_reference(reference_id)
            changed["items"][0]["markup_multiplier"] = 3
            changed["items"][0].pop("sale_unit_price")
            storage.save_pricing_reference(s.normalize_pricing_reference_payload(changed))
            self.delete(backend, "quote-priced-deleted")
            status, body = self.save(backend, kept, kept_version, "Synthetic change", f"{PAGE}:1-1")
            self.assertEqual((status, body["quoteCommercialReview"]["reason_code"]), (400, "pricing_reference_digest_mismatch"))
            for send in (self.save(backend, payload, opened, "Synthetic change", f"{PAGE}:1-1"),
                         self.select(backend, "quote-priced-deleted", payload, opened, f"{PAGE}:1-1")):
                self.assertEqual((send[0], send[1].get("quote_gone")), (409, True), send)
            # Somebody else's quote is refused as before: nothing says whether it is there.
            with mock.patch.object(s.DatabaseSqagStorage, "_quote_session_editable_by_current_user", return_value=False):
                self.assertEqual(self.save(backend, kept, kept_version, "Synthetic change", f"{PAGE}:1-1"), (status, body))

    def test_a_quote_deleted_as_its_save_is_checked_is_gone_too(self):
        # Another server process deletes it after this save read it. Local files are one process, whose lock keeps that out.
        for backend_class in (lines.DatabaseBackend, DatabaseFilesBackend):
            with backend_class(self).running() as backend:
                checked = s.QuoteDraftPrecondition.from_version
                for name, send in (("whole", lambda: self.save(backend, payload, opened, "Synthetic change", f"{PAGE}:1-1")),
                                   ("tick", lambda: self.tick(backend, session_id, opened, f"{PAGE}:1-1"))):
                    session_id = "quote-deleted-during-" + name
                    payload, opened = self.create(backend, session_id)

                    def then_deleted(*args, **kwargs):
                        precondition = checked(*args, **kwargs)
                        self.assertTrue(backend.fixture.reopen().delete_quote_session(session_id))
                        return precondition

                    with self.subTest(storage=backend_class.__name__, save=name), mock.patch.object(
                            s.QuoteDraftPrecondition, "from_version", side_effect=then_deleted):
                        status, body = send()
                        self.assertEqual((status, body.get("reason_code"), body.get("quote_gone")), (409, "quote_draft_stale", True), body)
                    self.assertEqual(backend.call("GET", f"{SAVE}/{session_id}")[0], 404, "a refused save brought the quote back")

    def told_as_a_save_lands(self, backend, session_id, sender):
        """What this page is told when `sender` saves the quote right after the server first read it for that page's answer,
        and whether the quote it gets is the newer one."""
        payload, opened = self.create(backend, session_id)
        owner, name = (s, "_read_local_quote_session_state") if backend.name == "local" else (
            s.DatabaseSqagStorage, "_read_quote_session_metadata_for_workspace")
        read, landed = getattr(owner, name), []

        def then_a_save(*args, **kwargs):
            record = read(*args, **kwargs)
            if not landed:
                landed.append("")  # the save reads the quote too
                landed[0] = self.saved(self.save(backend, payload, opened, "Synthetic save meanwhile", f"{sender}:1-1"))
            return record

        with mock.patch.object(owner, name, then_a_save):
            status, body = backend.call("GET", f"{SAVE}/{session_id}", extra={HEADER: f"{PAGE}:1-1"})
        self.assertEqual(status, 200, body)
        self.assertIn(body["quote_session"]["draft_version"], (opened, *landed))
        self.assertNotEqual(landed, [], "no save landed during the read")
        self.assertNotEqual(landed[0], opened)
        return body["page_saves"], body["quote_session"]["draft_version"] == landed[0]

    @on_each_storage
    def test_a_save_that_lands_as_the_quote_is_read_is_told_with_the_quote_it_made(self, backend):
        # Row 124: the newer quote came with "not yours", so a page refreshed as its file was made let go of the run.
        told, newer = self.told_as_a_save_lands(backend, "quote-own-meanwhile", PAGE)
        self.assertEqual(told, {"arrived": newer, "wrote_last": newer}, "told of another quote than the one sent")
        self.assertEqual(self.told(backend, "quote-own-meanwhile", f"{PAGE}:1-1"), {"arrived": True, "wrote_last": True})
        for told in (self.told_as_a_save_lands(backend, "quote-other-meanwhile", OTHER)[0],
                     self.told(backend, "quote-other-meanwhile", f"{PAGE}:1-1")):
            self.assertEqual(told, {"arrived": False, "wrote_last": False}, "another tab's save counts as this page's")

    @on_each_storage
    def test_a_page_that_names_saves_gets_the_same_quote(self, backend):
        payload, opened = self.create(backend, "quote-own-same")
        self.saved(self.save(backend, payload, opened, "Synthetic own save", f"{PAGE}:1-1"))
        plain = backend.call("GET", f"{SAVE}/quote-own-same")
        named = backend.call("GET", f"{SAVE}/quote-own-same", extra={HEADER: f"{PAGE}:1-1"})
        self.assertEqual(plain, (200, {"quote_session": plain[1]["quote_session"]}))
        self.assertEqual(named, (200, {**plain[1], "page_saves": {"arrived": True, "wrote_last": True}}))
        # A quote this sign-in may not read, one that is gone and one that never was say nothing of saves.
        never = backend.call("GET", f"{SAVE}/quote-never-saved")
        self.assertEqual(never[0], 404)
        if backend.name == "database":  # local files have no signed-in user
            with mock.patch.object(s.DatabaseSqagStorage, "_quote_session_visible_to_current_user", return_value=False):
                self.assertEqual(backend.call("GET", f"{SAVE}/quote-own-same", extra={HEADER: f"{PAGE}:1-1"}), never)
        self.delete(backend, "quote-own-same")
        for session_id in ("quote-own-same", "quote-never-saved"):
            self.assertEqual(backend.call("GET", f"{SAVE}/{session_id}", extra={HEADER: f"{PAGE}:1-1"}), never)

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

    def excel_run(self, backend, body, job_id):
        """An Excel run asked for by the page, as the page reads it once it has ended."""
        fixture = backend.fixture
        fixture.outputs[job_id] = (b"PK-synthetic-workbook", None)
        status, job = backend.call("POST", "/api/jobs", {"type": "generate", "payload": body, "job_id": job_id}, {HEADER: f"{PAGE}:1-1"})
        self.assertEqual(status, 202, job)
        deadline = time.monotonic() + 30
        while job["status"] in {"queued", "running"} and time.monotonic() < deadline:
            time.sleep(0.1)
            job = backend.call("GET", f"/api/jobs/{job_id}")[1]
        self.assertNotIn(PAGE, str(job))
        return job

    def test_the_next_save_goes_on_from_an_excel_run_whose_end_the_page_never_heard(self):
        # Row 65: a failed run saves the quote too. When the page never hears how it ended, that is still its own work.
        for fails in (True, False):
            with self.subTest(fails=fails), lines.DatabaseBackend(self).running() as backend:
                fixture = backend.fixture
                session_id = fixture.session_id
                submitted = backend.call("GET", f"{SAVE}/{session_id}")[1]["quote_session"]["draft_version"]
                if fails:
                    fixture.generator.side_effect = lambda command, **_: s.subprocess.CompletedProcess(command, 1, stdout="", stderr="synthetic")
                body = {**copy.deepcopy(fixture.payload), "expected_draft_version": submitted}
                job = self.excel_run(backend, copy.deepcopy(body), "job-synthetic-page-saves")
                self.assertEqual(job["status"], "failed" if fails else "completed", job)
                self.assertTrue(self.arrived(backend, session_id, f"{PAGE}:1-1"), "the run did not save the quote as the page's own")
                self.refused(backend, session_id, lambda: backend.call("POST", SAVE, body, {HEADER: f"{OTHER}:1-1"}))
                self.saved(backend.call("POST", SAVE, body, {HEADER: f"{PAGE}:1-2"}))

    def test_a_save_between_a_run_and_its_publishing_stays_that_pages_save(self):
        # The storage keeps a newer save's own fields when it publishes a run that names no version of the quote.
        with DatabaseFilesBackend(self).running() as backend:
            storage, session_id = backend.fixture.reopen(), "quote-own-published"
            payload = {"quote_session": {"session_id": session_id}}
            output = backend.fixture.root / "synthetic-run"
            output.mkdir()
            (output / "quotation.xlsx").write_bytes(b"PK-synthetic-workbook")
            storage.create_or_update_quote_session(payload, result={"status": "completed"}, output_dir=output, publish=False,
                                                   generation_run_id="run-synthetic", generation_job_id="job-synthetic")
            storage.create_or_update_quote_session({**payload, s.PAGE_SAVES.PAYLOAD_KEY: f"{PAGE}:1-1"})
            files = storage.quote_session_evidence_files(session_id, "run-synthetic")
            storage._run_storage_transaction(
                lambda connection: storage.publish_quote_session_forensic_transaction(connection, session_id, "run-synthetic", files))
            published = backend.metadata(session_id)
            self.assertEqual(published["publication"]["state"], "published")
            self.assertTrue(s.PAGE_SAVES.arrived(published, f"{PAGE}:1-1"), "publishing took the newer save's page away")

    def test_a_run_whose_quote_cannot_be_read_back_does_not_tell_the_saves(self):
        publish, project, published = s.DatabaseSqagStorage.publish_quote_session_forensic_transaction, s.DatabaseSqagStorage.get_quote_session, []

        def publish_then_break(storage, *args, **kwargs):
            published.append(publish(storage, *args, **kwargs))
            return published[-1]

        def read(storage, *args, **kwargs):
            if published:
                raise OSError("Synthetic read failure")
            return project(storage, *args, **kwargs)

        stage = s.DatabaseSqagStorage._stage_versioned_quote_publication
        with lines.DatabaseBackend(self).running() as backend, mock.patch.multiple(
            s.DatabaseSqagStorage, publish_quote_session_forensic_transaction=publish_then_break, get_quote_session=read,
            _stage_versioned_quote_publication=lambda storage, *args, **kwargs: stage(storage, *args, **{**kwargs, "publish": True}),
        ):
            submitted = backend.call("GET", f"{SAVE}/{backend.fixture.session_id}")[1]["quote_session"]["draft_version"]
            job = self.excel_run(backend, {**copy.deepcopy(backend.fixture.payload), "expected_draft_version": submitted}, "job-synthetic-unread")
            self.assertEqual(job["status"], "completed", job)
            self.assertEqual(job["result"]["post_commit_projection"]["code"], "post_commit_projection_failed")
            self.assertIn(PAGE, str(backend.metadata(backend.fixture.session_id)), "the run is not marked as the page's own")

    def test_the_saves_do_not_change_the_evidence_of_a_request(self):
        payload = lines.existing.valid_payload()
        blocked = functools.partial(s.pre_generator_terminal_manifest, "job-synthetic-evidence", terminal_status="failed", error_category="synthetic")
        for evidence in (s.minimal_forensic_request_summary, s.forensic_request_summary, blocked):
            with self.subTest(evidence=getattr(evidence, "__name__", "a refused run")):
                self.assertEqual(evidence({**payload, s.PAGE_SAVES.PAYLOAD_KEY: f"{PAGE}:1-1"}), evidence(payload))
                self.assertNotEqual(evidence({**payload, "synthetic_field": 1}), evidence(payload))


if __name__ == "__main__":
    unittest.main()
