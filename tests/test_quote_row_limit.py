"""A long quote keeps every row, and one with too many is refused, never cut (#445).

Saves, reopens, copies and Excel files go through the app's own routes and generator, on local file storage and on
database storage (SQLite), with made-up quotes only: no live system, provider or paid AI. Rows are counted from
`QUOTE_MAX_ROWS`, the one place the limit is set.
"""
import copy
import functools
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import quote_steps_support as sup
from tests import test_pricing_spatial_context as spatial
from tests import test_quote_line_decisions as line_decisions
from tests import test_webapp as existing
from tests.test_customer_file_check import NEEDS_LIBREOFFICE
from tests.test_quote_template_render import cached_formula_values, custom_template, workbook_summary

webapp = existing.webapp
LIMIT = webapp.QUOTE_MAX_ROWS
CARPET_PRICE = 14.40  # the made-up price list's carpet tile, a sqm
SAVE, SELECT = "/api/quote-sessions", "/api/quote-sessions/pricing-selections"
FIXTURE = existing.WebappServerTest()


def refusal(count):
    return (f"A quote can hold up to {LIMIT} rows, counting lines left out on Quote Basis. "
            f"This one has {count}. Split it into two quotes.")


def ids(rows):
    return [row["source_basis_line_id"] for row in rows]


def row_ids(count):
    return [f"long-{number}" for number in range(1, count + 1)]


def draft_rows(count, output=False):
    return [{"source_basis_line_id": row_id, "section": "Floors", "description": f"Synthetic panel {row_id}",
             "quantity": number, "unit": "nos", **({"amount": number * 10} if output else {})}
            for number, row_id in enumerate(row_ids(count), 1)]


def long_draft(draft, count):
    """The draft a page saves for a quote of this many lines, all of them in Output with typed rows held."""
    rows, output = draft_rows(count), draft_rows(count, output=True)
    lines = [{"id": row["source_basis_line_id"], "tag": "Include", "text": row["description"],
              "quantity": row["quantity"], "unit": "nos"} for row in rows]
    sections = [{"id": "floors", "title": "Floors", "lines": lines}]
    draft.pop("quoteBasis", None)
    draft.update(
        quoteBasisSections=sections, lineItems=rows, outputRows=output, originalOutputRows=copy.deepcopy(output),
        pricingMatches=copy.deepcopy(output),
        heldOutput={"rows": copy.deepcopy(output), "confirmedRows": copy.deepcopy(output),
                    "lines": [{"ids": [line["id"]], "text": line["text"]} for line in lines],
                    "out": row_ids(count), "again": row_ids(count)},
        originalAnalysisSnapshot={"quote_basis_sections": copy.deepcopy(sections), "line_items": copy.deepcopy(rows),
                                  "copied_matches": [{"source_basis_line_id": row_id} for row_id in row_ids(count)]},
        knownDetailsSize={"proposal": {"booth_size": "6m x 3m", "applied": {
            "quote_basis_sections": copy.deepcopy(sections), "line_items": copy.deepcopy(rows), "project": {}},
            "resized_lines": {"line_ids": row_ids(count), "notes": [f"{number} kept" for number in range(count + 1)]}}},
        analysisFindings=[{"id": "same-lines", "text": "Synthetic finding", "line_ids": row_ids(count)}],
    )
    return draft


def saved_lists(draft):
    """The length of each list with an entry a row or line, as saved."""
    held, snapshot = draft["heldOutput"], draft["originalAnalysisSnapshot"]
    proposal = draft["knownDetailsSize"]["proposal"]
    return {
        **{name: len(draft[name]) for name in ("lineItems", "outputRows", "originalOutputRows", "pricingMatches")},
        **{f"held {name}": len(held[name]) for name in ("rows", "confirmedRows", "lines", "out", "again")},
        **{f"analysis {name}": len(snapshot[name]) for name in ("line_items", "copied_matches")},
        "basis lines": len(draft["quoteBasisSections"][0]["lines"]),
        "size rows": len(proposal["applied"]["line_items"]),
        "size lines": len(proposal["resized_lines"]["line_ids"]),
        "size notes": len(proposal["resized_lines"]["notes"]) - 1,
        "finding lines": len(draft["analysisFindings"][0]["line_ids"]),
    }


def on_each_storage(check):
    """Runs a test on local file storage and on database storage, each a quote store of its own."""
    @functools.wraps(check)
    def run(self):
        for backend_class in (line_decisions.LocalBackend, line_decisions.DatabaseBackend):
            with self.subTest(storage=backend_class.name), backend_class(self).running() as backend:
                check(self, backend)
    return run


class FixtureCase(unittest.TestCase):
    """The made-up profile and price list every case here quotes with."""

    def setUp(self):
        fixture = existing.WebappServerTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)


class SavedRowsTest(FixtureCase):
    """The draft saves of a long quote, over HTTP."""

    def quote(self, backend, session_id, count):
        payload = line_decisions.QuoteLineDecisionsTest().base_payload(backend, session_id)
        long_draft(payload["draft_state"], count)
        return payload

    def save(self, backend, payload, version=""):
        return backend.call("POST", SAVE, {**payload, "expected_draft_version": version})

    @on_each_storage
    def test_a_quote_at_the_limit_is_saved_and_reopened_with_every_row(self, backend):
        payload = self.quote(backend, "quote-long", LIMIT)
        # Output can hold several messages a row; they are messages, not rows, and never stop the save.
        payload["draft_state"]["outputErrors"] = [f"Synthetic message {number}" for number in range(4 * LIMIT)]
        status, saved = self.save(backend, payload)
        self.assertEqual(status, 200, saved)
        status, opened = backend.call("GET", f"{SAVE}/quote-long")
        self.assertEqual(status, 200, opened)
        draft = opened["quote_session"]["draft_state"]
        lengths = saved_lists(draft)
        self.assertEqual(lengths, dict.fromkeys(lengths, LIMIT))
        for name in ("lineItems", "outputRows"):
            self.assertEqual([(row["source_basis_line_id"], row["quantity"]) for row in draft[name]],
                             [(row_id, number) for number, row_id in enumerate(row_ids(LIMIT), 1)], name)
        self.assertEqual([row["amount"] for row in draft["outputRows"]], [number * 10 for number in range(1, LIMIT + 1)])
        self.assertEqual(set(backend.metadata("quote-long")["pricing_ledger"]["rows"]), set(row_ids(LIMIT)))
        # Saved again from what was reopened, as the page does, it still holds them all.
        again = {**payload, "draft_state": draft}
        status, second = self.save(backend, again, saved["quote_session"]["draft_version"])
        self.assertEqual(status, 200, second)
        lengths = saved_lists(backend.metadata("quote-long")["draft_state"])
        self.assertEqual(lengths, dict.fromkeys(lengths, LIMIT))

    @on_each_storage
    def test_one_row_over_the_limit_is_refused_and_nothing_is_stored(self, backend):
        payload = self.quote(backend, "quote-over", 3)
        status, saved = self.save(backend, payload)
        self.assertEqual(status, 200, saved)
        version, before = saved["quote_session"]["draft_version"], backend.raw("quote-over")
        for name in ("lineItems", "outputRows"):
            over = copy.deepcopy(payload)
            over["draft_state"][name] = draft_rows(LIMIT + 1)
            requests = {
                SAVE: {**over, "expected_draft_version": version},
                SELECT: {"quote_session": over, "expected_draft_version": version, "pricing_selections": [
                    {"source_basis_line_id": "long-1", "catalog_item_id": FIXTURE.LEDGER_CARPET, "expected_revision": 0}]},
                "/api/jobs": {"type": "generate", "payload": {"quote_session": over}},
                "/api/generate": {"quote_session": over},
                # A caller may put the draft beside the quote; it is the same draft.
                "/api/generate ": {"quote_session": {"session_id": "quote-over"}, "draft_state": over["draft_state"]},
            }
            with mock.patch.object(webapp.subprocess, "run", side_effect=AssertionError("an Excel was started")):
                for route, body in requests.items():
                    with self.subTest(list=name, route=route):
                        status, answer = backend.call("POST", route.strip(), body)
                        self.assertEqual((status, answer.get("errors"), answer.get("limit_message"), answer.get("error_code")),
                                         (413, [refusal(LIMIT + 1)], refusal(LIMIT + 1), "NEEDS_INPUT"))
            self.assertEqual(backend.raw("quote-over"), before, "a refused save changed the quote")
        # A quote that was never saved is not made either.
        status, answer = self.save(backend, {**self.quote(backend, "quote-new-over", LIMIT + 1)})
        self.assertEqual((status, answer.get("errors")), (413, [refusal(LIMIT + 1)]))
        self.assertEqual(backend.call("GET", f"{SAVE}/quote-new-over")[0], 404)

    @on_each_storage
    def test_a_quote_over_the_limit_can_still_be_analysed_again(self, backend):
        # An analysis saves no rows, and is a way back under the limit.
        payload = self.quote(backend, "quote-reanalyse", LIMIT + 1)
        with mock.patch.object(webapp, "create_job", return_value={"status": "running"}) as create:
            status, answer = backend.call("POST", "/api/jobs", {"type": "draft", "payload": {"quote_session": payload}})
        self.assertEqual((status, answer), (202, {"status": "running"}))
        create.assert_called_once()

    @on_each_storage
    def test_a_save_that_does_not_come_through_a_route_is_refused_too(self, backend):
        payload = self.quote(backend, "quote-direct", LIMIT + 1)
        storage = webapp.LocalSqagStorage() if backend.name == "local" else backend.fixture.storage
        with self.assertRaisesRegex(ValueError, re.escape(refusal(LIMIT + 1))):
            storage.create_or_update_quote_session(payload)
        self.assertEqual(backend.call("GET", f"{SAVE}/quote-direct")[0], 404)

    @on_each_storage
    def test_a_saved_quote_reads_whole_if_the_limit_is_ever_lowered(self, backend):
        status, saved = self.save(backend, self.quote(backend, "quote-lowered", LIMIT))
        self.assertEqual(status, 200, saved)
        with mock.patch.object(webapp, "QUOTE_MAX_ROWS", 10):
            status, opened = backend.call("GET", f"{SAVE}/quote-lowered")
        self.assertEqual(status, 200, opened)
        lengths = saved_lists(opened["quote_session"]["draft_state"])
        self.assertEqual(lengths, dict.fromkeys(lengths, LIMIT))
        self.assertEqual(opened["quote_session"]["draft_version"], saved["quote_session"]["draft_version"])

    def test_a_change_on_a_late_row_puts_an_older_excel_out_of_date(self):
        with line_decisions.LocalBackend(self).running() as backend:
            payload = self.quote(backend, "quote-digest", LIMIT)
            changed = copy.deepcopy(payload)
            changed["draft_state"]["outputRows"][-1]["quantity"] = 7
            first, second = (webapp.quote_session_publication_freshness_proof(request) for request in (payload, changed))
            self.assertNotEqual(first["commercial_state_digest"], second["commercial_state_digest"])


class PricedRowsTest(FixtureCase):
    """Prices of a long quote: each comes from the analysis' seal, and stays with its row."""

    def analysis(self, count, session_id, item=None):
        """An analysis of this many carpet lines, 1 sqm, 2 sqm and so on, and the request a page makes of it."""
        rows = [(row_id, "Floors", f"Synthetic carpet tile flooring across the full booth footprint, part {number}", number,
                 "sqm", item or FIXTURE.LEDGER_CARPET) for number, row_id in enumerate(row_ids(count), 1)]
        request, draft = FIXTURE._ledger_analysis(rows, session_id=session_id)
        for line in request["quote_basis_sections"][0]["lines"]:
            line["tag"] = "Include"
        return FIXTURE._ledger_sync(request), draft

    def prices(self, rows):
        return {row["source_basis_line_id"]: FIXTURE._ledger_price([row], row["source_basis_line_id"]) for row in rows}

    def test_an_analysis_is_sealed_up_to_the_quotation_apis_own_line_limit(self):
        with tempfile.TemporaryDirectory(dir=existing.test_temp_root()) as tmp, \
                mock.patch.dict(os.environ, {**FIXTURE._ledger_env(), "QUOTE_DATA_ROOT": tmp}):
            for count in (500, 501):
                with self.subTest(lines=count):
                    request, draft = self.analysis(count, f"quote-sealed-{count}")
                    if count > 500:
                        self.assertIsNone(draft.get("pricing_analysis_seal"))
                        continue
                    self.assertEqual(len(draft["pricing_analysis_seal"]["rows"]), count)
                    self.assertEqual(self.prices(FIXTURE._ledger_brief_rows(request)), dict.fromkeys(row_ids(count), CARPET_PRICE))

    def test_every_row_keeps_its_price_through_two_saves_and_a_reopen(self):
        with tempfile.TemporaryDirectory(dir=existing.test_temp_root()) as tmp, \
                mock.patch.dict(os.environ, {**FIXTURE._ledger_env(), "QUOTE_DATA_ROOT": tmp}), existing.LocalRunnerServer() as runner:
            headers = FIXTURE._ledger_runner_headers(runner)
            request, _ = self.analysis(LIMIT, "quote-priced")
            first = FIXTURE.http_json(runner, "POST", SAVE, body=request, headers=headers, timeout=60)
            self.assertEqual(first["status"], 200, first["text"][-500:])
            restored = FIXTURE._ledger_reopened(request, FIXTURE.http_json(runner, "GET", f"{SAVE}/quote-priced", headers=headers, timeout=60))
            restored["expected_draft_version"] = first["body"]["quote_session"]["draft_version"]
            second = FIXTURE.http_json(runner, "POST", SAVE, body=restored, headers=headers, timeout=60)
            self.assertEqual(second["status"], 200, second["text"][-500:])
            answer = FIXTURE.http_json(runner, "GET", f"{SAVE}/quote-priced", headers=headers, timeout=60)
            reopened = FIXTURE._ledger_reopened(request, answer)
            self.assertEqual(self.prices(FIXTURE._ledger_brief_rows(reopened)), dict.fromkeys(row_ids(LIMIT), CARPET_PRICE))
            # 1 + 2 + ... + 400 = 80,200 sqm at 14.40.
            self.assertEqual(answer["body"]["quote_session"]["commercials"]["subtotal"], 1154880.00)

    def test_a_late_line_ticked_back_in_gets_its_price_back(self):
        case = spatial.PricingSpatialContextTest()
        case.setUp()
        self.addCleanup(case.doCleanups)
        with tempfile.TemporaryDirectory(dir=existing.test_temp_root()) as tmp, \
                mock.patch.dict(os.environ, {**FIXTURE._ledger_env(), "QUOTE_DATA_ROOT": tmp}), existing.LocalRunnerServer() as runner:
            payload, item = case.selection_payload("Synthetic cafe chairs at the synthetic round tables")
            payload["quote_session"] = {"session_id": "quote-late-tick"}
            [row], [section] = payload["line_items"], payload["quote_basis_sections"]
            [line], late = section["lines"], row_ids(LIMIT)[-1]
            payload["line_items"] = [{**row, "source_basis_line_id": row_id, "pricing_keyword": item["id"]} for row_id in row_ids(LIMIT)]
            for each in payload["line_items"]:
                each["pricing_authority"] = webapp.build_pricing_authority(
                    "catalog", each, price=webapp.pricing_reference_sale_unit_price(item),
                    reference_authority=webapp.exact_pricing_reference_authority(payload), catalog_item=item)
            section["lines"] = [{**line, "id": row_id, "tag": "Include"} for row_id in row_ids(LIMIT)]
            payload["pricing_analysis_seal"] = webapp.issue_pricing_analysis_seal(
                payload, payload["line_items"], source_units=dict.fromkeys(row_ids(LIMIT), "nos"))
            storage = webapp.LocalSqagStorage()
            storage.create_or_update_quote_session(FIXTURE._ledger_sync(payload))
            section["lines"][-1]["tag"] = "Exclude"
            saved = storage.create_or_update_quote_session(FIXTURE._ledger_sync(payload))
            section["lines"][-1]["tag"] = "Include"
            FIXTURE._ledger_sync(payload)
            payload.update(expected_draft_version=saved["draft_version"], pricing_selections=[
                {"source_basis_line_id": late, "catalog_item_id": item["id"], "reinclude": True,
                 "expected_revision": saved["pricing_ledger"]["rows"][late]}])
            answer = FIXTURE.http_json(runner, "POST", SELECT, body=payload, headers=FIXTURE._ledger_runner_headers(runner), timeout=60)
            self.assertEqual(answer["status"], 200, answer["text"][-500:])
            self.assertEqual(answer["body"]["selections"], [{"source_basis_line_id": late, "status": "selected"}])
            self.assertEqual(ids(answer["body"]["line_items"]), row_ids(LIMIT))
            self.assertEqual(FIXTURE._ledger_price(answer["body"]["line_items"], late), 6.00)

    def test_a_copy_can_leave_a_late_line_to_price_later(self):
        case = spatial.PricingSpatialContextTest()
        case.setUp()
        self.addCleanup(case.doCleanups)
        with tempfile.TemporaryDirectory(dir=existing.test_temp_root()) as tmp, \
                mock.patch.dict(os.environ, {**FIXTURE._ledger_env(), "QUOTE_DATA_ROOT": tmp}):
            copied, token = case.copied_offer_request()
            request = copied["copied_pricing_offers"]
            [row], [line] = request["line_items"], request["quote_basis_sections"][0]["lines"]
            # The other lines carry receipts this server never signed, so only the last can be granted.
            others = [f"other-{number}" for number in range(LIMIT - 1)]
            request["line_items"] = [{**row, "source_basis_line_id": row_id, "unmatched_pricing_offer": "0" * 64}
                                     for row_id in others] + [row]
            request["quote_basis_sections"][0]["lines"] = [{**line, "id": row_id} for row_id in others] + [line]
            self.assertEqual(list(webapp.copied_pricing_offers(copied)), [token])


class LongQuoteFilesTest(FixtureCase):
    """The customer's files of a quote at the limit, made by the real generator from the reopened quote and its copy."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(dir=existing.test_temp_root())
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        database_url = f"sqlite:///{(cls.root / 'long.sqlite3').as_posix()}"
        env = mock.patch.dict(os.environ, existing.isolated_env(
            APP_MODE="local", USER_TYPE="admin", SESSION_SECRET="test-session-secret-long-quote", SQAG_STORAGE_MODE="database",
            SQAG_ARTIFACT_STORAGE_MODE="database", SQAG_DATABASE_URL=database_url, QUOTE_DATA_ROOT=str(cls.root / "data")), clear=True)
        env.start()
        cls.addClassCleanup(env.stop)
        webapp.apply_sqag_storage_migrations(database_url)
        admin = webapp.app_storage_for_auth_session(
            FIXTURE.platform_auth_session("workspace-long", membership_role="admin", user_id="long-admin"))
        catalog = json.loads(existing.KONCEPT_CATALOG.read_text(encoding="utf-8"))
        admin.save_pricing_reference(webapp.normalize_pricing_reference_payload(
            {"id": "long-pricing", "label": "Synthetic Long Pricing", "currency": "SGD", "items": catalog["items"]}))
        admin.set_pricing_reference_quote_template("long-pricing", webapp.QuoteTemplateStore(admin).create(custom_template())["id"])
        cls.owner = FIXTURE.platform_auth_session("workspace-long", membership_role="operator", user_id="long-owner")
        storage = webapp.app_storage_for_auth_session(cls.owner)
        storage.save_profile(existing.workspace_profile_with_layout("long-profile"))
        cls.basis = {"currency": "SGD", "source": "company", "id": "long-pricing",
                     "digest": storage.pricing_reference_detail("long-pricing", source="company")["digest_sha256"]}
        cookie = f"{webapp.SESSION_COOKIE_NAME}={webapp.signed_cookie_value(cls.owner)}"
        cls.headers = {"Cookie": cookie, webapp.configured_csrf_header_name(): webapp.csrf_token_for_cookie_header(cookie)}

    def request(self, session_id, words):
        base = existing.valid_payload()
        base.update(profile_id="long-profile", profile_source="company", pricing_reference_id="long-pricing",
                    pricing_reference_source="company", pricing_reference={"id": "long-pricing", "source": "company", "currency": "SGD"})
        request, _ = FIXTURE._ledger_analysis(
            [(row_id, "Floors", words(number), number, "sqm", FIXTURE.LEDGER_CARPET)
             for number, row_id in enumerate(row_ids(LIMIT), 1)], session_id=session_id, auth_session=self.owner, payload=base)
        details = existing.recovered_convergence_payload(exchange_rate=1)["quote_session"]["draft_state"]["quoteDetails"]
        details["currency"] = "SGD"
        details["company"].pop("logo_data_url", None)
        details["company"]["logo_session_file_key"] = "synthetic-logo-key"
        details["commercial_snapshot"].update(pricing_basis=self.basis, presence={
            key: "captured" if webapp.quote_commercial_value_is_present(value) else "intentional_empty"
            for key, value in webapp.quote_commercial_snapshot_raw_values(details).items()})
        request["quote_session"]["draft_state"]["quoteDetails"] = details
        for line in request["quote_basis_sections"][0]["lines"]:
            line["tag"] = "Include"
        return FIXTURE._ledger_sync(request)

    def saved_and_reopened(self, request):
        """Saved over HTTP; the answer is the request a page makes from the reopened quote only."""
        with existing.LocalRunnerServer() as runner:
            saved = FIXTURE.http_json(runner, "POST", SAVE, body=request, headers=self.headers, timeout=60)
            self.assertEqual(saved["status"], 200, saved["text"][-500:])
            opened = FIXTURE.http_json(runner, "GET", f"{SAVE}/{request['quote_session']['session_id']}", headers=self.headers, timeout=60)
        restored = FIXTURE._ledger_reopened(request, opened)
        restored["quote_session"]["draft_state"]["quoteDetails"]["company"]["logo_data_url"] = existing.SANITIZED_LOGO_DATA_URL
        return restored

    def generate(self, request):
        return webapp.run_quote_job(request, output_root=self.root / "out", tmp_root=self.root / "tmp", auth_session=self.owner)

    def workbook(self, name):
        words = lambda number: f"Synthetic carpet tile flooring across the full booth footprint, part {number}"  # noqa: E731
        result = self.generate(self.saved_and_reopened(self.request(name, words)))
        self.assertEqual(result["status"], "completed", result)
        return Path(result["output_dir"]) / "quotation.xlsx"

    def test_the_excel_of_a_reopened_quote_has_every_row_and_the_right_totals(self):
        path = self.workbook("quote-long-excel")
        cells = {ref: value for ref, (value, _) in workbook_summary(path)["cells"].items()}
        rows = [tuple(cells[f"{column}{row}"][1] for column in "BCDE")
                for row in sorted(int(ref[1:]) for ref, (kind, _) in cells.items() if ref[0] == "E" and kind == "number")]
        self.assertEqual(rows, [(str(number), "sqm", CARPET_PRICE, round(number * CARPET_PRICE, 2)) for number in range(1, LIMIT + 1)])
        # 1 + 2 + ... + 400 = 80,200 sqm x 14.40 = 1,154,880.00; GST 9% = 103,939.20; together 1,258,819.20.
        totals = cached_formula_values(path)
        self.assertEqual([totals[ref] for ref in sorted(totals)], [1154880.00, 103939.20, 1258819.20])

    @NEEDS_LIBREOFFICE
    def test_the_pdf_has_every_row_and_the_right_total(self):
        sys.path.insert(0, str(existing.ROOT / "scripts"))
        import generate_quote
        import pypdfium2
        path = self.workbook("quote-long-pdf")
        self.assertEqual(generate_quote.export_layout_pdf(path, printed := path.with_suffix(".pdf")), "libreoffice_exported")
        document = pypdfium2.PdfDocument(printed)
        self.addCleanup(document.close)
        text = " ".join(" ".join(page.get_textpage().get_text_range() for page in document).split())
        amounts = [f"{round(number * CARPET_PRICE, 2):,.2f}" for number in range(1, LIMIT + 1)]
        missing = [f"{number} sqm at {amount}" for number, amount in enumerate(amounts, 1)
                   if f" {number} sqm 14.40 {amount}" not in text]
        self.assertEqual(missing, [])
        self.assertIn("1,258,819.20", text)

    def test_very_long_wording_saves_and_only_its_excel_is_refused(self):
        # The size limit of one Excel request stays: a quote at the row limit can still be too large for it.
        words = lambda number: f"Synthetic carpet tile {number} " + "flooring across the booth footprint " * 16  # noqa: E731
        request = self.request("quote-long-words", words)
        for row in request["line_items"]:
            row["description"] += " as agreed on site" * 20
        restored = self.saved_and_reopened(FIXTURE._ledger_sync(request))
        self.assertEqual(ids(restored["line_items"]), row_ids(LIMIT))
        with mock.patch.object(webapp.subprocess, "run", side_effect=AssertionError("an Excel was started")):
            result = self.generate(restored)
        self.assertEqual((result["status"], result["errors"]), ("blocked", ["Quote request details are too large."]))


class QuotationApiRowsTest(unittest.TestCase):
    def test_an_api_quote_between_the_page_limit_and_its_own_keeps_every_line_and_price(self):
        # The API stores no draft for the page, so its own limit (500 lines) stands.
        count = LIMIT + 50
        analysis = {
            "quote_basis_sections": [{"id": "gfx", "title": "Graphics", "lines": [
                {"id": row_id, "tag": "Confirm", "text": f"Workspace printed graphics {number}", "confidence_pct": 95,
                 "pricing_keyword": "workspace-row", "quantity": number, "unit": "sqm"}
                for number, row_id in enumerate(row_ids(count), 1)]}],
            "line_items": [
                {"section": "Graphics", "description": f"Workspace printed graphics {number}", "quantity": number, "unit": "sqm",
                 "pricing_keyword": "workspace-row", "source_basis_line_id": row_id}
                for number, row_id in enumerate(row_ids(count), 1)],
        }
        with sup.composed_world() as world:
            world.provider.side_effect = lambda *args, **kwargs: copy.deepcopy(analysis)
            request_id = world.create(world.straight()).request_id
            world.runner.run_once()
            record = world.request(request_id)
            self.assertEqual(record.state, "completed", record)
            for rows in (record.json("priced_json")["line_items"], world.briefs[-1]["line_items"]):
                self.assertEqual({row["source_basis_line_id"]: row["quantity"] for row in rows},
                                 {row_id: number for number, row_id in enumerate(row_ids(count), 1)})
            self.assertEqual([row["catalog_unit_price"] for row in world.briefs[-1]["line_items"]], [20.0] * count)


if __name__ == "__main__":
    unittest.main()
