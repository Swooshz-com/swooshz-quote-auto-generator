"""Download Excel on a quote that did not change gives the file already made, never one that a run now would make
differently (#429, owner decision INT-SQAG-202612260002 choice 6).

The page asks for the file "only as made now": the file when nothing it was made from changed, else 204, and the page
starts a run. Local files, a database and object storage. What the page does with the answer:
scripts/playwright-fast-steps.mjs, part "made". Synthetic data, no paid AI.
"""
import copy
import dataclasses
import unittest
from contextlib import contextmanager
from unittest import mock

from tests import test_quote_publication_projection as projection

s = projection.s
ASKED = "&only=as-made-now"


class ExcelAlreadyMadeTest(unittest.TestCase):
    def setUp(self):
        self.quote = projection.PublicationProjectionTest()
        self.quote.setUp()
        self.addCleanup(self.quote.doCleanups)

    @contextmanager
    def finished_quote(self, mode):
        with self.subTest(mode=mode), self.quote.case(mode):
            _job, result, content = self.quote.publish()
            yield self.quote.links(result)[0], content["xlsx"]

    def ask(self, link, **kwargs):
        status, body = self.quote.request(link + ASKED, **kwargs)[:2]
        return status, body

    def assert_made_anew(self, link, content, why):
        self.assertEqual(self.ask(link), (204, b""), why)
        # The file itself stays: only a press that asks for "as made now" goes on to a run.
        self.assertEqual(self.quote.request(link)[:2], (200, content), why)

    def test_an_unchanged_quote_gives_the_same_file(self):
        for mode in ("local", "database", "object"):
            with self.finished_quote(mode) as (link, content):
                self.assertEqual(self.ask(link), (200, content))
                self.quote.generator.assert_called_once()

    def test_another_release_of_the_app_makes_it_anew(self):
        for mode in ("local", "database"):
            with self.finished_quote(mode) as (link, content):
                with mock.patch.object(s, "app_release_mark", return_value="f" * 64):
                    self.assert_made_anew(link, content, "another release")
                self.assertEqual(self.ask(link), (200, content))

    def test_another_template_makes_it_anew(self):
        resolve = s.resolve_quote_template

        def another(*args, **kwargs):
            found = resolve(*args, **kwargs)
            return dataclasses.replace(found, record={**found.record, "sha256": "e" * 64})

        for mode in ("local", "database"):
            with self.finished_quote(mode) as (link, content), mock.patch.object(s, "resolve_quote_template", new=another):
                self.assert_made_anew(link, content, "another template")

    def test_a_proof_from_before_these_marks_makes_it_anew(self):
        for mark in ("app_release", "other_inputs_digest", "quote_template"):
            for mode in ("local", "database"):
                with self.finished_quote(mode) as (link, content):
                    read = s.read_pricing_ledger_record

                    def without_the_mark(*args, **kwargs):
                        metadata, editable = copy.deepcopy(read(*args, **kwargs))
                        metadata["publication"]["proof"].pop(mark)
                        return metadata, editable

                    with mock.patch.object(s, "read_pricing_ledger_record", new=without_the_mark):
                        self.assert_made_anew(link, content, "a proof without " + mark)

    def test_a_changed_profile_or_pricing_reference_makes_it_anew(self):
        for mode, current in (("local", "local_current_publication_authority"), ("database", "database_current_publication_authority")):
            for part in ("profile", "pricing_reference"):
                with self.finished_quote(mode) as (link, _content):
                    read = getattr(s, current)

                    def changed(*args, **kwargs):
                        authority = copy.deepcopy(read(*args, **kwargs))
                        authority[part]["digest"] = "d" * 64
                        return authority

                    with mock.patch.object(s, current, new=changed):
                        self.assertEqual(self.ask(link), (204, b""), part)

    def save_as_finished(self, **changes):
        """What the page saves of a finished quote: "generated" as before, with these changes."""
        payload = copy.deepcopy(self.quote.payload)
        payload["quote_session"]["status"] = {"quote_generated": True}
        payload["quote_session"]["draft_state"].update(changes)
        self.quote.storage.create_or_update_quote_session(payload)

    def test_a_changed_picture_or_booth_size_makes_it_anew(self):
        # Neither is part of the proof's own check, so the link still gives the file; only these marks say it is old.
        picture = {"name": "synthetic.png", "type": "image/png", "size": 9, "content_fingerprint": "sha256:" + "a" * 64}
        for mode in ("local", "database"):
            with self.finished_quote(mode) as (link, content):
                self.save_as_finished()
                self.assertEqual(self.ask(link), (200, content), "a save that changes nothing")
                for changes in ({"images": [picture]}, {"boothDimensions": {"width": 9, "depth": 3}}):
                    self.save_as_finished(**changes)
                    self.assert_made_anew(link, content, str(list(changes)))

    def test_a_changed_line_makes_it_anew(self):
        for mode in ("local", "database"):
            with self.finished_quote(mode) as (link, _content):
                [row] = self.quote.payload["quote_session"]["draft_state"]["outputRows"]
                self.save_as_finished(outputRows=[{**row, "description": "Another synthetic row"}], outputRevision=1)
                self.assertNotEqual(self.ask(link)[0], 200)

    def test_only_a_link_that_names_its_file_is_answered(self):
        for mode in ("local", "database"):
            with self.finished_quote(mode) as (link, _content):
                self.assertEqual(self.quote.request(link.split("?")[0] + "?only=as-made-now")[0], 404)

    def test_someone_not_signed_in_is_told_nothing(self):
        with self.finished_quote("database") as (link, _content):
            self.assertEqual(self.ask(link, unauthenticated=True)[0], 401)


if __name__ == "__main__":
    unittest.main()
