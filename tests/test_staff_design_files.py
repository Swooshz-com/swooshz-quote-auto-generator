"""A staff quote keeps one 3D file: sent once, never sent back, and named by its key from then on. Its analysis reads it (#447).

The code before dropped a .glb, .zip, .blend, .fbx, .3ds or .obj without a word from a save, an analysis and an Excel run.
Real routes, real jobs and real saves on every storage the app has, made-up files only. The 3D converter is the app's own
client with a stand-in for the network, the AI provider a stub that keeps what it was sent; nothing live.
"""
import base64
import contextlib
import copy
import dataclasses
import hashlib
import io
import json
import random
import subprocess
import threading
import time
import tracemalloc
import unittest
from unittest import mock

from PIL import Image

from tests import test_design_converter as conversions
from tests.publication_storage_support import existing, s
from tests.test_ai_before_customer import SentToTheAi
from tests.test_model_intake import THREE_DS, booth_glb_document, full_package, glb, plan_document, png
from tests import test_quote_line_decisions as quote_lines  # the module: a test class named here would run here too
from tests.test_quote_line_decisions import DatabaseBackend, LocalBackend
from webapp import design_converter, error_codes, model_intake
from webapp.model_readings import ModelReadings

SAVE, JOBS, DRAFT = "/api/quote-sessions", "/api/jobs", "/api/draft"
UNSUPPORTED = ("This file cannot be used. Add JPG, PNG, WebP or PDF files, or one 3D file: .blend, .fbx, .3ds, .obj, .glb or a "
               "design package (.zip).")
ONLY_ONE = "A quote can have one 3D file. Remove the other one and try again."
TOO_LARGE = "A 3D file can be up to 128 MiB."
ONLY_FROM_THE_PAGE = "A 3D file can only be analysed from the quote page."
# What a browser says of each file: nothing it knows, or, for a .3ds, that it is a picture.
FILES = {
    "blend": (b"BLENDER-v402RENDH" + bytes(range(256)), "application/octet-stream", "application/x-blender"),
    "fbx": (b"Kaydara FBX Binary  \x00\x1a\x00" + bytes(range(256)), "application/octet-stream", "application/vnd.autodesk.fbx"),
    "3ds": (THREE_DS, "image/x-3ds", "application/x-3ds"),
    "obj": (b"# made up\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", "text/plain", "model/obj"),
    "glb": (glb(booth_glb_document()), "application/octet-stream", "model/gltf-binary"),
    "zip": (full_package(), "application/x-zip-compressed", "application/zip"),
}


PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj "
       b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 9 9]>>endobj trailer<</Root 1 0 R>>\n%%EOF")
APP_JS = s.STATIC_DIR / "app.js"


def page_says(status, answer):
    """What today's page tells staff of a refused save: its own function on the server's own answer."""
    text = APP_JS.read_text(encoding="utf-8")
    # The page takes the server's sentence only from a 413 (quoteSessionSaveFailure).
    assert 'limit_message: result.status === 413 && typeof data.limit_message === "string" ? data.limit_message.trim() : ""' in text
    start = text.index("function quoteSessionDraftSynchronizationFailureMessage(")
    function = text[start:text.index("\n}\n", start) + 2]
    failure = {"status": status, "error_code": answer["error_code"], "limit_message": answer["limit_message"] if status == 413 else ""}
    script = f"""
const QUOTE_COMMERCIAL_REVIEW_REASONS = new Set(), quoteSaveConflict = {{ onlyOnThisPage: false }};
const pendingPricingReferenceSelectionChanged = () => false, safeQuoteSessionErrorReference = () => "";
const quoteSessionSaveFailureCode = (failure) => failure.error_code, withErrorCode = (message) => message;
{function}
console.log(quoteSessionDraftSynchronizationFailureMessage({json.dumps(failure)}));"""
    return subprocess.run(["node", "-e", script], capture_output=True, encoding="utf-8", check=True).stdout.strip()


class DatabaseContentsBackend(DatabaseBackend):
    """The database holds the files' contents itself."""

    label = "database contents"

    @contextlib.contextmanager
    def running(self):
        with super().running(), mock.patch.object(s, "configured_artifact_storage_mode", return_value="database"):
            yield self


def label(backend):
    return getattr(backend, "label", backend.name)


BACKENDS = (LocalBackend, DatabaseBackend, DatabaseContentsBackend)


def sent(key, content, browser_type, name, **changes):
    return {"session_file_key": key, "name": name, "type": browser_type, "size": len(content), "file_role": "reference",
            "data_url": f"data:{browser_type};base64,{base64.b64encode(content).decode()}", **changes}


def model(kind="glb", key="model-1", **changes):
    content, browser_type, _media = FILES[kind]
    return {**sent(key, content, browser_type, f"Booth design.{kind}"), **changes}


def named(kind="glb", key="model-1", **changes):
    """What a page sends of a 3D file the server holds: all it was told of it, without contents."""
    content, _browser_type, media = FILES[kind]
    return {"session_file_key": key, "name": f"Booth design.{kind}", "type": media, "size": len(content), "file_role": "reference",
            "held": True, **changes}


def picture(key="render-1", shade=128):
    return sent(key, png(shade=shade), "image/png", f"{key}.png")


def logo(shade=30):
    return sent("logo-1", png(shade=shade), "image/png", "logo.png", file_role="quote_company_logo")


class StaffDesignFilesTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        existing.own_request_counts(self)
        self.versions, self.payloads = {}, {}

    def each_storage(self, check, backends=BACKENDS):
        for backend_class in backends:
            with self.subTest(storage=label(backend_class)), backend_class(self).running() as backend:
                self.versions.clear(), self.payloads.clear()
                check(backend)

    def ask_save(self, backend, quote, files, **changes):
        s.RATE_LIMIT_BUCKETS.clear()
        if quote not in self.payloads:
            self.payloads[quote] = quote_lines.QuoteLineDecisionsTest.base_payload(self, backend, quote)
        body = {**copy.deepcopy(self.payloads[quote]), "expected_draft_version": self.versions.get(quote, ""), "draft_files": files, **changes}
        status, answer = backend.call("POST", SAVE, body)
        if status == 200:
            self.versions[quote] = answer["quote_session"]["draft_version"]
        return status, answer

    def save(self, backend, quote, files, **changes):
        status, answer = self.ask_save(backend, quote, files, **changes)
        self.assertEqual(status, 200, str(answer)[:600])
        return answer

    def open(self, backend, quote, later=False):
        s.RATE_LIMIT_BUCKETS.clear()
        status, answer = backend.call("GET", f"{SAVE}/{quote}", extra={"X-SQAG-Pictures": "later"} if later else None)
        self.assertEqual(status, 200, str(answer)[:600])
        return answer["quote_session"]

    @staticmethod
    def stored(backend, quote):
        """Every file the storage itself holds for the quote: key to (bytes, type), read past the app's own answers."""
        if backend.name == "local":
            path = backend.data_root / "quote-sessions" / quote / s.QUOTE_SESSION_DRAFT_FILES_FILENAME
            records = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        else:
            storage = backend.fixture.reopen()
            with storage.connection() as connection:
                row = connection.execute("select draft_files_json from sqag_quote_sessions where workspace_id = ? and session_id = ?",
                                         (storage.workspace_id, quote)).fetchone()
            records = json.loads(row["draft_files_json"]) if row else []
        files = {}
        for record in records:
            if record.get("data_url"):
                files[record["session_file_key"]] = base64.b64decode(record["data_url"].partition(",")[2]), record["type"]
            else:
                held = storage._read_object_file_artifact("uploaded_reference", quote, record["artifact_kind"])
                files[record["session_file_key"]] = held["content"], held["content_type"]
        return files

    def assert_refused(self, status, answer, message, code, wanted=None):
        self.assertEqual((answer.get("status"), answer.get("errors"), answer.get("limit_message"), answer.get("error_code")),
                         ("blocked", [message], message, code), str(answer)[:600])
        self.assertIn(status, (wanted,) if wanted else (400, 413, 415, 422))

    def assert_save_refused(self, backend, quote, files, message, code, **changes):
        """The save is refused with a sentence the page shows, and the quote and its files stay as they were."""
        before = self.stored(backend, quote), self.versions.get(quote) and backend.metadata(quote)
        self.assert_refused(*self.ask_save(backend, quote, files, **changes), message, code, wanted=413)
        self.assertEqual((self.stored(backend, quote), self.versions.get(quote) and backend.metadata(quote)), before)

    # ----- save, open, copy, delete

    def test_every_kind_is_saved_reopened_copied_and_deleted_byte_for_byte(self):
        def check(backend):
            for kind, (content, _browser_type, media) in FILES.items():
                with self.subTest(kind=kind):
                    quote, copied = f"quote-3d-{kind}", f"quote-3d-{kind}-copy"
                    self.save(backend, quote, [picture(), model(kind)])
                    self.assertEqual(self.stored(backend, quote), {"render-1": (png(), "image/png"), "model-1": (content, media)})
                    for later in (False, True):
                        files = self.open(backend, quote, later)["draft_files"]
                        self.assertEqual(files[1], named(kind), "no contents, and nothing of how it is stored")
                        self.assertEqual("data_url" in files[0], not later)
                    self.save(backend, copied, [picture(), named(kind)], copied_from_session_id=quote)
                    self.assertEqual(self.stored(backend, copied), self.stored(backend, quote))
                    s.RATE_LIMIT_BUCKETS.clear()
                    status, answer = backend.call("DELETE", f"{SAVE}/{quote}", body={})
                    self.assertEqual((status, answer.get("status")), (200, "deleted"), answer)
                    self.assertEqual(self.stored(backend, quote), {})
                    self.assertEqual(self.stored(backend, copied)["model-1"], (content, media), "the copy has its own")
                    self.save(backend, copied, [named(kind)])
                    self.assertEqual(self.stored(backend, copied), {"model-1": (content, media)})
        self.each_storage(check)

    def test_a_held_file_stays_when_a_picture_or_the_logo_changes_and_goes_when_the_list_leaves_it_out(self):
        def check(backend):
            quote = "quote-3d-kept"
            content, _browser_type, media = FILES["blend"]
            self.save(backend, quote, [picture(), model("blend"), logo()])
            for files in ([picture(), picture("render-2", 60), named("blend"), logo()], [picture("render-2", 60), named("blend"), logo()],
                          [picture("render-2", 60), named("blend"), logo(90)],
                          # What the page says of it counts for nothing: the server has its own record.
                          [named("blend", name="other.png", type="image/png", size=1), logo(90)]):
                self.save(backend, quote, files)
                self.assertEqual(self.stored(backend, quote)["model-1"], (content, media))
                self.assertEqual([file["session_file_key"] for file in self.open(backend, quote)["draft_files"]],
                                 [file["session_file_key"] for file in files])
                self.assertIn(named("blend"), self.open(backend, quote)["draft_files"])
            self.save(backend, quote, [logo(90)])
            self.assertEqual(set(self.stored(backend, quote)), {"logo-1"})
        self.each_storage(check)

    def test_a_3d_file_the_server_does_not_hold_under_that_key_is_refused_and_nothing_is_saved(self):
        def check(backend):
            missing = model_intake.IntakeRefused("staff_model_not_held").message
            self.save(backend, "quote-3d-own", [picture(), model()])
            self.save(backend, "quote-3d-other", [model("obj", "model-other")])
            for name, file in (("never saved", named(key="model-9")), ("another quote's", named("obj", "model-other")),
                               ("a picture's key", named(key="render-1")), ("no mark but its kind", named(key="model-9", held=None)),
                               ("no mark, only its name", {"session_file_key": "model-9", "name": "Booth.blend", "type": "", "file_role": "reference"}),
                               ("no key", named(key="")), ("contents of only spaces", named(key="model-9", data_url="  "))):
                with self.subTest(name):
                    self.assert_save_refused(backend, "quote-3d-own", [picture("render-3"), file], missing, "DESIGN_REQUIRED")
            self.assert_save_refused(backend, "quote-3d-new", [named()], missing, "DESIGN_REQUIRED", copied_from_session_id="quote-3d-other")
        self.each_storage(check)

    def test_a_picture_without_contents_means_what_it_meant(self):
        """Contract 5: only 3D files are new. A picture without contents is left out of the save, as before."""
        def check(backend):
            self.save(backend, "quote-3d-pictures", [picture(), picture("render-2")])
            contentless = {key: value for key, value in picture("render-2").items() if key != "data_url"}
            self.save(backend, "quote-3d-pictures", [picture(), contentless])
            self.assertEqual(set(self.stored(backend, "quote-3d-pictures")), {"render-1"})
        self.each_storage(check)

    def test_another_person_gets_the_file_only_from_a_quote_they_may_read(self):
        def check(backend):
            self.save(backend, "quote-3d-owner", [model()])
            owner = backend.fixture.auth
            for role, may_read in (("member", False), ("admin", True)):
                other = backend.fixture.fixture.platform_auth_session(backend.fixture.storage.workspace_id, role, f"platform-user-{role}")
                with self.subTest(role), mock.patch.object(backend.fixture, "auth", other):
                    status, answer = backend.call("GET", f"{SAVE}/quote-3d-owner")
                    self.assertEqual(status, 200 if may_read else 404)
                    if may_read:
                        self.assertTrue(answer["quote_session"]["view_only"])
                        self.assertEqual(answer["quote_session"]["draft_files"], [named()])
                    copied = f"quote-3d-copy-{role}"
                    status, answer = self.ask_save(backend, copied, [named()], copied_from_session_id="quote-3d-owner")
                    self.assertEqual(status == 200, may_read, answer)
                    if may_read:
                        self.assertEqual(self.stored(backend, copied), {"model-1": (FILES["glb"][0], FILES["glb"][2])})
                    else:
                        self.assertEqual(answer["error_code"], "DESIGN_REQUIRED")
            self.assertEqual(backend.fixture.auth, owner)
        self.each_storage(check, (DatabaseBackend, DatabaseContentsBackend))

    def test_stored_bytes_that_do_not_match_their_record_stop_the_save(self):
        def check(backend):
            self.save(backend, "quote-3d-damaged", [picture(), model("blend")])
            other_bytes = "data:application/x-blender;base64," + base64.b64encode(b"BLENDER other bytes").decode()
            damage = contextlib.nullcontext()
            if backend.name == "local":
                path = s.read_quote_session_draft_files_path("quote-3d-damaged")
                records = json.loads(path.read_text(encoding="utf-8"))
                records[1]["data_url"] = other_bytes
                path.write_text(json.dumps(records), encoding="utf-8")
            elif label(backend) == "database":
                damage = mock.patch.object(backend.fixture.backend, "retrieve_artifact", side_effect=s.ObjectStorageContractError("made up"))
            else:
                with backend.fixture.reopen().connection() as connection:
                    text = connection.execute("select draft_files_json from sqag_quote_sessions where session_id = 'quote-3d-damaged'").fetchone()[0]
                    records = json.loads(text)
                    records[1]["data_url"] = other_bytes
                    connection.execute("update sqag_quote_sessions set draft_files_json = ? where session_id = 'quote-3d-damaged'", (json.dumps(records),))
                    connection.commit()
            before = backend.metadata("quote-3d-damaged")
            with damage:
                status, answer = self.ask_save(backend, "quote-3d-damaged", [named("blend")])
            self.assertEqual((status, answer["error_code"]), (503, "CAPACITY_UNAVAILABLE"), answer)
            self.assertEqual(backend.metadata("quote-3d-damaged"), before)
            self.assertEqual(set(self.stored(backend, "quote-3d-damaged")), {"render-1", "model-1"})
        self.each_storage(check)

    def test_a_long_name_keeps_its_ending(self):
        def check(backend):
            self.save(backend, "quote-3d-long", [model("blend", name="b" * 300 + ".BLEND")])
            for _again in range(2):
                (file,) = self.open(backend, "quote-3d-long")["draft_files"]
                self.assertEqual((len(file["name"]), file["name"][-7:], file["type"]), (180, "b.BLEND", FILES["blend"][2]))
                self.save(backend, "quote-3d-long", [file])
        self.each_storage(check)

    def test_retention_deletes_the_file_with_its_quote(self):
        with DatabaseBackend(self).running() as backend:
            self.save(backend, "quote-3d-old", [model("fbx")])
            objects = lambda: [key for key in backend.fixture.backend._objects if "quote-3d-old" in str(key)]
            self.assertEqual(len(objects()), 1)
            storage = backend.fixture.reopen()
            storage.role = "admin"
            self.assertTrue(storage.delete_quote_session_for_retention("quote-3d-old"))
            self.assertEqual((self.stored(backend, "quote-3d-old"), objects()), ({}, []))

    # ----- refusals

    def test_a_file_the_server_will_not_keep_is_refused_in_a_small_and_a_large_save(self):
        text_fbx = sent("model-1", b"; FBX 7.4.0 project file\n", "application/octet-stream", "Booth.fbx")
        cases = (
            ("an .stl", [sent("model-1", b"solid made-up\n", "model/stl", "Booth.stl")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("a .gltf", [sent("model-1", b'{"asset": {"version": "2.0"}}', "model/gltf+json", "Booth.gltf")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("a text .fbx", [text_fbx], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("a Word file", [sent("model-1", FILES["zip"][0], "application/octet-stream", "Booth.docx")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("a .3ds that is none", [sent("model-1", b"made up", "image/x-3ds", "Booth.3ds")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("a .blend named .obj", [model("blend", name="Booth.obj")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            # The browser's label says 3D and nothing else does.
            ("a picture called a .glb", [sent("model-1", png(), "model/gltf-binary", "render.glb")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("an .stl called an .obj", [sent("model-1", b"solid made-up\n facet normal 0 0 0\n", "model/obj", "Booth.stl")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("text called a .zip", [sent("model-1", b"plain words\n", "application/zip", "notes.txt")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("a program called a .blend", [sent("model-1", b"MZ\x90\x00" + bytes(200), "application/x-blender", "tool.exe")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("an address without a comma", [{**sent("model-1", b"", "model/obj", "Booth"), "data_url": "data:model/obj;base64"}], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("an empty file", [model("blend", data_url="data:application/octet-stream;base64,")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ("two 3D files", [model(), model("obj", "model-2")], ONLY_ONE, "UPLOAD_LIMIT_EXCEEDED"),
            ("one kept and a new one", [named(key="model-0"), model("obj", "model-2")], ONLY_ONE, "UPLOAD_LIMIT_EXCEEDED"),
        )

        def check(backend):
            quote = "quote-3d-refused"
            self.save(backend, quote, [picture(), model(key="model-0")])
            for limit in (s.MAX_REQUEST_BYTES, 64):
                for name, files, message, code in cases:
                    with self.subTest(name, request="small" if limit > 64 else "large"), mock.patch.object(s, "MAX_REQUEST_BYTES", limit):
                        self.assert_save_refused(backend, quote, files, message, code)
        self.each_storage(check, (LocalBackend, DatabaseBackend))

    def test_a_pdf_or_picture_under_another_label_is_kept_as_what_it_is(self):
        """A browser gives some PDFs no type, and the page takes them by their name; main left them out without a word."""
        pdf, side = PDF.replace(b"trailer", b"%" + b"x" * 150_000 + b"\ntrailer"), png(shade=9).ljust(150_000, b"x")

        def check(backend):
            for limit in (s.MAX_REQUEST_BYTES, 100_000):
                for label_given in ("application/octet-stream", "application/x-pdf", "model/gltf-binary"):
                    with self.subTest(label_given, limit=limit), mock.patch.object(s, "MAX_REQUEST_BYTES", limit):
                        self.save(backend, "quote-3d-pdf", [picture(), sent("pdf-1", pdf, label_given, "Booth.pdf"),
                                                            sent("render-2", side, label_given, "side.png")])
                        self.assertEqual({key: (content, kind) for key, (content, kind) in self.stored(backend, "quote-3d-pdf").items() if key != "render-1"},
                                         {"pdf-1": (pdf, "application/pdf"), "render-2": (side, "image/png")})
                        opened = {file["session_file_key"]: file for file in self.open(backend, "quote-3d-pdf")["draft_files"]}
                        self.assertTrue(opened["pdf-1"]["data_url"].startswith("data:application/pdf;base64,"))
                        self.assertEqual(opened["pdf-1"]["type"], "application/pdf")
        self.each_storage(check)

    def test_the_page_shows_a_true_sentence_for_a_refused_file(self):
        damaged = ("We could not read Booth.pdf. It is damaged or needs a password. Save it again as a PDF without a password, or as pictures, "
                   "and upload it again.")
        cases = (
            ([sent("pdf-1", b"no PDF at all", "application/octet-stream", "Booth.pdf")], damaged, "FILE_UNREADABLE"),
            ([sent("model-1", b"solid made-up\n", "model/stl", "Booth.stl")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
            ([named(key="model-9")], model_intake.IntakeRefused("staff_model_not_held").message, "DESIGN_REQUIRED"),
            ([model("blend", data_url="data:application/octet-stream;base64," + base64.b64encode(FILES["blend"][0].ljust(70_000, b"x")).decode() + "!")],
             model_intake.IntakeRefused("model_unreadable").message, "FILE_UNREADABLE"),
            ([model(), model("obj", "model-2")], ONLY_ONE, "UPLOAD_LIMIT_EXCEEDED"))

        def check(backend):
            self.save(backend, "quote-3d-told", [picture()])
            for files, message, code in cases:
                with self.subTest(code=code, message=message):
                    status, answer = self.ask_save(backend, "quote-3d-told", files)
                    self.assert_refused(status, answer, message, code)
                    self.assertEqual(page_says(status, answer), f"Quote could not be saved. {message}")
        self.each_storage(check, (LocalBackend,))

    def test_the_size_of_the_file_and_of_all_files_together_is_checked(self):
        content = FILES["blend"][0]
        small = {kind: dataclasses.replace(entry, max_bytes=len(content) - 1) for kind, entry in model_intake.STAFF_DESIGN_FORMATS.items()}

        def check(backend):
            self.save(backend, "quote-3d-size", [picture(), model("blend")])
            for limit in (s.MAX_REQUEST_BYTES, 64):
                with self.subTest(request="small" if limit > 64 else "large"), mock.patch.object(s, "MAX_REQUEST_BYTES", limit):
                    with mock.patch.object(model_intake, "STAFF_DESIGN_FORMATS", small):
                        self.assert_save_refused(backend, "quote-3d-size", [model("blend")], TOO_LARGE, "UPLOAD_LIMIT_EXCEEDED")
                    with mock.patch.object(s, "MAX_DRAFT_SOURCE_BYTES", len(content) + len(png()) - 1):
                        self.assert_save_refused(backend, "quote-3d-size", [picture(), model("blend")],
                                                 s.draft_limit_message("source_byte_limit"), "UPLOAD_LIMIT_EXCEEDED")
            # A file named by its key counts as much as one that was sent.
            with mock.patch.object(s, "MAX_DRAFT_SOURCE_BYTES", len(content) + len(png()) - 1):
                self.assert_save_refused(backend, "quote-3d-size", [picture(), named("blend")],
                                         s.draft_limit_message("source_byte_limit"), "UPLOAD_LIMIT_EXCEEDED")
            # A list the server would cut before it reached the 3D file, or save without it, is refused too.
            unsent = [{"session_file_key": f"none-{number}", "name": "x.png", "type": "image/png"} for number in range(s.MAX_DRAFT_FILES)]
            self.assert_save_refused(backend, "quote-3d-size", [*unsent, named("blend")],
                                     f"Please upload no more than {s.MAX_REFERENCE_IMAGES} reference files.", "UPLOAD_LIMIT_EXCEEDED")
            for files in ([picture("model-1"), named("blend")], [picture(), model("blend", session_file_key="")]):
                self.assert_save_refused(backend, "quote-3d-size", files, model_intake.IntakeRefused("staff_model_not_held").message, "DESIGN_REQUIRED")
            many = [picture(f"render-{number}", 10 + number) for number in range(s.MAX_REFERENCE_IMAGES)]
            self.assert_save_refused(backend, "quote-3d-size", [*many, named("blend")],
                                     f"Please upload no more than {s.MAX_REFERENCE_IMAGES} reference files.", "UPLOAD_LIMIT_EXCEEDED")
        self.each_storage(check, (LocalBackend, DatabaseBackend))

    def test_contents_that_cannot_be_decoded_are_refused(self):
        head = "data:application/octet-stream;base64," + base64.b64encode(FILES["blend"][0].ljust(70_000, b"x")).decode()

        def check(backend):
            self.save(backend, "quote-3d-broken", [picture()])
            self.assert_save_refused(backend, "quote-3d-broken", [model("blend", data_url=head + "!")],
                                     model_intake.IntakeRefused("model_unreadable").message, "FILE_UNREADABLE")
        self.each_storage(check, (LocalBackend, DatabaseBackend))

    def test_a_large_save_with_a_3d_file_is_taken(self):
        content = FILES["blend"][0].ljust(200_000, b"x")

        def check(backend):
            with mock.patch.object(s, "MAX_REQUEST_BYTES", 100_000):
                self.save(backend, "quote-3d-large", [picture(), sent("model-1", content, "application/octet-stream", "Booth.blend")])
            self.assertEqual(self.stored(backend, "quote-3d-large")["model-1"], (content, FILES["blend"][2]))
        self.each_storage(check, (LocalBackend, DatabaseBackend))

    def test_the_staff_kinds_are_one_table_and_none_is_a_picture(self):
        table = model_intake.STAFF_DESIGN_FORMATS
        self.assertEqual({kind: entry.media_type for kind, entry in table.items()}, {kind: media for kind, (_c, _b, media) in FILES.items()})
        self.assertEqual({entry.ending for entry in table.values()}, {f".{kind}" for kind in FILES})
        self.assertEqual({entry.max_bytes for entry in table.values()}, {128 * 1024 * 1024})
        self.assertEqual([entry.media_type for entry in table.values() if entry.media_type.startswith("image/")], [])


class DataUrlStepsTest(unittest.TestCase):
    """A 3D file can be 128 MiB: it is decoded and encoded in steps, with the same result as whole."""

    def test_steps_read_and_refuse_what_one_decode_does(self):
        def answer(read, url):
            try:
                return read(url)
            except ValueError:
                return "refused"
        numbers, refused = random.Random(447), 0
        with mock.patch.object(s, "DATA_URL_STEP_BYTES", 6):
            for _ in range(20_000):
                raw = numbers.randbytes(numbers.randrange(26))
                url = f"data:x/y;base64,{base64.b64encode(raw).decode()}"
                self.assertEqual(s.data_url_of("x/y", raw), url)
                for _ in range(numbers.randrange(3)):
                    place = numbers.randrange(16, len(url) + 1)
                    url = url[:place] + numbers.choice(("", "=", "A", "\n", ",", "\u00e9")) + url[place + numbers.randrange(2):]
                whole = answer(lambda text: base64.b64decode(text.partition(",")[2], validate=True), url)
                refused += whole == "refused"
                self.assertEqual(answer(s.data_url_bytes, url), whole, url)
        self.assertGreater(refused, 2_000)

    def test_reading_a_file_needs_no_second_copy_of_its_text(self):
        content = b"BLENDER".ljust(12 * 1024 * 1024, b"x")
        file = {"session_file_key": "m", "name": "Booth.blend", "data_url": s.data_url_of("application/octet-stream", content)}
        tracemalloc.start()
        try:
            record = s.quote_session_draft_file_record(file)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual((record["size"], record["type"]), (len(content), "application/x-blender"))
        self.assertLess(peak, len(content) * 1.5)


class QuoteWithDesign(unittest.TestCase):
    """A saved quote with one .blend, and the jobs its page asks for."""

    def setUp(self):
        from tests.test_one_price_list_per_step import LongQuote
        from tests.test_request_work_budget import publication_fixture

        existing.own_request_counts(self)
        self.fixture = publication_fixture(None)
        self.enterContext(self.fixture.case("memory"))
        self.quote = LongQuote(self.fixture, 2)
        self.save_files([model("blend"), logo()])
        self.handed, self.worker = [], s.run_job_worker
        self.enterContext(mock.patch.object(s, "run_job_worker", lambda *args: self.handed.append(args)))
        self.claims = self.enterContext(mock.patch.object(s, "claim_quote_spend", wraps=s.claim_quote_spend))
        self.number = 0

    def save_files(self, files):
        answer = self.quote.call("POST", SAVE, {**copy.deepcopy(self.quote.saved), "draft_files": files, "expected_draft_version": self.quote.version})
        self.quote.keep(answer["quote_session"])

    def body(self, images, **changes):
        section = self.quote.draft["quoteBasisSections"][0]
        return self.quote.request(
            **changes, images=images, basis_chat={"question": "Make it larger", "field": section["id"], "line_index": 0, "line": section["lines"][0]["text"]},
            company={**self.quote.draft["quoteDetails"].get("company", {}), "logo_data_url": logo()["data_url"]})

    def start(self, kind, images, **changes):
        self.number += 1
        self.handed.clear(), self.claims.reset_mock()
        status, answer = self.quote.ask("POST", JOBS, {"type": kind, "job_id": f"job-staff-3d-{self.number:04d}", "payload": self.body(images, **changes)})
        deadline = time.monotonic() + 10
        while status == 202 and not self.handed and time.monotonic() < deadline:
            time.sleep(0.01)
        return status, answer, self.handed[0][2] if self.handed else None

    def assert_refused(self, answer, message, code):
        self.assertEqual((answer.get("status"), answer.get("errors"), answer.get("limit_message"), answer.get("error_code")),
                         ("blocked", [message], message, code), str(answer)[:600])

    def runs(self):
        with self.fixture.storage.connection() as connection:
            return connection.execute("select count(*) as n from sqag_generation_runs").fetchone()["n"]

    def assert_job_refused(self, kind, images, message, code):
        runs = self.runs()
        status, answer, handed = self.start(kind, images)
        self.assertEqual(status, 400, answer)
        self.assert_refused(answer, message, code)
        self.assertEqual((handed, self.claims.call_count, self.runs()), (None, 0, runs), "no job, no AI money, no run record")


class StaffDesignJobsTest(QuoteWithDesign):
    """What starts with a quote that holds a 3D file."""

    def test_an_excel_of_a_quote_with_only_a_3d_file_notes_it_without_its_name_or_bytes(self):
        content = FILES["blend"][0]
        facts = {"role": "design_model", "content_type": FILES["blend"][2], "size_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        for how, images in (("named", [named("blend")]), ("sent", [model("blend")]), ("beside a picture", [picture(), named("blend")])):
            with self.subTest(how):
                status, answer, payload = self.start("generate", images)
                self.assertEqual(status, 202, answer)
                self.assertNotIn(base64.b64encode(content).decode(), json.dumps(payload, default=str), "no contents wait with the job")
                job = self.handed[0][1]
                self.fixture.outputs[job] = (b"PK-synthetic-workbook", None)
                folders = []
                real_save = s.save_uploaded_images

                def noted(entries, folder):
                    saved = real_save(entries, folder)
                    folders.extend(path.read_bytes() for path in (folder / "uploads").iterdir())
                    return saved
                with mock.patch.object(s, "save_uploaded_images", side_effect=noted):
                    s.finish_generate_job(job, payload, self.handed[0][4])
                self.assertEqual(s.get_job(job, self.fixture.auth)["status"], "completed")
                self.assertNotIn(content, folders)
                with self.fixture.storage.connection() as connection:
                    text = connection.execute(
                        "select evidence_json from sqag_generation_evidence e join sqag_generation_runs r on r.run_id = e.run_id "
                        "where r.job_id = ? and evidence_type = 'generation_manifest'", (job,)).fetchone()["evidence_json"]
                self.assertEqual([item for item in json.loads(text)["inputs"] if item["role"] == "design_model"], [facts])
                self.assertNotIn("Booth design", text)
                self.quote.keep(self.quote.call("GET", f"{SAVE}/{self.quote.session}")["quote_session"])
        blocked = s.pre_generator_terminal_manifest("job-x", {"images": [model("blend")]}, terminal_status="blocked", error_category="x")
        self.assertEqual([{key: item.get(key) for key in facts} for item in blocked["inputs"]], [facts])

    def test_the_direct_generation_notes_the_3d_file_or_refuses_it(self):
        content = FILES["blend"][0]
        with mock.patch.object(s, "run_quote_job", return_value={"status": "blocked", "errors": ["made up"]}) as run:
            for images in ([named("blend")], [model("blend")]):
                self.quote.ask("POST", "/api/generate", self.body(images))
                (design,) = s.design_entries(run.call_args.args[0])
                self.assertEqual(s.stored_picture(design), s.StoredPicture(len(content), hashlib.sha256(content).hexdigest()))
            run.reset_mock()
            status, answer = self.quote.ask("POST", "/api/generate", self.body([named(key="model-9")]))
            self.assertEqual((status, run.call_count), (400, 0))
            self.assert_refused(answer, model_intake.IntakeRefused("staff_model_not_held").message, "DESIGN_REQUIRED")

    def test_a_re_starts_without_a_picture_and_holds_no_contents(self):
        for images in ([named("blend")], [model("blend")]):
            status, answer, payload = self.start("basis_chat", images)
            self.assertEqual((status, self.claims.call_count), (202, 1), answer)
            self.assertNotIn(base64.b64encode(FILES["blend"][0]).decode(), json.dumps(payload, default=str))

    def test_a_file_that_cannot_be_used_stops_the_start_with_its_sentence(self):
        missing = model_intake.IntakeRefused("staff_model_not_held").message
        for kind in ("draft", "generate"):
            for name, images, message, code in (
                    ("an .stl", [picture(), sent("model-1", b"solid made-up\n", "model/stl", "Booth.stl")], UNSUPPORTED, "UNSUPPORTED_MEDIA"),
                    ("two", [model("blend"), model("obj", "model-2")], ONLY_ONE, "UPLOAD_LIMIT_EXCEEDED")):
                with self.subTest(name, kind=kind):
                    self.assert_job_refused(kind, images, message, code)
        for kind in ("generate", "generate_pdf", "basis_chat"):
            with self.subTest("two, one by its key and called a picture", kind=kind):
                self.assert_job_refused(kind, [model("obj", "model-2"), named("blend", name="render.png", type="image/png", held=None)],
                                        ONLY_ONE, "UPLOAD_LIMIT_EXCEEDED")
        with self.subTest("not held"):
            self.assert_job_refused("generate", [picture(), named(key="model-9")], missing, "DESIGN_REQUIRED")
        with self.subTest("one of nine"):
            status, answer, handed = self.start("generate", [*(picture(f"render-{number}") for number in range(8)), named("blend")])
            self.assertEqual((status, answer["errors"], answer["error_code"], handed),
                             (400, ["Please upload no more than 8 reference files."], "UPLOAD_LIMIT_EXCEEDED", None))

    def test_the_direct_analysis_refuses_a_3d_file_before_it_asks_for_pictures(self):
        for limit in (s.MAX_REQUEST_BYTES, 64):
            for images in ([model("blend")], [named("blend")], [picture(), model("glb")]):
                with self.subTest(limit=limit, images=len(images)), mock.patch.object(s, "MAX_REQUEST_BYTES", limit):
                    status, answer = self.quote.ask("POST", DRAFT, self.body(images))
                    self.assertEqual(status, 415, answer)
                    self.assert_refused(answer, ONLY_FROM_THE_PAGE, "UNSUPPORTED_MEDIA")
                    self.assertEqual(self.claims.call_count, 0)

    def test_the_direct_routes_say_so_when_they_would_leave_a_file_out(self):
        """Before: both went on with the picture alone, and the analysis had claimed AI money."""
        files = {"an .stl": sent("model-1", b"solid made-up\n", "model/stl", "Booth.stl"), "a .blend named .fbx": model("blend", name="Booth.fbx")}
        with mock.patch.object(s, "run_quote_job", return_value={"status": "blocked", "errors": ["made up"]}) as run:
            for route in (DRAFT, "/api/generate"):
                for limit in (s.MAX_REQUEST_BYTES, 64) if route == DRAFT else (s.MAX_REQUEST_BYTES,):
                    for name, file in files.items():
                        with self.subTest(name, route=route, limit=limit), mock.patch.object(s, "MAX_REQUEST_BYTES", limit):
                            status, answer = self.quote.ask("POST", route, self.body([picture(), file]))
                            self.assert_refused(answer, UNSUPPORTED, "UNSUPPORTED_MEDIA")
                            self.assertEqual((status, self.claims.call_count, run.call_count), (413, 0, 0))

    def test_a_pdf_without_a_type_reaches_the_analysis_as_a_pdf(self):
        status, answer, payload = self.start("draft", [sent("pdf-1", PDF, "application/octet-stream", "Booth.pdf")])
        self.assertEqual(status, 202, answer)
        (file,) = s.image_entries(payload)
        self.assertEqual((file["type"], file["data_url"]), ("application/pdf", s.data_url_of("application/pdf", PDF)))

    def test_a_file_named_by_its_key_is_what_the_quote_recorded_not_what_the_page_calls_it(self):
        """Before (row 65): a PDF a browser gave no type, saved and named by its key, was left out or read as "images missing"."""
        unlabelled = {"session_file_key": "pdf-1", "name": "Booth.pdf", "type": "application/octet-stream", "size": len(PDF)}
        self.save_files([sent("pdf-1", PDF, "application/octet-stream", "Booth.pdf"), picture(), logo()])
        for images in ([unlabelled], [picture(), unlabelled], [{**unlabelled, "name": "Booth", "type": ""}]):
            with self.subTest(images=len(images), name=images[-1]["name"]):
                status, answer, payload = self.start("draft", images)
                self.assertEqual(status, 202, answer)
                self.assertEqual([(file["type"], file["data_url"]) for file in s.image_entries(payload)][-1],
                                 ("application/pdf", s.data_url_of("application/pdf", PDF)))
                self.assertEqual(len(s.image_entries(payload)), len(images))
                status, answer, payload = self.start("generate", images)
                self.assertEqual(status, 202, answer)
                self.assertEqual(s.stored_picture(payload["images"][-1]), s.StoredPicture(len(PDF), hashlib.sha256(PDF).hexdigest()))
                status, answer, payload = self.start("basis_chat", images)
                self.assertEqual(status, 202, answer)
        for kind in ("draft", "generate"):  # never left out without a word: the page asks again, with the contents
            status, answer, handed = self.start(kind, [picture(), {**unlabelled, "session_file_key": "pdf-9"}])
            self.assertEqual((status, answer.get("reason_code"), handed), (400, "stored_files_missing", None), answer)
        with mock.patch.object(s, "run_quote_job", return_value={"status": "blocked", "errors": ["made up"]}) as run:
            self.quote.ask("POST", "/api/generate", self.body([unlabelled]))
            self.assertEqual([file["type"] for file in s.image_entries(run.call_args.args[0])], ["application/pdf"])
        with mock.patch.object(s, "draft_quote_basis", return_value={"status": "drafted"}) as draft:
            self.quote.ask("POST", DRAFT, self.body([unlabelled]))
            self.assertEqual([file["type"] for file in s.image_entries(draft.call_args.args[0])], ["application/pdf"])

    def test_a_save_decodes_its_files_before_it_locks_the_quote(self):
        """Before (row 64): a large file was decoded and hashed again inside the save's transaction, for seconds."""
        done, decode = [], s.decode_reference_data_url_bytes
        begin = s.DatabaseSqagStorage._begin_object_lifecycle_transactions
        with (mock.patch.object(s, "decode_reference_data_url_bytes", side_effect=lambda *a, **k: done.append("decode") or decode(*a, **k)),
              mock.patch.object(s.DatabaseSqagStorage, "_begin_object_lifecycle_transactions", autospec=True,
                                side_effect=lambda *a, **k: done.append("lock") or begin(*a, **k))):
            self.save_files([model("obj"), picture(), logo()])
        self.assertEqual((done.count("lock"), done[-1]), (1, "lock"))
        self.assertGreaterEqual(done.count("decode"), 3)

    def test_a_re_that_only_names_its_files_starts_with_them_as_they_came(self):
        """The page's own form of a Re: name and type, no key and no contents. Nothing of the 3D file waits with the job."""
        design = {"name": "Booth design.blend", "type": FILES["blend"][2]}
        for images in ([{"name": "render-1.png", "type": "image/png"}, design], [{"name": "Booth.pdf", "type": "application/pdf"}, design]):
            with self.subTest(first=images[0]["name"]):
                status, answer, payload = self.start("basis_chat", images)
                self.assertEqual((status, payload and payload["images"]), (202, images), answer)

    def test_the_direct_analysis_goes_by_the_record_too(self):
        status, answer = self.quote.ask("POST", DRAFT, self.body([picture(), named("blend", name="render.png", type="image/png", held=None)]))
        self.assertEqual((status, self.claims.call_count), (400, 0))
        self.assert_refused(answer, ONLY_FROM_THE_PAGE, "UNSUPPORTED_MEDIA")

    def test_a_pdf_without_a_type_that_begins_with_a_line_break_is_a_pdf(self):
        """Before: refused as damaged, while the same file with its type was read."""
        content = b"\r\n" + PDF
        status, answer, payload = self.start("draft", [sent("pdf-1", content, "application/octet-stream", "Booth.pdf")])
        self.assertEqual(status, 202, answer)
        self.assertEqual(payload["images"][0]["data_url"], s.data_url_of("application/pdf", content))
        self.assertEqual(s.validate_draft_references(payload), payload["images"])

    def test_saving_a_finished_quote_with_nothing_changed_keeps_its_excel(self):
        """The page lists the 3D file by its key; the same list is no change (#250)."""
        status, answer, payload = self.start("generate", [named("blend")])
        self.assertEqual(status, 202, answer)
        job = self.handed[0][1]
        self.fixture.outputs[job] = (b"PK-synthetic-workbook", None)
        s.finish_generate_job(job, payload, self.handed[0][4])
        opened = self.quote.call("GET", f"{SAVE}/{self.quote.session}")["quote_session"]
        self.assertTrue(opened["exports"]["xlsx"]["verified"], opened["exports"])
        body = {**copy.deepcopy(self.quote.saved), "draft_state": opened["draft_state"], "draft_files": [named("blend"), logo()],
                "expected_draft_version": opened["draft_version"]}
        self.assertEqual(self.quote.call("POST", SAVE, body)["quote_session"]["draft_version"], opened["draft_version"])
        self.assertTrue(self.quote.call("GET", f"{SAVE}/{self.quote.session}")["quote_session"]["exports"]["xlsx"]["verified"])


def drawn(shade):
    """A picture as the 3D converter makes one."""
    made = io.BytesIO()
    Image.new("RGB", (64, 48), (shade, shade, shade)).save(made, "JPEG")
    return made.getvalue()


VIEWS = {name: drawn(20 + 40 * number) for number, name in enumerate(design_converter.VIEW_NAMES)}


def converted(kind="blend", **changes):
    return conversions.answer(kind, **{"views": [{"name": name, "mime": "image/jpeg", "data": conversions.b64(data)}
                                                 for name, data in VIEWS.items()], **changes})


class Helper(conversions.Transport):
    """The network to the 3D converter: answers for any kind, and runs `during` while it has the file."""

    during = staticmethod(lambda: None)

    def __call__(self, url, key, kind, data, *, timeout):
        self.calls.append((kind, hashlib.sha256(data).hexdigest()))
        self.during()
        if self.error is not None:
            raise self.error
        return self.status, converted(kind) if self.body is None else self.body


def line(line_id, quantity, unit, *parts, **changes):
    return {"id": line_id, "tag": "Confirm", "text": f"Made-up {line_id}", "quantity": quantity, "unit": unit, "confidence_pct": 80,
            "quantity_estimated": False, "model_part_ids": list(parts) or None, **changes}


def reply(*lines, **changes):
    return {"project": {"booth_width": 6, "booth_depth": 6}, "line_items": [],
            "quote_basis_sections": [{"id": "structure", "title": "Structure", "lines": list(lines) or [line("fascia", 1, "nos")]}], **changes}


SIGN = "reading_3d_file"


class StaffDesignReadingTest(QuoteWithDesign):
    """The analysis of a quote that holds a 3D file, from the page's request to the job's answer."""

    maxDiff = None

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(s.os.environ, {"OPENROUTER_API_KEY": "synthetic-key", **existing.SYNTHETIC_DRAFT_CONFIG}))
        self.set_up_helper(Helper())
        self.log = self.enterContext(mock.patch.object(s, "write_local_log", wraps=s.write_local_log))

    def set_up_helper(self, transport, **options):
        self.helper = transport
        converter = design_converter.NoConverter() if transport is None else conversions.helper(transport)
        self.enterContext(mock.patch.object(s, "MODEL_READINGS", ModelReadings(converter, **options)))

    def job(self):
        return self.quote.call("GET", f"{JOBS}/{self.handed[0][1]}")

    def analyse(self, images, draft=None, **changes):
        """(the finished job as its page reads it, what the AI was sent)"""
        status, answer, _payload = self.start("draft", images, **changes)
        self.assertEqual(status, 202, str(answer)[:600])
        self.assertNotIn("stage", answer)
        return self.work(draft)

    def work(self, draft=None):
        self.log.reset_mock()
        ai = SentToTheAi(draft or reply())
        with mock.patch.object(s.urllib.request, "urlopen", side_effect=ai):
            self.worker(*self.handed[0])
        job = self.job()
        self.assertNotIn("stage", job, "the sign is gone with the reading, also a failed one")
        return job, ai

    def drafted(self, images, draft=None, **changes):
        job, ai = self.analyse(images, draft, **changes)
        self.assertEqual((job["status"], len(ai.bodies)), ("completed", 1), str(job)[:900])
        return job["result"], ai

    def read_log(self):
        """The one event of this analysis's reading, as it was handed to the log."""
        (event,) = [call.args[1] for call in self.log.call_args_list if call.args[0] == "design_file_read"]
        self.assertIs(type(event.pop("seconds")), float)
        return event

    @staticmethod
    def facts(ai):
        prompt = json.loads(ai.bodies[0])["input"][0]["content"][0]["text"]
        return json.JSONDecoder().raw_decode(prompt.split("Quote context JSON: ", 1)[1])[0]["project"].get("design_model_facts")

    @staticmethod
    def pictures(ai):
        """How red each reference picture is that the AI was sent, in order."""
        found = []
        for part in json.loads(ai.bodies[0])["input"][0]["content"]:
            if part["type"] == "input_image":
                with Image.open(io.BytesIO(base64.b64decode(part["image_url"].partition(",")[2]))) as image:
                    found.append(image.convert("RGB").getpixel((5, 5))[0])
        return found

    # ----- the file is read

    def test_an_analysis_reads_the_quotes_3d_file(self):
        """Before: refused with "3D files cannot be analysed yet"."""
        seen = []
        self.helper.during = lambda: seen.append(self.job().get("stage"))
        result, ai = self.drafted([picture(shade=250), named("blend")], reply(
            line("floor", 36, "sqm", "P1"), line("wall", 6, "m run", "P2"), line("counter", 1, "nos", "P3"), line("shelf", 2, "nos")))
        self.assertEqual(self.helper.calls, [("blend", hashlib.sha256(FILES["blend"][0]).hexdigest())])
        self.assertEqual(seen, [SIGN])
        facts = self.facts(ai)
        self.assertEqual((facts["sizes_trusted"], facts["booth"]["width"], facts["booth"]["depth"], len(facts["parts"])), (True, 6, 6, 4))
        shades = self.pictures(ai)
        self.assertEqual(len(shades), 5)
        self.assertGreater(shades[0], 240, "the pictures staff added come first")
        for shade, wanted in zip(shades[1:], (20, 60, 100, 140)):
            self.assertAlmostEqual(shade, wanted, delta=3)
        self.assertEqual(result["design_model"], {
            "sizes_used": True, "booth": {"width": 6, "depth": 6}, "notes": [],
            "lines": [
                {"line_id": "floor", "parts": "all", "basis": "size", "unit": "sqm", "measured": [36]},
                {"line_id": "wall", "parts": "all", "basis": "size", "unit": "m run", "measured": [0.1, 3, 6]},
                {"line_id": "counter", "parts": "all", "basis": "count", "unit": "nos", "measured": [1]}],
            "parts_without_line": {"total": 1, "parts": [{"type": "product_plinth", "label": None}]}})
        self.assertIn("design_model_checks", result)
        self.assertEqual(self.read_log(), {"kind": "blend", "how": "converted"})

    def test_a_booth_the_file_measures_is_never_said_to_be_missing(self):
        """6 x 6 m is also the app's own default: a booth of that size was called "no clear dimensions found" and lost the file's
        words, and a quote left on the default did not say that the file measures another size (PR 861 G2 M1)."""
        missing = "Booth size defaults to 6m x 6m because no clear dimensions were found"
        wider = {"glb": conversions.b64(glb(plan_document("y", [("comp__0__platform", (0, 0, 0), (10, 6, 0.1))]))),
                 "facts": {"units": {"known": True, "scale_to_metres": 1.0}, "size": [10.0, 6.0, 0.1], "notes": []}}
        silent = {"booth_width": None, "booth_depth": None}
        cases = [
            # name, the 3D file, what the helper measures of it, the AI's own booth size, the quote's size and its source, is it missing,
            # the size the file is said to differ by
            ("the file's own", named("blend"), None, {"booth_width": 6, "booth_depth": 6}, ("6m x 6m", "analysis"), False, None),
            ("the AI gives none", named("blend"), None, silent, ("6m x 6m", "analysis"), False, None),
            ("another size than the file's", named("blend"), wider, silent, ("6m x 6m", "default"), False, "10 m x 6 m"),
            ("the AI's size is not the file's", named("blend"), None, {"booth_width": 9, "booth_depth": 6}, ("9m x 6m", "analysis"), False, "6 m x 6 m"),
            ("the file has no unit", named("blend"), {"facts": {"units": {"known": False}, "size": [6.0, 6.0, 3.0], "notes": []}}, silent, ("6m x 6m", "default"), True, None),
            ("pictures alone", None, None, {"booth_width": 6, "booth_depth": 6}, ("6m x 6m", "default"), True, None),
        ]
        for name, design, measured, said, size, is_missing, differs_from in cases:
            with self.subTest(name):
                self.set_up_helper(Helper(body=converted(**(measured or {}))))
                result, _ai = self.drafted([picture(), *([design] if design else [])], reply(line("floor", 36, "sqm", "P1"), project=said),
                                           project={"title": "Synthetic"})  # as the page sends a quote that has no size yet
                self.assertEqual((result["project"]["booth_size"], result["project"]["dimension_source"]), size)
                self.assertEqual((missing in json.dumps(result["quote_basis"]), missing in json.dumps(result["quote_basis_sections"])),
                                 (is_missing, is_missing))
                # The server's own note goes by the size the draft ends with, not by the AI's first answer (PR 861 G2 L4).
                self.assertEqual([check["text"] for check in result.get("design_model_checks", []) if "booth size" in check["text"]],
                                 [f"The Quote Basis booth size differs from the design model's {differs_from}."] if differs_from else [])

    def test_a_file_sent_with_the_request_is_read_and_its_text_never_waits(self):
        self.save_files([picture(), logo()])
        content = FILES["blend"][0]
        status, answer, payload = self.start("draft", [model("blend")])
        self.assertEqual(status, 202, answer)
        self.assertNotIn(base64.b64encode(content).decode(), repr(payload))
        self.assertNotIn(repr(content)[2:-1], repr(payload))
        (design,) = s.design_entries(payload)
        job, ai = self.work()
        self.assertEqual((job["status"], len(ai.bodies), len(self.helper.calls)), ("completed", 1, 1))
        self.assertEqual(design["_design_contents"].take(), b"", "the analysis that follows does not hold them")

    def test_the_contents_sent_with_the_request_are_let_go_before_the_ai_however_the_file_was_read(self):
        """Before: with a kept reading nobody took them, so up to 128 MiB waited for the AI's answer."""
        self.save_files([picture(), model("blend"), logo()])
        real, held = s.draft_quote_basis, []
        for how in ("converted", "kept", "refused"):
            with self.subTest(how):
                if how == "refused":  # before its contents are read: no place is free
                    self.set_up_helper(Helper(), places=0)
                self.assertEqual(self.start("draft", [picture(), model("blend")])[0], 202)
                contents = s.design_entries(self.handed[0][2])[0]["_design_contents"]
                self.assertEqual(len(contents._content), len(FILES["blend"][0]))
                held.clear()
                with mock.patch.object(s, "draft_quote_basis", side_effect=lambda payload, **given: held.append(len(contents._content)) or real(payload, **given)):
                    self.work()
                self.assertEqual((self.read_log()["how"], held, len(contents._content)), (how, [] if how == "refused" else [0], 0))

    def test_no_contents_of_a_named_file_wait_with_the_job(self):
        _status, _answer, payload = self.start("draft", [picture(), named("blend")])
        (design,) = s.design_entries(payload)
        self.assertEqual(set(design), {"name", "type", "size", "_stored_picture", "session_file_key"})

    def test_what_the_page_calls_the_file_does_not_matter(self):
        result, _ai = self.drafted([named("blend", name="render.png", type="image/png", held=None)])
        self.assertTrue(result["design_model"]["sizes_used"])

    def open_connections(self):
        """A list whose one number is how many database connections are open now."""
        opened, real = [0], s.sqlite_storage_connection

        @contextlib.contextmanager
        def counted(url):
            with real(url) as connection:
                opened[0] += 1
                try:
                    yield connection
                finally:
                    opened[0] -= 1
        self.enterContext(mock.patch.object(s, "sqlite_storage_connection", counted))
        return opened

    def test_no_database_connection_is_open_while_the_converter_works(self):
        opened, seen = self.open_connections(), []
        self.helper.during = lambda: seen.append(opened[0])
        self.drafted([named("blend")])
        self.assertEqual(seen, [0])

    def test_nothing_that_names_the_file_reaches_the_ai(self):
        _result, ai = self.drafted([named("blend")])
        for body in ai.bodies:
            for word in ("Booth design", ".blend", "design-front", hashlib.sha256(FILES["blend"][0]).hexdigest()):
                self.assertNotIn(word, body)
        self.save_files([model("zip"), logo()])
        result, ai = self.drafted([named("zip")])
        for word in ("Booth design", "hero.png", "top.png"):
            self.assertNotIn(word, ai.bodies[0])
        self.assertEqual((result["design_model"]["booth"], self.helper.calls[1:]), ({"width": 6, "depth": 6}, []))
        self.assertEqual(self.read_log(), {"kind": "zip", "how": "read"})

    def test_the_models_pictures_fit_in_with_the_pictures_staff_added(self):
        images = [picture(f"render-{number}", 250) for number in range(6)]
        result, ai = self.drafted([*images, named("blend")])
        self.assertEqual(len(self.pictures(ai)), 8)
        self.assertEqual(result["design_model"]["notes"], [
            {"code": "pictures_cut", "text": "2 design pictures were left out to stay within the picture limit."}])
        with mock.patch.object(s, "MAX_DRAFT_SOURCE_BYTES", len(png(shade=250)) + len(VIEWS["front"]) + 1):
            result, ai = self.drafted([images[0], named("blend")])
        self.assertEqual(len(self.pictures(ai)), 2)
        self.assertEqual(result["design_model"]["notes"][0]["text"], "3 design pictures were left out to stay within the picture limit.")

    def test_a_file_whose_sizes_are_not_known_gives_no_booth_and_no_measured_size(self):
        unknown = {"units": {"known": False}, "size": [6.0, 6.0, 3.0], "notes": ["objects_truncated"]}
        for kind in ("3ds", "obj", "glb"):
            with self.subTest(kind=kind):
                self.save_files([model(kind), logo()])
                self.helper.body = converted(kind, facts=unknown)
                result, ai = self.drafted([named(kind)], reply(line("floor", 36, "sqm", "P1"), line("counter", 3, "nos", "P3", "P4", "P9"),
                                                               line("ghost", 1, "nos", "P9"), line("lot", 1, "lot", "P2")))
                made = result["design_model"]
                self.assertEqual((made["sizes_used"], made["booth"]), (False, None))
                self.assertEqual(made["lines"], [
                    {"line_id": "floor", "parts": "all", "basis": "count", "unit": "sqm", "measured": []},
                    {"line_id": "counter", "parts": "some", "basis": "count", "unit": "nos", "measured": [2]},
                    {"line_id": "ghost", "parts": "none", "basis": "count", "unit": "nos", "measured": []},
                    {"line_id": "lot", "parts": "all", "basis": "count", "unit": "lot", "measured": []}])
                self.assertIn("objects_truncated", [note["code"] for note in made["notes"]])
                self.assertIn("up_unknown" if kind == "glb" else "units_unknown", [note["code"] for note in made["notes"]])
                self.assertIsNone(self.facts(ai)["booth"]["width"])

    def test_without_a_3d_file_the_answer_and_the_request_hold_nothing_of_one(self):
        forged = {"parts": [{"id": "P1", "type": "wall"}]}
        status, answer, payload = self.start("draft", [picture()], _design_evidence=forged)
        self.assertEqual(status, 202, answer)
        self.assertNotIn("_design_evidence", payload)
        job, ai = self.work()
        self.assertEqual({key for key in job["result"] if "design" in key}, set())
        self.assertIsNone(self.facts(ai))
        self.assertEqual([call for call in self.log.call_args_list if call.args[0] == "design_file_read"], [])

    # ----- a .glb

    def test_a_glb_alone_gets_its_pictures_from_the_converter_and_none_is_named_for_a_side(self):
        """The design tool also exports +Z up, and the converter reads +Y up: its "front" can be the booth's top."""
        for up in ("y", "z"):
            with self.subTest(up=up):
                content, seen = glb(booth_glb_document(up)), []
                self.helper.during = lambda: seen.append(self.job().get("stage"))
                self.save_files([model("glb", data_url=s.data_url_of("application/octet-stream", content), size=len(content)), logo()])
                handed = []
                with mock.patch.object(s, "draft_quote_basis", side_effect=lambda payload, **_: handed.append(payload) or {"status": "drafted"}):
                    self.analyse([named("glb")])
                (payload,) = handed
                self.assertEqual([image["name"] for image in payload["images"]], [f"design-view-{number}" for number in range(1, 5)])
                evidence = model_intake.evidence_of(payload)
                self.assertFalse(evidence.sizes_trusted)
                self.assertTrue(evidence.has_model)
                self.assertEqual({note.code for note in evidence.notes}, {"up_unknown", "pictures_up_unknown"})
                self.assertEqual(seen, [SIGN])
        self.assertEqual([kind for kind, _checksum in self.helper.calls], ["glb", "glb"])

    def test_a_glb_with_a_picture_or_pdf_beside_it_needs_no_converter(self):
        self.save_files([model("glb"), sent("pdf-1", PDF, "application/pdf", "Booth.pdf"), logo()])
        for beside in (picture(), {"session_file_key": "pdf-1", "name": "Booth.pdf", "type": "", "size": len(PDF)}):
            with self.subTest(beside=beside["name"]):
                with mock.patch.object(s, "reading_design_stage", side_effect=AssertionError("no sign")):
                    result, _ai = self.drafted([beside, named("glb")])
                self.assertEqual([note["code"] for note in result["design_model"]["notes"]], ["up_unknown"])
                self.assertEqual(self.read_log(), {"kind": "glb", "how": "read"})
        self.assertEqual(self.helper.calls, [])

    # ----- refusals

    def assert_failed(self, images, message, error_code, **logged):
        """The analysis fails with a sentence the page shows and a reference, before any AI call."""
        job, ai = self.analyse(images)
        result, reference = job["result"], job["error_reference"]
        self.assertRegex(reference, r"^ERR-[0-9A-F]{8}$")
        self.assertEqual((job["status"], result["status"], job["errors"], result["errors"], result["limit_message"], result["error_code"],
                          result["error_reference"], ai.bodies),
                         ("failed", "failed", [f"{message} Reference: {reference}."], [f"{message} Reference: {reference}."], message, error_code,
                          reference, []))
        event = self.read_log()
        self.assertEqual(event, {"kind": event["kind"], "how": "refused", "cause": event["cause"], "error_reference": reference, **logged})
        return job

    def test_every_refusal_of_the_converter_is_told_and_costs_no_ai(self):
        """A picture beside the file does not help: the analysis never goes on without the 3D file."""
        words = {code: model_intake.IntakeRefused(code).message for code in (
            "converter_busy", "converter_failed", "model_too_large", "model_too_complex", "model_unreadable")}
        cases = {
            "busy": ("converter_busy", "CAPACITY_UNAVAILABLE"), "too_large": ("model_too_large", "UPLOAD_LIMIT_EXCEEDED"),
            "too_slow": ("model_too_complex", "UPLOAD_LIMIT_EXCEEDED"), "out_of_memory": ("model_too_complex", "UPLOAD_LIMIT_EXCEEDED"),
            "output_too_large": ("model_too_complex", "UPLOAD_LIMIT_EXCEEDED"), "unreadable": ("model_unreadable", "FILE_UNREADABLE"),
            "nothing_to_show": ("model_unreadable", "FILE_UNREADABLE"), "wrong_kind": ("model_unreadable", "FILE_UNREADABLE"),
            "bad_signature": ("converter_failed", "CAPACITY_UNAVAILABLE")}
        advice = " Or add a picture or PDF of the booth and start the analysis again."
        self.assertLessEqual(set(design_converter._HELPER_REFUSALS), set(cases))
        for reason, (cause, code) in cases.items():
            self.helper.status, self.helper.body = 422, {"error": reason}
            with self.subTest(reason, kind="blend"):
                self.save_files([model("blend"), logo()])
                self.assert_failed([picture(), named("blend")], words[cause], code, code=cause, cause=f"helper_{reason}")
            with self.subTest(reason, kind="a .glb alone"):
                self.save_files([model("glb"), logo()])
                job = self.assert_failed([named("glb")], model_intake._GLB_ALONE_REASONS[cause] + advice, code, code=cause)
                self.assertNotIn(".glb export", job["result"]["limit_message"])
        self.helper.error = ConnectionRefusedError("synthetic")
        self.assert_failed([named("glb")], model_intake._GLB_ALONE_REASONS["converter_failed"] + advice, "CAPACITY_UNAVAILABLE",
                           code="converter_failed", cause="transport_ConnectionRefusedError")

    def test_without_a_converter_the_files_that_need_one_are_refused(self):
        self.set_up_helper(None)
        self.assert_failed([picture(), named("blend")], model_intake.IntakeRefused("converter_missing").message, "UNSUPPORTED_MEDIA",
                           code="converter_missing")
        self.save_files([model("glb"), logo()])
        job = self.assert_failed([named("glb")], "A .glb file on its own needs the 3D converter, which is not set up here. Send the design "
                                 "package. Or add a picture or PDF of the booth and start the analysis again.", "UNSUPPORTED_MEDIA",
                                 code="converter_missing")
        self.assertNotIn(".glb export", str(job))
        self.drafted([picture(), named("glb")])

    def test_a_design_package_without_pictures_asks_for_one_unless_staff_added_one(self):
        content = full_package(**{"design/renders/hero.png": None, "design/renders/top.png": None})
        self.save_files([model("zip", data_url=s.data_url_of("application/zip", content), size=len(content)), logo()])
        self.assert_failed([named("zip")], "This 3D file has no pictures of the booth. Add a picture or PDF of the booth and start the "
                           "analysis again.", "DESIGN_REQUIRED", code="staff_model_no_pictures")
        result, _ai = self.drafted([picture(), named("zip")])
        self.assertIn("package_no_pictures", [note["code"] for note in result["design_model"]["notes"]])

    def test_a_damaged_file_and_one_the_quote_lost_meanwhile_are_refused(self):
        self.save_files([model("glb", data_url=s.data_url_of("application/octet-stream", b"glTF" + b"\0" * 40)), logo()])
        self.assert_failed([picture(), named("glb")], "The 3D model could not be read.", "FILE_UNREADABLE", code="model_unreadable")
        for later in ([logo()], [model("blend", "model-2"), logo()], [model("obj", "model-1"), logo()]):
            with self.subTest(files=len(later)):
                self.save_files([model("blend"), logo()])
                self.assertEqual(self.start("draft", [named("blend")])[0], 202)
                self.save_files(later)
                job, ai = self.work()
                self.assertEqual((job["result"]["limit_message"], job["result"]["error_code"], ai.bodies, self.helper.calls),
                                 (model_intake.IntakeRefused("staff_model_not_held").message, "DESIGN_REQUIRED", [], []))

    def test_every_reason_of_the_reader_has_a_code_staff_see(self):
        self.assertEqual([code for code in model_intake._MESSAGES if not error_codes.reason_code(code)], [])

    # ----- what is kept

    def test_a_second_analysis_and_one_of_a_copy_convert_nothing(self):
        first, _ai = self.drafted([named("blend")])
        with mock.patch.object(s, "reading_design_stage", side_effect=AssertionError("no sign")):
            again, _ai = self.drafted([named("blend")])
            self.assertEqual(self.read_log(), {"kind": "blend", "how": "kept"})
            copied = "quote-one-list-copy"
            body = {**copy.deepcopy(self.quote.saved), "session_id": copied, "copied_from_session_id": self.quote.session,
                    "draft_files": [named("blend"), logo()], "expected_draft_version": ""}
            self.quote.call("POST", SAVE, body)
            self.start("draft", [named("blend")], quote_session={**copy.deepcopy(self.quote.saved), "session_id": copied})
            job, _ai = self.work()
        self.assertEqual(len(self.helper.calls), 1)
        self.assertEqual((again["design_model"], job["result"]["design_model"]), (first["design_model"], first["design_model"]))

    def test_what_was_read_goes_when_the_quote_no_longer_holds_the_file(self):
        """Reset Draft on Upload, another 3D file in its place, and the quote deleted."""
        readings = s.MODEL_READINGS
        for name, change in (("reset", lambda: self.save_files([])), ("replaced", lambda: self.save_files([model("obj"), logo()])),
                             ("deleted", lambda: self.quote.call("DELETE", f"{SAVE}/{self.quote.session}", {}))):
            with self.subTest(name):
                self.save_files([model("blend"), logo()])
                self.drafted([named("blend")])
                self.save_files([model("blend"), picture(), logo()])
                self.assertGreater(readings.size_bytes, 0, "a save that keeps the file keeps what was read of it")
                change()
                self.assertEqual(readings.size_bytes, 0)

    def test_a_stored_save_says_so_also_when_its_files_cannot_be_read_again(self):
        """Before: 503, and the next try was told that the quote changed in another tab."""
        self.save_files([model("blend"), logo()])
        self.drafted([named("blend")])
        self.log.reset_mock()
        with mock.patch.object(s.DatabaseSqagStorage, "quote_session_file_checksums", side_effect=s.SavedReferenceFiles._unreadable()):
            self.save_files([model("blend"), picture(), logo()])
        held = self.quote.call("GET", f"{SAVE}/{self.quote.session}")["quote_session"]["draft_files"]
        self.assertEqual([file["session_file_key"] for file in held], ["model-1", "render-1", "logo-1"])
        self.assertEqual([call.args for call in self.log.call_args_list], [("design_readings_dropped", {"cause": "SqagStorageAccessError"})])
        self.assertTrue(s.is_loggable_event("design_readings_dropped"))
        self.assertEqual(s.MODEL_READINGS.size_bytes, 0, "what the quote may no longer hold is not kept")
        self.drafted([named("blend")])
        self.assertEqual(self.read_log()["how"], "converted")

    def test_a_copy_that_waits_goes_on_with_its_own_file_when_the_first_quote_lost_it(self):
        self.save_files([model("blend"), logo()])
        copied = {**copy.deepcopy(self.quote.saved), "session_id": "quote-one-list-copy"}
        self.quote.call("POST", SAVE, {**copied, "copied_from_session_id": self.quote.session, "draft_files": [named("blend"), logo()],
                                       "expected_draft_version": ""})
        jobs = []
        for changes in ({}, {"quote_session": copied}):
            self.assertEqual(self.start("draft", [named("blend")], **changes)[0], 202)
            jobs.append(self.handed[0])
        self.save_files([logo()])
        loading, waiting, go_on, real = threading.Event(), threading.Event(), threading.Event(), s.SavedReferenceFiles.design_bytes
        sign = s.reading_design_stage

        def slow(files, *given):
            loading.set()
            go_on.wait(20)
            return real(files, *given)

        def shown(job_id):
            waiting.set()
            return sign(job_id)
        with (mock.patch.object(s.urllib.request, "urlopen", side_effect=SentToTheAi(reply())),
              mock.patch.object(s.SavedReferenceFiles, "design_bytes", slow), mock.patch.object(s, "reading_design_stage", shown)):
            threads = [threading.Thread(target=self.worker, args=job) for job in jobs]
            try:
                for thread, reached in zip(threads, (loading, waiting)):
                    thread.start()
                    self.assertTrue(reached.wait(20))
            finally:
                go_on.set()
                for thread in threads:
                    thread.join(20)
        lost, kept = (self.quote.call("GET", f"{JOBS}/{job[1]}") for job in jobs)
        self.assertEqual((lost["status"], lost["result"]["limit_message"]), ("failed", model_intake.IntakeRefused("staff_model_not_held").message))
        self.assertEqual((kept["status"], len(self.helper.calls)), ("completed", 1))

    def test_a_fourth_file_is_told_busy_before_its_bytes_are_read(self):
        self.set_up_helper(Helper(), places=1)
        working, go_on = threading.Event(), threading.Event()
        self.helper.during = lambda: (working.set(), go_on.wait(20))
        self.start("draft", [named("blend")])
        first = threading.Thread(target=self.worker, args=self.handed[0])
        with mock.patch.object(s.urllib.request, "urlopen", side_effect=SentToTheAi(reply())):
            first.start()
            try:
                self.assertTrue(working.wait(20))
                self.save_files([model("obj"), logo()])
                with mock.patch.object(s.SavedReferenceFiles, "design_bytes", side_effect=AssertionError("its bytes were read")):
                    self.start("draft", [named("obj")])
                    self.worker(*self.handed[0])
                    self.assertEqual(self.job()["result"]["limit_message"], model_intake.IntakeRefused("converter_busy").message)
            finally:
                go_on.set()
                first.join(20)
        self.assertEqual([kind for kind, _checksum in self.helper.calls], ["blend"])
        self.assertEqual(s.MODEL_READINGS.size_bytes, 0, "the quote dropped the first file while it was converted")

    # ----- what the page keeps of it

    def test_the_pages_record_of_the_file_is_not_in_a_later_request(self):
        record = {"id": "design-model", "text": "Zanzibar wall measures 77 m", "lines": ["Quillon plinth"], "notes": ["Vantongeren note"]}
        other = {"id": "finding-1", "text": "The counter is red"}
        for files in ([named("blend")], [named("obj")]):
            for feedback in ("", "The carpet is red."):
                with self.subTest(file=files[0]["name"], feedback=feedback):
                    self.save_files([model(files[0]["name"].rsplit(".", 1)[1]), logo()])
                    _result, ai = self.drafted(files, analysis_findings=[record, *([other] * 20)], user_feedback=feedback)
                    for word in ("Zanzibar", "Quillon", "Vantongeren", "design-model"):
                        self.assertNotIn(word, ai.bodies[0])
                    self.assertEqual(ai.bodies[0].count(other["text"]), 20)

    def test_the_size_from_known_details_keeps_the_ids_of_the_lines(self):
        """So the page holds the same entries against the new quantities after Apply."""
        result, _ai = self.drafted([named("blend")], reply(
            line("floor-1", 36, "sqm", "P1", text="Raised platform floor 6m x 6m"), line("wall_2", 6, "m", "P2"), line("counter", 1, "nos", "P3"),
            project={"booth_width": 6, "booth_depth": 6, "staff_booth_size": {
                "booth_width": 9, "booth_depth": 5, "booth_area_sqm": None, "stated": "clear"}}),
            project={"title": "Synthetic", "known_details": "The booth is 9 m x 5 m."})
        proposal = result["known_details_size_proposal"]
        ids = [each["line_id"] for each in result["design_model"]["lines"]]
        self.assertEqual(ids, ["floor-1", "wall_2", "counter"])
        self.assertNotEqual(proposal["applied"]["quote_basis_sections"], result["quote_basis_sections"], "the size changed a quantity")
        for draft in (result, proposal["applied"]):
            self.assertEqual([each["id"] for section in draft["quote_basis_sections"] for each in section["lines"] if each.get("id") in ids], ids)


class StartingTheAppTest(unittest.TestCase):
    """The two settings of the 3D converter are read once, when the app starts."""

    URL, KEY = "http://zanzibar-helper:8080", "quillon-" * 5

    def start(self, **settings):
        said, readings = [], s.MODEL_READINGS
        self.addCleanup(setattr, s, "MODEL_READINGS", readings)
        values = {design_converter.URL_SETTING: "", design_converter.KEY_SETTING: "", **settings}
        with (mock.patch.dict(s.os.environ, {**values, "APP_MODE": "local", "SQAG_DISABLE_DOTENV": "1"}),
              mock.patch.object(s, "parse_args", return_value=mock.Mock(check_deploy_uat_env=False, check_production_readiness=False,
                                                                        host="127.0.0.1", port=0)),
              mock.patch.object(s, "safe_stderr", side_effect=said.append), mock.patch.object(s, "safe_stdout"),
              mock.patch.object(s, "reconcile_forensic_runs_on_startup"), mock.patch.object(s, "ThreadingHTTPServer") as server):
            code = s.main()
        return code, "".join(said), server.called

    def test_a_half_set_pair_stops_the_start_and_names_only_the_settings(self):
        for settings in ({design_converter.URL_SETTING: self.URL}, {design_converter.KEY_SETTING: self.KEY},
                         {design_converter.URL_SETTING: "http://[zanzibar", design_converter.KEY_SETTING: self.KEY},
                         {design_converter.URL_SETTING: self.URL, design_converter.KEY_SETTING: "quillon"}):
            with self.subTest(settings=sorted(settings)):
                code, said, started = self.start(**settings)
                self.assertEqual((code, started), (2, False))
                self.assertTrue(any(name in said for name in (design_converter.URL_SETTING, design_converter.KEY_SETTING)), said)
                self.assertNotIn("zanzibar", said)
                self.assertNotIn("quillon", said)

    def test_both_or_neither_starts(self):
        before = s.MODEL_READINGS
        for settings in ({}, {design_converter.URL_SETTING: self.URL, design_converter.KEY_SETTING: self.KEY}):
            with self.subTest(settings=len(settings)):
                self.assertEqual(self.start(**settings), (0, "", True))
                self.assertIsNot(s.MODEL_READINGS, before)
                self.assertIs(type(s.MODEL_READINGS._converter),
                              design_converter.HelperConverter if settings else design_converter.NoConverter)


if __name__ == "__main__":
    unittest.main()
