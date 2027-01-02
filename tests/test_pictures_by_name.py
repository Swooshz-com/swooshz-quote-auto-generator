"""A picture that comes without contents is the one saved with the quote, and only for the person who may edit it (#429).

The code before took any picture without contents: an Excel noted an empty file for it, and an analysis claimed its AI money
before it found nothing to look at. A Re sends the AI no picture and needs none. Real routes, real saves, files in made-up object storage, made-up data only.
"""
import base64
import copy
import hashlib
import json
import time
import unittest
from unittest import mock

from tests.gateway_test_support import install_mock_responses_transport, json_response, revise_line_reply
from tests.publication_storage_support import existing, s
from tests.test_one_price_list_per_step import SAVE, LongQuote
from tests.test_provider_response_admission import synthetic_image
from tests.test_request_work_budget import publication_fixture

JOBS = "/api/jobs"
STORED = "sqag_object_artifacts"


def content_of(data_url):
    return base64.b64decode(data_url.partition(",")[2])


class PicturesByNameTest(unittest.TestCase):
    def setUp(self):
        self.fixture = publication_fixture(None)
        self.enterContext(self.fixture.case("memory"))
        self.quote = LongQuote(self.fixture, 2)
        self.data_url = synthetic_image()
        self.save_files(self.quote, [self.file("render-1"), self.file("render-2"), self.file("logo-1", file_role="quote_company_logo")])
        self.handed = []
        self.enterContext(mock.patch.object(s, "run_job_worker", lambda *args: self.handed.append(args)))
        self.claims = self.enterContext(mock.patch.object(s, "claim_quote_spend", wraps=s.claim_quote_spend))
        self.reads = self.enterContext(mock.patch.object(self.fixture.backend, "retrieve_artifact", wraps=self.fixture.backend.retrieve_artifact))
        self.number = 0

    def file(self, key, **changes):
        return {"session_file_key": key, "name": f"{key}.png", "type": "image/png", "size": len(content_of(self.data_url)),
                "file_role": "reference", "data_url": self.data_url, **changes}

    def save_files(self, quote, files):
        answer = quote.call("POST", SAVE, {**copy.deepcopy(quote.saved), "draft_files": files, "expected_draft_version": quote.version})
        quote.keep(answer["quote_session"])

    def another_quote(self, files):
        """A second saved quote of the same person."""
        other = copy.copy(self.quote)
        other.saved, other.session, other.version = {**copy.deepcopy(self.quote.saved), "session_id": "quote-another"}, "quote-another", ""
        self.save_files(other, files)
        return other

    @staticmethod
    def named(key, **changes):
        """What the page holds of a saved picture whose contents it does not send."""
        return {"name": f"{key}.png", "type": "image/png", "size": 1, "session_file_key": key, **changes}

    def start(self, kind, images, quote=None):
        """(status, answer, the payload its worker got or None)."""
        self.number += 1
        self.handed.clear(), self.claims.reset_mock(), self.reads.reset_mock()
        quote = quote or self.quote
        section = quote.draft["quoteBasisSections"][0]
        status, answer = quote.ask("POST", JOBS, {"type": kind, "job_id": f"job-by-name-{self.number:04d}", "payload": quote.request(
            images=images, basis_chat={"question": "Make it larger", "field": section["id"], "line_index": 0, "line": section["lines"][0]["text"]},
            company={**quote.draft["quoteDetails"].get("company", {}), "logo_data_url": self.data_url})})
        deadline = time.monotonic() + 10
        while status == 202 and not self.handed and time.monotonic() < deadline:
            time.sleep(0.01)
        return status, answer, self.handed[0][2] if self.handed else None

    def runs(self):
        with self.fixture.storage.connection() as connection:
            return connection.execute("select count(*) as n from sqag_generation_runs").fetchone()["n"]

    def assert_refused(self, kind, images, quote=None):
        runs = self.runs()
        status, answer, handed = self.start(kind, images, quote)
        self.assertEqual((status, answer.get("reason_code"), answer.get("error_code"), answer.get("errors")),
                         (400, "stored_files_missing", "DESIGN_REQUIRED", [s.MISSING_IMAGES_MESSAGE]))
        self.assertEqual((handed, self.claims.call_count, self.runs()), (None, 0, runs), "no job, no AI money, no run record")

    def test_only_a_reference_picture_saved_with_this_quote_is_taken(self):
        other = self.another_quote([self.file("render-of-another")])
        # Too many keep the words they had, whether or not they are saved.
        status, answer, handed = self.start("generate", [self.named(f"render-{number}") for number in range(s.MAX_REFERENCE_IMAGES + 1)])
        self.assertEqual((status, answer["errors"], handed), (400, [f"Please upload no more than {s.MAX_REFERENCE_IMAGES} reference files."], None))
        for kind in ("generate", "draft"):
            for name, image in (("another quote's picture", self.named("render-of-another")), ("the logo", self.named("logo-1")),
                                ("no such picture", self.named("render-9")), ("only a name", {"name": "render-1.png", "type": "image/png"}),
                                ("facts a browser made up", {"name": "x.png", "type": "image/png", "_stored_picture": {"size": 9, "sha256": "0" * 64}}),
                                ("contents of only spaces", self.named("render-9", data_url="  ")), ("one of two", self.named("render-1"))):
                with self.subTest(name, kind=kind):
                    self.assert_refused(kind, [self.named("render-9"), image] if name == "one of two" else [image])
        self.assertEqual(self.start("generate", [self.named("render-of-another")], other)[0], 202)
        self.save_files(other, [])
        self.assert_refused("generate", [self.named("render-of-another")], other)

    def test_another_person_gets_no_picture_of_a_quote_they_may_not_edit(self):
        others = {role: existing.WebappServerTest.platform_auth_session(self.fixture.fixture, self.fixture.storage.workspace_id, role, f"platform-user-{role}")
                  for role in ("admin", "member")}
        for role, auth in others.items():
            for kind in ("generate", "draft", "basis_chat"):
                with self.subTest(role, kind=kind), mock.patch.object(self.fixture, "auth", auth):
                    status, answer, handed = self.start(kind, [self.named("render-1")])
                    self.assertGreaterEqual(status, 400)
                    self.assertEqual((handed, self.claims.call_count, self.reads.call_count), (None, 0, 0), answer)
                    # The pictures' own rule, whatever a check before or after it says; a Re takes none.
                    if kind != "basis_chat":
                        self.assertIsNone(s.payload_with_saved_pictures(self.quote.request(images=[self.named("render-1")]), kind, auth))
                    self.assertEqual(self.reads.call_count, 0)

    def lose_the_files(self):
        with self.fixture.storage.connection() as connection:
            connection.execute(f"update {STORED} set status = 'deleted' where owner_type = 'uploaded_reference'")
            connection.commit()

    def test_a_re_asks_the_same_whatever_became_of_the_pictures_and_reads_none(self):
        """A Re asks the AI about a line's words, so a lost picture stops none of it."""
        install_mock_responses_transport(self)
        self.enterContext(mock.patch.dict(s.os.environ, {"OPENROUTER_API_KEY": "synthetic-key", **existing.SYNTHETIC_DRAFT_CONFIG}))
        model, asked = existing.SYNTHETIC_DRAFT_CONFIG["OPENROUTER_BASIS_LINE_MODEL"], {}
        for how, images in (("sent", [self.file("render-1")]), ("saved", [self.named("render-1")]), ("not on the quote", [self.named("render-9")]),
                            ("name and type only", [{"name": "render-1.png", "type": "image/png"}]),
                            ("lost", [self.named("render-1")])):
            with self.subTest(how):
                if how == "lost":
                    self.lose_the_files()
                status, answer, payload = self.start("basis_chat", images)
                self.assertEqual((status, self.claims.call_count), (202, 1), answer)
                with mock.patch.object(s.urllib.request, "urlopen", side_effect=[
                        json_response(model, revise_line_reply("answer", answer="A made-up answer."))]) as send:
                    s.finish_basis_chat_job(self.handed[0][1], payload, self.handed[0][4])
                done = s.get_job(self.handed[0][1], self.fixture.auth)
                self.assertEqual((done["status"], done["result"]["answer"]), ("completed", "A made-up answer."), done)
                asked[how] = json.loads(send.call_args.args[0].data)["input"]
                self.assertEqual(self.reads.call_count, 0)
        self.assertEqual([how for how in asked if asked[how] != asked["sent"]], [])

    def test_a_pdf_without_a_type_counts_as_a_pdf_by_its_name(self):
        """Before: a Re on a quote whose only file is a PDF for which the browser gave no type asked for the files again."""
        def unlabelled(name="Synthetic plan.PDF", type="application/octet-stream"):
            return {"name": name, "type": type}
        for images in ([unlabelled()], [unlabelled(type="application/x-pdf")]):
            with self.subTest("Re", images=images):
                status, answer, payload = self.start("basis_chat", images)
                self.assertEqual((status, payload and payload["images"]), (202, images), answer)
        for images in ([], [unlabelled("notes.txt", "text/plain")], [unlabelled("plan.pdf.txt")], [unlabelled("plan")]):
            with self.subTest("Re without a file", images=images):
                status, answer, handed = self.start("basis_chat", images)
                self.assertEqual((status, answer["errors"], handed), (400, [s.MISSING_IMAGES_MESSAGE], None))
        for kind in ("draft", "generate"):  # never left out without a word: the page asks again, with the contents
            for images in ([unlabelled()], [self.named("render-1"), unlabelled()]):
                with self.subTest(kind, images=len(images)):
                    self.assert_refused(kind, images)
        self.assertEqual(s.reference_file_mime_type(unlabelled(type="image/gif")), "image/gif", "a picture stays what its record says")

    def test_an_analysis_gets_the_saved_bytes_before_any_money_is_claimed(self):
        _status, _answer, sent = self.start("draft", [self.file("render-1"), self.file("render-2")])
        self.assertEqual(self.reads.call_count, 0)
        status, answer, named = self.start("draft", [self.named("render-1"), self.named("render-2")])
        self.assertEqual(status, 202, answer)
        self.assertEqual([image["data_url"] for image in named["images"]], [image["data_url"] for image in sent["images"]])
        self.assertEqual(s.validate_draft_references(named), named["images"])
        self.lose_the_files()
        status, answer, handed = self.start("draft", [self.named("render-1")])
        self.assertEqual((status, handed, self.claims.call_count), (503, None, 0), answer)

    def test_a_damaged_record_of_a_picture_is_a_storage_failure_and_starts_nothing(self):
        def stored(change=None):
            with self.fixture.storage.connection() as connection:
                where = "where workspace_id = ? and session_id = ?", (self.fixture.storage.workspace_id, self.quote.session)
                text = connection.execute(f"select draft_files_json from sqag_quote_sessions {where[0]}", where[1]).fetchone()["draft_files_json"]
                if change is not None:
                    connection.execute(f"update sqag_quote_sessions set draft_files_json = ? {where[0]}", (change, *where[1]))
                    connection.commit()
            return text
        good = stored()
        for name, damage in (("no size", {"size": 0}), ("a size in words", {"size": "big"}), ("no checksum", {"sha256": ""}),
                             ("another checksum's form", {"sha256": "z" * 64}), ("no name", {"name": ""})):
            with self.subTest(name):
                stored(json.dumps([{**record, **damage} for record in json.loads(good)]))
                runs = self.runs()
                status, answer, handed = self.start("generate", [self.named("render-1")])
                self.assertEqual((status, handed, self.runs()), (503, None, runs), answer)
        stored(good)
        # A record that should hold its contents itself and does not: refused before an analysis claims money.
        with mock.patch.object(s, "configured_artifact_storage_mode", return_value="database"), self.assertRaises(s.SqagStorageAccessError):
            s.payload_with_saved_pictures(self.quote.request(images=[self.named("render-1")]), "draft", self.fixture.auth)

    def open_quote(self, headers=None, status=200):
        got, answer = self.quote.ask("GET", f"{SAVE}/{self.quote.session}", headers=headers)
        self.assertEqual(got, status, answer)
        return answer.get("quote_session")

    def test_a_quote_opens_without_its_pictures_contents_only_when_the_page_asks_so(self):
        """The page asks for the contents behind the open quote: the first answer reads the logo alone from storage."""
        later = {"X-SQAG-Pictures": "later"}
        whole = self.open_quote()
        self.assertEqual([bool(file.get("data_url")) for file in whole["draft_files"]], [True, True, True])
        for headers in ({"X-SQAG-Pictures": "now"}, {"X-SQAG-Pictures": ""}):
            self.assertEqual(self.open_quote(headers)["draft_files"], whole["draft_files"])
        self.reads.reset_mock()
        first = self.open_quote(later)
        self.assertEqual(self.reads.call_count, 1, "only the logo is read")
        # The same quote and the same files in the same order; a picture lacks its contents and no storage fact is told.
        self.assertEqual(first["draft_files"], [{key: value for key, value in file.items() if key != "data_url" or file["file_role"] != "reference"}
                                                for file in whole["draft_files"]])
        self.assertEqual({key: value for key, value in first.items() if key != "draft_files"},
                         {key: value for key, value in whole.items() if key != "draft_files"})
        self.lose_the_files()
        self.open_quote(later, status=503)  # the logo is gone too
        self.open_quote(status=503)

    def test_a_picture_still_kept_in_its_record_needs_recovery_also_when_the_pictures_come_later(self):
        """Files are in object storage, so a record that holds a picture's contents was never moved there: the page must not
        open the quote as if that picture were only on its way."""
        with self.fixture.storage.connection() as connection:
            records = json.loads(connection.execute("select draft_files_json from sqag_quote_sessions where session_id = ?", (self.quote.session,)).fetchone()["draft_files_json"])
            self.assertEqual([record["session_file_key"] for record in records if record["file_role"] == "reference"], ["render-1", "render-2"])
            records[0]["data_url"] = self.data_url
            connection.execute("update sqag_quote_sessions set draft_files_json = ? where session_id = ?", (json.dumps(records), self.quote.session))
            connection.commit()
        self.open_quote({"X-SQAG-Pictures": "later"}, status=503)
        self.open_quote(status=503)

    def test_files_kept_in_the_database_or_on_disk_follow_the_same_rule(self):
        records = [self.file("render-1", artifact_kind="kind", sha256="0" * 64), self.file("old", file_role=""), self.file("logo-1", file_role="quote_company_logo")]
        self.assertEqual([s.picture_without_contents(record) for record in records],
                         [{key: value for key, value in self.file("render-1").items() if key != "data_url"}, None, None])
        public = {"session_id": "quote-local", "draft_files": records}
        with mock.patch.object(s, "get_quote_session", side_effect=lambda *args, **kwargs: copy.deepcopy(public)):
            local = s.LocalSqagStorage()
            self.assertEqual(local.get_quote_session("quote-local", include_draft_state=True), public)
            self.assertEqual(["data_url" in file for file in local.get_quote_session("quote-local", include_draft_state=True, pictures_later=True)["draft_files"]],
                             [False, True, True])

    def test_an_excel_notes_the_same_picture_as_with_its_contents_and_reads_no_file(self):
        noted, reads = {}, {}
        for how, images in (("sent", [self.file("render-1"), self.file("render-2")]), ("named", [self.named("render-1"), self.named("render-2")]),
                            ("mixed", [self.file("render-1"), self.named("render-2")]),
                            ("sent with facts a browser made up", [self.file(key, size=9, _stored_picture={"size": 9, "sha256": "0" * 64})
                                                                   for key in ("render-1", "render-2")])):
            status, answer, payload = self.start("generate", images)
            self.assertEqual(status, 202, answer)
            job = self.handed[0][1]
            self.fixture.outputs[job] = (b"PK-synthetic-workbook", None)
            s.finish_generate_job(job, payload, self.handed[0][4])
            reads[how] = self.reads.call_count
            self.assertEqual(s.get_job(job, self.fixture.auth)["status"], "completed")
            with self.fixture.storage.connection() as connection:
                manifest = json.loads(connection.execute(
                    "select evidence_json from sqag_generation_evidence e join sqag_generation_runs r on r.run_id = e.run_id "
                    "where r.job_id = ? and evidence_type = 'generation_manifest'", (job,)).fetchone()["evidence_json"])
            noted[how] = manifest["inputs"], manifest["normalized_brief"].get("_webapp", {}).get("uploaded_images")
            self.quote.keep(self.quote.call("GET", f"{SAVE}/{self.quote.session}")["quote_session"])
        self.assertEqual(set(reads.values()), {reads["sent"]}, reads)
        self.assertEqual(noted["named"], noted["sent"])
        self.assertEqual(noted["mixed"], noted["sent"])
        self.assertEqual(noted["sent with facts a browser made up"], noted["sent"])
        self.assertEqual([(picture["size_bytes"], picture["sha256"]) for picture in noted["sent"][0]],
                         [(len(content_of(self.data_url)), hashlib.sha256(content_of(self.data_url)).hexdigest())] * 2)
        facts = [s.pre_generator_terminal_manifest("job-x", {"images": images}, terminal_status="blocked", error_category="x")["inputs"] for images in (
            [self.file("render-1")], s.payload_with_saved_pictures(self.quote.request(images=[self.named("render-1")]), "generate", self.fixture.auth)["images"])]
        self.assertEqual(facts[0], facts[1])


if __name__ == "__main__":
    unittest.main()
