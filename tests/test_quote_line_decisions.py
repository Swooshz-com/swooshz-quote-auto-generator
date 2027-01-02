"""A tick or X saves only the lines it changed (#429): POST /api/quote-sessions/line-decisions.

The route merges a click's line decisions into the saved draft under the same version check and ledger lock
as a whole-quote save, and then saves it the same way. Driven over HTTP on local file storage and on database
storage (SQLite), with synthetic quotes only: no live system, provider or paid AI.
"""
from __future__ import annotations

import contextlib
import copy
import http.client
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import test_webapp as existing
from tests.publication_storage_support import PublicationStorageCases, s

ROUTE = "/api/quote-sessions/line-decisions"
SECTIONS = [
    {"id": "synthetic-floors", "title": "Floors", "lines": [
        {"id": "ld-carpet", "tag": "Include", "text": "Synthetic carpet across the booth floor"},
        {"id": "ld-vinyl", "source_line_item_id": "item-vinyl", "tag": "Exclude", "text": "Synthetic vinyl strip by the counter"},
    ]},
    {"id": "synthetic-features", "title": "Features", "lines": [
        {"id": "ld-sculpture", "tag": "Custom", "custom_pricing": True, "custom_confirmed": False,
         "text": "Synthetic kinetic sculpture for the corner"},
        {"id": "ld-banner", "tag": "Include", "text": "Synthetic hanging banner over the stand"},
    ]},
]
ROWS = [
    {"source_basis_line_id": "ld-carpet", "description": "Synthetic carpet", "quantity": 36, "unit": "sqm"},
    {"source_basis_line_id": "item-vinyl", "description": "Synthetic vinyl strip", "quantity": 4, "unit": "m"},
    {"source_basis_line_id": "ld-sculpture", "description": "Synthetic kinetic sculpture", "quantity": 1, "unit": "nos",
     "unmatched_pricing_offer": "synthetic-offer-token-1"},
    {"source_basis_line_id": "ld-banner", "description": "Synthetic hanging banner", "quantity": 1, "unit": "nos"},
]


# What QuoteLineDecisionsTest.block_marks_as_saved gives.
BLOCK_MARKS = [{"ld-vinyl": None, "ld-banner": "Unmatched"}, {"ld-carpet": None, "ld-vinyl": None, "ld-banner": "Unmatched"},
               {"ld-carpet": None, "ld-vinyl": None, "ld-banner": None}]


def decisions(version, session_id, **overrides):
    """What the browser sends when the sculpture is ticked (its offer deferred), the vinyl is ticked back in
    (saved as excluded with its mark) and the banner is X'd, with Output cleared."""
    body = {
        "session_id": session_id,
        "expected_draft_version": version,
        "lines": [
            {"section_id": "synthetic-features", "id": "ld-sculpture", "source_line_item_id": "", "tag": "Custom",
             "custom_pricing": True, "custom_confirmed": True},
            {"section_id": "synthetic-floors", "id": "ld-vinyl", "source_line_item_id": "item-vinyl", "tag": "Exclude",
             "custom_confirmed": False},
            {"section_id": "synthetic-features", "id": "ld-banner", "source_line_item_id": "", "tag": "Exclude",
             "custom_confirmed": False},
        ],
        "line_items": [
            {"source_basis_line_id": "ld-sculpture", "deferred_pricing": "synthetic-offer-token-1",
             "unmatched_pricing_offer": "synthetic-offer-token-1", "reincluded_catalog_selection": None},
            {"source_basis_line_id": "item-vinyl", "deferred_pricing": None, "unmatched_pricing_offer": None,
             "reincluded_catalog_selection": "synthetickey1"},
        ],
        "draft": {"basisConfirmed": False, "outputRevision": 4, "outputRows": [], "originalOutputRows": []},
    }
    body.update(overrides)
    return body


def whole_draft_after_decisions(draft):
    """The same click as one whole-quote save would carry it."""
    draft = copy.deepcopy(draft)
    lines = {line["id"]: line for section in draft["quoteBasisSections"] for line in section["lines"]}
    lines["ld-sculpture"].update(tag="Custom", custom_pricing=True, custom_confirmed=True)
    lines["ld-vinyl"].update(tag="Exclude", custom_confirmed=False)
    lines["ld-banner"].update(tag="Exclude", custom_confirmed=False)
    rows = {row["source_basis_line_id"]: row for row in draft["lineItems"]}
    rows["ld-sculpture"]["deferred_pricing"] = "synthetic-offer-token-1"
    rows["item-vinyl"]["reincluded_catalog_selection"] = "synthetickey1"
    draft.update(basisConfirmed=False, outputRevision=4, outputRows=[], originalOutputRows=[])
    # The browser sends the basis text its sections give; the server checks and rebuilds it from them.
    draft.pop("quoteBasis", None)
    return draft


def comparable(metadata):
    """A saved quote with its identity and save times left out."""
    metadata = copy.deepcopy(metadata)
    for key in ("session_id", "created_at", "updated_at"):
        metadata.pop(key, None)
    metadata["draft_state"].pop("savedAt", None)
    for row in (metadata.get("pricing_ledger") or {}).get("rows", {}).values():
        row.pop("changed_at", None)
    return metadata


class LocalBackend:
    name = "local"

    def __init__(self, case):
        self.case = case

    @contextlib.contextmanager
    def running(self):
        with tempfile.TemporaryDirectory(dir=existing.test_temp_root()) as tmp:
            self.data_root, log_root = Path(tmp) / "data", Path(tmp) / "_logs" / "app"
            env = existing.isolated_env(QUOTE_DATA_ROOT=str(self.data_root), QUOTE_OUTPUT_ROOT=str(Path(tmp) / "output"),
                                        QUOTE_LOG_ROOT=str(log_root))
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch.object(s, "configured_data_root", return_value=self.data_root),
                mock.patch.object(s, "configured_log_root", return_value=log_root),
                existing.LocalRunnerServer() as self.runner,
            ):
                self.fixture = existing.WebappServerTest()
                session = self.fixture.http_json(self.runner, "GET", "/api/session")
                self.case.assertEqual(session["status"], 200, session)
                self.headers = {"Origin": self.runner.base_url, session["body"]["csrf_header"]: session["body"]["csrf_token"]}
                yield self

    def call(self, method, path, body=None, extra=None):
        response = self.fixture.http_json(self.runner, method, path, body=body,
                                          headers={**(self.headers if body is not None else {}), **(extra or {})})
        return response["status"], response["body"]

    def record_path(self, session_id):
        return self.data_root / "quote-sessions" / session_id / "quote-session.json"

    def raw(self, session_id):
        return self.record_path(session_id).read_bytes()

    def metadata(self, session_id):
        return json.loads(self.raw(session_id))


class DatabaseBackend:
    name = "database"

    def __init__(self, case):
        self.case = case

    @contextlib.contextmanager
    def running(self):
        class Publication(PublicationStorageCases, unittest.TestCase):
            pass

        fixture = Publication("reopen")
        fixture.database_url = None
        with fixture.case("memory"):
            self.fixture = fixture
            yield self

    def call(self, method, path, body=None, extra=None):
        cookie = f"{s.SESSION_COOKIE_NAME}={s.signed_cookie_value(self.fixture.auth)}"
        headers = {"Cookie": cookie, **(extra or {})}
        if body is not None:
            headers.update({"Content-Type": "application/json", "Origin": self.fixture.runner.base_url,
                            s.configured_csrf_header_name(): s.csrf_token_for_cookie_header(cookie)})
        host, port = self.fixture.runner.server.server_address[:2]
        connection = http.client.HTTPConnection(host, port, timeout=60)
        try:
            connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            response = connection.getresponse()
            text = response.read().decode("utf-8")
        finally:
            connection.close()
        return response.status, json.loads(text) if text else {}

    def raw(self, session_id):
        return json.dumps(self.metadata(session_id), sort_keys=True).encode()

    def metadata(self, session_id):
        return self.fixture.reopen()._read_quote_session_metadata(session_id)[0]


class QuoteLineDecisionsTest(unittest.TestCase):
    backends = (LocalBackend, DatabaseBackend)

    def setUp(self):
        existing.own_request_counts(self)

    def base_payload(self, backend, session_id):
        """A quote saved as the browser saves it (currentQuoteSessionPayload): summaries plus the draft."""
        generation = existing.WebappServerTest()._run466_payload(session_id, "Synthetic output row", 3, quote_generated=False,
                                                                 workflow_stage="basis_review")
        if backend.name == "database":
            # One saved profile and pricing reference for every quote of the case, so two quotes compare whole.
            if not getattr(backend, "bound", None):
                existing.bind_database_publication_authority(backend.fixture.storage, generation, suffix="ld")
                backend.bound = {key: copy.deepcopy(generation[key]) for key in (
                    "profile_id", "profile_source", "pricing_reference_id", "pricing_reference_source", "pricing_reference")}
                backend.bound["basis"] = copy.deepcopy(generation["quote_session"]["draft_state"]["quoteDetails"]["commercial_snapshot"]["pricing_basis"])
            generation.update({key: copy.deepcopy(value) for key, value in backend.bound.items() if key != "basis"})
            generation["quote_session"]["draft_state"]["quoteDetails"]["commercial_snapshot"]["pricing_basis"] = copy.deepcopy(backend.bound["basis"])
        draft = generation["quote_session"]["draft_state"]
        details = draft["quoteDetails"]
        # A browser keeps the logo as a saved file and never sends its data in a quote save.
        details["company"].pop("logo_data_url", None)
        details["commercial_snapshot"]["presence"] = {
            key: "captured" if s.quote_commercial_value_is_present(value) else "intentional_empty"
            for key, value in s.quote_commercial_snapshot_raw_values(details).items()
        }
        draft.update(quoteBasisSections=copy.deepcopy(SECTIONS), lineItems=copy.deepcopy(ROWS), basisConfirmed=False,
                     originalOutputRows=copy.deepcopy(draft["outputRows"]), profileId=generation["profile_id"],
                     pricingReferenceId=generation["pricing_reference_id"],
                     pricingReferenceSource=generation["pricing_reference_source"])
        return {
            "session_id": session_id,
            "customer_summary": {"customer_name": details["client"].get("name", ""), "project_name": details["project"].get("title", ""),
                                 "show_name": "", "project_number": details["project_number"], "event_or_project_date": details["quote_date"]},
            "quote_company_profile": {"id": generation["profile_id"], "display_name": "Synthetic profile"},
            "pricing_reference": {"id": generation["pricing_reference_id"], "display_name": "Synthetic pricing",
                                  "source": generation["pricing_reference_source"]},
            "commercials": {"currency": "SGD", "tax_label": "GST", "tax_rate": 0.09, "exchange_rate": 1,
                            "subtotal": None, "tax_amount": None, "grand_total": None},
            "status": {"quote_generated": False},
            "draft_state": draft,
        }

    def create(self, backend, session_id):
        payload = self.base_payload(backend, session_id)
        status, body = backend.call("POST", "/api/quote-sessions", {**payload, "expected_draft_version": ""})
        self.assertEqual(status, 200, body)
        return payload, body["quote_session"]["draft_version"]

    def test_line_save_matches_a_whole_quote_save_of_the_same_click(self):
        for backend_class in self.backends:
            with self.subTest(storage=backend_class.name), backend_class(self).running() as backend:
                payload, whole_version = self.create(backend, "quote-ld-whole")
                _, line_version = self.create(backend, "quote-ld-lines")
                saved_draft = backend.metadata("quote-ld-whole")["draft_state"]
                whole = {**copy.deepcopy(payload), "draft_state": whole_draft_after_decisions(saved_draft)}
                status, saved_whole = backend.call("POST", "/api/quote-sessions", {**whole, "expected_draft_version": whole_version})
                self.assertEqual(status, 200, saved_whole)
                request = decisions(line_version, "quote-ld-lines")
                status, saved_lines = backend.call("POST", ROUTE, request)
                self.assertEqual(status, 200, saved_lines)
                self.assertEqual(saved_lines["status"], "saved")
                session = saved_lines["quote_session"]
                self.assertNotIn("draft_state", session, "the answer carries the whole quote back")
                self.assertRegex(session["draft_version"], r"^[0-9a-f]{64}$")
                self.assertNotEqual(session["draft_version"], line_version)
                self.assertEqual(comparable(backend.metadata("quote-ld-lines")), comparable(backend.metadata("quote-ld-whole")))
                # A few KB against the whole quote.
                self.assertLess(len(json.dumps(request)), 2048)
                self.assertGreater(len(json.dumps(whole)), 4 * len(json.dumps(request)))

                # Reopened (reload or another browser): the decisions and the new version are what the server holds.
                status, reopened = backend.call("GET", "/api/quote-sessions/quote-ld-lines")
                self.assertEqual(status, 200, reopened)
                reopened = reopened["quote_session"]
                self.assertEqual(reopened["draft_version"], session["draft_version"])
                tags = {line["id"]: line["tag"] for section in reopened["draft_state"]["quoteBasisSections"] for line in section["lines"]}
                self.assertEqual(tags, {"ld-carpet": "Include", "ld-vinyl": "Exclude", "ld-sculpture": "Custom", "ld-banner": "Exclude"})
                rows = {row["source_basis_line_id"]: row for row in reopened["draft_state"]["lineItems"]}
                self.assertEqual(rows["ld-sculpture"]["deferred_pricing"], "synthetic-offer-token-1")
                self.assertEqual(rows["item-vinyl"]["reincluded_catalog_selection"], "synthetickey1")
                self.assertEqual(reopened["draft_state"]["outputRows"], [])
                self.assertIs(reopened["draft_state"]["basisConfirmed"], False)

                # The next click goes on from the new version; a row's mark and deferral come off again.
                undo = decisions(session["draft_version"], "quote-ld-lines", lines=[], draft={"basisConfirmed": False, "outputRevision": 5},
                                 line_items=[{"source_basis_line_id": "ld-sculpture", "deferred_pricing": None,
                                              "unmatched_pricing_offer": "synthetic-offer-token-1", "reincluded_catalog_selection": None},
                                             {"source_basis_line_id": "item-vinyl", "deferred_pricing": None,
                                              "unmatched_pricing_offer": None, "reincluded_catalog_selection": None}])
                status, again = backend.call("POST", ROUTE, undo)
                self.assertEqual(status, 200, again)
                rows = {row["source_basis_line_id"]: row for row in backend.metadata("quote-ld-lines")["draft_state"]["lineItems"]}
                self.assertNotIn("deferred_pricing", rows["ld-sculpture"])
                self.assertNotIn("reincluded_catalog_selection", rows["item-vinyl"])
                self.assertEqual(rows["ld-carpet"], ROWS[0], "a row the click did not name changed")

    def block_marks_as_saved(self, backend):
        """The block saved with a line after its block's X (#209 row 122), after an X of another line, and after a page of an
        earlier release, which names no block, X'd the line itself. tests/test_publication_storage_postgres.py asks the same."""
        _, version = self.create(backend, "quote-ld-block")
        saved = []
        banner = {"section_id": "synthetic-features", "id": "ld-banner", "source_line_item_id": "", "tag": "Exclude", "custom_confirmed": False}
        other = {**banner, "section_id": "synthetic-floors", "id": "ld-carpet"}
        for line in ({**banner, "block_x": "Unmatched"}, other, banner):
            status, body = backend.call("POST", ROUTE, decisions(version, "quote-ld-block", lines=[line], line_items=[]))
            self.assertEqual(status, 200, body)
            version = body["quote_session"]["draft_version"]
            sections = backend.metadata("quote-ld-block")["draft_state"]["quoteBasisSections"]
            saved.append({line["id"]: line.get("block_x") for section in sections for line in section["lines"] if line["tag"] == "Exclude"})
        return saved

    def test_the_block_whose_x_took_a_line_out_is_saved_until_the_lines_next_decision(self):
        for backend_class in self.backends:
            with self.subTest(storage=backend_class.name), backend_class(self).running() as backend:
                self.assertEqual(self.block_marks_as_saved(backend), BLOCK_MARKS)

    def test_stale_version_is_refused_and_changes_nothing(self):
        for backend_class in self.backends:
            with self.subTest(storage=backend_class.name), backend_class(self).running() as backend:
                payload, opened = self.create(backend, "quote-ld-stale")
                # Another browser saves the quote first.
                other = {**copy.deepcopy(payload), "customer_summary": {"project_name": "Synthetic other browser"}}
                status, body = backend.call("POST", "/api/quote-sessions", {**other, "expected_draft_version": opened})
                self.assertEqual(status, 200, body)
                saved = backend.raw("quote-ld-stale")
                for version in (opened, "0" * 64):
                    status, body = backend.call("POST", ROUTE, decisions(version, "quote-ld-stale"))
                    self.assertEqual(status, 409, body)
                    self.assertEqual((body["status"], body["reason_code"]), ("conflict", "quote_draft_stale"))
                    self.assertEqual(backend.raw("quote-ld-stale"), saved, "a refused line save changed the quote")
                status, body = backend.call("POST", ROUTE, decisions(opened, "quote-ld-missing"))
                self.assertEqual((status, body.get("reason_code")), (409, "quote_draft_stale"))

    def test_a_line_the_saved_quote_lacks_asks_for_the_whole_quote_and_changes_nothing(self):
        for backend_class in self.backends:
            with self.subTest(storage=backend_class.name), backend_class(self).running() as backend:
                _, version = self.create(backend, "quote-ld-unsaved")
                saved = backend.raw("quote-ld-unsaved")
                unknown_line = {"section_id": "synthetic-floors", "id": "ld-new-line", "source_line_item_id": "", "tag": "Include"}
                cases = {
                    "a line not saved yet": {"lines": [unknown_line]},
                    "a line in another section": {"lines": [{**unknown_line, "id": "ld-carpet", "section_id": "synthetic-features"}]},
                    "a line by only one of its ids": {"lines": [{**unknown_line, "id": "ld-vinyl"}]},
                    "a row not saved yet": {"line_items": [{"source_basis_line_id": "ld-new-line", "deferred_pricing": None,
                                                            "unmatched_pricing_offer": None, "reincluded_catalog_selection": None}]},
                }
                for name, change in cases.items():
                    with self.subTest(case=name):
                        status, body = backend.call("POST", ROUTE, decisions(version, "quote-ld-unsaved", **change))
                        self.assertEqual((status, body), (200, {"status": "unsaved", "reason_code": "quote_line_decisions_unsaved"}))
                        self.assertEqual(backend.raw("quote-ld-unsaved"), saved)
                status, body = backend.call("POST", ROUTE, decisions(version, "quote-ld-unsaved"))
                self.assertEqual(status, 200, "the version a refused merge was sent at is still current")

    def test_commercials_that_need_review_block_a_line_save_as_they_block_a_whole_save(self):
        review = {"reason": "synthetic_pricing_reference_changed"}
        for backend_class in self.backends:
            with self.subTest(storage=backend_class.name), backend_class(self).running() as backend:
                payload, version = self.create(backend, "quote-ld-review")
                saved = backend.raw("quote-ld-review")
                with mock.patch.object(s, "quote_commercial_persistence_preflight", return_value=review) as preflight:
                    whole = backend.call("POST", "/api/quote-sessions", {**copy.deepcopy(payload), "expected_draft_version": version})
                    line = backend.call("POST", ROUTE, decisions(version, "quote-ld-review"))
                self.assertEqual(whole[0], 400, whole[1])
                self.assertEqual(line, whole)
                self.assertEqual(line[1]["quoteCommercialReview"], review)
                # The line save is judged on the saved quote with its decisions in it.
                checked = preflight.call_args_list[-1].args[0]
                self.assertEqual(checked["session_id"], "quote-ld-review")
                tags = {line["id"]: line["tag"] for section in checked["draft_state"]["quoteBasisSections"] for line in section["lines"]}
                self.assertEqual((tags["ld-sculpture"], tags["ld-banner"]), ("Custom", "Exclude"))
                self.assertEqual(backend.raw("quote-ld-review"), saved, "a blocked line save changed the quote")

    def test_both_save_routes_refuse_a_quote_whose_price_list_really_changed(self):
        # No stand-in for the check: an admin saves a new price, and both routes read the live price list. Only
        # database storage can show it: local files have no signed-in user, and a save there is not checked.
        with DatabaseBackend(self).running() as backend:
            session_id = "quote-ld-price-list"
            payload, version = self.create(backend, session_id)
            whole = {**copy.deepcopy(payload), "expected_draft_version": version}
            self.assertEqual(backend.call("POST", "/api/quote-sessions", whole)[0], 200, "unchanged price list")
            saved = backend.raw(session_id)
            version = backend.call("GET", "/api/quote-sessions/" + session_id)[1]["quote_session"]["draft_version"]
            whole["expected_draft_version"] = version
            storage, reference_id = backend.fixture.storage, payload["pricing_reference"]["id"]
            price_list = existing.workspace_pricing_reference(reference_id)

            def save_price(markup):
                changed = copy.deepcopy(price_list)
                changed["items"][0]["markup_multiplier"] = markup
                changed["items"][0].pop("sale_unit_price")
                storage.save_pricing_reference(s.normalize_pricing_reference_payload(changed))
                return storage.pricing_reference_detail(reference_id, source="company")["items"][0]["sale_unit_price"]

            self.assertEqual(save_price(3), 30.00)  # cost 10.00 x 3
            for name, path, body in (("whole quote", "/api/quote-sessions", whole),
                                     ("line decisions", ROUTE, decisions(version, session_id))):
                with self.subTest(route=name):
                    status, answer = backend.call("POST", path, body)
                    self.assertEqual((status, answer.get("status"), answer.get("errors")), (400, "blocked", [s.QUOTE_COMMERCIAL_REVIEW_MESSAGE]))
                    self.assertEqual(answer["quoteCommercialReview"]["reason_code"], "pricing_reference_digest_mismatch")
                    self.assertEqual(backend.raw(session_id), saved, "a refused save changed the quote")
            # The same two requests go through once the old price is back, so nothing else refused them.
            self.assertEqual(save_price(2), 20.00)  # cost 10.00 x 2, as the quote was saved
            status, answer = backend.call("POST", ROUTE, decisions(version, session_id))
            self.assertEqual(status, 200, answer)
            whole["expected_draft_version"] = answer["quote_session"]["draft_version"]
            self.assertEqual(backend.call("POST", "/api/quote-sessions", whole)[0], 200)

    def test_only_the_exact_decision_shape_is_accepted(self):
        version = "a" * 64
        line = decisions(version, "quote-ld-shape")["lines"][0]
        row = decisions(version, "quote-ld-shape")["line_items"][0]
        too_long = "x" * 5001
        cases = {
            "an extra field": {"note": "x"},
            "no version": {"expected_draft_version": ""},
            "a version that is not one": {"expected_draft_version": "A" * 64},
            "nothing to save": {"lines": [], "line_items": []},
            "a tag the click never sets": {"lines": [{**line, "tag": "Confirm"}]},
            "line text": {"lines": [{**line, "text": "=HYPERLINK(\"https://example.test\")"}]},
            "a flag that is not true or false": {"lines": [{**line, "custom_confirmed": "true"}]},
            "a block Quote Basis does not have": {"lines": [{**line, "block_x": "Elsewhere"}]},
            "a block that is not text": {"lines": [{**line, "block_x": ["Review"]}]},
            "a line with no id": {"lines": [{**line, "id": "", "source_line_item_id": ""}]},
            "the same line twice": {"lines": [line, line]},
            "an id that is too long": {"lines": [{**line, "id": "x" * 201}]},
            "too many lines": {"lines": [{**line, "id": f"ld-{index}"} for index in range(201)]},
            "a row field it does not own": {"line_items": [{**row, "quantity": 99}]},
            "a row field left out": {"line_items": [{key: value for key, value in row.items() if key != "deferred_pricing"}]},
            "an empty mark": {"line_items": [{**row, "reincluded_catalog_selection": ""}]},
            "a value that is too long": {"line_items": [{**row, "deferred_pricing": too_long}]},
            "a value that is not text": {"line_items": [{**row, "deferred_pricing": 7}]},
            "the same row twice": {"line_items": [row, row]},
            "a basis left confirmed": {"draft": {"basisConfirmed": True, "outputRevision": 1}},
            "output rows written": {"draft": {"basisConfirmed": False, "outputRevision": 1, "outputRows": [{"description": "x"}]}},
            "a draft field it does not own": {"draft": {"basisConfirmed": False, "outputRevision": 1, "quoteDetails": {}}},
            "a revision that is not a count": {"draft": {"basisConfirmed": False, "outputRevision": True}},
            "a negative revision": {"draft": {"basisConfirmed": False, "outputRevision": -1}},
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                self.assertIsNone(s.quote_line_decision_request(decisions(version, "quote-ld-shape", **change)))
        self.assertIsNone(s.quote_line_decision_request([decisions(version, "quote-ld-shape")]))
        self.assertIsNone(s.quote_line_decision_request(decisions(version, "quote-ld-shape/../x")), "a session id that changes when made safe")
        self.assertIsNotNone(s.quote_line_decision_request(decisions(version, "quote-ld-shape")))
        with LocalBackend(self).running() as backend:
            _, version = self.create(backend, "quote-ld-shape")
            saved = backend.raw("quote-ld-shape")
            status, body = backend.call("POST", ROUTE, decisions(version, "quote-ld-shape", lines=[{**line, "tag": "Confirm"}]))
            self.assertEqual((status, body["reason_code"]), (400, "quote_line_decisions_invalid"))
            self.assertEqual(backend.raw("quote-ld-shape"), saved)

    def test_output_revision_never_goes_back_to_a_saved_file(self):
        draft = {"quoteBasisSections": copy.deepcopy(SECTIONS), "lineItems": copy.deepcopy(ROWS), "outputRevision": 9,
                 "downloadFileRevision": 9, "quoteBasis": {"included": "x"}, "outputRows": [{"description": "kept"}]}
        request = s.quote_line_decision_request(decisions("a" * 64, "quote-ld-rev", draft={"basisConfirmed": False, "outputRevision": 2}))
        merged = s.merge_quote_line_decisions(draft, request)
        self.assertEqual(merged["outputRevision"], 10)
        self.assertEqual(merged["outputRows"], [{"description": "kept"}], "output rows the click did not clear were cleared")
        self.assertNotIn("quoteBasis", merged)
        self.assertEqual(draft["outputRevision"], 9, "the saved draft was changed in place")

    def test_route_is_signed_in_csrf_protected_and_rate_limited_like_its_neighbours(self):
        self.assertEqual(s.rate_limit_path_key(ROUTE), ROUTE)
        self.assertEqual(s.POST_RATE_LIMITS[ROUTE], s.POST_RATE_LIMITS["/api/quote-sessions"])
        with LocalBackend(self).running() as backend:
            _, version = self.create(backend, "quote-ld-guard")
            saved = backend.raw("quote-ld-guard")
            response = backend.fixture.http_json(backend.runner, "POST", ROUTE, body=decisions(version, "quote-ld-guard"),
                                                 headers={"Origin": backend.runner.base_url})
            self.assertEqual(response["status"], 403, response)
            with mock.patch.dict(s.POST_RATE_LIMITS, {ROUTE: 1}), mock.patch.dict(s.RATE_LIMIT_BUCKETS, {}, clear=True):
                first, _ = backend.call("POST", ROUTE, decisions(version, "quote-ld-guard"))
                second, body = backend.call("POST", ROUTE, decisions(version, "quote-ld-guard"))
            self.assertEqual((first, second), (200, 429), body)
            self.assertNotEqual(backend.raw("quote-ld-guard"), saved)


if __name__ == "__main__":
    unittest.main()
