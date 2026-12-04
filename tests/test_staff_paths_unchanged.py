"""Staff quote paths answer byte-for-byte as before the shared feature cores (#306, slice D2b-1).

The staff routes now call three shared feature cores (`price_line_items`, the quote request
guards with `draft_quote_core`, and `render_quote_files`) that the quote service will call too.
This module drives the real routes over HTTP on the SQLite publication fixture with synthetic
inputs and compares every status and body with responses recorded on the base commit before the
extraction (`tests/fixtures/staff-paths-golden.json`). Ids, error references and run ids come
from one counter and wall time is one frozen instant, so bodies compare byte for byte with no masks.

Re-record only for an intended staff response change, and say why in the PR:
`python -m tests.test_staff_paths_unchanged --record`.
"""
from __future__ import annotations

import contextlib
import copy
import datetime as dt
import http.client
import itertools
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.publication_storage_support import PublicationStorageCases, s

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = ROOT / "tests" / "fixtures" / "staff-paths-golden.json"
LOG_ROOT = ROOT / "_logs" / "app" / "publication-storage" / "pub-staff-golden"
SERVICE_TABLES = (ROOT / "migrations" / "012_quote_api_admission.sql", ROOT / "migrations" / "014_quote_service.sql")
SYNTHETIC_PROVIDER_KEY = "sk-synthetic-staff-golden"
FROZEN_EPOCH = 1_796_000_000.0  # one fixed clock for wall time; the monotonic clock stays real


class FrozenDatetime(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(FROZEN_EPOCH, tz)

    @classmethod
    def utcnow(cls):
        return cls.fromtimestamp(FROZEN_EPOCH, dt.timezone.utc).replace(tzinfo=None)


def synthetic_ai_draft() -> dict:
    return {
        "quote_basis_sections": [
            {"title": "Floor Design", "lines": [
                {"tag": "Confirm", "text": "Confirm synthetic raised platform finish.", "confidence_pct": 90},
            ]},
            {"title": "Graphics", "lines": [
                {"tag": "Confirm", "text": "Workspace printed graphics on the back wall.", "confidence_pct": 95,
                 "pricing_keyword": "workspace-row", "quantity": 12, "unit": "sqm"},
            ]},
        ],
        "line_items": [
            {"section": "Floor Design", "description": "Synthetic raised platform", "quantity": 36, "unit": "sqm"},
            {"section": "Graphics", "description": "Workspace printed graphics", "quantity": 12, "unit": "sqm",
             "pricing_keyword": "workspace-row"},
        ],
    }


@contextlib.contextmanager
def fixed_name_directory(prefix=None, dir=None, **_kwargs):
    """A fresh folder whose own name is fixed: the fixture names its workspace after it."""
    parent = Path(tempfile.mkdtemp(prefix="staff-golden-", dir=dir))
    root = parent / "pub-staff-golden"
    root.mkdir()
    try:
        yield str(root)
    finally:
        shutil.rmtree(parent, ignore_errors=True)


def publication_fixture():
    """The publication fixture alone; its own journeys run in their modules, not from here."""

    class Publication(PublicationStorageCases, unittest.TestCase):
        database_url = None

    return Publication("reopen")


class StaffPaths:
    """Runs every case in order and returns {case name: [status, body text]}."""

    def __init__(self) -> None:
        self.fixture = publication_fixture()
        self.counter = itertools.count(1)

    def fixed_hex(self, nbytes=None):
        return f"{next(self.counter):0{2 * (nbytes or 32)}x}"[-2 * (nbytes or 32):]

    def fixed_urlsafe(self, nbytes=None):
        return f"fixed{next(self.counter):08d}"

    def call(self, method, path, body=None):
        fixture = self.fixture
        headers = {"Cookie": f"{s.SESSION_COOKIE_NAME}={s.signed_cookie_value(fixture.auth)}"}
        if body is not None:
            headers.update({"Content-Type": "application/json", "Origin": fixture.runner.base_url,
                            s.configured_csrf_header_name(): s.csrf_token_for_cookie_header(headers["Cookie"])})
        host, port = fixture.runner.server.server_address[:2]
        connection = http.client.HTTPConnection(host, port, timeout=60)
        try:
            connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def record(self, results, name, status, body):
        results[name] = [status, body.decode("utf-8")]

    def job(self, results, name, body, *, run_worker=True):
        dispatched = []
        with mock.patch.object(s, "run_job_worker", side_effect=lambda *args: dispatched.append(args)):
            status, response = self.call("POST", "/api/jobs", body)
        self.record(results, name + ": start", status, response)
        if status != 202 or not run_worker:
            return
        assert len(dispatched) == 1, dispatched
        s.run_job_worker(*dispatched[0])
        job_id = json.loads(response)["job_id"]
        status, response = self.call("GET", f"/api/jobs/{job_id}")
        self.record(results, name + ": poll", status, response)

    def run(self) -> dict[str, list]:
        fixture = self.fixture
        results: dict[str, list] = {}
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(dt, "datetime", FrozenDatetime))
            stack.enter_context(mock.patch.object(time, "time", return_value=FROZEN_EPOCH))
            stack.enter_context(mock.patch.object(s.secrets, "token_hex", side_effect=self.fixed_hex))
            stack.enter_context(mock.patch.object(s.secrets, "token_urlsafe", side_effect=self.fixed_urlsafe))
            # Rate limits count wall time, which is frozen here: start from empty buckets.
            stack.enter_context(mock.patch.dict(s.RATE_LIMIT_BUCKETS, {}, clear=True))
            stack.enter_context(mock.patch.dict(s.RATE_LIMIT_OVERFLOW_BUCKETS, {}, clear=True))
            shutil.rmtree(LOG_ROOT, ignore_errors=True)  # the fixed folder name keeps its logs between runs
            with mock.patch.object(tempfile, "TemporaryDirectory", fixed_name_directory):
                stack.enter_context(fixture.case("memory"))
            self.add_service_tables()
            stack.enter_context(mock.patch.dict(os.environ, {s.OPENROUTER_API_KEY_ENV_NAME: SYNTHETIC_PROVIDER_KEY}))
            provider = stack.enter_context(mock.patch.object(s, "request_openai_quote_basis",
                                                             side_effect=lambda *a, **k: synthetic_ai_draft()))
            base = copy.deepcopy(fixture.payload)

            # Draft (analysis) jobs.
            review = copy.deepcopy(base)
            review["quote_exchange_rate"] = 0
            review["quote_session"]["draft_state"]["quoteDetails"]["exchange_rate"] = 0
            moved = copy.deepcopy(base)
            moved["pricing_reference_id"] = "synthetic-missing-pricing"
            moved["pricing_reference"] = {**moved["pricing_reference"], "id": "synthetic-missing-pricing"}
            unsaved = copy.deepcopy(moved)
            unsaved.pop("quote_session")
            no_images = copy.deepcopy(base)
            no_images["images"] = []
            no_details = copy.deepcopy(base)
            no_details["client"] = {**no_details["client"], "name": ""}
            no_details["project"] = {**no_details["project"], "title": ""}
            self.job(results, "draft: missing images", {"type": "draft", "payload": no_images, "job_id": "job-golden-draft-images"})
            self.job(results, "draft: missing details", {"type": "draft", "payload": no_details, "job_id": "job-golden-draft-details"})
            self.job(results, "draft: pricing review required",
                     {"type": "draft", "payload": copy.deepcopy(moved), "job_id": "job-golden-draft-moved"})
            self.job(results, "draft: pricing reference not found",
                     {"type": "draft", "payload": copy.deepcopy(unsaved), "job_id": "job-golden-draft-unsaved"})
            self.job(results, "draft: exchange rate refused",
                     {"type": "draft", "payload": copy.deepcopy(review), "job_id": "job-golden-draft-review"})
            self.job(results, "draft: accepted with the fake provider",
                     {"type": "draft", "payload": copy.deepcopy(base), "job_id": "job-golden-draft-ok"})
            # A draft that did not finish shows as a body difference below, not an error here.
            drafted = json.loads((results.get("draft: accepted with the fake provider: poll") or [0, "{}"])[1]).get("result", {})
            self.job(results, "basis chat: missing images",
                     {"type": "basis_chat", "payload": copy.deepcopy(no_images), "job_id": "job-golden-chat-images"})

            # Normalize: the drafted rows priced, then each refusal.
            status, response = self.call("GET", f"/api/quote-sessions/{fixture.session_id}")
            assert status == 200, response
            version = json.loads(response)["quote_session"]["draft_version"]
            priced = {**copy.deepcopy(base), "expected_draft_version": version,
                      **{key: copy.deepcopy(drafted.get(key) or []) for key in ("quote_basis", "quote_basis_sections", "line_items")}}
            for section in priced["quote_basis_sections"]:  # the user ticks every drafted line
                for line in section["lines"]:
                    line["tag"] = "Include"
            self.record(results, "normalize: drafted rows priced", *self.call("POST", "/api/line-items/normalize", priced))
            self.record(results, "normalize: exchange rate refused", *self.call("POST", "/api/line-items/normalize", review))
            self.record(results, "normalize: pricing review required", *self.call("POST", "/api/line-items/normalize", moved))
            self.record(results, "normalize: pricing reference not found",
                        *self.call("POST", "/api/line-items/normalize", unsaved))
            with mock.patch.object(s, "payload_with_database_pricing_reference_detail", return_value=None):
                self.record(results, "normalize: unresolved reference",
                            *self.call("POST", "/api/line-items/normalize", copy.deepcopy(priced)))

            # Generate (Excel) and generate PDF jobs.
            fixture.outputs["job-golden-generate"] = (b"PK-synthetic-golden-workbook", None)
            self.job(results, "generate: accepted", {"type": "generate", "payload": copy.deepcopy(base), "job_id": "job-golden-generate"})
            fixture.outputs["job-golden-generate-pdf"] = (b"PK-synthetic-golden-workbook-2", b"%PDF-1.4\n% Synthetic golden PDF\n%%EOF\n")
            status, response = self.call("GET", f"/api/quote-sessions/{fixture.session_id}")
            pdf_payload = {**copy.deepcopy(base), "expected_draft_version": json.loads(response)["quote_session"]["draft_version"]}
            self.job(results, "generate pdf: accepted", {"type": "generate_pdf", "payload": pdf_payload, "job_id": "job-golden-generate-pdf"})
            no_profile = copy.deepcopy(base)
            no_profile["profile_id"] = "synthetic-missing-profile"
            no_profile["quote_session"]["session_id"] = "quote-golden-no-profile"
            self.job(results, "generate: blocked by profile",
                     {"type": "generate", "payload": no_profile, "job_id": "job-golden-generate-profile"})
            stale = {**copy.deepcopy(base), "expected_draft_version": "0" * 64}
            self.job(results, "generate: stale draft version",
                     {"type": "generate", "payload": stale, "job_id": "job-golden-generate-stale"})
            with mock.patch.object(s.subprocess, "run", side_effect=OSError("synthetic generator crash")):
                self.job(results, "generate: generator crash",
                         {"type": "generate", "payload": copy.deepcopy(base), "job_id": "job-golden-generate-crash"})
            results["provider calls"] = [provider.call_count, ""]
            results["service request rows"] = [self.service_request_rows(), ""]
        return results

    def database(self) -> sqlite3.Connection:
        return sqlite3.connect(self.fixture.root / "db.sqlite3")

    def add_service_tables(self) -> None:
        """The quote service tables exist beside the staff tables, as they will once the API is on."""
        with contextlib.closing(self.database()) as connection:
            for path in SERVICE_TABLES:
                connection.executescript(path.read_text(encoding="utf-8"))
            connection.commit()

    def service_request_rows(self) -> int:
        """No staff route creates or changes a quote service request (G0 closure matrix addition 1)."""
        with contextlib.closing(self.database()) as connection:
            return sum(connection.execute(f"select count(*) from {table}").fetchone()[0]
                       for table in ("sqag_quote_requests", "sqag_quote_jobs", "sqag_quote_receipts"))


class StaffPathsUnchangedTest(unittest.TestCase):
    maxDiff = None

    def test_every_staff_response_matches_the_base_recording(self):
        golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        observed = StaffPaths().run()
        for name, expected in golden.items():
            with self.subTest(case=name):
                self.assertEqual(observed.get(name), expected)
        self.assertEqual(list(observed), list(golden), "the case list changed")


if __name__ == "__main__":
    if "--record" in sys.argv:
        GOLDEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN_PATH.write_text(json.dumps(StaffPaths().run(), indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"recorded {GOLDEN_PATH}")
    else:
        unittest.main()
