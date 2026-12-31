"""A save that staff did not cause never takes a finished quote's total or files away (#250).

A page that learned that a finished quote's prices need a review, or that its company profile is gone, saves the quote as
it stands on that page. The server compares that draft with the one it holds: with nothing of staff's own in it, the quote
stays as it is. In file, SQLite and PostgreSQL storage. The page's own journeys: tests/test_finished_quote_kept_browser.py.
"""
import contextlib
import copy
import itertools
import sqlite3
import unittest
from unittest import mock

from tests import test_generation_admission as admission
from tests import test_quote_line_decisions as lines
from tests import test_runtime_privilege_contract as runtime

s = admission.s
# The page's own links to its files: none before the first run, then the one that a run gave it.
NO_LINKS = {"downloadFile": None, "pdfFile": None, "downloadFileRevision": -1, "pdfFileRevision": -1}
EXCEL_LINK = {"downloadFile": {"name": "quotation.xlsx", "url": "/api/quote-sessions/synthetic/download/xlsx?v=synthetic", "output_revision": 0}, "downloadFileRevision": 0}
PDF_LINK = {"pdfFile": {"name": "quotation.pdf", "url": "/api/quote-sessions/synthetic/view/pdf?v=synthetic", "output_revision": 0}, "pdfFileRevision": 0}
TOTALS = {"currency": "SGD", "tax_label": "GST", "tax_rate": 0.09, "subtotal": 100.0, "tax_amount": 9.0, "grand_total": 109.0}


def review(reason="pricing_reference_digest_mismatch"):
    return {
        "schema": s.QUOTE_COMMERCIAL_REVIEW_SCHEMA, "version": s.QUOTE_COMMERCIAL_REVIEW_VERSION,
        "status": s.QUOTE_COMMERCIAL_REVIEW_STATUS, "reason_code": reason,
        "blocked_identity": {"id": "", "source": ""},
    }


class FinishedQuoteKeptTest(unittest.TestCase):
    modes = ("file", "object", "database")
    # The comparison is the same everywhere: a file, and live's own database with its files kept apart.
    live_modes = modes[:2]
    flow_type = admission.GenerationAdmissionTest

    def flow(self):
        return self.flow_type()

    def finished(self, flow, *, by_an_earlier_page=False, sorted_by_an_earlier_page=False):
        """The quote with a total, one row at a catalogue price and one Included, and its Excel."""
        draft = flow.payload["quote_session"]["draft_state"]
        digest = "sha256:" + "a" * 64
        row = draft["outputRows"][0]
        draft["outputRows"] = [
            {**row, "source_basis_line_id": "carpet", "pricing_authority": {
                "variant": "catalog", "price": 100, "currency": "SGD", "catalog_item_id": "synthetic-carpet", "catalog_digest": digest,
                "catalog_description": row["description"], "catalog_section": "Floor Design", "catalog_unit": "sqm", "catalog_source": "company"}},
            {**row, "source_basis_line_id": "door", "description": "Synthetic door", "unit": "nos", "amount": 0,
             "price_mode": "Included", "pricing_authority": {"variant": "included"}},
        ]
        draft.update({"pricingMatches": [], "clarificationFileSignature": "", **NO_LINKS})
        if sorted_by_an_earlier_page:
            # The release before this one saved the rows in the order Sort by showed them in: here the last place first.
            rows = [{**row, "basis_order": 100001 + index, "source_basis_line_id": f"line-{index}"} for index, row in enumerate(draft["outputRows"])]
            draft["outputRows"] = rows[::-1]
            line = {"description": "Synthetic line", "quantity": 1, "unit": "nos"}
            draft["lineItems"] = [{**line, "basis_order": row["basis_order"], "source_basis_line_id": row["source_basis_line_id"]} for row in rows[::-1]]
            draft["originalOutputRows"] = copy.deepcopy(rows)
        if by_an_earlier_page:
            # As the release before this one saves it: the rows a second time, and no clarificationFileSignature.
            draft["pricingMatches"] = copy.deepcopy(draft["outputRows"])
            del draft["clarificationFileSignature"]
        flow.payload["quote_session"]["commercials"] = dict(TOTALS)
        flow.payload["quote_session"]["status"] = {"quote_generated": True}
        self.save(flow, draft)
        run = admission.AdmissionRun(flow, "first").admit()
        self.assertEqual(run.finish()["status"], "completed")
        saved = flow.detail()
        self.assertEqual((saved["commercials"]["grand_total"], saved["status"]["quote_generated"], bool(flow.published_xlsx())), (109.0, True, True), saved["status"])
        return saved

    def save(self, flow, draft, **patch):
        session = {**copy.deepcopy(flow.payload["quote_session"]), "draft_state": copy.deepcopy(draft), "commercials": dict(TOTALS), **patch}
        return s.save_quote_session_from_browser({"quote_session": session, "expected_draft_version": flow.draft_version()}, flow.storage)

    def reviewed_after_a_run(self, flow):
        """The same after a run during which the price list changed: it gave the page its files, and the page's save of
        their links was refused for the review, so the stored draft has none (#167 row 12)."""
        return {**self.reviewed(flow), **EXCEL_LINK, **PDF_LINK}

    def reviewed(self, flow):
        """The draft as a page has it once it learned of the review: no catalogue price, no amount."""
        draft = copy.deepcopy(flow.payload["quote_session"]["draft_state"])
        draft.update({"pricingMatches": [], "clarificationFileSignature": "", "quoteCommercialReview": review(), "savedAt": "2026-09-10T00:00:00Z", "activeSidePanel": "customer", "workflowStage": "details_review"})
        for row in draft["outputRows"]:
            row.update({"amount": "", "display_price": "", "output_unit_locked": True})
            if row["pricing_authority"]["variant"] == "catalog":
                row["pricing_authority"] = {"variant": "historical"}
        return draft

    def test_a_save_with_nothing_of_staffs_own_leaves_the_quote_as_it_is(self):
        for mode in self.modes:
            flow = self.flow()
            with self.subTest(mode=mode), flow.case(mode):
                saved = self.finished(flow)
                before, sent = flow.metadata(), flow.payload["quote_session"]["draft_state"]
                gone_profile = {"quote_company_profile": {"id": "", "display_name": "Another company"}}
                for how, draft, patch in (
                    ("a pricing review", self.reviewed(flow), {}),
                    ("a pricing review after a run", self.reviewed_after_a_run(flow), {}),
                    ("a pricing review after a run for an Excel", {**self.reviewed(flow), **EXCEL_LINK}, {}),
                    ("a company profile that is gone", {**sent, "workflowStage": "generating"}, gone_profile),
                    ("a company profile that is gone after a run", {**sent, **EXCEL_LINK, **PDF_LINK}, gone_profile),
                    ("only a sort", {**sent, "outputSortMode": "name"}, {}),
                ):
                    with self.subTest(how=how):
                        answer = self.save(flow, draft, **patch)
                        self.assertEqual(flow.metadata(), before)
                        # The page goes on from this answer as from any save.
                        self.assertEqual((answer["draft_version"], answer["commercials"]["grand_total"], answer["status"]["quote_generated"]),
                                         (saved["draft_version"], 109.0, True))
                        self.assertEqual(answer["pricing_ledger"], saved["pricing_ledger"])
                        self.assertNotIn("draft_state", answer)
                        self.assertTrue(flow.published_xlsx())

    def test_a_quote_finished_on_the_earlier_release_is_kept_as_well(self):
        for mode in self.live_modes:
            flow = self.flow()
            with self.subTest(mode=mode), flow.case(mode):
                self.finished(flow, by_an_earlier_page=True)
                before = flow.metadata()
                self.assertTrue(before["draft_state"]["pricingMatches"])
                sent = {**flow.payload["quote_session"]["draft_state"], "pricingMatches": [], "clarificationFileSignature": "", "workflowStage": "generating"}
                for how, draft in (("a pricing review", self.reviewed(flow)), ("a company profile that is gone", sent)):
                    with self.subTest(how=how):
                        self.save(flow, draft)
                        self.assertEqual(flow.metadata(), before)

    def test_a_quote_finished_with_a_sort_on_the_earlier_release_is_kept_as_well(self):
        def by_place(draft):
            for rows in ("outputRows", "lineItems"):
                draft[rows].sort(key=lambda row: row["basis_order"])
            draft["outputErrors"] = ["Row 1: Quantity must be greater than 0."]  # as a later release's page says of the same row
            return draft

        def swapped(rows):
            def change(draft):
                for row in draft[rows]:
                    row["basis_order"] = 200003 - row["basis_order"]
            return change

        def repriced(draft):
            draft["outputRows"][1]["quantity"] = 7

        def a_row_deleted(draft):
            draft["outputRows"].pop()

        changes = {"repriced": repriced, "deleted": a_row_deleted, **{f"{rows} swapped": swapped(rows) for rows in ("outputRows", "lineItems", "originalOutputRows")}}

        for mode in self.live_modes:
            flow = self.flow()
            with self.subTest(mode=mode), flow.case(mode):
                self.finished(flow, sorted_by_an_earlier_page=True)
                before = flow.metadata()
                sent = flow.payload["quote_session"]["draft_state"]
                for how, draft in (("a pricing review", self.reviewed(flow)), ("Next", {**copy.deepcopy(sent), "workflowStage": "generating"})):
                    with self.subTest(how=how):
                        draft = by_place(draft)
                        self.assertNotEqual([row["basis_order"] for row in draft["outputRows"]], [row["basis_order"] for row in sent["outputRows"]])
                        self.save(flow, draft)
                        self.assertEqual(flow.metadata(), before)
                        for what, change in changes.items():
                            changed = copy.deepcopy(draft)
                            change(changed)
                            with self.subTest(change=what):
                                self.assertTrue(self.reaches_storage(flow, changed), "what staff changed would be dropped")

    def reaches_storage(self, flow, draft, **patch):
        """Whether the server goes on to write this save. Nothing is written, so one finished quote serves every case."""
        class Written(Exception):
            pass

        with mock.patch.object(type(flow.storage), "create_or_update_quote_session", side_effect=Written):
            try:
                self.save(flow, draft, **patch)
            except Written:
                return True
        return False

    def test_what_staff_change_is_saved(self):
        def reworded(draft):
            draft["outputRows"][0]["description"] = "Synthetic other wording"

        def recounted(draft):
            draft["outputRows"][0]["quantity"] = 7

        def priced(draft):
            draft["outputRows"][0]["pricing_authority"] = {"variant": "manual", "price": 80, "currency": "SGD"}

        def unpriced(draft):
            draft["outputRows"][1].update({"price_mode": "Priced", "pricing_authority": {"variant": "historical"}})

        def deleted(draft):
            draft["outputRows"].pop()

        def reordered(draft):
            draft["outputRows"].reverse()

        def customer(draft):
            draft["quoteDetails"]["project_number"] = "SQ-CHANGED"

        def customer_cleared(draft):
            draft["quoteDetails"]["project"]["title"] = ""

        for mode in self.live_modes:
            flow = self.flow()
            with self.subTest(mode=mode), flow.case(mode):
                saved = self.finished(flow)
                self.assertTrue(saved["draft_state"]["quoteDetails"]["project"]["title"])
                for start in (self.reviewed, self.reviewed_after_a_run, lambda flow: copy.deepcopy(flow.payload["quote_session"]["draft_state"])):
                    for change in (reworded, recounted, priced, unpriced, deleted, reordered, customer, customer_cleared):
                        draft = start(flow)
                        change(draft)
                        with self.subTest(change=change.__name__, start=start.__name__):
                            self.assertTrue(self.reaches_storage(flow, draft), "what staff changed would be dropped")
                draft = self.reviewed_after_a_run(flow)
                customer(draft)
                answer = self.save(flow, draft)
                self.assertNotEqual(answer["draft_version"], saved["draft_version"], "what staff changed was dropped")
                self.assertEqual(flow.metadata()["draft_state"]["quoteDetails"]["project_number"], "SQ-CHANGED")
                self.assertIsNone(answer["commercials"]["grand_total"], "a price in review still counts")
                self.assertIsNone(flow.published_xlsx(), "a file that the quote no longer says is still offered")

    def test_a_typed_price_or_wording_in_any_row_list_is_saved(self):
        flow = self.flow()
        with flow.case(self.modes[0]):
            draft = flow.payload["quote_session"]["draft_state"]
            row = {"source_basis_line_id": "held", "description": "Synthetic held row", "quantity": 2, "unit": "nos", "unit_price_override": 5}
            draft["heldOutput"] = {"rows": [dict(row)], "confirmedRows": [dict(row)]}
            draft["lineItems"], draft["originalOutputRows"] = [dict(row)], [dict(row)]
            self.finished(flow)
            kept = flow.metadata()["draft_state"]
            for path in (("lineItems",), ("outputRows",), ("originalOutputRows",), ("heldOutput", "rows"), ("heldOutput", "confirmedRows")):
                for field, value in (("description", "Synthetic other wording"), ("unit_price_override", 6), ("description", ""), ("synthetic_new_field", "x")):
                    draft = self.reviewed(flow)
                    rows, stored = draft, kept
                    for key in path:
                        rows, stored = rows[key], (stored or {}).get(key)
                    if not stored:
                        continue
                    rows[0][field] = value
                    with self.subTest(path=path, field=field, value=value):
                        self.assertTrue(self.reaches_storage(flow, draft), "what staff changed would be dropped")

    def test_every_field_that_is_not_the_pages_own_counts(self):
        # The page's own: where it is, when it saved, how it sorts the rows and what it says of them; and the second copy of the rows.
        own = {"savedAt", "activeAppView", "activeSidePanel", "firstUnfinishedStep", "workflowStage", "outputSortMode", "outputErrors", "pricingMatches", "quoteCommercialReview"}
        flow = self.flow()
        with flow.case(self.modes[0]):
            self.finished(flow)
            existing, reviewed = flow.metadata(), self.reviewed(flow)
            for start, in_review in ((flow.payload["quote_session"]["draft_state"], False), (reviewed, True)):
                same = {**copy.deepcopy(start), "version": existing["draft_state"].get("version", start.get("version"))}
                self.assertFalse(self.reaches_storage(flow, same))
                for key in sorted((set(same) | {"analysisFindings", "boothDimensions", "knownDetailsSize", "clarificationFileSignature", "syntheticLaterField"}) - own):
                    before = same.get(key)
                    changes = ["synthetic"] if not before else [None] if not isinstance(before, (list, dict)) else [type(before)()]
                    # The links to the files are the page's own in a save that can only take them away.
                    for value, links_count in itertools.product(changes, (True, False)):
                        with self.subTest(key=key, value=value, in_review=in_review, links_count=links_count):
                            left = s.quote_draft_as_staff_left_it({**same, key: value}, same, in_review=in_review, links_count=links_count)
                            self.assertEqual(left, key in NO_LINKS and not links_count, "a change of this field would be lost")

    def test_the_links_of_a_run_are_saved(self):
        """A page that can go on saves the links to the files a run gave it; only a save that takes away leaves them out."""
        flow = self.flow()
        with flow.case(self.modes[0]):
            self.finished(flow)
            draft = flow.payload["quote_session"]["draft_state"]
            profile = flow.metadata()["quote_company_profile"]
            self.assertTrue(profile["id"])
            for links in (EXCEL_LINK, PDF_LINK):
                with self.subTest(links=sorted(links)):
                    self.assertTrue(self.reaches_storage(flow, {**draft, **links}, quote_company_profile=profile))
                    self.assertFalse(self.reaches_storage(flow, {**draft, **links}, quote_company_profile={"id": "", "display_name": "Another company"}))

    file_record = {"session_file_key": "synthetic-file", "file_role": "reference", "name": "plan.png", "type": "image/png",
                   "data_url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="}

    def test_an_added_file_is_saved(self):
        for mode in self.live_modes:
            flow = self.flow()
            with self.subTest(mode=mode), flow.case(mode):
                saved = self.finished(flow)
                draft = flow.payload["quote_session"]["draft_state"]
                self.assertFalse(self.reaches_storage(flow, draft, draft_files=[]), "the same file list counts as a change")
                added = self.save(flow, draft, draft_files=[self.file_record])
                self.assertNotEqual(added["draft_version"], saved["draft_version"])
                self.assertEqual(len(flow.storage.quote_session_file_checksums(flow.session_id)), 1)

    def test_a_removed_file_does_not_come_back(self):
        flow = self.flow()
        with flow.case(self.modes[0]):
            draft = flow.payload["quote_session"]["draft_state"]
            self.save(flow, draft, draft_files=[self.file_record])
            self.finished(flow)
            self.assertFalse(self.reaches_storage(flow, draft, draft_files=[self.file_record]), "the same file counts as a change")
            self.assertTrue(self.reaches_storage(flow, draft, draft_files=[]), "a removed file would come back")

    def test_a_new_name_in_the_list_alone_is_saved(self):
        """The Dashboard's own names are saved beside the draft, so they count too."""
        flow = self.flow()
        with flow.case(self.modes[0]):
            self.finished(flow)
            draft = flow.payload["quote_session"]["draft_state"]
            self.assertTrue(self.reaches_storage(flow, draft, customer_summary={"project_name": "Synthetic new project"}))

    def test_a_name_too_long_for_the_list_is_no_change(self):
        """The list keeps 160 characters of a name, trimmed: one cut at a space is the same name all the same."""
        flow = self.flow()
        with flow.case(self.modes[0]):
            at_a_space = "Synthetic ".ljust(159, "x") + " Pte Ltd"
            cut = ("project_name", "customer_name", "show_name")
            flow.payload["quote_session"]["customer_summary"] = dict.fromkeys(cut, at_a_space)
            self.finished(flow)
            names = {**flow.metadata()["customer_summary"], **dict.fromkeys(cut, at_a_space)}
            draft = flow.payload["quote_session"]["draft_state"]
            self.assertFalse(self.reaches_storage(flow, draft, customer_summary=names), "the same names count as a change")
            for key in cut:
                with self.subTest(key=key):
                    self.assertTrue(self.reaches_storage(flow, draft, customer_summary={**names, key: "Synthetic other name"}))

    def test_a_quote_without_a_total_or_a_file_is_saved_as_before(self):
        flow = self.flow()
        with flow.case(self.modes[0]):
            before = flow.detail()
            answer = self.save(flow, {**flow.payload["quote_session"]["draft_state"], "workflowStage": "completed"})
            self.assertNotEqual(answer["draft_version"], before["draft_version"])


class ActivityRecordTest(unittest.TestCase):
    def test_the_activity_record_tells_a_save_that_changed_nothing_from_a_stored_one(self):
        with lines.DatabaseBackend(self).running() as backend:
            quote = lines.QuoteLineDecisionsTest("setUp").base_payload(backend, "quote-kept-record")
            quote["commercials"] = dict(TOTALS)
            draft = quote["draft_state"]

            def saved(version, page_saves=None, **patch):
                status, body = backend.call("POST", "/api/quote-sessions", {**quote, **patch, "expected_draft_version": version},
                                            {s.PAGE_SAVES.HEADER: page_saves} if page_saves else None)
                self.assertEqual((status, body.get("status")), (200, "saved"), body)
                return body["quote_session"]["draft_version"]

            version = saved("")
            self.assertEqual(saved(version, draft_state={**draft, "quoteCommercialReview": review()}), version)
            words = {**draft, "clarifications": "Synthetic new words"}
            page = "a" * 32
            newer = saved(version, f"{page}:1-1", draft_state=words)
            self.assertNotEqual(newer, version)
            # The answer to that save was lost: the page still names the version before it.
            self.assertEqual(saved(version, f"{page}:1-2", draft_state={**words, "quoteCommercialReview": review()}), newer)
            with contextlib.closing(sqlite3.connect(backend.fixture.root / "db.sqlite3")) as connection:
                purposes = connection.execute("select purpose from sqag_telemetry_events where purpose like 'quote_session_%' order by source_sequence").fetchall()
        self.assertEqual([purpose for purpose, in purposes], ["quote_session_saved", "quote_session_unchanged", "quote_session_saved", "quote_session_unchanged"])


@unittest.skipUnless(runtime.postgres_test_enabled(), "real disposable PostgreSQL-17 service is not configured")
class FinishedQuoteKeptPostgresTest(FinishedQuoteKeptTest):
    modes = live_modes = ("object",)
    flow_type = admission.GenerationAdmissionPostgresTest

    @classmethod
    def setUpClass(cls):
        cls.flow_type.setUpClass()

    def flow(self):
        flow = self.flow_type()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        return flow


if __name__ == "__main__":
    unittest.main()
