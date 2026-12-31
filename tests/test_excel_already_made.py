"""Download Excel and View PDF on a quote that did not change give the file already made, never one that a run now would
make differently (#429, owner decision INT-SQAG-202612260002 choice 6).

The page asks for the Excel "only as made now": the file when nothing it was made from changed, else 204, and the page
starts a run. View PDF opens the file in a tab of its own later, so it just asks: yes, or 204. Local files, a database and
object storage. What the page does with the answer: scripts/playwright-fast-steps.mjs, part "made", and
scripts/playwright-current-files.mjs. Synthetic data, no paid AI.
"""
import copy
import dataclasses
import json
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from tests import test_quote_publication_projection as projection

s = projection.s
ASKED = "&only=as-made-now"
JUST_ASKED = "&ask=as-made-now"
YES = {"as_made_now": True}


class ExcelAlreadyMadeTest(unittest.TestCase):
    def setUp(self):
        self.quote = projection.PublicationProjectionTest()
        self.quote.setUp()
        self.addCleanup(self.quote.doCleanups)

    @contextmanager
    def finished_quote(self, mode):
        with self.subTest(mode=mode), self.quote.own_pricing_reference(mode):
            _job, result, content = self.quote.publish()
            self.others = list(zip(self.quote.links(result)[1:], (content["pdf"],) * 2))
            yield self.quote.links(result)[0], content["xlsx"]

    def ask(self, link, **kwargs):
        """The answer for the Excel. The question alone, for the Excel and for the PDF to download and to view, says the same."""
        status, body = self.quote.request(link + ASKED, **kwargs)[:2]
        for other in (link, *(link for link, _content in self.others)) if not kwargs else ():
            just_asked, said = self.quote.request(other + JUST_ASKED)[:2]
            self.assertEqual((just_asked, json.loads(said) if status == 200 else YES), (status, YES), other)
        return status, body

    def assert_made_anew(self, link, content, why):
        self.assertEqual(self.ask(link), (204, b""), why)
        # The file itself stays: only a press that asks for "as made now" goes on to a run.
        for file, made in ((link, content), *self.others):
            self.assertEqual(self.quote.request(file)[:2], (200, made), why)

    def test_an_unchanged_quote_gives_the_same_file(self):
        for mode in ("local", "database", "object"):
            with self.finished_quote(mode) as (link, content):
                self.assertEqual(self.ask(link), (200, content))
                self.quote.generator.assert_called_once()
                # Only a link that names its file is answered.
                for file, made in ((link, content), *self.others):
                    for asked in (ASKED, JUST_ASKED):
                        self.assertEqual(self.quote.request(file.split("?")[0] + "?" + asked[1:])[0], 404)
                        self.assertEqual(self.quote.request(file.replace(self.quote.session_id, "quote-that-is-not-there") + asked)[0], 204)
                        if mode != "local":
                            self.assertEqual(self.quote.request(file + asked, unauthenticated=True)[0], 401)
                    self.assertEqual(self.quote.request(file + ASKED)[:2], (200, made))

    def test_a_question_counts_as_no_download(self):
        with self.finished_quote("database") as (link, _content), mock.patch.object(s, "append_runtime_telemetry") as noted:
            self.assertEqual(self.quote.request(link + JUST_ASKED)[0], 200)
            noted.assert_not_called()
            self.assertEqual(self.quote.request(link + ASKED)[0], 200)
            noted.assert_called_once()

    def test_another_release_template_or_older_proof_makes_it_anew(self):
        resolve, read = s.resolve_quote_template, s.read_pricing_ledger_record

        def another_template(*args, **kwargs):
            found = resolve(*args, **kwargs)
            return dataclasses.replace(found, record={**found.record, "sha256": "e" * 64})

        def proof_without(mark):
            def older(*args, **kwargs):
                metadata, editable = copy.deepcopy(read(*args, **kwargs))
                metadata["publication"]["proof"].pop(mark)
                return metadata, editable
            return older

        changes = {
            "another release": ("app_release_mark", lambda: "f" * 64),
            "another template": ("resolve_quote_template", another_template),
            **{"a proof without " + mark: ("read_pricing_ledger_record", proof_without(mark))
               for mark in ("app_release", "other_inputs_digest", "quote_template")},
        }
        for mode in ("local", "database"):
            with self.finished_quote(mode) as (link, content):
                for why, (name, changed) in changes.items():
                    with mock.patch.object(s, name, new=changed):
                        self.assert_made_anew(link, content, why)
                self.assertEqual(self.ask(link), (200, content), "as it was again")

    def test_a_changed_profile_or_pricing_reference_makes_it_anew(self):
        for mode, current in (("local", "local_current_publication_authority"), ("database", "database_current_publication_authority")):
            with self.finished_quote(mode) as (link, content):
                read = getattr(s, current)
                for part in ("profile", "pricing_reference"):
                    def changed(*args, **kwargs):
                        authority = copy.deepcopy(read(*args, **kwargs))
                        authority[part]["digest"] = "d" * 64
                        return authority

                    with mock.patch.object(s, current, new=changed):
                        self.assertEqual(self.ask(link), (204, b""), part)
                self.assertEqual(self.ask(link), (200, content), "as it was again")

    def test_a_pricing_reference_changed_or_deleted_in_settings_makes_it_anew_and_the_issued_file_stays(self):
        for mode in ("local", "database", "object"):
            with self.finished_quote(mode) as (link, content):
                self.quote.change_an_item()
                self.assert_made_anew(link, content, "an item changed")
                self.quote.delete_reference()
                self.assert_made_anew(link, content, "the pricing reference deleted")

    def test_the_issued_file_stays_when_the_tax_or_the_quote_template_changes(self):
        with self.finished_quote("local") as (link, content):
            self.quote.change_reference(lambda reference: reference.update(tax={"label": "VAT", "rate": 0.2}))
            self.assertEqual(self.quote.request(link)[:2], (200, content), "another tax")
        for mode in ("database", "object"):
            with self.finished_quote(mode) as (link, content):
                storage, reference_id = self.quote.storage, self.quote.payload["pricing_reference_id"]
                self.quote.change_reference(lambda reference: reference.update(tax={"label": "VAT", "rate": 0.2}))
                self.assertEqual(storage.pricing_reference_detail(reference_id)["tax"], {"label": "VAT", "rate": 0.2})
                self.assertEqual(self.quote.request(link)[:2], (200, content), "another tax")
                store = s.QuoteTemplateStore(storage)
                look = {**copy.deepcopy(s.quote_template.load_standard_quote_template()), "name": "Synthetic look"}
                template = store.create(look)
                storage.set_pricing_reference_quote_template(reference_id, template["id"])
                self.assert_made_anew(link, content, "another template")
                store.delete(template["id"], template["save_number"])
                self.assertEqual(self.quote.request(link)[:2], (200, content), "that template deleted")

    def test_a_save_after_settings_changed_keeps_the_files_unless_staff_changed_the_quote(self):
        """A save takes no file away for what Settings holds now: neither the pricing reference nor the company profile."""
        for mode in ("local", "database", "object"):
            with self.finished_quote(mode) as (link, content):
                changes = [("an item changed", self.quote.change_an_item), ("the pricing reference deleted", self.quote.delete_reference)]
                if mode != "local":
                    changes.insert(0, ("the company profile saved again", self.quote.save_profile_again))
                for why, change in changes:
                    change()
                    self.save_as_finished()
                    self.assertEqual(self.quote.request(link)[:2], (200, content), why)
                    self.assertFalse(self.quote.metadata()["exports"]["xlsx"]["stale"], why)
                [row] = self.quote.payload["quote_session"]["draft_state"]["outputRows"]
                self.save_as_finished(outputRows=[{**row, "unit_price_override": 12}], outputRevision=1)
                self.assertTrue(self.quote.metadata()["exports"]["xlsx"]["stale"], "a changed price")
                self.assertEqual(self.quote.request(link)[0], 404, "a changed price")

    def test_what_cannot_be_read_gives_no_file(self):
        unread = mock.Mock(side_effect=s.SqagStorageAccessError("Synthetic storage failure."))
        for mode, authority in (("local", "local_current_publication_authority"), ("database", "database_current_publication_authority")):
            with self.finished_quote(mode) as (link, content):
                for name in ("resolve_quote_template", authority):
                    with mock.patch.object(s, name, new=unread):
                        self.assertEqual(self.ask(link), (204, b""), name)
                self.assertEqual(self.ask(link), (200, content), "read again")

    def test_a_change_to_any_part_of_the_app_is_another_release(self):
        # The mark the app works out itself, on a copy of its folders. They are named here, so one left out there is seen.
        with tempfile.TemporaryDirectory() as folder:
            copy_of_app = Path(folder)
            for name in ("webapp", "scripts", "templates"):
                shutil.copytree(s.PROJECT_ROOT / name, copy_of_app / name, ignore=shutil.ignore_patterns("__pycache__"))

            def mark():
                with mock.patch.object(s, "PROJECT_ROOT", new=copy_of_app):
                    return s.app_release_mark.__wrapped__()

            as_it_is = mark()
            self.assertEqual(as_it_is, s.app_release_mark(), "the same files in another folder")
            for name in ("scripts/generate_quote.py", "templates/quote-layout/quotation-layout.xlsx",
                         "templates/quote-template/standard.json", "webapp/server.py", "webapp/static/app.js"):
                with self.subTest(changed=name):
                    path = copy_of_app / name
                    content = path.read_bytes()
                    path.write_bytes(content + b" ")
                    self.assertNotEqual(mark(), as_it_is)
                    path.write_bytes(content)
                    self.assertEqual(mark(), as_it_is, "put back")

    def save_as_finished(self, **changes):
        """What the page saves of a finished quote: "generated" as before, with these changes."""
        payload = copy.deepcopy(self.quote.payload)
        payload["quote_session"]["status"] = {"quote_generated": True}
        payload["quote_session"]["draft_state"].update(changes)
        self.quote.storage.create_or_update_quote_session(payload)

    def test_a_changed_picture_booth_size_or_line_makes_it_anew(self):
        # Pictures and booth size are no part of the proof's own check, so the link still gives the file; only these marks
        # say it is old.
        picture = {"name": "synthetic.png", "type": "image/png", "size": 9, "content_fingerprint": "sha256:" + "a" * 64}
        for mode in ("local", "database"):
            with self.finished_quote(mode) as (link, content):
                self.save_as_finished()
                self.assertEqual(self.ask(link), (200, content), "a save that changes nothing")
                for changes in ({"images": [picture]}, {"boothDimensions": {"width": 9, "depth": 3}}):
                    self.save_as_finished(**changes)
                    self.assert_made_anew(link, content, str(list(changes)))
                [row] = self.quote.payload["quote_session"]["draft_state"]["outputRows"]
                self.save_as_finished(outputRows=[{**row, "description": "Another synthetic row"}], outputRevision=1)
                self.assertNotEqual(self.ask(link)[0], 200, "a changed line")


if __name__ == "__main__":
    unittest.main()
