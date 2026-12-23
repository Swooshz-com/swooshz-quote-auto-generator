"""#446: one draft works its captured pricing reference out once, however many steps read it.

Both storage modes, because live keeps its references in the database. Work is counted in builds of one row, so a
slow machine cannot fail it. Synthetic data, SQLite and a mocked provider only.
"""
import collections
import contextlib
import copy
import json
import random
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from tests import test_duplicate_rows as drafts
from tests import test_pricing_catalog_prompt as catalog_prompt

webapp = drafts.webapp
ROWS = 12
# Once when the draft captures the reference and once when its end checks that the live one still is the same; between
# them once each for the catalogue, its lookup, the AI's rows and the priced rows.
BUILDS_OF_A_DRAFT = 6


def rows(price=10, words="synthetic module"):
    return [{
        "id": catalog_prompt.row_id(number), "section": "Synthetic", "description": f"nos {words} {number:03d}",
        "unit_hint": "nos", "internal_cost": price + number, "markup_multiplier": 1.5,
        "match_terms": [f"{words} {number:03d}"], "object_families": [f"{words} {number:03d}"],
    } for number in range(1, ROWS + 1)]


def signed_in(workspace):
    return catalog_prompt.existing.WebappServerTest().platform_auth_session(workspace)


def draft_scaffold():
    """The duplicate row tests' scaffold, made here so that its own tests do not run again in this module."""

    class DraftScaffold(drafts.DuplicateRowsDraftTest):
        """A full draft on a small reference, in file storage or in a database with one workspace per staff session."""

        def setUp(self):
            with mock.patch.object(catalog_prompt, "synthetic_rows", rows):
                super().setUp()

        def use_database(self):
            root = Path(self.enterContext(tempfile.TemporaryDirectory()))
            url = f"sqlite:///{(root / 'storage.sqlite3').as_posix()}"
            self.enterContext(mock.patch.object(webapp, "configured_storage_mode", return_value="database"))
            webapp.apply_sqag_storage_migrations(url)
            self.enterContext(mock.patch.object(
                webapp, "app_storage_for_auth_session",
                side_effect=lambda session: webapp.DatabaseSqagStorage(url, webapp.platform_workspace_id_from_auth_session(session), "admin", "staff-test")))
            self.enterContext(mock.patch.object(webapp, "profile_defaults_source_for_payload", return_value={}))
            self.enterContext(mock.patch.object(webapp, "protected_ai_draft_mode_enabled", return_value=False))

        def save(self, items, workspace=None):
            reference = webapp.normalize_pricing_reference_payload(
                {"id": catalog_prompt.REFERENCE_ID, "label": "Synthetic", "currency": "SGD", "items": items})
            if workspace is None:
                webapp.save_pricing_reference_pack(reference)
            else:
                webapp.app_storage_for_auth_session(signed_in(workspace)).save_pricing_reference(reference)

        def run_draft(self, workspace=None, **payload):
            request = {**self.payload(), "pricing_reference_source": "company" if workspace else "local", **payload}
            result = webapp.draft_quote_core(request, signed_in(workspace) if workspace else None).result
            if result["status"] != "drafted":
                raise AssertionError(result)
            return result

    return DraftScaffold("draft")


def prices(result):
    return {row["source_basis_line_id"]: row["pricing_authority"].get("price") for row in result["line_items"]}


class DraftReferenceReadingsTest(unittest.TestCase):
    def scaffold(self, workspace=None):
        scaffold = draft_scaffold()
        self.addCleanup(scaffold.doCleanups)
        scaffold.setUp()
        if workspace:
            scaffold.use_database()
        scaffold.save(rows(), workspace)
        scaffold.reply_lines = [
            drafts.line("matched-3", 3), drafts.line("matched-7", 7, "near entrance"),
            {**drafts.line("unmatched", 1, keyword=False), "text": "curved synthetic bench with shelf"}]
        return scaffold

    @contextlib.contextmanager
    def counted_builds(self):
        """How many times each row of a reference is built."""
        enrichment, builds = webapp.pricing_reference_enrichment, collections.Counter()
        build = enrichment.enrich_pricing_reference_item

        def counted(item):
            builds[item.get("id")] += 1
            return build(item)

        with mock.patch.object(enrichment, "enrich_pricing_reference_item", counted):
            yield builds

    def test_one_draft_builds_the_reference_once_for_all_its_steps(self):
        for workspace in (None, "workspace-a"):
            scaffold = self.scaffold(workspace)
            for lines in (scaffold.reply_lines[:1], scaffold.reply_lines):
                with self.subTest(storage="database" if workspace else "files", lines=len(lines)):
                    scaffold.reply_lines = lines
                    with self.counted_builds() as builds:
                        result = scaffold.run_draft(workspace)
                    self.assertEqual(len(result["line_items"]), len(lines))
                    self.assertEqual(result["line_items"][0]["pricing_authority"]["variant"], "catalog")
                    self.assertEqual(set(builds), {row["id"] for row in rows()})
                    self.assertEqual(set(builds.values()), {BUILDS_OF_A_DRAFT})

    def test_a_step_reads_the_wording_of_a_row_with_an_old_style_id_once(self):
        # Each row the app numbers also goes by an old-style ID. The copy a step gets split the two into two rows, so
        # every step read the wording of each row twice (PR 662 G2 L1).
        for workspace in (None, "workspace-a"):
            scaffold = self.scaffold(workspace)
            steps = []
            read = webapp.CatalogEvidence.__init__

            def noted(evidence, catalog_items=None):
                read(evidence, catalog_items)
                steps.append(collections.Counter(row.identity for row in evidence._rows.values()))

            with self.subTest(storage="database" if workspace else "files"):
                with mock.patch.object(webapp.CatalogEvidence, "__init__", noted):
                    scaffold.run_draft(workspace)
                every_row = [step for step in steps if set(step) == {row["id"] for row in rows()}]
                self.assertGreater(len(every_row), 2, steps)
                self.assertEqual({count for step in every_row for count in step.values()}, {1})

    def test_the_next_draft_sees_a_saved_change(self):
        for workspace in (None, "workspace-a"):
            scaffold = self.scaffold(workspace)
            for price in (10, 50, 10):
                with self.subTest(storage="database" if workspace else "files", price=price):
                    scaffold.save(rows(price), workspace)
                    self.assertEqual(prices(scaffold.run_draft(workspace)),
                                     {"matched-3": (price + 3) * 1.5, "matched-7": (price + 7) * 1.5, "unmatched": None})

    def test_a_change_saved_during_a_draft_still_stops_it(self):
        for workspace in (None, "workspace-a"):
            scaffold = self.scaffold(workspace)
            reply = scaffold.reply

            def save_then_reply(request, **kwargs):
                scaffold.save(rows(99), workspace)
                return reply(request, **kwargs)

            scaffold.send.side_effect = save_then_reply
            with self.subTest(storage="database" if workspace else "files"):
                with self.assertRaisesRegex(AssertionError, "pricing_reference_digest_mismatch"):
                    scaffold.run_draft(workspace)

    def test_drafts_of_two_workspaces_at_once_keep_their_own_prices(self):
        scaffold = self.scaffold("workspace-a")
        scaffold.save(rows(500), "workspace-b")
        together = threading.Barrier(2)
        reply = scaffold.reply

        def reply_together(request, **kwargs):
            together.wait(timeout=60)  # Both drafts hold their reference by now, under the same reference and row IDs.
            return reply(request, **kwargs)

        scaffold.send.side_effect = reply_together
        for _ in range(2):
            with ThreadPoolExecutor(max_workers=2) as pool:
                running = {base: pool.submit(scaffold.run_draft, workspace)
                           for base, workspace in ((10, "workspace-a"), (500, "workspace-b"))}
                for base, draft in running.items():
                    self.assertEqual(prices(draft.result(timeout=120)),
                                     {"matched-3": (base + 3) * 1.5, "matched-7": (base + 7) * 1.5, "unmatched": None})


class CapturedReadingsTest(unittest.TestCase):
    """The readings themselves: the same as working them out afresh, and no caller's change reaches another."""

    @staticmethod
    def captured(items):
        detail = {"id": "synthetic", "source": "company", "currency": "SGD", "items": items, "digest_sha256": "sha256:" + "0" * 64}
        snapshot = webapp.PricingReferenceSnapshot(
            source="company", reference_id="synthetic", digest=detail["digest_sha256"], currency="SGD", detail_json=json.dumps(detail))
        return {"pricing_reference_id": "synthetic", "pricing_reference_source": "company", "_pricing_reference_snapshot": snapshot}

    @staticmethod
    def readings(payload):
        return {
            "lookup": webapp.pricing_catalog_runtime_lookup_for_payload(payload),
            "every row": webapp.local_pricing_reference_items(payload, include_unpriced=True),
            "priced rows": webapp.local_pricing_reference_items(payload),
        }

    def odd_rows(self, pick):
        numbers = (None, "", 0, -2, 7, 12.5, "12.50", "n/a", 9007199254740993, "9007199254740993", 0.1)
        words = (None, "", " ", "nos synthetic wall", "SQM  Synthetic \u5c55\u53f0 caf\u00e9", "m run rail; 3m, curved", "=1+1")
        lists = (None, "", [], ["", None, " wall "], ["synthetic wall", "SYNTHETIC wall"], "wall; rail", [7])
        visuals = (None, [], [{"source": "xl/media/wall.png", "anchor_row": "3"}], [{"path": "../x.png"}], "[]")
        return [item if pick.random() > 0.05 else pick.choice((None, "row", 5)) for item in ({
            "id": pick.choice((f"row-{number}", f"row-{number}", "row-0", "", None)), "section": pick.choice(words),
            "reference_section": pick.choice(words), "description": pick.choice(words), "unit_hint": pick.choice(words),
            "internal_cost": pick.choice(numbers), "markup_multiplier": pick.choice(numbers),
            "sale_unit_price": pick.choice(numbers), "category_order": pick.choice(numbers), "item_order": pick.choice(numbers),
            "aliases": pick.choice(lists), "match_terms": pick.choice(lists), "object_families": pick.choice(lists),
            "remarks": pick.choice(lists), "visual_references": pick.choice(visuals),
        } for number in range(pick.choice((1, 3, 9))))]

    def test_a_reading_is_what_working_the_rows_out_afresh_gives(self):
        pick, seen = random.Random(446), collections.Counter()
        for _ in range(300):
            payload = self.captured(self.odd_rows(pick))
            detail = payload["_pricing_reference_snapshot"].detail()
            afresh = {
                "lookup": webapp.pricing_catalog_runtime_lookup(webapp.pricing_reference_catalog_payload(detail)),
                **{name: webapp.pricing_reference_rows(detail, include_unpriced=unpriced, visual_base_dir=None)
                   for name, unpriced in (("every row", True), ("priced rows", False))},
            }
            for _again in range(2):
                # repr also tells 1 from 1.0 and True, and one order of rows or fields from another.
                self.assertEqual(repr(self.readings(payload)), repr(afresh))
            seen.update({name: len(reading) for name, reading in afresh.items()})
        self.assertGreater(min(seen.values()), 20, seen)
        self.assertGreater(seen["every row"], seen["priced rows"])

    def test_a_row_and_its_old_style_id_stay_one_row_in_every_copy(self):
        payload = self.captured(rows())
        snapshot = payload["_pricing_reference_snapshot"]
        afresh = webapp.pricing_catalog_runtime_lookup(webapp.pricing_reference_catalog_payload(snapshot.detail()))
        self.assertGreater(len(afresh), ROWS)
        first, second = (webapp.pricing_catalog_runtime_lookup_for_payload(payload) for _ in range(2))
        for lookup in (first, second):
            self.assertEqual(len({id(row) for row in lookup.values()}), ROWS)
            self.assertEqual({name: row["id"] for name, row in lookup.items()}, {name: row["id"] for name, row in afresh.items()})
        self.assertFalse({id(row) for row in first.values()} & {id(row) for row in second.values()})

    def test_a_changed_reading_reaches_no_other_caller(self):
        payload = self.captured(rows())
        expected = repr(self.readings(payload))
        for holder in (payload, copy.deepcopy(payload), {**payload}):
            changed = self.readings(holder)
            for row in (*changed["lookup"].values(), *changed["every row"], *changed["priced rows"]):
                row["description"] = "changed"
                row["match_terms"].append("changed")
            changed["lookup"].clear()
        self.assertEqual(repr(self.readings(payload)), expected)

    def test_readings_go_with_their_own_captured_reference(self):
        first, second = self.captured(rows(10)), self.captured(rows(500))
        self.readings(first)
        self.assertEqual(self.readings(second)["priced rows"][0]["internal_cost"], 501)
        self.assertIsNot(first["_pricing_reference_snapshot"].readings, second["_pricing_reference_snapshot"].readings)
        # A payload that now selects another reference gets nothing from the captured one.
        self.assertEqual(webapp.local_pricing_reference_items({**first, "pricing_reference_id": "another"}), [])


if __name__ == "__main__":
    unittest.main()
