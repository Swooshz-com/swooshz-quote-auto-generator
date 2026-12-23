"""Offline synthetic PDF admission, planning, persistence and safe limit messages."""
import base64
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import contextlib
import json
import re
import shutil
import subprocess
from pathlib import Path
import socket
import sqlite3
import struct
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import zlib

import pypdfium2 as pdfium

from tests.test_openai_draft_request_contract import synthetic_pdf
from webapp import server
from webapp.quote_uploads import EncodedFile, ServiceError, UploadEnvelope


ROOT = Path(__file__).resolve().parents[1]


def reference(pages):
    return {"name": "synthetic-reference.pdf", "data_url": synthetic_pdf(pages)}


def padded_pdf(size):
    raw = base64.b64decode(synthetic_pdf().partition(",")[2])
    end = raw.rindex(b"startxref")
    # A comment before startxref preserves every object and xref offset.
    raw = raw[:end] + b"%" + b"x" * (size - len(raw) - 2) + b"\n" + raw[end:]
    return "data:application/pdf;base64," + base64.b64encode(raw).decode("ascii")


def compressed_pdf(pages, *, predictor=True, extra=b""):
    """A PDF laid out as design tools save it: the page tree in an object stream, the index in a compressed table."""
    objects = {1: b"<</Type/Catalog/Note(a \\) (b) /Pages 9 0 R)/Pages 2 0 R/Names<</Pages 7 0 R>>>>",
               2: b"<</Type/Pages/Count %d/Kids[%s]>>" % (pages, b" ".join(b"%d 0 R" % (n + 5) for n in range(pages))),
               **{n + 5: b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 72 72]>>" for n in range(pages)}}
    index, body = b"", b""
    for number, content in objects.items():
        index += b"%d %d " % (number, len(body))
        body += content + b"\n"
    packed = zlib.compress(index + body)
    raw = b"%PDF-1.5\n"
    stream_at = len(raw)
    raw += (b"3 0 obj\n<</Type/ObjStm/N %d/First %d/Filter/FlateDecode/Length %d>>\nstream\n" % (len(objects), len(index), len(packed))
            + packed + b"\nendstream\nendobj\n")
    table_at = len(raw)
    places = {3: (1, stream_at, 0), 4: (1, table_at, 0), **{number: (2, 3, n) for n, number in enumerate(objects)}}
    rows = [struct.pack(">BIH", *places.get(number, (0, 0, 0))) for number in range(pages + 5)]
    parms = b""
    if predictor:
        rows = [b"\2" + bytes((new - old) & 255 for new, old in zip(row, before))
                for row, before in zip(rows, [bytes(7), *rows])]
        parms = b"/DecodeParms<</Predictor 12/Columns 7>>"
    table = zlib.compress(b"".join(rows))
    raw += (b"4 0 obj\n<</Type/XRef/Size %d/W[1 4 2]/Root 1 0 R%s%s/Filter/FlateDecode/Length %d>>\nstream\n"
            % (pages + 5, parms, extra, len(table)) + table + b"\nendstream\nendobj\n")
    return raw + b"startxref\n%d\n%%%%EOF\n" % table_at


def plain_pdf(pages):
    return base64.b64decode(synthetic_pdf(pages).partition(",")[2])


def updated_pdf(raw, pages, *, hybrid=False):
    """Saved again by a tool that appends: the newer page tree wins over the older one.

    hybrid=True puts the new tree in an object stream that a plain table points to, as Word saves.
    """
    number = int(re.search(rb"/Pages (\d+) 0 R", raw)[1])
    kids = b" ".join([b"%d 0 R" % (number + 1)] * pages)
    size = int(re.search(rb"/Size (\d+)", raw)[1])
    root = re.search(rb"/Root (\d+) 0 R", raw)[1]
    before = re.findall(rb"startxref\s+(\d+)", raw)[-1]
    if hybrid:
        packed, index = b"<</Type/Pages/Count %d/Kids[%s]>>" % (pages, kids), b"%d 0 " % number
        holder, holder_at = size, len(raw)
        raw += (b"%d 0 obj\n<</Type/ObjStm/N 1/First %d/Length %d>>\nstream\n" % (holder, len(index), len(index + packed))
                + index + packed + b"\nendstream\nendobj\n")
        rows = struct.pack(">BIH", 2, holder, 0) + struct.pack(">BIH", 1, holder_at, 0)
        stream_at = len(raw)
        raw += (b"%d 0 obj\n<</Type/XRef/Size %d/Index[%d 1 %d 1]/W[1 4 2]/Root %s 0 R/Length %d>>\nstream\n"
                % (size + 1, size + 2, number, holder, root, len(rows)) + rows + b"\nendstream\nendobj\n")
        return raw + b"xref\n0 0\ntrailer\n<</Size %d/Root %s 0 R/Prev %s/XRefStm %d>>\nstartxref\n%d\n%%%%EOF\n" % (
            size + 2, root, before, stream_at, len(raw))
    tree_at = len(raw)
    raw += b"%d 0 obj\n<</Type/Pages/Count %d/Kids[%s]>>\nendobj\n" % (number, pages, kids)
    table_at = len(raw)
    return raw + (b"xref\n%d 1\n%010d 00000 n \ntrailer\n<</Size %d/Root %s 0 R/Prev %s>>\nstartxref\n%d\n%%%%EOF\n"
                  % (number, tree_at, size, root, before, table_at))


@contextlib.contextmanager
def page_being_drawn():
    """PDFium stays busy with one page of another quote until the block ends."""
    drawing, finish = threading.Event(), threading.Event()

    def slow_render(*_args, **_options):
        drawing.set()
        finish.wait(60)
        raise RuntimeError("synthetic page")

    def draw():
        with contextlib.suppress(RuntimeError):
            server.render_pdf_pages_with_pdfium(plain_pdf(1), "synthetic.pdf", 96)

    with mock.patch.object(pdfium.PdfPage, "render", slow_render):
        drawn = threading.Thread(target=draw, daemon=True)
        drawn.start()
        try:
            assert drawing.wait(30)
            yield
        finally:
            finish.set()
            drawn.join(30)


def stacked_index_pdf(pages, indexes, unpacked, parms=b"", index=b"/Index[0 0]"):
    """A countable PDF with more compressed indexes before it in the chain, each unpacking to `unpacked` bytes."""
    raw = plain_pdf(pages)
    packed = zlib.compress(bytes(unpacked), 9)
    before = int(re.findall(rb"startxref\s+(\d+)", raw)[-1])
    root = re.search(rb"/Root (\d+) 0 R", raw)[1]
    for _ in range(indexes):
        at = len(raw)
        raw += (b"900 0 obj\n<</Type/XRef/Size 1/W[1 4 2]%s/Root %s 0 R/Prev %d%s/Filter/FlateDecode/Length %d>>\nstream\n"
                % (index, root, before, parms, len(packed)) + packed + b"\nendstream\nendobj\n")
        before = at
    return raw + b"startxref\n%d\n%%%%EOF\n" % before


def large_packed_index_pdf(size):
    """A PDF whose compressed index is `size` packed bytes that do not unpack."""
    head = b"%PDF-1.5\n"
    index = b"1 0 obj\n<</Type/XRef/Size 1/W[1 4 2]/Root 2 0 R/Filter/FlateDecode/Length %d>>\nstream\n" % size
    return head + index + b"A" * size + b"\nendstream\nendobj\n\nstartxref\n%d\n%%%%EOF\n" % len(head)


def long_index_pdf(pages, size):
    """A PDF whose index stream, stored without compression, has `size` bytes: its rows, then padding no reader needs."""
    parts = [b"%PDF-1.5\n", b"1 0 obj\n<</Type/Catalog/Pages 2 0 R>>\nendobj\n", b"2 0 obj\n<</Type/Pages/Count %d/Kids[]>>\nendobj\n" % pages]
    first, second, index = (sum(map(len, parts[:n])) for n in (1, 2, 3))
    rows = struct.pack(">BIH", 0, 0, 0) + struct.pack(">BIH", 1, first, 0) + struct.pack(">BIH", 1, second, 0)
    parts += [b"3 0 obj\n<</Type/XRef/Size 3/W[1 4 2]/Root 1 0 R/Length %d>>\nstream\n" % size, rows.ljust(size, b"\0"),
              b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % index]
    return b"".join(parts)


def large_object_pdf(size):
    """A small PDF whose catalog, kept in a compressed object stream, unpacks to `size` bytes of tiny parts."""
    head = b"%PDF-1.5\n"
    packed = zlib.compress(b"5 0 <<" + b"/A 1" * (size // 4) + b">>", 9)
    objects = b"3 0 obj\n<</Type/ObjStm/N 1/First 4/Filter/FlateDecode/Length %d>>\nstream\n" % len(packed) + packed + b"\nendstream\nendobj\n"
    at = len(head) + len(objects)
    rows = struct.pack(">BIH", 1, len(head), 0) + struct.pack(">BIH", 0, 0, 0) + struct.pack(">BIH", 2, 3, 0)
    index = b"4 0 obj\n<</Type/XRef/Size 6/W[1 4 2]/Index[3 3]/Root 5 0 R/Length %d>>\nstream\n" % len(rows) + rows
    return head + objects + index + b"\nendstream\nendobj\n\nstartxref\n%d\n%%%%EOF\n" % at


class PdfReferenceLimitsTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(socket.socket, "connect", side_effect=AssertionError("Network disabled")))
        self.enterContext(mock.patch.object(socket, "create_connection", side_effect=AssertionError("Network disabled")))
        self.transport = self.enterContext(mock.patch.object(server.urllib.request, "urlopen", side_effect=AssertionError("Provider disabled")))
        self.addCleanup(self.transport.assert_not_called)

    def test_96_pages_render_and_plan_within_18_sends(self):
        references = [reference(96)]
        server.validate_draft_references({"images": references})
        prepared = server.prepare_draft_media(references)
        self.assertFalse(prepared.single_send)
        self.assertEqual([len(batch) for batch in prepared.batches], [6] * 16)
        self.assertEqual(sum(len(batch) for batch in prepared.batches), 96)
        budget = server.DraftSendBudget("draft", "synthetic/model", len(prepared.batches))
        for _ in prepared.batches:
            budget.next_stage()
            budget.claim("draft", "synthetic/model")
            budget.finish(None)
        budget.next_stage(synthesis=True)
        budget.claim("draft", "synthetic/model")
        budget.finish(None)
        self.assertEqual(budget.summary()["total"]["sends"], 17)
        self.assertEqual(server.MAX_DRAFT_BATCH_CALLS, 18)
        with self.assertRaises(server.DraftBatchError):
            budget.next_stage(synthesis=True)
            budget.claim("draft", "synthetic/model")

    def test_maximum_encoded_page_sizes_still_fit_six_per_batch(self):
        image = "data:image/jpeg;base64," + "A" * (4 * ((server.MAX_RENDERED_PDF_PAGE_BYTES + 2) // 3))
        pages = [{"page": n, "data_url": image} for n in range(1, 97)]
        with (mock.patch.object(server, "render_pdf_pages_with_pdfium", return_value=pages),
              mock.patch.object(server, "validate_draft_media", return_value="image/jpeg")):
            prepared = server.prepare_draft_media([reference(96)])
        self.assertEqual([len(batch) for batch in prepared.batches], [6] * 16)
        self.assertTrue(all(sum(len(image["image_url"]) for _, image in batch) <= server.MAX_DRAFT_BATCH_MEDIA_CHARS
                            for batch in prepared.batches))

    def test_97_pages_fail_validation_and_renderer(self):
        entry = reference(97)
        for action in (
            lambda: server.validate_draft_references({"images": [entry]}),
            lambda: server.prepare_draft_media([entry]),
        ):
            with self.subTest(action=action), self.assertRaises(server.DraftBatchError) as caught:
                action()
            self.assertEqual(caught.exception.diagnostics["batch_failure_reason"], "pdf_page_limit")
            self.assertEqual(caught.exception.diagnostics["pdf_total_pages"], 97)
            self.assertEqual(caught.exception.diagnostics["pdf_page_limit"], 96)

    def test_pages_across_two_pdfs_share_one_cap(self):
        admitted = [reference(48), reference(48)]
        server.validate_draft_references({"images": admitted})
        prepared = server.prepare_draft_media(admitted)
        self.assertEqual([len(batch) for batch in prepared.batches], [6] * 16)
        refused = [reference(60), reference(60)]
        for action in (
            # Validation refuses the total before any page is drawn; the renderer still holds it too.
            lambda: server.validate_draft_references({"images": refused}),
            lambda: server.prepare_draft_media(refused),
        ):
            with self.subTest(action=action), self.assertRaises(server.DraftBatchError) as caught:
                action()
            diagnostics = caught.exception.diagnostics
            self.assertEqual(diagnostics["batch_failure_reason"], "pdf_page_limit")
            self.assertEqual(diagnostics["source_number"], 2)
            self.assertEqual(diagnostics["pdf_total_pages"], 120)
            self.assertEqual(diagnostics["pdf_total_bytes"], sum(len(base64.b64decode(e["data_url"].partition(",")[2])) for e in refused))
            self.assert_safe_counts(caught.exception, pages=120)

    def test_pdfium_is_only_ever_used_by_one_thread_at_a_time(self):
        # PDFium has no lock of its own: two threads inside it corrupt it for the whole process.
        inside, overlaps, guard = set(), [], threading.Lock()

        def alone(real):
            def call(*args, **options):
                me = threading.get_ident()
                with guard:
                    outermost = me not in inside
                    if outermost:
                        if inside:
                            overlaps.append(real.__name__)
                        inside.add(me)
                try:
                    if outermost:
                        time.sleep(0.002)  # long enough for another thread to walk in
                    return real(*args, **options)
                finally:
                    if outermost:
                        with guard:
                            inside.discard(me)
            return call

        for owner, names in ((pdfium.PdfDocument, ("__init__", "__len__", "__getitem__", "close")),
                             (pdfium.PdfPage, ("get_size", "render", "close")), (pdfium.PdfBitmap, ("close",))):
            for name in names:
                self.enterContext(mock.patch.object(owner, name, alone(getattr(owner, name))))
        entry = reference(3)
        raw = base64.b64decode(entry["data_url"].partition(",")[2])
        work = (lambda: server.validate_draft_media(entry["data_url"]) == "application/pdf",
                lambda: len(server.render_pdf_pages_with_pdfium(raw, "synthetic.pdf", 96, complete=True)) == 3,
                lambda: server.draft_pdf_limit_diagnostics([entry])["pdf_total_pages"] == 3)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = [future.result(timeout=60) for future in [pool.submit(job) for job in work * 6]]
        self.assertEqual(overlaps, [])
        self.assertEqual(results, [True] * 18)

    def test_drawing_pages_lets_another_pdf_in_between_pages(self):
        raw = base64.b64decode(synthetic_pdf(2).partition(",")[2])
        counted = []

        def count_while_encoding(_image, *_args):
            # A save that counts pages must not wait for the whole PDF to be drawn.
            with ThreadPoolExecutor(max_workers=1) as pool:
                counted.append(pool.submit(server.draft_pdf_limit_diagnostics, [reference(5)]).result(timeout=20)["pdf_total_pages"])
            return "data:image/jpeg;base64,synthetic"

        with mock.patch.object(server, "prompt_image_data_url_from_pil", side_effect=count_while_encoding):
            self.assertEqual(len(server.render_pdf_pages_with_pdfium(raw, "synthetic.pdf", 96, complete=True)), 2)
        self.assertEqual(counted, [5, 5])

    def test_an_api_upload_waits_only_briefly_for_a_page_being_drawn(self):
        upload = EncodedFile("synthetic.pdf", "application/pdf", reference(60)["data_url"].partition(",")[2], False)
        envelope = UploadEnvelope((upload, upload), "", None)
        with page_being_drawn(), ThreadPoolExecutor(max_workers=1) as pool:
            decoding = pool.submit(envelope.decode)
            try:
                # Two PDFs share one wait; the analysis counts what could not be counted here.
                self.assertEqual(len(decoding.result(timeout=5)), 2)
            except FutureTimeout:
                self.fail("the upload waited for the page")
        with self.assertRaises(ServiceError):
            envelope.decode()

    def assert_safe_counts(self, exception, *, pages):
        details = server.sanitize_log_value(server.ai_error_log_details("ERR-PDF-LIMIT", exception))
        self.assertEqual(details["pdf_total_pages"], pages)
        self.assertEqual(details["pdf_page_limit"], 96)
        self.assertEqual(details["pdf_byte_limit"], 48 * 1024 * 1024)
        self.assertGreater(details["pdf_total_bytes"], 0)
        self.assertNotIn("synthetic-reference.pdf", json.dumps(details))
        for key in ("pdf_total_pages", "pdf_total_bytes", "pdf_page_limit", "pdf_byte_limit", "pdf_page_count_complete"):
            self.assertIs(type(details[key]), int)
        return details

    def test_48_mib_boundaries_and_reference_only_checkpoint_allowance(self):
        self.assertEqual(server.MAX_PDF_BYTES, 48 * 1024 * 1024)
        for size in (server.MAX_PDF_BYTES - 1, server.MAX_PDF_BYTES, server.MAX_PDF_BYTES + 1):
            with self.subTest(size=size):
                entry = {"name": "synthetic-reference.pdf", "data_url": padded_pdf(size)}
                if size > server.MAX_PDF_BYTES:
                    with self.assertRaises(server.OpenAIAnalysisError) as caught:
                        server.validate_draft_references({"images": [entry]})
                    details = self.assert_safe_counts(caught.exception, pages=0)
                    self.assertEqual(details["pdf_total_bytes"], size)
                    self.assertEqual(details["pdf_page_count_complete"], 0)
                    self.assertEqual(details["batch_failure_reason"], "pdf_byte_limit")
                    continue
                self.assertEqual(server.validate_draft_media(entry["data_url"]), "application/pdf")
                record = {**entry, "session_file_key": "synthetic-reference", "file_role": "reference", "size": size}
                self.assertEqual(server.quote_session_draft_file_record(record)["data_url"], entry["data_url"])
                payload = {"draft_files": [record]}
                length = len(json.dumps(payload).encode("utf-8"))
                self.assertTrue(server.reference_media_request_fits_budget("/api/quote-sessions", payload, length))
                self.assertLess(length, server.request_body_limit("/api/quote-sessions"))
                self.assertFalse(server.reference_media_request_fits_budget(
                    "/api/quote-sessions", {"draft_files": [{**record, "file_role": "logo"}]}, length))

    def test_48_mib_reference_persists_in_database_and_object_adapter(self):
        content = b"x" * server.MAX_PDF_BYTES
        self.assertEqual(server.MAX_QUOTE_ARTIFACT_BYTES, len(content))
        with contextlib.closing(sqlite3.connect(":memory:")) as connection:
            connection.row_factory = sqlite3.Row
            connection.executescript(server.SQAG_ARTIFACT_STORAGE_SQL)
            owner = SimpleNamespace(workspace_id="synthetic-workspace")
            server.DatabaseSqagStorage._execute_upsert_file_artifact(
                owner, connection, "uploaded_reference", "synthetic-quote", "reference",
                "synthetic-reference.pdf", "application/pdf", content,
            )
            row = connection.execute("select size_bytes, length(content_blob) as stored_bytes from sqag_file_artifacts").fetchone()
            self.assertEqual((row["size_bytes"], row["stored_bytes"]), (len(content), len(content)))
            with self.assertRaises(ValueError):
                server.DatabaseSqagStorage._execute_upsert_file_artifact(
                    owner, connection, "uploaded_reference", "synthetic-quote", "reference",
                    "synthetic-reference.pdf", "application/pdf", content + b"x",
                )
        client = SimpleNamespace(put_object=mock.Mock())
        backend = server.S3CompatibleObjectStorageBackend(bucket="synthetic-bucket", client=client)
        metadata = backend.store_artifact(
            workspace_id="synthetic-workspace", owner_type="uploaded_reference", owner_id="synthetic-quote",
            artifact_kind="reference", filename="synthetic-reference.pdf", content_type="application/pdf", content=content,
        )
        self.assertEqual(metadata.size_bytes, len(content))
        self.assertEqual(client.put_object.call_args.kwargs["Body"], content)

    def browser_counts(self, files, count="Promise.all(files.map(file => PdfPageCount.of(file)))"):
        """What `count` gives for these files with the page's own PdfPageCount."""
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node is required for the browser page count check")
        script = (
            "const source = require('fs').readFileSync('webapp/static/app.js', 'utf8').replace(/\\r\\n/g, '\\n');"
            "const start = source.indexOf('class PdfPageCount {');"
            "const PdfPageCount = eval(`(${source.slice(start, source.indexOf('\\n}\\n', start) + 2)})`);"
            "const files = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
            f"({count}).then(counts => console.log(JSON.stringify(counts)));"
        )
        completed = subprocess.run(
            [node, "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=120,
            input=json.dumps([raw if raw is None else "data:application/pdf;base64," + base64.b64encode(raw).decode("ascii") for raw in files]))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def test_a_crafted_pdf_cannot_keep_the_page_busy(self):
        timed = ("(async () => { const [file] = files; const started = Date.now(); const pages = await PdfPageCount.of(file);"
                 " return [pages, Date.now() - started]; })()")
        # Five such indexes froze the page for 17 s; a field or a row of a billion bytes is as slow.
        for label, raw in (
            ("many unpacked bytes", stacked_index_pdf(2, 5, 16 * 1024 * 1024 - 16, b"/DecodeParms<</Predictor 12/Columns 1>>")),
            ("wide field", stacked_index_pdf(2, 1, 64, index=b"/Index[0 9]").replace(b"/W[1 4 2]", b"/W[1 999999999 2]")),
            ("wide row", stacked_index_pdf(2, 1, 64, b"/DecodeParms<</Predictor 12/Columns 999999999>>")),
        ):
            with self.subTest(case=label):
                pages, milliseconds = self.browser_counts([raw], timed)
                self.assertEqual(pages, 0)
                self.assertLess(milliseconds, 4000)
        # One step of these held the page for 3 to 10 s, and no time limit can stop a step midway.
        frozen = ("(async () => { let last = performance.now(), longest = 0;"
                  " const beat = () => { const now = performance.now(); longest = Math.max(longest, now - last); last = now; };"
                  " const timer = setInterval(beat, 5); const pages = await PdfPageCount.of(files[0], Infinity); beat(); clearInterval(timer);"
                  " return [pages, longest]; })()")
        for label, raw in (("large packed index", large_packed_index_pdf(47 * 1024 * 1024)),
                           ("small file with a large object", large_object_pdf(15 * 1024 * 1024))):
            with self.subTest(case=label):
                pages, milliseconds = self.browser_counts([raw], frozen)
                self.assertEqual(pages, 0)
                self.assertLess(milliseconds, 1000)
        # Each limit without the clock: bytes unpacked across the whole file, then rows.
        rows = [stacked_index_pdf(2, 1, 64, index=b"/Index[500 %d]" % count).replace(b"/W[1 4 2]", b"/W[0 0 0]") for count in (999000, 1000001)]
        self.assertEqual(self.browser_counts([stacked_index_pdf(2, 3, size * 1024 * 1024) for size in (5, 6)] + rows,
                                             "Promise.all(files.map(file => PdfPageCount.of(file, Infinity)))"), [2, 0, 2, 0])
        # The length of one stream, which is decoded in a single step.
        limit = 4 * 1024 * 1024
        self.assertEqual(self.browser_counts([long_index_pdf(2, limit), long_index_pdf(2, limit + 1)],
                                             "Promise.all(files.map(file => PdfPageCount.of(file, Infinity)))"), [2, 0])
        # The clock alone: files that are counted together share it.
        self.assertEqual(self.browser_counts([plain_pdf(2)], "Promise.all(files.map(file => PdfPageCount.of(file, Date.now() - 1)))"), [0])

    def test_page_counts_a_pdf_as_the_server_does_or_leaves_it_to_the_server(self):
        known = {"plain": (plain_pdf(97), 97), "one page": (plain_pdf(1), 1), "compressed": (compressed_pdf(97), 97),
                 "compressed without predictor": (compressed_pdf(5, predictor=False), 5),
                 "padded": (base64.b64decode(padded_pdf(4096).partition(",")[2]), 1),
                 "saved again": (updated_pdf(plain_pdf(2), 98), 98), "saved by word": (updated_pdf(plain_pdf(2), 97, hybrid=True), 97)}
        whole = compressed_pdf(97)
        unknown = {"not a pdf": b"synthetic" * 200, "empty": b"", "cut short": whole[:-60], "wrong index": whole.replace(b"startxref\n", b"startxref\n9"),
                   "encrypted": compressed_pdf(97, extra=b"/Encrypt 8 0 R"), "endless index": compressed_pdf(97, extra=b"/Prev %d" % whole.index(b"4 0 obj")),
                   "huge index": compressed_pdf(97, extra=b"/Index[0 999999999]").replace(b"/W[1 4 2]", b"/W[0 0 0]"),
                   "damaged stream": whole.replace(b"/First ", b"/Fxrst ")}
        for label, (raw, pages) in known.items():
            with self.subTest(server=label):
                self.assertEqual(server.draft_pdf_limit_diagnostics([{
                    "data_url": "data:application/pdf;base64," + base64.b64encode(raw).decode("ascii")}])["pdf_total_pages"], pages)
        counts = dict(zip([*known, *unknown, "no content"],
                          self.browser_counts([raw for raw, _ in known.values()] + list(unknown.values()) + [None]), strict=True))
        self.assertEqual(counts, {label: pages for label, (_, pages) in known.items()} | dict.fromkeys([*unknown, "no content"], 0))

    def test_total_source_size_failure_has_numeric_pdf_counts(self):
        entries = [reference(2), reference(3)]
        with mock.patch.object(server, "MAX_DRAFT_SOURCE_BYTES", 1):
            with self.assertRaises(server.DraftBatchError) as caught:
                server.validate_draft_references({"images": entries})
        self.assertEqual(caught.exception.diagnostics["source_byte_limit"], 1)
        self.assert_safe_counts(caught.exception, pages=5)

    def test_numeric_diagnostics_refuse_text_booleans_and_negative_values(self):
        for value in ("synthetic-reference.pdf", True, -1, 1 << 64):
            self.assertNotIn("pdf_total_bytes", server.safe_ai_output_diagnostics({"pdf_total_bytes": value}))
        self.assertEqual(server.safe_ai_output_diagnostics({"pdf_total_bytes": 128 * 1024 * 1024}),
                         {"pdf_total_bytes": 128 * 1024 * 1024})

    def test_limit_messages_and_visible_copy(self):
        html = (ROOT / "webapp/static/index.html").read_text(encoding="utf-8")
        js = (ROOT / "webapp/static/app.js").read_text(encoding="utf-8")
        self.assertIn("up to 48 MiB each and 128 MiB in total. PDFs up to 96 pages in total across PDFs", html)
        self.assertIn("const MAX_REFERENCE_PDF_MIB = 48;", js)
        self.assertIn("96 pages in total across PDFs", js)
        self.assertIn(f"const MAX_REFERENCE_PDF_PAGES = {server.MAX_DRAFT_PDF_PAGES};", js)
        for reason, limit in (("pdf_page_limit", "96"), ("pdf_byte_limit", "48"), ("source_byte_limit", "128")):
            exception = server.DraftBatchError(reason)
            result = server.failed_result_payload("ERR-PDF-LIMIT", exception=exception)
            self.assertIn(limit, result["errors"][0])
            self.assertIn("ERR-PDF-LIMIT", result["errors"][0])
            self.assertIn(limit, server.ai_failure_metadata(exception)["safe_error_summary"])
        self.assertEqual(server.failed_result_payload("ERR-PDF-LIMIT", exception=ValueError("synthetic-reference.pdf")),
                         server.failed_result_payload("ERR-PDF-LIMIT"))

    def test_business_draft_preserves_page_failure_before_generic_block(self):
        from tests.test_openai_draft_request_contract import DraftRequestContractTest

        fixture = DraftRequestContractTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        payload = fixture.payload(synthetic_pdf(60), synthetic_pdf(60))
        with (mock.patch.object(server, "pricing_reference_authority_error", return_value=""),
              mock.patch.object(server, "protected_ai_draft_mode_enabled", return_value=False),
              mock.patch.object(server, "write_local_log")):
            with self.assertRaises(server.DraftBatchError) as caught:
                server.draft_quote_basis(payload)
        self.assert_safe_counts(caught.exception, pages=120)
        fixture.send.assert_not_called()

    def test_async_draft_failure_keeps_safe_limit_message_and_log(self):
        exception = server.DraftBatchError("pdf_page_limit", diagnostics={
            "pdf_total_pages": 120, "pdf_total_bytes": 12345, "pdf_page_count_complete": 1,
        })
        with (mock.patch.object(server, "draft_quote_basis", side_effect=exception),
              mock.patch.object(server, "write_local_log") as log,
              mock.patch.object(server, "set_job_state") as state):
            server.finish_draft_job("synthetic-job", {})
        result = state.call_args.kwargs["result"]
        self.assertIn("96", result["errors"][0])
        self.assertEqual(result["limit_message"], "PDF references can have up to 96 pages in total across PDFs.")
        # The page shows that limit instead of the generic failure, with the reference (#443).
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node is required for the browser message check")
        script = (
            "const source = require('fs').readFileSync('webapp/static/app.js', 'utf8');"
            "const take = (name) => { const start = source.indexOf(`function ${name}(`); let depth = 0;"
            " for (let i = source.indexOf(') {', start) + 2; i < source.length; i++) {"
            "  if (source[i] === '{') depth++; if (source[i] === '}' && --depth === 0) return source.slice(start, i + 1); } };"
            "const GENERIC_FAILURE_MESSAGE = eval(source.match(/^const GENERIC_FAILURE_MESSAGE = (.+);$/m)[1]);"
            "const ERROR_CODES = eval(source.match(/const ERROR_CODES = (new Set\\(\\[[^]*?\\]\\));/)[1]);"
            "eval(['FAILURE_REASON_MESSAGES', 'FAILURE_CODE_MESSAGES', 'JOB_GONE_MESSAGE'].map((name) =>"
            " source.match(new RegExp('^const ' + name + ' = [^]*?;$', 'm'))[0].replace('const', 'var')).join('\\n'));"
            "eval(['errorReferenceFrom', 'errorCodeFrom', 'withErrorCode', 'failureMessage', 'genericFailureMessage', 'analysisJobFailureMessage'].map(take).join('\\n'));"
            "const result = JSON.parse(process.argv[1]);"
            "console.log(JSON.stringify([analysisJobFailureMessage(result),"
            " analysisJobFailureMessage({ status: 'failed', error_reference: result.error_reference })]));"
        )
        completed = subprocess.run([node, "-e", script, json.dumps(result)], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        reference = result["error_reference"]
        self.assertEqual(json.loads(completed.stdout), [
            f"PDF references can have up to 96 pages in total across PDFs. Reference: {reference}. Code: UPLOAD_LIMIT_EXCEEDED.",
            f"Failed. Please try again. Contact support if this keeps happening. Reference: {reference}. Code: ANALYSIS_FAILED.",
        ])
        failure = next(call.args[1] for call in log.call_args_list if call.args[0] == "draft_failed")
        self.assertEqual(failure["pdf_total_pages"], 120)
        self.assertEqual(failure["pdf_total_bytes"], 12345)


if __name__ == "__main__":
    unittest.main()
