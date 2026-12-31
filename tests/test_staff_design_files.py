"""A staff quote keeps one 3D file: sent once, never sent back, and named by its key from then on (#447).

The code before dropped a .glb, .zip, .blend, .fbx, .3ds or .obj without a word from a save, an analysis and an Excel run.
Real routes and real saves on every storage the app has, made-up files only; no helper, no AI, nothing live.
"""
import base64
import contextlib
import copy
import dataclasses
import hashlib
import json
import random
import subprocess
import time
import tracemalloc
import unittest
from unittest import mock

from tests.publication_storage_support import existing, s
from tests.test_model_intake import THREE_DS, booth_glb_document, full_package, glb, png
from tests import test_quote_line_decisions as quote_lines  # the module: a test class named here would run here too
from tests.test_quote_line_decisions import DatabaseBackend, LocalBackend
from webapp import model_intake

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


class StaffDesignJobsTest(unittest.TestCase):
    """What starts with a quote that holds a 3D file."""

    def setUp(self):
        from tests.test_one_price_list_per_step import LongQuote
        from tests.test_request_work_budget import publication_fixture

        existing.own_request_counts(self)
        self.fixture = publication_fixture(None)
        self.enterContext(self.fixture.case("memory"))
        self.quote = LongQuote(self.fixture, 2)
        self.save_files([model("blend"), logo()])
        self.handed = []
        self.enterContext(mock.patch.object(s, "run_job_worker", lambda *args: self.handed.append(args)))
        self.claims = self.enterContext(mock.patch.object(s, "claim_quote_spend", wraps=s.claim_quote_spend))
        self.number = 0

    def save_files(self, files):
        answer = self.quote.call("POST", SAVE, {**copy.deepcopy(self.quote.saved), "draft_files": files, "expected_draft_version": self.quote.version})
        self.quote.keep(answer["quote_session"])

    def body(self, images):
        section = self.quote.draft["quoteBasisSections"][0]
        return self.quote.request(
            images=images, basis_chat={"question": "Make it larger", "field": section["id"], "line_index": 0, "line": section["lines"][0]["text"]},
            company={**self.quote.draft["quoteDetails"].get("company", {}), "logo_data_url": logo()["data_url"]})

    def start(self, kind, images):
        self.number += 1
        self.handed.clear(), self.claims.reset_mock()
        status, answer = self.quote.ask("POST", JOBS, {"type": kind, "job_id": f"job-staff-3d-{self.number:04d}", "payload": self.body(images)})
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

    def test_an_analysis_with_a_3d_file_says_it_is_not_read_yet_and_costs_nothing(self):
        message = model_intake.IntakeRefused("staff_model_not_read").message
        for images in ([model("blend")], [named("blend")], [picture(), named("blend")],
                       # What the page says of a file counts for nothing: the record says it is a 3D file.
                       [named("blend", name="render.png", type="image/png", held=None)]):
            self.assert_job_refused("draft", images, message, "UNSUPPORTED_MEDIA")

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


if __name__ == "__main__":
    unittest.main()
