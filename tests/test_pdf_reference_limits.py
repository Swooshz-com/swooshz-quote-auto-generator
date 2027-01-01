"""Offline synthetic PDF admission, planning, persistence and safe limit messages."""
import base64
import contextlib
import dataclasses
import io
import json
import os
import re
import shutil
import subprocess
import sys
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

from PIL import Image
import pypdfium2 as pdfium

from tests.test_openai_draft_request_contract import synthetic_pdf
from tests.test_model_intake import booth_glb_document, glb
from webapp import model_intake, pdf_pages, server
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


def drawn_pdf(drawing, pages=1, box=b"0 0 800 600"):
    """A PDF whose pages all show the same packed drawing."""
    packed = zlib.compress(drawing, 9)
    kids = b" ".join(b"%d 0 R" % (number + 4) for number in range(pages))
    return pdf_of([b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[%s]/Count %d>>" % (kids, pages),
                   pdf_stream(b"/Filter/FlateDecode", packed),
                   *[b"<</Type/Page/Parent 2 0 R/MediaBox[%s]/Contents 3 0 R/Resources<<>>>>" % box] * pages])


def pdf_stream(head, content):
    return b"<<%s/Length %d>>\nstream\n" % (head, len(content)) + content + b"\nendstream"


def pdf_of(objects):
    raw, places = b"%PDF-1.5\n", []
    for number, content in enumerate(objects, 1):
        places.append(len(raw))
        raw += b"%d 0 obj\n" % number + content + b"\nendobj\n"
    table = b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    return raw + table + b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, len(raw))


PHOTO_COLOURS = [(20 + 18 * n, 235 - 16 * n, 60 + n * 53 % 180) for n in range(13)]


def photo_board_pdf(in_form, on_page):
    """One page of made-up 12-megapixel photos, four in a row, each of one colour; the first of them stand in a form."""
    count = in_form + on_page
    show = [b"q 280 0 0 200 %d %d cm /I%d Do Q\n" % (10 + n % 4 * 300, 910 - n // 4 * 230, n) for n in range(count)]
    names = b"/Resources<</XObject<</F 5 0 R%s>>>>" % b"".join(b"/I%d %d 0 R" % (n, n + 6) for n in range(count))
    return pdf_of([
        b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 1200 1120]/Contents 4 0 R%s>>" % names,
        pdf_stream(b"", b"/F Do\n" + b"".join(show[in_form:])),
        pdf_stream(b"/Type/XObject/Subtype/Form/BBox[0 0 1200 1120]" + names, b"".join(show[:in_form])),
        *[pdf_stream(b"/Type/XObject/Subtype/Image/Width 4000/Height 3000/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/FlateDecode",
                     zlib.compress(bytes(colour) * 12_000_000, 1)) for colour in PHOTO_COLOURS[:count]]])


def wall_graphic_pdf():
    """One page with one photo: a wall graphic of 3 x 2.4 m at 100 dpi, 112 megapixels, as a progressive JPEG."""
    packed = io.BytesIO()
    Image.new("RGB", (11816, 9448), PHOTO_COLOURS[0]).save(packed, "JPEG", progressive=True)
    return pdf_of([
        b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 1200 1120]/Contents 4 0 R/Resources<</XObject<</I0 5 0 R>>>>>>",
        pdf_stream(b"", b"q 1200 0 0 1120 0 0 cm /I0 Do Q\n"),
        pdf_stream(b"/Type/XObject/Subtype/Image/Width 11816/Height 9448/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/DCTDecode",
                   packed.getvalue())])


def missing_photos(page_url, count):
    """The numbers of the photos that are not at their place in the picture of a photo board that the AI gets."""
    page = Image.open(io.BytesIO(base64.b64decode(page_url.partition(",")[2]))).convert("RGB")
    size = page.width / 1200
    seen = [page.getpixel((int((150 + n % 4 * 300) * size), int((110 + n // 4 * 230) * size))) for n in range(count)]
    return [n + 1 for n, colour in enumerate(seen) if max(abs(a - b) for a, b in zip(colour, PHOTO_COLOURS[n])) > 12]


# Under 5 KB, and minutes of drawing: a full page painted a hundred thousand times.
ENDLESS_PAGE = drawn_pdf(b"0 0 800 600 re f\n" * 100_000)


def pdf_reference(raw):
    return {"name": "synthetic-reference.pdf", "data_url": "data:application/pdf;base64," + base64.b64encode(raw).decode("ascii")}


def slow_to_count_pdf(pages=96, length=200_000):
    """A PDF whose page sizes take many seconds to look up: each page hangs from a chain of parents this long. Little memory."""
    kids = b" ".join(b"%d 0 R" % (number + 3) for number in range(pages))
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count %d/Kids[%s]>>" % (pages, kids),
               *[b"<</Type/Page/MediaBox[0 0 72 72]/Parent %d 0 R>>" % (pages + 3)] * pages,
               *[b"<</Parent %d 0 R>>" % (pages + 4 + number) for number in range(length)]]
    raw, places = bytearray(b"%PDF-1.5\n"), []
    for number, content in enumerate(objects, 1):
        places.append(len(raw))
        raw += b"%d 0 obj\n" % number + content + b"\nendobj\n"
    table = b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    return bytes(raw + table + b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, len(raw)))


def packed_page_list_pdf(mebibytes):
    """A PDF of a few KB whose page list, in an object stream packed twice, unpacks to that many MiB."""
    def packed(parts):
        packer = zlib.compressobj(9)
        return b"".join([*map(packer.compress, parts), packer.flush()])

    objects = b"2 0 4 30 <</Type/Pages/Count 1/Kids[4 0 R]>>".ljust(39) + b"<</Type/Page/MediaBox[0 0 72 72]/Parent 2 0 R>>"
    stream = packed([packed([objects, *[b" " * 1024 * 1024] * mebibytes])])
    raw = b"%PDF-1.5\n"
    places = [len(raw)]
    raw += b"1 0 obj\n<</Type/Catalog/Pages 2 0 R>>\nendobj\n"
    places.append(len(raw))
    raw += (b"3 0 obj\n<</Type/ObjStm/N 2/First 9/Filter[/FlateDecode/FlateDecode]/Length %d>>\nstream\n" % len(stream)
            + stream + b"\nendstream\nendobj\n")
    rows = (struct.pack(">BIH", 0, 0, 0) + struct.pack(">BIH", 1, places[0], 0) + struct.pack(">BIH", 2, 3, 0)
            + struct.pack(">BIH", 1, places[1], 0) + struct.pack(">BIH", 2, 3, 1))
    at = len(raw)
    return (raw + b"5 0 obj\n<</Type/XRef/Size 5/W[1 4 2]/Root 1 0 R/Length %d>>\nstream\n" % len(rows) + rows
            + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % at)


def more_request_time():
    return mock.patch.object(pdf_pages, "FOR_A_REQUEST", dataclasses.replace(pdf_pages.FOR_A_REQUEST, seconds=60.0))


def save_of(*entries):
    """The body of a quote save that brings these reference files."""
    return {"draft_files": [{**entry, "session_file_key": f"r{number}", "file_role": "reference"} for number, entry in enumerate(entries)]}


class InBackground:
    """Work in a thread of its own that no test has to wait for: result() fails when it is not there in time."""

    def __init__(self, work):
        self._outcome = []
        self._thread = threading.Thread(target=self._run, args=(work,), daemon=True)
        self._thread.start()

    def _run(self, work):
        try:
            self._outcome.append((work(), None))
        except Exception as exc:
            self._outcome.append((None, exc))

    def running(self):
        return self._thread.is_alive()

    def result(self, seconds):
        self._thread.join(seconds)
        if not self._outcome:
            raise AssertionError(f"still waiting after {seconds} s")
        value, exc = self._outcome[0]
        if exc is not None:
            raise exc
        return value


def is_running(process_id):
    if sys.platform == "win32":
        listed = subprocess.run(["tasklist", "/FI", f"PID eq {process_id}", "/NH"], capture_output=True, text=True, timeout=30).stdout
        return str(process_id) in listed
    try:
        return Path(f"/proc/{process_id}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except OSError:
        return False


@contextlib.contextmanager
def programs_started():
    """Every PDF program started in the block; at its end each has ended and every place is free again."""
    started, start = [], subprocess.Popen

    def recorded(command, *args, **options):
        process = start(command, *args, **options)
        if str(Path(pdf_pages.__file__).resolve()) in command:
            started.append(process)
        return process

    with mock.patch.object(pdf_pages.subprocess, "Popen", recorded):
        yield started
    assert all(process.poll() is not None for process in started), "a PDF program was left running"
    for user in (pdf_pages.FOR_A_REQUEST, pdf_pages.FOR_AN_ANALYSIS):
        taken = [user.places.acquire(blocking=False) for _ in range(2)]
        for _ in filter(None, taken):
            user.places.release()
        assert all(taken), "a place was not given back"


# How an analysis ends when a test kills its program; the second, when a busy computer had not even started it.
STOPPED = (server.OpenAIAnalysisError, pdf_pages.PdfProgramNotStarted)


def wait_for_programs(started, count):
    """Until this many PDF programs are started, however busy the computer is; on code without them, 20 seconds."""
    for _ in range(200):
        if len(started) >= count:
            break
        time.sleep(0.1)


def another_program(code):
    """In place of the real program, one that does this."""
    start = subprocess.Popen
    return mock.patch.object(pdf_pages.subprocess, "Popen", lambda command, **options: start(
        [sys.executable, "-c", code] if str(Path(pdf_pages.__file__).resolve()) in command else command, **options))


# Counts one page in each PDF, and ends when it is to draw it.
DIES_DRAWING = """import struct, sys
ask, answer = sys.stdin.buffer, sys.stdout.buffer
answer.write(b"R")
long_edge = 0
while not long_edge:
    answer.flush()
    size, _, long_edge = struct.unpack("<QII", ask.read(16))
    ask.read(size)
    answer.write(struct.pack("<?I?", True, 1, True))
"""


def dense_plan_pdf(strokes):
    """One page of separate short strokes, each with a width and grey of its own, as a drawing program writes a plan."""
    places = [(n * 37 % 3370, n * 91 % 2384) for n in range(1000)]
    thousand = b"".join(b"%.2f w %.3f G %d %d m %d %d l S\n" % (0.1 + n % 7 / 10, n / 1000, x, y, x + n % 60 - 30, y + n % 41 - 20)
                        for n, (x, y) in enumerate(places))
    return drawn_pdf(thousand * (strokes // 1000), box=b"0 0 3370 2384")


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
        # Starting a program can take seconds where many tests run at once; the tests of the time limit set their own.
        self.enterContext(more_request_time())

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
        with (mock.patch.object(server, "pdf_page_copies", return_value=[image] * 96),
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

    def assert_others_go_on(self, started, crafted_program, crafted):
        """While one quote's crafted PDF is worked on, another quote's PDF is analysed and one more save is checked."""
        ordinary = reference(3)
        wait_for_programs(started, crafted_program + 1)
        analysis = InBackground(lambda: (server.validate_draft_references({"images": [ordinary]}),
                                         len(server.prepare_draft_media([ordinary]).single_send)))
        self.assertEqual(analysis.result(40)[1], 5)
        save = InBackground(lambda: server.quote_save_limit_message(save_of(reference(97)), frozenset))
        self.assertIn("96 pages", save.result(40))
        self.assertTrue(crafted.running(), "the crafted PDF was over before the others were done")
        started[crafted_program].kill()
        with self.assertRaises(STOPPED):
            crafted.result(40)

    def test_a_page_that_never_gets_drawn_holds_up_nobody_else(self):
        with programs_started() as started, mock.patch.object(pdf_pages, "PAGE_SECONDS", 150):
            crafted = InBackground(lambda: server.prepare_draft_media([reference(1), pdf_reference(ENDLESS_PAGE)]))
            self.assert_others_go_on(started, 1, crafted)

    def test_a_pdf_that_is_slow_to_count_holds_up_nobody_else(self):
        with programs_started() as started, mock.patch.object(pdf_pages, "COUNT_SECONDS", 150):
            crafted = InBackground(lambda: server.validate_draft_references({"images": [pdf_reference(slow_to_count_pdf())]}))
            self.assert_others_go_on(started, 0, crafted)

    def test_two_busy_analyses_leave_a_save_its_places(self):
        with programs_started() as started, mock.patch.object(pdf_pages, "PAGE_SECONDS", 150), more_request_time():
            crafted = [InBackground(lambda: server.prepare_draft_media([pdf_reference(ENDLESS_PAGE)])) for _ in range(2)]
            wait_for_programs(started, 2)
            save = InBackground(lambda: server.quote_save_limit_message(save_of(reference(97)), frozenset))
            try:
                self.assertIn("96 pages", save.result(40))
                self.assertEqual([analysis.running() for analysis in crafted], [True, True])
            finally:
                for process in started[:2]:
                    process.kill()
            for analysis in crafted:
                with self.assertRaises(STOPPED):
                    analysis.result(40)

    def test_an_upload_gives_its_place_back_before_its_3d_file_is_read(self):
        read, free = model_intake.read_design, []

        def reading(*args, **options):
            free.append([pdf_pages.FOR_A_REQUEST.places.acquire(blocking=False) for _ in range(2)])
            for _ in filter(None, free[-1]):
                pdf_pages.FOR_A_REQUEST.places.release()
            return read(*args, **options)

        model = base64.b64encode(glb(booth_glb_document())).decode("ascii")
        files = (EncodedFile("synthetic.pdf", "application/pdf", reference(2)["data_url"].partition(",")[2], False),
                 EncodedFile("synthetic.glb", "model/gltf-binary", model, True))
        with programs_started() as started, mock.patch.object(model_intake, "read_design", reading):
            self.assertEqual(len(UploadEnvelope(files, "", None).decode()), 2)
        self.assertEqual((len(started), free), (1, [[True, True]]))

    def test_words_for_a_pdf_that_is_too_much_to_read(self):
        rest = " PDF is too large or too detailed to read here. Save the pages you need as pictures (JPG or PNG) and upload those instead."
        with another_program(DIES_DRAWING):
            for others, first_word in (([], "The"), ([reference(1)], "A")):
                with self.subTest(pdfs=1 + len(others)), self.assertRaises(server.DraftBatchError) as caught:
                    server.prepare_draft_media([reference(1), *others])
                self.assertEqual(caught.exception.diagnostics["batch_failure_reason"], "pdf_memory_limit")
                self.assertEqual(server.failed_result_payload("ERR-SYNTHETIC", exception=caught.exception)["limit_message"], first_word + rest)
        with server.DraftImageCopies.scope() as copies, self.assertRaises(server.DraftBatchError) as caught:
            copies.pdfs.seconds_left = 0.0
            server.validate_draft_references({"images": [reference(1), reference(2)]})
        self.assertEqual(server.draft_failure_message(caught.exception.diagnostics), "A" + rest)

    @unittest.skipIf(sys.platform == "win32", "Windows cannot limit a program's memory; the app runs there for development only")
    def test_a_dense_plan_is_drawn_and_one_past_the_memory_limit_is_a_limit_of_the_pdf(self):
        with programs_started():
            plan = pdf_reference(dense_plan_pdf(300_000))
            self.assertEqual(len(server.prepare_draft_media([plan]).single_send), 3)
            with self.assertRaises(server.DraftBatchError) as caught:
                server.prepare_draft_media([pdf_reference(dense_plan_pdf(2_000_000))])
        self.assertEqual(caught.exception.diagnostics["batch_failure_reason"], "pdf_memory_limit")

    def test_a_page_of_many_photos_never_passes_with_a_photo_missing(self):
        # PDFium keeps a photo of 12 megapixels unpacked in 36 MB. Ten fill the 384 MiB, and where memory is refused it leaves
        # out the next without a word: so 12 on one page. Photos inside a form all stay until the page is closed: 6 fit there,
        # 12 do not. The one after the form makes PDFium give that memory back. The JPEG reader holds the wall graphic whole
        # and asks for over 200 MiB of it in one piece. Windows has no limit: there every page is drawn whole.
        for label, raw, photos, must_be_drawn in (
                ("12 on the page", photo_board_pdf(0, 12), 12, True), ("6 in a form", photo_board_pdf(6, 0), 6, True),
                ("12 in a form", photo_board_pdf(12, 0), 12, False), ("12 in a form, 1 after it", photo_board_pdf(12, 1), 13, False),
                ("a wall graphic", wall_graphic_pdf(), 1, False)):
            with self.subTest(label):
                try:
                    pages = server.pdf_page_copies(raw, 96, pdf_pages.PdfWork(pdf_pages.FOR_AN_ANALYSIS))
                except server.DraftBatchError as refused:
                    self.assertFalse(must_be_drawn)
                    self.assertEqual(refused.diagnostics["batch_failure_reason"], "pdf_memory_limit")
                    self.assertIn("too large or too detailed", server.draft_failure_message(refused.diagnostics))
                else:
                    self.assertEqual([missing_photos(page, photos) for page in pages], [[]])

    def test_a_page_that_takes_too_long_is_stopped_and_staff_read_why(self):
        with programs_started(), mock.patch.object(pdf_pages, "PAGE_SECONDS", 3), self.assertRaises(server.DraftBatchError) as caught:
            server.prepare_draft_media([reference(1), pdf_reference(ENDLESS_PAGE)])
        details = caught.exception.diagnostics
        self.assertEqual((details["batch_failure_reason"], details["source_number"], details["page_number"]), ("pdf_time_limit", 2, 1))
        with mock.patch.object(server, "write_local_log") as log, mock.patch.object(server, "set_job_state") as state, \
                mock.patch.object(server, "draft_quote_basis", side_effect=caught.exception):
            server.finish_draft_job("synthetic-job", {})
        self.assertEqual(state.call_args.kwargs["result"]["limit_message"],
                         "A PDF is too large or too detailed to read here. Save the pages you need as pictures (JPG or PNG) and upload those instead.")
        logged = next(call.args[1] for call in log.call_args_list if call.args[0] == "draft_failed")
        self.assertEqual((logged["batch_failure_reason"], logged["source_number"], logged["page_number"]), ("pdf_time_limit", 2, 1))
        self.assertNotIn("synthetic-reference", json.dumps(logged))

    def test_counting_pages_never_reads_what_is_drawn_on_them(self):
        # 14 KB, and 96 times the work of drawing once a page is opened.
        entry, counted = pdf_reference(drawn_pdf(b"1 1 2 2 re f\n" * 100_000, pages=96)), []
        counting = InBackground(lambda: server.validate_draft_media(entry["data_url"], pdf_page_counts=counted))
        self.assertEqual(counting.result(15), "application/pdf")
        self.assertEqual(counted, [96])

    def test_what_each_kind_of_work_does_with_each_kind_of_pdf(self):
        """The closure matrix of docs/ARCHITECTURE.md, "Reading uploaded PDFs": every row, for each of the four that read a PDF."""
        def save(entry):
            return "refused" if server.quote_save_limit_message(save_of(entry), frozenset) else "passes"

        def size_check(entry):
            body = save_of(entry)
            try:
                return "passes" if server.reference_media_request_fits_budget(
                    "/api/quote-sessions", body, len(json.dumps(body))) else "too large"
            except server.RequestBodyError as exc:
                return "unreadable" if exc.error_code == "FILE_UNREADABLE" else "refused"

        def upload(entry):
            media = EncodedFile("synthetic.pdf", "application/pdf", entry["data_url"].partition(",")[2], False)
            try:
                return "passes" if len(UploadEnvelope((media,), "", None).decode()) == 1 else "lost"
            except ServiceError as exc:
                return exc.code

        def analysis(entry):
            try:
                with server.DraftImageCopies.scope():
                    server.validate_draft_references({"images": [entry]})
                    return "drawn" if server.prepare_draft_media([entry]).single_send else "not drawn"
            except server.UnreadableFileError:
                return "unreadable"
            except server.DraftBatchError as exc:
                return exc.diagnostics["batch_failure_reason"]
            except pdf_pages.PdfProgramNotStarted:
                return "server at fault"

        def seconds(**limits):
            return [mock.patch.object(pdf_pages, name, value) for name, value in limits.items()]

        short = seconds(COUNT_SECONDS=2, PAGE_SECONDS=2)
        dies = another_program("import sys; sys.stdout.buffer.write(b'R'); sys.stdout.flush(); sys.stdin.buffer.read(16)")
        no_program = mock.patch.object(pdf_pages.subprocess, "Popen", side_effect=OSError("synthetic"))
        no_thread = mock.patch.object(threading.Timer, "start", side_effect=RuntimeError("can't start new thread"))
        rows = (
            ("ordinary", reference(3), [], "passes", "passes", "passes", "drawn"),
            ("over the page limit", reference(97), [], "refused", "refused", "DESIGN_REQUIRED", "pdf_page_limit"),
            ("damaged", pdf_reference(b"%PDF-1.7\ncorrupt document\n%%EOF"), [], "passes", "unreadable", "DESIGN_REQUIRED", "unreadable"),
            ("slow to count", pdf_reference(slow_to_count_pdf()), short, "passes", "passes", "passes", "pdf_time_limit"),
            ("slow to draw", pdf_reference(ENDLESS_PAGE), short, "passes", "passes", "passes", "pdf_time_limit"),
            ("ends its program", reference(97), [dies], "passes", "passes", "passes", "pdf_memory_limit"),
            ("ends its program when drawn", reference(1), [another_program(DIES_DRAWING)], "passes", "passes", "passes", "pdf_memory_limit"),
            ("no program to be had", reference(97), [no_program], "passes", "passes", "passes", "server at fault"),
            ("a program that ends at once", reference(97), [another_program("")], "passes", "passes", "passes", "server at fault"),
            ("no thread to be had", reference(97), [no_thread], "passes", "passes", "passes", "server at fault"),
        )
        # A count that is left out is in the log each time, so that it shows how often that happens.
        logged = {"slow to count": "pdf_not_counted", "ends its program": "pdf_not_counted", "no program to be had": "pdf_program_not_started",
                  "a program that ends at once": "pdf_program_not_started", "no thread to be had": "pdf_program_not_started"}
        for label, entry, conditions, *expected in rows:
            with self.subTest(pdf=label), programs_started(), contextlib.ExitStack() as patches, \
                    mock.patch.object(server, "write_local_log") as log:
                for condition in conditions:
                    patches.enter_context(condition)
                self.assertEqual([work(entry) for work in (save, size_check, upload, analysis)], expected)
                self.assertEqual([call.args[0] for call in log.call_args_list], [logged[label]] * 3 if label in logged else [])
                self.assertNotIn("synthetic-reference", str(log.call_args_list))

    def test_all_pdfs_of_one_request_are_counted_by_one_program(self):
        eight = [reference(13) for _ in range(8)]
        for n, entry in enumerate(eight):
            entry["data_url"] = synthetic_pdf(13 + n % 2) if n else entry["data_url"]
        body = {"draft_files": [{**entry, "session_file_key": f"r{n}", "file_role": "reference"} for n, entry in enumerate(eight)]}
        files = tuple(EncodedFile("synthetic.pdf", "application/pdf", entry["data_url"].partition(",")[2], False) for entry in eight)
        with programs_started() as started:
            self.assertIn("96 pages", server.quote_save_limit_message(body, frozenset))
            self.assertEqual(len(started), 1)
            with self.assertRaises(ServiceError):
                UploadEnvelope(files, "", None).decode()
            self.assertEqual(len(started), 2)
            with self.assertRaises(server.DraftBatchError):
                server.validate_draft_references({"images": eight})
            self.assertEqual(len(started), 3)

    @unittest.skipUnless(hasattr(os, "sched_setaffinity"), "Only Linux can keep a program to one processor")
    def test_three_saves_of_eight_pdfs_at_once_are_counted_in_time_on_one_processor(self):
        # The server has one processor, and a save 5 seconds for its PDFs.
        code = ("import os\nos.sched_setaffinity(0, {min(os.sched_getaffinity(0))})\n"
                "from tests.test_pdf_reference_limits import InBackground, reference, save_of\nfrom webapp import server\n"
                "body = save_of(*[reference(13 + number) for number in range(8)])\n"
                "saves = [InBackground(lambda: server.quote_save_limit_message(body, frozenset)) for _ in range(3)]\n"
                "print([bool(save.result(30)) for save in saves])")
        completed = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=90)
        self.assertEqual(completed.stdout.strip(), "[True, True, True]", completed.stderr)

    def test_a_pdf_that_ends_the_program_does_not_hide_the_pages_of_the_next(self):
        start, first = subprocess.Popen, []

        def once(command, **options):
            first.append(command)
            return start([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'R'); sys.stdout.flush(); sys.stdin.buffer.read(16)"]
                         if len(first) == 1 else command, **options)

        with mock.patch.object(pdf_pages.subprocess, "Popen", once):
            self.assertIn("96 pages", server.quote_save_limit_message(save_of(reference(5), reference(97)), frozenset))
        self.assertEqual(len(first), 2)

    def test_the_whole_draft_has_one_time_limit(self):
        with programs_started(), server.DraftImageCopies.scope() as copies:
            entries = [reference(1), reference(2)]
            server.validate_draft_references({"images": entries})
            counted = copies.pdfs.seconds_left
            self.assertLess(counted, pdf_pages.FOR_AN_ANALYSIS.seconds)
            server.prepare_draft_media(entries)
            self.assertLess(copies.pdfs.seconds_left, counted)
            copies.pdfs.seconds_left = 0.0
            with self.assertRaises(server.DraftBatchError) as caught:
                server.prepare_draft_media(entries)
            self.assertEqual(caught.exception.diagnostics["batch_failure_reason"], "pdf_time_limit")
            # What was counted before stays known: the request to the AI is checked again before it goes out.
            self.assertEqual(server.validate_draft_media(entries[1]["data_url"]), "application/pdf")

    def test_waiting_for_a_free_place_costs_a_request_its_time_and_an_analysis_none(self):
        for user, costs in ((pdf_pages.FOR_AN_ANALYSIS, False), (pdf_pages.FOR_A_REQUEST, True)):
            with self.subTest(costs=costs):
                work = pdf_pages.PdfWork(dataclasses.replace(user, seconds=30.0))
                held = [user.places.acquire(blocking=False) for _ in range(2)]
                try:
                    counting = InBackground(lambda: work.count(plain_pdf(1), 96))
                    time.sleep(2)
                    self.assertTrue(counting.running())
                finally:
                    for _ in filter(None, held):
                        user.places.release()
                self.assertEqual(counting.result(20).pages, 1)
                self.assertEqual(held, [True, True])
                self.assertEqual(30 - work.seconds_left >= 2, costs)
        held = [pdf_pages.FOR_A_REQUEST.places.acquire(blocking=False) for _ in range(2)]
        try:
            with mock.patch.object(pdf_pages, "FOR_A_REQUEST", dataclasses.replace(pdf_pages.FOR_A_REQUEST, seconds=1.0)):
                saving = InBackground(lambda: server.quote_save_limit_message(save_of(reference(97)), frozenset))
                self.assertEqual(saving.result(5), "")
        finally:
            for _ in held:
                pdf_pages.FOR_A_REQUEST.places.release()

    def test_every_way_out_of_a_drawing_ends_the_program_and_frees_its_place(self):
        with programs_started() as started:
            work = pdf_pages.PdfWork(pdf_pages.FOR_AN_ANALYSIS)
            self.assertEqual(len(server.pdf_page_copies(plain_pdf(2), 96, work)), 2)
            for raw, reason in ((b"%PDF-1.7\ncorrupt document\n%%EOF", "pdf_page_render"), (plain_pdf(97), "pdf_page_limit")):
                with self.assertRaises(server.DraftBatchError) as caught:
                    server.pdf_page_copies(raw, 96, work)
                self.assertEqual(caught.exception.diagnostics["batch_failure_reason"], reason)
            with mock.patch.object(server, "prompt_image_data_url_from_pil", return_value=""), self.assertRaises(server.DraftBatchError):
                server.pdf_page_copies(plain_pdf(2), 96, work)
            with self.assertRaises(ZeroDivisionError), work.drawing(plain_pdf(1), 96, 1600):
                1 / 0
            with self.assertRaises(ZeroDivisionError), work:
                work.count(plain_pdf(3), 96)
                1 / 0
            self.assertEqual(len(started), 6)

    def test_a_missing_page_or_one_without_a_size_is_refused_when_it_is_counted(self):
        missing = pdf_reference(drawn_pdf(b"", pages=2).replace(b"Kids[4 0 R", b"Kids[9 0 R"))
        with self.assertRaises(server.OpenAIAnalysisError) as caught:
            server.validate_draft_references({"images": [missing]})
        self.assertEqual(caught.exception.diagnostics["request_validation_reason"], "media_decode_failed")
        for sizes, usable in (([(1, 1), (0, 5)], False), ([(float("inf"), 5), (1, 1)], False), ([(1, 1), (5, 5)], True)):
            document, said = mock.MagicMock(), []
            document.__len__.return_value, document.get_page_size.side_effect = 2, sizes
            with mock.patch.object(pdfium, "PdfDocument", return_value=document), self.assertRaises(EOFError):
                pdf_pages.answer_pdfs(mock.Mock(side_effect=[(b"", 96, 0), EOFError]), lambda *parts: said.extend(parts))
            self.assertEqual(said, [pdf_pages.READY, pdf_pages.ANSWER.pack(True, 2, usable)])

    def test_the_programs_answer_is_checked_and_read_as_pdfium_writes_it(self):
        def drawing(*size, dots):
            code = ("import struct, sys; sys.stdout.buffer.write(b'R'); sys.stdout.flush(); sys.stdin.buffer.read(16); "
                    f"sys.stdout.buffer.write(struct.pack('<?I?', True, 1, True) + struct.pack('<III', *{size}) + {dots}); "
                    "sys.stdout.flush(); sys.stdin.buffer.read()")
            start = subprocess.Popen
            patched = mock.patch.object(pdf_pages.subprocess, "Popen", lambda _command, **options: start([sys.executable, "-c", code], **options))
            with patched, pdf_pages.PdfWork(pdf_pages.FOR_AN_ANALYSIS).drawing(plain_pdf(1), 96, 1600) as pages:
                return pages.next_page()

        for size in ((3000, 10, 9000), (10, 3000, 30), (0, 10, 0), (10, 10, 20), (10, 10, 2**20)):
            with self.subTest(size=size), self.assertRaises(pdf_pages.PdfUnreadable):
                drawing(*size, dots=f"bytes({size[1] * size[2]})")
        # PDFium may fill each line of a picture up to a round length: 1 x 2 blue dots with a spare byte after each.
        self.assertEqual(drawing(1, 2, 4, dots="bytes((255, 0, 0, 9)) * 2").tobytes(), bytes((0, 0, 255)) * 2)

    def test_pages_look_as_pdfium_draws_them(self):
        lines = b"1 0 0 rg 10 10 200 30 re f 0 0 1 RG 3 w 0 0 m 700 400 l S"
        for box in (b"0 0 800 600", b"10 20 711.5 401.25", b"0 0 5000 80", b"0 0 33 4000"):
            raw = drawn_pdf(lines, pages=2, box=box)
            document = pdfium.PdfDocument(raw)
            try:
                scale = min(2.5, 1600 / max(document[0].get_size()))
                expected = [server.prompt_image_data_url_from_pil(document[number].render(scale=scale).to_pil()) for number in range(2)]
            finally:
                document.close()
            with self.subTest(box=box):
                self.assertEqual(server.pdf_page_copies(raw, 96, pdf_pages.PdfWork(pdf_pages.FOR_AN_ANALYSIS)), expected)

    def test_a_draft_counts_each_pdf_once(self):
        from tests.test_openai_draft_request_contract import DraftRequestContractTest

        fixture = DraftRequestContractTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with programs_started() as started:
            fixture.capture(fixture.payload(synthetic_pdf(2), synthetic_pdf(3)))
        # One count for both and one drawing for each, although the request to the AI is checked again before it goes out.
        self.assertEqual(len(started), 3)

    def test_the_program_ends_when_the_server_is_gone(self):
        code = ("import sys\nfrom webapp import pdf_pages\nfrom tests.test_pdf_reference_limits import ENDLESS_PAGE\n"
                "with pdf_pages.PdfWork(pdf_pages.FOR_AN_ANALYSIS).drawing(ENDLESS_PAGE, 96, 1600) as pages:\n"
                "    print(pages._program._process.pid, flush=True)\n    pages.next_page()\n")
        with subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE, text=True) as served:
            try:
                program = int(served.stdout.readline())
                time.sleep(1)  # well into the page
                self.assertTrue(is_running(program))
            finally:
                served.kill()  # no way to tidy up, as when the container's memory runs out
        for _ in range(50):
            if not is_running(program):
                return
            time.sleep(0.1)
        self.fail("the program went on without its server")

    def test_the_program_gets_none_of_the_servers_settings(self):
        given = []
        start = subprocess.Popen

        def recorded(command, **options):
            given.append(options["env"])
            return start(command, **options)

        with (mock.patch.dict(os.environ, {"DATABASE_URL": "synthetic", "OPENROUTER_API_KEY": "synthetic"}),
              mock.patch.object(pdf_pages.subprocess, "Popen", recorded)):
            self.assertEqual(server.draft_pdf_limit_diagnostics([reference(2)])["pdf_total_pages"], 2)
        self.assertEqual(set(given[0]) - set(pdf_pages.PROGRAM_SETTINGS), set())
        self.assertNotIn("synthetic", given[0].values())

    def test_all_programs_and_the_server_fit_the_container(self):
        shape = (ROOT / "deploy/rehearsal/compose.yaml").read_text(encoding="utf-8")
        container = int(re.search(r"^    mem_limit: (\d+)g$", shape, re.MULTILINE)[1]) * 1024
        programs = 0
        for user in (pdf_pages.FOR_A_REQUEST, pdf_pages.FOR_AN_ANALYSIS):
            taken = []
            while user.places.acquire(blocking=False):
                taken.append(user)
            for _ in taken:
                user.places.release()
            programs += len(taken) * user.memory_bytes // pdf_pages.MIB
        self.assertEqual(programs, 1152)
        self.assertGreaterEqual(container - programs, 768, "the server itself needs room")

    @unittest.skipIf(sys.platform == "win32", "Windows cannot limit a program's memory; the app runs there for development only")
    def test_a_pdf_that_unpacks_to_gigabytes_ends_its_program_only(self):
        # One page, in an object stream packed twice over: 6 KB that unpack to 3 GiB.
        large = pdf_reference(packed_page_list_pdf(3 * 1024))
        code = ("from webapp import pdf_pages; pdf_pages.limit_program(192 * pdf_pages.MIB, 0); bytearray(100 * pdf_pages.MIB); print('small', flush=True)\n"
                "import time; large = bytearray(300 * pdf_pages.MIB); time.sleep(5); print('large')")
        completed = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((completed.stdout, completed.returncode), ("small\n", 1), completed.stderr)
        with programs_started():
            self.assertEqual(server.quote_save_limit_message(save_of(large, reference(97)), frozenset),
                             "PDF references can have up to 96 pages in total across PDFs.")
            with self.assertRaises(server.DraftBatchError) as caught:
                server.validate_draft_references({"images": [large]})
        self.assertEqual(caught.exception.diagnostics["batch_failure_reason"], "pdf_memory_limit")

    @unittest.skipIf(sys.platform == "win32", "Windows has no limit; the app runs there only for development")
    def test_a_program_that_cannot_tell_its_memory_ends(self):
        for broken in ("os.sysconf", "builtins.open"):
            code = (f"import time\nfrom unittest import mock\nfrom webapp import pdf_pages\nmock.patch({broken!r}, side_effect=OSError).start()\n"
                    "pdf_pages.limit_program(192 * pdf_pages.MIB, 0); time.sleep(10); print('runs without a limit')")
            with self.subTest(broken):
                completed = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
                self.assertEqual((completed.stdout, completed.returncode), ("", 1), completed.stderr)

    @unittest.skipIf(sys.platform == "win32", "Linux writes the dump")
    def test_a_program_that_crashes_leaves_no_dump_with_the_pdf_in_it(self):
        # Also where the host allows no dumps at all: there the limit for them cannot be raised.
        for most in ("resource.getrlimit(resource.RLIMIT_CORE)[1]", "0"):
            code = (f"import ctypes, resource\nresource.setrlimit(resource.RLIMIT_CORE, (0, {most}))\nfrom webapp import pdf_pages\n"
                    "pdf_pages.limit_program(192 * pdf_pages.MIB, 0); PR_GET_DUMPABLE = 3; print(ctypes.CDLL(None).prctl(PR_GET_DUMPABLE, 0, 0, 0, 0))")
            with self.subTest(most):
                completed = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
                self.assertEqual((completed.stdout, completed.returncode), ("0\n", 0), completed.stderr)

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
        self.assertIn("up to 48 MiB each, the 3D file up to 128 MiB, and 128 MiB in total. PDFs up to 96 pages in total across PDFs", html)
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
