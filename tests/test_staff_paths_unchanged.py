"""Staff quote paths answer byte-for-byte as before the shared feature cores (#306, slice D2b-1).

The staff routes now call three shared feature cores (`price_line_items`, the quote request
guards with `draft_quote_core`, and `render_quote_files`) that the quote service will call too.
This module drives the real routes over HTTP on the SQLite publication fixture with synthetic
inputs and compares every status and body with responses recorded on the base commit before the
extraction (`tests/fixtures/staff-paths-golden.json`). Ids, error references and run ids come
from one counter, wall time is one frozen instant, and the app revision and the layout workbook's
zip container are pinned to host-independent values and the pricing catalogue file keeps Linux line
ends, so bodies compare byte for byte with no masks on Windows and Linux alike.

Re-record only for an intended staff response change, and say why in the PR:
`python -m tests.test_staff_paths_unchanged --record`.
"""
from __future__ import annotations

import contextlib
import copy
import datetime as dt
import http.client
import io
import itertools
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests.publication_storage_support import PublicationStorageCases, s

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = ROOT / "tests" / "fixtures" / "staff-paths-golden.json"
LOG_ROOT = ROOT / "_logs" / "app" / "publication-storage" / "pub-staff-golden"
SERVICE_TABLES = (ROOT / "migrations" / "012_quote_api_admission.sql", ROOT / "migrations" / "014_quote_service.sql")
SYNTHETIC_PROVIDER_KEY = "sk-synthetic-staff-golden"
FROZEN_EPOCH = 1_796_000_000.0  # one fixed clock for wall time; the monotonic clock stays real
# The forensic manifests record the app revision, read from the checkout's git HEAD (the fixture
# clears GIT_REVISION): a commit id on CI, often empty in a worktree. Pin one synthetic value.
FIXED_APP_REVISION = "0" * 40
# A finished quote's proof names the release that made its files, a digest of the app's own files: every change would move it.
FIXED_APP_RELEASE = "0" * 64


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


REAL_EMBED_LAYOUT_RULES = s.xlsx_bytes_with_embedded_layout_rules
REAL_PRICING_CATALOG_PATH = s.pricing_catalog_path_for_payload


def canonical_zip(raw: bytes) -> bytes:
    """The same members and contents in a zip whose own bytes do not depend on the host.

    The server rewrites the layout workbook with `zipfile` defaults, so the archive bytes (and the
    layout digest in the generation manifest, the publication proof and the draft version) differ
    by OS, zlib build and Python version. Stored entries with fixed header fields are the same
    everywhere; every member and its content is kept as the server wrote it.
    """
    with zipfile.ZipFile(io.BytesIO(raw)) as source:
        members = [(info.filename, source.read(info)) for info in source.infolist()]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as target:
        for name, content in members:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o600 << 16
            target.writestr(info, content)
    return buffer.getvalue()


def host_independent_layout(raw: bytes, rules: dict) -> bytes:
    return canonical_zip(REAL_EMBED_LAYOUT_RULES(raw, rules))


def lf_pricing_catalog(*args, **kwargs) -> Path:
    """The pricing catalogue file as Linux writes it.

    The server writes it with `Path.write_text`, so Windows gives CRLF line ends, and the generation
    manifest hashes the file's bytes. Linux (CI and the deploy image) writes LF; this keeps those bytes.
    """
    path = REAL_PRICING_CATALOG_PATH(*args, **kwargs)
    data = path.read_bytes()
    if b"\r\n" in data:
        path.write_bytes(data.replace(b"\r\n", b"\n"))
    return path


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
        # The job starts its (mocked) worker on a new thread after answering: wait for it.
        deadline = time.monotonic() + 10
        while not dispatched and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(dispatched) == 1, dispatched
        s.run_job_worker(*dispatched[0])
        job_id = json.loads(response)["job_id"]
        status, response = self.call("GET", f"/api/jobs/{job_id}")
        self.record(results, name + ": poll", status, response)

    @contextlib.contextmanager
    def staged(self):
        """The fixture with fixed ids, one frozen clock, the service tables and a fake provider."""
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(dt, "datetime", FrozenDatetime))
            stack.enter_context(mock.patch.object(time, "time", return_value=FROZEN_EPOCH))
            stack.enter_context(mock.patch.object(s.secrets, "token_hex", side_effect=self.fixed_hex))
            stack.enter_context(mock.patch.object(s.secrets, "token_urlsafe", side_effect=self.fixed_urlsafe))
            stack.enter_context(mock.patch.object(s, "runtime_application_revision", return_value=FIXED_APP_REVISION))
            stack.enter_context(mock.patch.object(s, "app_release_mark", return_value=FIXED_APP_RELEASE))
            stack.enter_context(mock.patch.object(s, "xlsx_bytes_with_embedded_layout_rules", host_independent_layout))
            stack.enter_context(mock.patch.object(s, "pricing_catalog_path_for_payload", lf_pricing_catalog))
            # Rate limits count wall time, which is frozen here: start from empty buckets.
            stack.enter_context(mock.patch.dict(s.RATE_LIMIT_BUCKETS, {}, clear=True))
            stack.enter_context(mock.patch.dict(s.RATE_LIMIT_OVERFLOW_BUCKETS, {}, clear=True))
            shutil.rmtree(LOG_ROOT, ignore_errors=True)  # the fixed folder name keeps its logs between runs
            with mock.patch.object(tempfile, "TemporaryDirectory", fixed_name_directory):
                stack.enter_context(self.fixture.case("memory"))
            self.add_service_tables()
            stack.enter_context(mock.patch.dict(os.environ, {s.OPENROUTER_API_KEY_ENV_NAME: SYNTHETIC_PROVIDER_KEY}))
            yield stack.enter_context(mock.patch.object(s, "request_openai_quote_basis",
                                                        side_effect=lambda *a, **k: synthetic_ai_draft()))

    def draft_version(self) -> str:
        status, response = self.call("GET", f"/api/quote-sessions/{self.fixture.session_id}")
        assert status == 200, response
        return json.loads(response)["quote_session"]["draft_version"]

    def priced_payload(self, base: dict, drafted: dict) -> dict:
        """The drafted rows and basis as the browser sends them after the user ticks every line."""
        priced = {**copy.deepcopy(base), "expected_draft_version": self.draft_version(),
                  **{key: copy.deepcopy(drafted.get(key) or []) for key in ("quote_basis", "quote_basis_sections", "line_items")}}
        for section in priced["quote_basis_sections"]:
            for line in section["lines"]:
                line["tag"] = "Include"
        return priced

    def run(self) -> dict[str, list]:
        fixture = self.fixture
        results: dict[str, list] = {}
        with self.staged() as provider:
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
            priced = self.priced_payload(base, drafted)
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
            pdf_payload = {**copy.deepcopy(base), "expected_draft_version": self.draft_version()}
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

            # Two refusals at once: the first guard in staff order answers.
            both = {**copy.deepcopy(no_details), "images": []}
            self.job(results, "draft: missing images and details",
                     {"type": "draft", "payload": copy.deepcopy(both), "job_id": "job-golden-draft-both"})
            self.job(results, "basis chat: missing images and details",
                     {"type": "basis_chat", "payload": copy.deepcopy(both), "job_id": "job-golden-chat-both"})
            self.job(results, "generate: missing images and profile",
                     {"type": "generate", "payload": {**copy.deepcopy(no_profile), "images": []}, "job_id": "job-golden-generate-both"})
            self.job(results, "generate: missing details and profile",
                     {"type": "generate", "payload": {**copy.deepcopy(no_profile), "client": no_details["client"],
                                                      "project": no_details["project"]}, "job_id": "job-golden-generate-details"})
            rate_and_reference = {**copy.deepcopy(review), "pricing_reference_id": "synthetic-missing-pricing",
                                  "pricing_reference": copy.deepcopy(moved["pricing_reference"])}
            self.record(results, "normalize: exchange rate refused and reference moved",
                        *self.call("POST", "/api/line-items/normalize", rate_and_reference))
            results["provider calls"] = [provider.call_count, ""]
            results["service request rows"] = [self.service_request_rows(), ""]
            results["forensic evidence"] = [0, self.forensic_evidence()]
        return results

    def database(self) -> sqlite3.Connection:
        return sqlite3.connect(self.fixture.root / "db.sqlite3")

    def add_service_tables(self) -> None:
        """The quote service tables exist beside the staff tables, as they will once the API is on."""
        with contextlib.closing(self.database()) as connection:
            for path in SERVICE_TABLES:
                connection.executescript(path.read_text(encoding="utf-8"))
            connection.commit()

    def forensic_evidence(self) -> str:
        """Every generation run and the hash of each evidence record it kept, manifests included, in write order."""
        with contextlib.closing(self.database()) as connection:
            runs = connection.execute("select run_id, job_id, job_type, status, coalesce(error_category, '') "
                                      "from sqag_generation_runs order by run_id").fetchall()
            evidence = connection.execute("select run_id, evidence_type, evidence_sha256 from sqag_generation_evidence "
                                          "order by rowid").fetchall()
        return json.dumps({"runs": [list(row) for row in runs], "evidence": [list(row) for row in evidence]}, indent=1)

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



def comparable_draft(result: dict) -> dict:
    """A draft result without what differs per call: the job and run ids, the seal's own id and MAC."""
    result = {key: value for key, value in result.items()
              if key not in {"job_id", "generation_run_id", "_forensic_pricing_counts"}}
    result["pricing_analysis_seal"] = {key: value for key, value in result["pricing_analysis_seal"].items()
                                       if key not in {"analysis_id", "mac"}}
    return result


class FeatureCoresTest(unittest.TestCase):
    """Each shared core called directly gives what its staff route gives for the same synthetic input."""

    maxDiff = None

    def staff_job(self, paths, name, job_type, payload, job_id):
        results = {}
        paths.job(results, name, {"type": job_type, "payload": copy.deepcopy(payload), "job_id": job_id})
        start = json.loads(results[name + ": start"][1])
        return start if name + ": poll" not in results else json.loads(results[name + ": poll"][1])["result"]

    def test_each_core_matches_its_staff_route(self):
        paths = StaffPaths()
        with paths.staged() as provider:
            fixture, auth = paths.fixture, paths.fixture.auth
            base = copy.deepcopy(fixture.payload)

            # Draft refusals: the staff message and its category, before any provider call.
            no_images = {**copy.deepcopy(base), "images": []}
            no_details = copy.deepcopy(base)
            no_details["client"] = {**no_details["client"], "name": ""}
            moved = copy.deepcopy(base)
            moved["pricing_reference_id"] = "synthetic-missing-pricing"
            moved["pricing_reference"] = {**moved["pricing_reference"], "id": "synthetic-missing-pricing"}
            unsaved = {key: value for key, value in copy.deepcopy(moved).items() if key != "quote_session"}
            review = {**copy.deepcopy(base), "quote_exchange_rate": 0}
            review["quote_session"]["draft_state"]["quoteDetails"]["exchange_rate"] = 0
            stale_basis = copy.deepcopy(base)  # the reference changed since this quote saved its pricing basis
            stale_basis["quote_session"]["draft_state"]["quoteDetails"]["commercial_snapshot"]["pricing_basis"]["digest"] = (
                "sha256:" + "0" * 64)
            for name, payload, category in (("images", no_images, "images_missing"),
                                            ("details", no_details, "quote_details_missing"),
                                            ("reference", unsaved, "pricing_reference_unavailable"),
                                            ("reference moved", moved, "pricing_reference_unavailable"),
                                            ("pricing review", stale_basis, "commercial_review_required"),
                                            ("exchange rate", review, "exchange_rate_invalid")):
                with self.subTest(draft_refusal=name):
                    core = s.draft_quote_core(payload, auth_session=auth)
                    staff = self.staff_job(paths, name, "draft", payload, f"job-core-draft-{name}")
                    # The route adds the failure's code (docs/error-codes.md) to what the core says.
                    self.assertEqual((core.refusal, {**core.result, "error_code": s.error_codes.reason_code(category)}),
                                     (category, staff))
            self.assertEqual(provider.call_count, 0, "a refused draft reached the provider")

            # Draft analysis.
            core = s.draft_quote_core(base, auth_session=auth)
            staff = self.staff_job(paths, "draft", "draft", base, "job-core-draft")
            self.assertEqual(core.refusal, "")
            self.assertEqual(comparable_draft(core.result), comparable_draft(staff))
            self.assertEqual(provider.call_count, 2)

            # Pricing: the normalize route answers the core's rows or its blocked result.
            priced = paths.priced_payload(base, staff)
            for name, payload in (("priced", priced), ("exchange rate", review), ("reference", unsaved)):
                with self.subTest(pricing=name):
                    pricing = s.price_line_items(copy.deepcopy(payload), auth_session=auth)
                    status, body = paths.call("POST", "/api/line-items/normalize", payload)
                    expected = ((400, s.error_codes.coded_answer(pricing.blocked, 400)) if pricing.blocked is not None
                                else (200, s.normalized_line_items_answer(payload, pricing.line_items)))
                    self.assertEqual((status, json.loads(body)), expected)
            self.assertTrue(s.price_line_items(copy.deepcopy(priced), auth_session=auth).line_items)

            # Render: the generator's result as the staff job reports it, with no quote-session change.
            payload = s.generation_payload_with_profile_defaults(copy.deepcopy(base), auth_session=auth)
            payload = s.payload_with_database_pricing_reference_detail(payload, auth_session=auth)
            job_tmp, output_dir = fixture.root / "scratch" / "job-core-render", fixture.root / "out" / "job-core-render"
            job_tmp.mkdir(parents=True)
            output_dir.mkdir(parents=True)
            fixture.outputs["job-core-render"] = (b"PK-synthetic-core-workbook", None)
            version = paths.draft_version()
            render = s.render_quote_files(payload, job_id="job-core-render", job_tmp=job_tmp,
                                          output_dir=output_dir, auth_session=auth)
            self.assertIsInstance(render, s.QuoteRender)
            self.assertEqual((output_dir / "quotation.xlsx").read_bytes(), b"PK-synthetic-core-workbook")
            self.assertEqual(paths.draft_version(), version, "rendering changed the quote session")
            fixture.outputs["job-core-generate"] = (b"PK-synthetic-core-workbook", None)
            staff = self.staff_job(paths, "generate", "generate", base, "job-core-generate")
            for key in ("status", "return_code", "pricing_matches", "output_rows", "export_status", "pdf_mode", "errors"):
                with self.subTest(render=key):
                    self.assertEqual(render.result.get(key), staff.get(key))

            no_profile = {**copy.deepcopy(payload), "profile_id": "synthetic-missing-profile"}
            stop = s.render_quote_files(no_profile, job_id="job-core-render", job_tmp=job_tmp,
                                        output_dir=output_dir, auth_session=auth)
            self.assertEqual((stop.category, stop.errors), ("profile_layout_unavailable", (s.PROFILE_SELECTION_ERROR_MESSAGE,)))
            with mock.patch.object(s.subprocess, "run", side_effect=OSError("synthetic generator crash")):
                stop = s.render_quote_files(payload, job_id="job-core-render", job_tmp=job_tmp,
                                            output_dir=output_dir, auth_session=auth)
            self.assertEqual(stop.category, "generator_execution_failed")
            self.assertRegex(stop.error_reference, r"^ERR-[0-9A-F]{8}$")
            self.assertEqual(paths.service_request_rows(), 0)


class StaffRenderStopTest(unittest.TestCase):
    """Each render stop reaches the staff generate job's answer and its forensic run as before the cores."""

    maxDiff = None

    def generate(self, paths, job_id):
        results = {}
        paths.job(results, "generate", {"type": "generate", "payload": copy.deepcopy(paths.fixture.payload),
                                        "job_id": job_id})
        self.assertEqual(results["generate: start"][0], 202, results)
        with contextlib.closing(paths.database()) as connection:
            category = connection.execute("select coalesce(error_category, '') from sqag_generation_runs "
                                          "where job_id = ?", (job_id,)).fetchone()[0]
        return json.loads(results["generate: poll"][1]), category

    def test_storage_error_and_missing_layout_inside_the_render(self):
        paths = StaffPaths()
        with paths.staged():
            outage = s.SqagStorageAccessError("synthetic storage outage", status=503, reason="storage_unavailable")
            with mock.patch.object(s, "resolve_quote_template", side_effect=outage):
                job, category = self.generate(paths, "job-stop-storage")
            expected = s.storage_access_error_payload(outage)
            self.assertEqual((job["status"], category), ("failed", "storage_unavailable"))
            result = job["result"]
            self.assertEqual({key: result[key] for key in expected if key != "error_reference"},
                             {key: value for key, value in expected.items() if key != "error_reference"})
            self.assertRegex(result["error_reference"], r"^ERR-[0-9A-F]{8}$")
            with mock.patch.object(s, "write_database_profile_layout_for_generation", return_value=None):
                job, category = self.generate(paths, "job-stop-layout")
            self.assertEqual(category, "profile_layout_unavailable")
            self.assertEqual((job["result"]["status"], job["result"]["errors"]),
                             ("blocked", [s.PROFILE_SELECTION_ERROR_MESSAGE]))

if __name__ == "__main__":
    if "--record" in sys.argv:
        GOLDEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN_PATH.write_text(json.dumps(StaffPaths().run(), indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"recorded {GOLDEN_PATH}")
    else:
        unittest.main()
