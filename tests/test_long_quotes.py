"""A long quote keeps every row: no rule counts them, and only the size of a quote can refuse it (#445).

Saves, reopens, copies and Excel files go through the app's own routes and generator, on local file storage and on
database storage (SQLite), with made-up quotes only: no live system, provider or paid AI.
"""
import bisect
import copy
import functools
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import quote_steps_support as sup
from tests import test_known_details as known_details
from tests import test_pricing_spatial_context as spatial
from tests import test_quote_line_decisions as line_decisions
from tests import test_webapp as existing
from tests.test_customer_file_check import NEEDS_LIBREOFFICE
from tests.test_quote_template_render import cached_formula_values, custom_template, workbook_summary
from webapp.api_catalogue import API_LIMITS

webapp = existing.webapp
TOO_LONG = webapp.QUOTE_TOO_LONG_MESSAGE
ROWS = 1000  # five times the 200 a saved quote used to be cut to
CARPET_PRICE = 14.40  # the made-up price list's carpet tile, a sqm
SAVE, SELECT = "/api/quote-sessions", "/api/quote-sessions/pricing-selections"
FIXTURE = existing.WebappServerTest()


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


def basis_of(count, words=0):
    """A Quote Basis of this many lines, each with this much wording."""
    return [{"id": "floors", "title": "Floors", "lines": [
        {"id": row_id, "tag": "Include", "text": "Panel" + " wording" * words, "quantity": 1, "unit": "nos"} for row_id in row_ids(count)]}]


CHOICES = 40  # possible matches kept on each line of a quote made for its choices


def basis_with_choices(count, choices=CHOICES, words=0):
    """A Quote Basis of this many lines still to price, each with this many possible matches of this much wording."""
    possible = [{"pricing_keyword": f"synthetic-stool-{number}", "description": f"nos. stool {number}" + " wording" * words, "section": "Floors",
                 "unit": "nos", "score": 56, "reference_section": "Floors"} for number in range(choices)]
    return [{"id": "floors", "title": "Floors", "lines": [
        {"id": row_id, "tag": "Custom", "custom_pricing": True, "text": f"Synthetic stool {row_id}", "quantity": 1, "unit": "nos",
         "possible_pricing_matches": copy.deepcopy(possible)} for row_id in row_ids(count)]}]


def most_that_fits(highest, sections):
    """The largest number whose Quote Basis is not too large to save."""
    return bisect.bisect_left(range(highest), True, key=lambda size: webapp.quote_basis_is_too_large({"quote_basis_sections": sections(size)})) - 1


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
        existing.own_request_counts(self)


class SavedRowsTest(FixtureCase):
    """The draft saves of a long quote, over HTTP."""

    def quote(self, backend, session_id, count):
        payload = line_decisions.QuoteLineDecisionsTest().base_payload(backend, session_id)
        long_draft(payload["draft_state"], count)
        return payload

    def save(self, backend, payload, version=""):
        return backend.call("POST", SAVE, {**payload, "expected_draft_version": version})

    @on_each_storage
    def test_a_long_quote_is_saved_and_reopened_with_every_row(self, backend):
        payload = self.quote(backend, "quote-long", ROWS)
        # Output can hold several messages a row; they are messages, not rows, and never stop the save.
        payload["draft_state"]["outputErrors"] = [f"Synthetic message {number}" for number in range(4 * ROWS)]
        status, saved = self.save(backend, payload)
        self.assertEqual(status, 200, saved)
        status, opened = backend.call("GET", f"{SAVE}/quote-long")
        self.assertEqual(status, 200, opened)
        draft = opened["quote_session"]["draft_state"]
        lengths = saved_lists(draft)
        self.assertEqual(lengths, dict.fromkeys(lengths, ROWS))
        for name in ("lineItems", "outputRows"):
            self.assertEqual([(row["source_basis_line_id"], row["quantity"]) for row in draft[name]],
                             [(row_id, number) for number, row_id in enumerate(row_ids(ROWS), 1)], name)
        self.assertEqual([row["amount"] for row in draft["outputRows"]], [number * 10 for number in range(1, ROWS + 1)])
        self.assertEqual(set(backend.metadata("quote-long")["pricing_ledger"]["rows"]), set(row_ids(ROWS)))
        # Saved again from what was reopened, as the page does, it still holds them all.
        again = {**payload, "draft_state": draft}
        status, second = self.save(backend, again, saved["quote_session"]["draft_version"])
        self.assertEqual(status, 200, second)
        lengths = saved_lists(backend.metadata("quote-long")["draft_state"])
        self.assertEqual(lengths, dict.fromkeys(lengths, ROWS))

    @on_each_storage
    def test_possible_matches_do_not_count_as_lines_and_have_a_limit_of_their_own(self, backend):
        payload = self.quote(backend, "quote-choices", 3)
        draft = payload["draft_state"]
        draft["quoteBasisSections"] = basis_with_choices(250)  # a quote of 80 such lines was refused after a paid analysis
        draft["originalAnalysisSnapshot"]["quote_basis_sections"] = basis_with_choices(250)
        status, saved = self.save(backend, payload)
        self.assertEqual(status, 200, saved)
        status, opened = backend.call("GET", f"{SAVE}/quote-choices")
        self.assertEqual(status, 200, opened)
        lines = opened["quote_session"]["draft_state"]["quoteBasisSections"][0]["lines"]
        self.assertEqual([(line["id"], len(line["possible_pricing_matches"])) for line in lines], [(row_id, CHOICES) for row_id in row_ids(250)])
        before = backend.raw("quote-choices")
        draft["quoteBasisSections"] = basis_with_choices(400)
        status, answer = self.save(backend, payload, saved["quote_session"]["draft_version"])
        self.assertEqual((status, answer.get("errors"), answer.get("limit_message")), (413, [TOO_LONG], TOO_LONG))
        self.assertEqual(backend.raw("quote-choices"), before, "a refused save changed the quote")

    def too_long(self, backend, session_id, words=30):
        """A long quote whose Quote Basis lines fit the 1 MiB of text one can hold, but not with their copy as text."""
        payload = self.quote(backend, session_id, ROWS)
        for line in payload["draft_state"]["quoteBasisSections"][0]["lines"]:
            line["text"] += " synthetic wording" * words
        if words == 30:
            webapp.admit_authoritative_basis_value(payload["draft_state"]["quoteBasisSections"])
        return payload

    @on_each_storage
    def test_a_quote_over_the_size_limit_is_refused_and_nothing_is_stored(self, backend):
        payload = self.quote(backend, "quote-over", 3)
        status, saved = self.save(backend, payload)
        self.assertEqual(status, 200, saved)
        version, before = saved["quote_session"]["draft_version"], backend.raw("quote-over")
        over = self.too_long(backend, "quote-over")
        requests = {
            SAVE: {**over, "expected_draft_version": version},
            SELECT: {"quote_session": over, "expected_draft_version": version, "pricing_selections": [
                {"source_basis_line_id": "long-1", "catalog_item_id": FIXTURE.LEDGER_CARPET, "expected_revision": 0}]},
            "/api/jobs": {"type": "generate", "payload": {"quote_session": over}},
            "/api/generate": {"quote_session": over},
        }
        with mock.patch.object(webapp.subprocess, "run", side_effect=AssertionError("an Excel was started")):
            for route, body in requests.items():
                with self.subTest(route=route):
                    status, answer = backend.call("POST", route, body)
                    self.assertEqual((status, answer.get("errors"), answer.get("limit_message"), answer.get("error_code")),
                                     (413, [TOO_LONG], TOO_LONG, "NEEDS_INPUT"))
        self.assertEqual(backend.raw("quote-over"), before, "a refused save changed the quote")
        # A quote that was never saved is not made either.
        status, answer = self.save(backend, self.too_long(backend, "quote-new-over"))
        self.assertEqual((status, answer.get("errors")), (413, [TOO_LONG]))
        self.assertEqual(backend.call("GET", f"{SAVE}/quote-new-over")[0], 404)

    @on_each_storage
    def test_ticks_that_take_a_quote_over_the_size_limit_are_refused_in_the_same_words(self, backend):
        count = most_that_fits(webapp.AUTHORITATIVE_BASIS_MAX_ARRAY_ELEMENTS, basis_of)
        payload = self.quote(backend, "quote-ticked", count)
        status, saved = self.save(backend, payload)
        self.assertEqual(status, 200, saved)
        before = backend.raw("quote-ticked")
        ticks = line_decisions.decisions(saved["quote_session"]["draft_version"], "quote-ticked", line_items=[], lines=[
            {"section_id": "floors", "id": row_id, "source_line_item_id": "", "tag": "Custom", "custom_pricing": True, "custom_confirmed": True}
            for row_id in row_ids(count)[:20]])
        status, answer = backend.call("POST", line_decisions.ROUTE, ticks)
        self.assertEqual((status, answer.get("errors"), answer.get("limit_message"), answer.get("error_code")),
                         (413, [TOO_LONG], TOO_LONG, "NEEDS_INPUT"))
        self.assertEqual(backend.raw("quote-ticked"), before, "refused ticks changed the quote")

    @on_each_storage
    def test_a_saved_analysis_over_the_size_limit_is_refused_in_the_same_words(self, backend):
        payload = self.quote(backend, "quote-analysis", 3)
        payload["draft_state"]["originalAnalysisSnapshot"]["quote_basis_sections"] = (
            self.too_long(backend, "quote-analysis", words=60)["draft_state"]["quoteBasisSections"])
        status, answer = self.save(backend, payload)
        self.assertEqual((status, answer.get("errors"), answer.get("limit_message")), (413, [TOO_LONG], TOO_LONG))

    @on_each_storage
    def test_a_quote_over_the_size_limit_can_still_be_analysed_again(self, backend):
        # An analysis does not save the quote, and is a way to a shorter one.
        payload = self.too_long(backend, "quote-reanalyse")
        with mock.patch.object(webapp, "create_job", return_value={"status": "running"}) as create:
            status, answer = backend.call("POST", "/api/jobs", {"type": "draft", "payload": {"quote_session": payload}})
        self.assertEqual((status, answer), (202, {"status": "running"}))
        create.assert_called_once()

    @on_each_storage
    def test_a_save_that_does_not_come_through_a_route_is_refused_too(self, backend):
        payload = self.too_long(backend, "quote-direct", words=60)
        storage = webapp.LocalSqagStorage() if backend.name == "local" else backend.fixture.storage
        with self.assertRaises(webapp.QuoteBasisTooLarge):
            storage.create_or_update_quote_session(payload)
        self.assertEqual(backend.call("GET", f"{SAVE}/quote-direct")[0], 404)

    def test_a_change_on_a_late_row_puts_an_older_excel_out_of_date(self):
        with line_decisions.LocalBackend(self).running() as backend:
            payload = self.quote(backend, "quote-digest", ROWS)
            changed = copy.deepcopy(payload)
            changed["draft_state"]["outputRows"][-1]["quantity"] = 7
            first, second = (webapp.quote_session_publication_freshness_proof(request) for request in (payload, changed))
            self.assertNotEqual(first["commercial_state_digest"], second["commercial_state_digest"])


class CheckedQuoteBasesTest(unittest.TestCase):
    def test_a_run_or_request_gets_the_answer_of_each_check_and_every_refusal_again(self):
        sections = basis_with_choices(2, choices=2)
        payload = {"quote_basis_sections": sections, "quote_basis": webapp.quote_basis_from_sections(sections)}

        def quantity(value):
            held = copy.deepcopy(payload)
            held["quote_basis_sections"][0]["lines"][0]["quantity"] = value
            return held

        def secret():
            held = quantity(1)
            held["quote_basis_sections"][0]["lines"][0]["api-token"] = "synthetic-value"
            return held

        asked = [payload, copy.deepcopy(payload), quantity(2), quantity(2.5), quantity(True), quantity("2"), quantity(None), secret(), secret(), payload,
                 {"quote_basis": payload["quote_basis"]}, {}, None, {"quote_basis_sections": (1, 2)}, {"quote_basis_sections": [{"title": object()}]}]

        def answers():
            found = []
            for each in asked:
                try:
                    found.append(webapp.canonical_quote_basis_sections(each))
                    kept = copy.deepcopy(found[-1])
                    found[-1].append("changed by its caller")
                    found[-1] = kept
                except ValueError as error:
                    found.append(str(error))
            return repr(found)  # tells 2, 2.0 and True apart

        alone = answers()
        self.assertEqual(alone.count("unsafe metadata"), 2)
        with mock.patch.object(webapp, "check_quote_basis_sections", side_effect=webapp.check_quote_basis_sections) as check:
            with webapp.CheckedQuoteBases.scope():
                self.assertEqual(answers(), alone)
                self.assertEqual(check.call_count, len(asked) - 2)  # the copy of the first and the first again
            webapp.canonical_quote_basis_sections(payload)
            self.assertEqual(check.call_count, len(asked) - 1)  # nothing is kept after it


class PageSizeCheckTest(unittest.TestCase):
    def test_the_page_refuses_what_the_server_refuses_in_the_same_words(self):
        """The page does not send a quote it finds too long, so its count and its words are the server's."""
        limits = [(webapp.AUTHORITATIVE_BASIS_MAX_ARRAY_ELEMENTS, basis_of),
                  (webapp.AUTHORITATIVE_BASIS_MAX_STRING_BYTES // 800, lambda words: basis_of(100, words)),
                  # The possible matches kept on lines: how many, and how much they say.
                  (1000, basis_with_choices), (400, lambda words: basis_with_choices(50, words=words))]
        most = [most_that_fits(highest, sections) for highest, sections in limits]
        quotes = [sections(size + more) for size, (_, sections) in zip(most, limits) for more in (0, 1)]
        self.assertEqual([webapp.quote_basis_is_too_large({"quote_basis_sections": quote}) for quote in quotes], [False, True] * len(limits))
        # A possible match does not count towards the limit for the lines themselves (#445).
        self.assertGreaterEqual(most[2], 250)
        script = known_details.PAGE_APPLY_SCRIPT.split("// The Known details Apply family")[0] + """
eval(withDependencies(["quoteBasisIsTooLong", "canonicalQuoteBasisSections", "QUOTE_TOO_LONG_MESSAGE"], ["QuoteBasisTooLarge", "state", "elements", "source"]));
var QuoteBasisTooLarge = eval("(" + /\\nclass QuoteBasisTooLarge [^\\n]+/.exec(source)[0].trim() + ")");
const quotes = JSON.parse(fs.readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify([QUOTE_TOO_LONG_MESSAGE, quotes.map((quote) => quoteBasisIsTooLong(canonicalQuoteBasisSections(quote)))]));
"""
        done = subprocess.run([existing.require_node(self), "-e", script], cwd=existing.ROOT, input=json.dumps(quotes),
                              text=True, encoding="utf-8", capture_output=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [TOO_LONG, [False, True] * len(limits)])

    def test_the_biggest_quotes_the_page_accepts_can_be_confirmed(self):
        """Confirm sends a quote's lines, rows and price choices more than once. The page's own request for the biggest
        quotes of each shape, with every row on Output and in the last Confirm, is one the server takes."""
        priced = {"tag": "Include", "custom_pricing": False}
        plain = "steel frame with a matt finish "
        inches = 'frame 6" x 4" x 2" '
        shapes = {
            # name: fields of each line, characters a line, how many lines keep choices, characters a choice, wording
            "many short lines": ({}, 40, 0, 0, plain), "priced lines": (priced, 180, 0, 0, inches), "long lines": ({}, 1430, 0, 0, inches),
            "long lines with choices": ({}, 1430, None, 200, inches), "short lines with choices": ({}, 60, None, 30, plain),
            "priced lines, some with choices": (priced, 400, 300, 60, inches),
        }
        quotes = []
        for fields, characters, with_choices, choice_characters, words in shapes.values():
            def sections(count, fields=fields, characters=characters, kept=with_choices, said=choice_characters, words=words):
                basis = basis_with_choices(count, choices=0)
                possible = basis_with_choices(1, CHOICES if kept != 0 else 0)[0]["lines"][0]["possible_pricing_matches"]
                possible = [{**match, "description": (match["description"] + " " + words * said)[:said].strip()} for match in possible]
                for number, line in enumerate(basis[0]["lines"]):
                    line["text"] = (line["text"] + " " + words * characters)[:characters].strip()
                    if fields:
                        line.update(fields, pricing_keyword=f"synthetic-item-{number}", catalog_description=line["text"], pricing_reference_description=line["text"])
                    if possible and (kept is None or number < kept):
                        line["possible_pricing_matches"] = possible
                    else:
                        line.pop("possible_pricing_matches")
                # A section's text is one string with a limit of its own.
                lines, parts = basis[0]["lines"], count * characters // 200000 + 1
                return [{"id": f"floors-{part}", "title": f"Floors {part}", "lines": lines[part::parts]} for part in range(parts)]
            quotes.append(sections(most_that_fits(3000, sections)))
        done = subprocess.run([existing.require_node(self), "tests/confirm_rows_harness.cjs"], cwd=existing.ROOT, capture_output=True, text=True,
                              encoding="utf-8", check=False, input=json.dumps({"reference": {"id": "synthetic", "source": "company", "items": []}, "biggest": quotes}))
        self.assertEqual(done.returncode, 0, done.stderr)
        sent = dict(zip(shapes, json.loads(done.stdout)["biggest"]))
        for name, (size, lines, rows, card) in sent.items():
            with self.subTest(quote=name):
                self.assertEqual(rows, [lines] * 3, "every line is a row of the quote, of Output and of the last Confirm")
                self.assertEqual(card, [lines] * 2, "the waiting size card is in the request, with every line and row")
                self.assertLess(size, webapp.MAX_REQUEST_BYTES)
        # The test is of quotes near the limit, not of small ones.
        self.assertGreater(max(size for size, *_ in sent.values()), webapp.MAX_REQUEST_BYTES // 2)

    def test_staff_are_told_when_a_quote_too_long_to_save_would_not_survive_a_refresh(self):
        """The page's own save to the browser, with and without room in it, and the words it then shows."""
        script = known_details.PAGE_APPLY_SCRIPT.split("// The Known details Apply family")[0] + PAGE_ROOM_SCRIPT
        most = most_that_fits(webapp.AUTHORITATIVE_BASIS_MAX_ARRAY_ELEMENTS, basis_of)
        cases = [[basis_of(size), room] for size in (most, most + 1) for room in (True, False)]
        done = subprocess.run([existing.require_node(self), "-e", script], cwd=existing.ROOT, input=json.dumps(cases),
                              text=True, encoding="utf-8", capture_output=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        said = f"Quote could not be saved. {TOO_LONG}"
        lost = " It is also too long for this browser to keep: refreshing or closing this page loses it."
        # The server has the quote that fits, so a full browser loses nothing of it.
        self.assertEqual(json.loads(done.stdout), [[], [], [f"{said} Code: NEEDS_INPUT."], [f"{said}{lost} Code: NEEDS_INPUT."]])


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

    def test_a_long_analysis_is_sealed_whole_so_every_line_has_its_price(self):
        with tempfile.TemporaryDirectory(dir=existing.test_temp_root()) as tmp, \
                mock.patch.dict(os.environ, {**FIXTURE._ledger_env(), "QUOTE_DATA_ROOT": tmp}):
            request, draft = self.analysis(ROWS, "quote-sealed")
            self.assertEqual(len(draft["pricing_analysis_seal"]["rows"]), ROWS)
            self.assertEqual(self.prices(FIXTURE._ledger_brief_rows(request)), dict.fromkeys(row_ids(ROWS), CARPET_PRICE))

    def test_the_price_record_keeps_the_quotes_own_lines_and_the_last_that_left_it(self):
        def saved(existing_record, names):
            draft = {"lineItems": [{"source_basis_line_id": name} for name in names]}
            return {"pricing_ledger": webapp.pricing_ledger_after_save(existing_record, draft, scope="s", session_id="q", now=1.0)}

        first, second = row_ids(ROWS), [f"new-{number}" for number in range(ROWS)]
        record = saved(saved({}, first), second)
        self.assertEqual(list(record["pricing_ledger"]["rows"]), [*first[-webapp.PRICING_LEDGER_MAX_DEPARTED_ROWS:], *second])
        self.assertEqual(webapp.normalized_pricing_ledger(record["pricing_ledger"]), record["pricing_ledger"])

    def test_every_row_keeps_its_price_through_two_saves_and_a_reopen(self):
        with tempfile.TemporaryDirectory(dir=existing.test_temp_root()) as tmp, \
                mock.patch.dict(os.environ, {**FIXTURE._ledger_env(), "QUOTE_DATA_ROOT": tmp}), existing.LocalRunnerServer() as runner:
            headers = FIXTURE._ledger_runner_headers(runner)
            request, _ = self.analysis(ROWS, "quote-priced")
            first = FIXTURE.http_json(runner, "POST", SAVE, body=request, headers=headers, timeout=60)
            self.assertEqual(first["status"], 200, first["text"][-500:])
            restored = FIXTURE._ledger_reopened(request, FIXTURE.http_json(runner, "GET", f"{SAVE}/quote-priced", headers=headers, timeout=60))
            restored["expected_draft_version"] = first["body"]["quote_session"]["draft_version"]
            second = FIXTURE.http_json(runner, "POST", SAVE, body=restored, headers=headers, timeout=60)
            self.assertEqual(second["status"], 200, second["text"][-500:])
            answer = FIXTURE.http_json(runner, "GET", f"{SAVE}/quote-priced", headers=headers, timeout=60)
            reopened = FIXTURE._ledger_reopened(request, answer)
            self.assertEqual(self.prices(FIXTURE._ledger_brief_rows(reopened)), dict.fromkeys(row_ids(ROWS), CARPET_PRICE))
            # 1 + 2 + ... + 1000 = 500,500 sqm at 14.40.
            self.assertEqual(answer["body"]["quote_session"]["commercials"]["subtotal"], 7207200.00)

    def test_a_late_line_ticked_back_in_gets_its_price_back(self):
        case = spatial.PricingSpatialContextTest()
        case.setUp()
        self.addCleanup(case.doCleanups)
        with tempfile.TemporaryDirectory(dir=existing.test_temp_root()) as tmp, \
                mock.patch.dict(os.environ, {**FIXTURE._ledger_env(), "QUOTE_DATA_ROOT": tmp}), existing.LocalRunnerServer() as runner:
            payload, item = case.selection_payload("Synthetic cafe chairs at the synthetic round tables")
            payload["quote_session"] = {"session_id": "quote-late-tick"}
            [row], [section] = payload["line_items"], payload["quote_basis_sections"]
            [line], late = section["lines"], row_ids(ROWS)[-1]
            payload["line_items"] = [{**row, "source_basis_line_id": row_id, "pricing_keyword": item["id"]} for row_id in row_ids(ROWS)]
            for each in payload["line_items"]:
                each["pricing_authority"] = webapp.build_pricing_authority(
                    "catalog", each, price=webapp.pricing_reference_sale_unit_price(item),
                    reference_authority=webapp.exact_pricing_reference_authority(payload), catalog_item=item)
            section["lines"] = [{**line, "id": row_id, "tag": "Include"} for row_id in row_ids(ROWS)]
            payload["pricing_analysis_seal"] = webapp.issue_pricing_analysis_seal(
                payload, payload["line_items"], source_units=dict.fromkeys(row_ids(ROWS), "nos"))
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
            self.assertEqual(ids(answer["body"]["line_items"]), row_ids(ROWS))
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
            others = [f"other-{number}" for number in range(ROWS - 1)]
            request["line_items"] = [{**row, "source_basis_line_id": row_id, "unmatched_pricing_offer": "0" * 64}
                                     for row_id in others] + [row]
            request["quote_basis_sections"][0]["lines"] = [{**line, "id": row_id} for row_id in others] + [line]
            self.assertEqual(list(webapp.copied_pricing_offers(copied)), [token])


PAGE_ROOM_SCRIPT = r"""
const [cases, dialogs] = [JSON.parse(fs.readFileSync(0, "utf8")), []];
let room = true;
eval(withDependencies(["saveSessionState", "canonicalQuoteBasisSections"], ["QuoteBasisTooLarge", "state", "elements", "source", "quoteSaveConflict", "QuoteSaveConflict",
  "commitActiveOutputEditor", "currentBrowserRecoveryScope", "browserTabRecovery", "ownQuoteSaves", "tabRecordKey", "buildRecoverySnapshot", "sessionFileRecordsFromDraft",
  "acknowledgePricingReviewInDraft", "redrawIssuedFiles", "saveWorkspaceViewState", "keepSessionFiles", "window", "quoteDraftShouldPersistToDashboard", "filesWaiting"]));
eval(withDependencies(["QUOTE_TOO_LONG_ANSWER", "quoteSessionDraftSynchronizationFailureMessage", "quoteSessionSaveFailureFrom", "quoteBasisIsTooLong"],
  ["QuoteBasisTooLarge", "state", "elements", "source", "quoteSaveConflict", "canonicalQuoteBasisSections", "showQuoteNotSavedModal"]));
var QuoteBasisTooLarge = eval("(" + /\nclass QuoteBasisTooLarge [^\n]+/.exec(source)[0].trim() + ")");
var QuoteSaveConflict = eval("(" + /\nclass QuoteSaveConflict \{[^]*?\n\}/.exec(source)[0].trim() + ")");
var commitActiveOutputEditor = () => "idle", currentBrowserRecoveryScope = () => "synthetic", browserTabRecovery = { touch() {} }, tabRecordKey = (key) => key;
var ownQuoteSaves = { copyWritten() {}, forget() {} }, filesWaiting = { files: [] };
var buildRecoverySnapshot = () => ({}), sessionFileRecordsFromDraft = () => [], acknowledgePricingReviewInDraft = () => {}, redrawIssuedFiles = () => {}, saveWorkspaceViewState = () => {};
var keepSessionFiles = async () => {}, showQuoteNotSavedModal = (message) => dialogs.at(-1).push(message);
var window = { localStorage: { setItem() { if (!room) throw new Error("the browser is full"); } } };
var state = { activeAppView: "quote", quoteSessionId: "quote-synthetic", pricingDraftVersion: "", quoteBasisSections: [] }, elements = {};
for (const [sections, hasRoom] of cases) {
  room = hasRoom; dialogs.push([]); state.quoteBasisSections = sections;
  var quoteSaveConflict = new QuoteSaveConflict({});
  saveSessionState(); saveSessionState(); // Said once, not at every save.
}
process.stdout.write(JSON.stringify(dialogs));
"""


class LongAnalysisTest(FixtureCase):
    def answer(self, count):
        """An AI answer of this many lines, a fifth of them in another group than their row, which come in any order."""
        payload = {"pricing_reference_id": "synthetic-exhibition-fixture-pricing", "pricing_reference_source": "local"}
        items = list(webapp.pricing_catalog_runtime_lookup_for_payload(payload, webapp.profile_id_from_payload(payload)).values())
        groups, rows = {}, []
        for number, row_id in enumerate(row_ids(count)):
            item = items[number % len(items)]
            said = {"pricing_keyword": item["id"], "quantity": number + 1, "unit": item["unit_hint"]}
            groups.setdefault(item["section"] if number % 5 else "Quote Basis", []).append(
                {"id": row_id, "tag": "Confirm", "text": item["description"], "confidence_pct": 80, **said})
            rows.append({"source_basis_line_id": row_id, "section": item["section"], "description": item["description"], **said})
        random.Random(4).shuffle(rows)
        return payload, {"project": {}, "line_items": rows, "quote_basis_sections": [
            {"id": f"group-{number}", "title": title, "lines": lines} for number, (title, lines) in enumerate(groups.items())]}

    def test_twice_the_lines_need_about_twice_the_row_checks(self):
        """Every row was held against every line: 400 lines asked 3.2 times as much as 200 (#445)."""
        asked, resource_id = {}, webapp.safe_resource_id
        for count in (200, 400):
            payload, answer = self.answer(count)
            with mock.patch.object(webapp, "safe_resource_id", side_effect=resource_id) as compared:
                draft = webapp.finalized_remote_draft_result(payload, copy.deepcopy(answer), "openai", "OpenAI", {"booth_width": 6, "booth_depth": 3}, [])
            asked[count] = compared.call_count
            sent = {row["source_basis_line_id"]: (row["pricing_keyword"], row["quantity"]) for row in answer["line_items"]}
            lines = [line for section in draft["quote_basis_sections"] for line in section["lines"] if not line.get("booth_profile")]
            for found in ([(line["id"], line["pricing_keyword"], float(line["quantity"])) for line in lines if line["id"] in sent],
                          [(row["source_basis_line_id"], row["pricing_keyword"], row["quantity"]) for row in draft["line_items"]]):
                self.assertEqual(sorted(found), sorted((row_id, *said) for row_id, said in sent.items()))
        self.assertLess(asked[400] / asked[200], 2.3, asked)


class LongQuoteFilesTest(FixtureCase):
    """The customer's files of a long quote, made by the real generator from the reopened quote and its copy."""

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

    def request(self, session_id, words, count=ROWS):
        base = existing.valid_payload()
        base.update(profile_id="long-profile", profile_source="company", pricing_reference_id="long-pricing",
                    pricing_reference_source="company", pricing_reference={"id": "long-pricing", "source": "company", "currency": "SGD"})
        request, _ = FIXTURE._ledger_analysis(
            [(row_id, "Floors", words(number), number, "sqm", FIXTURE.LEDGER_CARPET)
             for number, row_id in enumerate(row_ids(count), 1)], session_id=session_id, auth_session=self.owner, payload=base)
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
        request = self.saved_and_reopened(self.request(name, words))
        # A run asks for the same Quote Basis over 100 times and checks it a few times only: each check of a long one takes long.
        with mock.patch.object(webapp, "check_quote_basis_sections", side_effect=webapp.check_quote_basis_sections) as check:
            result = self.generate(request)
        self.assertEqual(result["status"], "completed", result)
        self.assertLessEqual(check.call_count, 12)
        return Path(result["output_dir"]) / "quotation.xlsx"

    def test_the_excel_of_a_reopened_quote_has_every_row_and_the_right_totals(self):
        path = self.workbook("quote-long-excel")
        cells = {ref: value for ref, (value, _) in workbook_summary(path)["cells"].items()}
        rows = [tuple(cells[f"{column}{row}"][1] for column in "BCDE")
                for row in sorted(int(ref[1:]) for ref, (kind, _) in cells.items() if ref[0] == "E" and kind == "number")]
        self.assertEqual(rows, [(str(number), "sqm", CARPET_PRICE, round(number * CARPET_PRICE, 2)) for number in range(1, ROWS + 1)])
        # 1 + 2 + ... + 1000 = 500,500 sqm x 14.40 = 7,207,200.00; GST 9% = 648,648.00; together 7,855,848.00.
        totals = cached_formula_values(path)
        self.assertEqual([totals[ref] for ref in sorted(totals)], [7207200.00, 648648.00, 7855848.00])
        # The run's own record holds the whole quote as well, well inside the most one record can hold.
        with webapp.app_storage_for_auth_session(self.owner).connection() as connection:
            (body,), = [tuple(row) for row in connection.execute(
                "select e.evidence_json from sqag_generation_evidence e join sqag_generation_runs r on r.run_id = e.run_id "
                "where e.evidence_type = 'generation_manifest' and r.quote_session_id = ?", ("quote-long-excel",))]
        self.assertLess(len(body), webapp.MAX_GENERATION_MANIFEST_BYTES // 2)
        record = json.loads(body)
        self.assertEqual(ids(record["output_rows"]), row_ids(ROWS))
        self.assertEqual([line["id"] for line in record["approved_basis"][0]["lines"]], row_ids(ROWS))

    def evidence(self, session_id):
        with webapp.app_storage_for_auth_session(self.owner).connection() as connection:
            return {kind: body for kind, body in connection.execute(
                "select e.evidence_type, e.evidence_json from sqag_generation_evidence e join sqag_generation_runs r on r.run_id = e.run_id "
                "where r.quote_session_id = ?", (session_id,))}

    def test_an_excel_that_is_not_made_keeps_a_short_record_until_its_rows_are_accepted(self):
        words = lambda number: f"Synthetic carpet tile flooring, part {number}"  # noqa: E731
        request = self.saved_and_reopened(self.request("quote-long-refused", words))
        refused = {**copy.deepcopy(request), "expected_draft_version": "a" * 64}
        for number in (3, 700):
            refused["line_items"][number - 1]["quantity"] = 0
        told = self.generate(refused)
        self.assertEqual((told["status"], told["errors"]), ("blocked", [f"Line item {number} needs a positive quantity and a unit." for number in (3, 700)]))
        kept = self.evidence("quote-long-refused")
        self.assertLess(sum(map(len, kept.values())), 4096, {kind: len(body) for kind, body in kept.items()})
        self.assertNotIn("Synthetic carpet tile", "".join(kept.values()))
        # Counts and sizes still say what was asked for.
        asked, why = json.loads(kept["request_manifest"]), json.loads(kept["result_summary"])
        self.assertEqual(asked["request_evidence"]["output_row_count"], ROWS)
        # Why it was refused, and which rows of which saved quote it was about.
        self.assertEqual((why["error_code"], why["refused_rows"], why["refused_row_count"]), (told["error_code"], [3, 700], 2))
        self.assertEqual(asked["expected_draft_version"], "a" * 64)
        fingerprint = webapp.minimal_forensic_request_summary(refused)["output_rows_sha256"]
        self.assertEqual(asked["output_rows_sha256"], fingerprint)
        self.assertNotEqual(webapp.minimal_forensic_request_summary(request)["output_rows_sha256"], fingerprint)
        # A run whose rows the checks accepted and whose Excel then failed keeps those rows, to find out why.
        with mock.patch.object(webapp.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", "synthetic failure")):
            self.assertNotEqual(self.generate(request)["status"], "completed")
        kept = self.evidence("quote-long-refused")
        self.assertLess(len(kept["request_manifest"]), 4096)
        self.assertEqual(ids(json.loads(kept["request_rows"])["output_rows"]), row_ids(ROWS))

    def test_an_excel_that_takes_long_is_never_stopped_and_one_that_fails_says_so_as_before(self):
        """The maker was ended after 90 seconds, and staff read "Failed. Please try again" (#445). The owner: let it finish."""
        folder = self.root / "slow-maker"
        folder.mkdir()
        starts, go = folder / "starts.txt", folder / "go.txt"
        self.addCleanup(go.touch)  # a maker still waiting ends with the test
        real_run = subprocess.run

        def limits_pass_sooner(command, **named):
            return real_run(command, **{**named, **({"timeout": named["timeout"] / 90} if named.get("timeout") else {})})

        with mock.patch.object(webapp.subprocess, "run", limits_pass_sooner), existing.LocalRunnerServer() as runner:
            ask = lambda method, path, body=None: FIXTURE.http_json(runner, method, path, body=body, headers=self.headers, timeout=60)["body"]  # noqa: E731
            for name, then in (("made", f"sys.path.insert(0, {str(webapp.GENERATOR_PATH.parent)!r}); runpy.run_path({str(webapp.GENERATOR_PATH)!r}, run_name='__main__')"),
                               ("failed", "sys.exit(1)")):
                with self.subTest(maker=name):
                    maker = folder / f"{name}.py"
                    maker.write_text(f"import pathlib, runpy, sys, time\nopen({str(starts)!r}, 'a').write('started ')\n"
                                     f"while not pathlib.Path({str(go)!r}).exists(): time.sleep(0.05)\n{then}\n", encoding="utf-8")
                    starts.write_text("", encoding="utf-8")
                    go.unlink(missing_ok=True)
                    request = self.saved_and_reopened(self.request(f"quote-slow-{name}", lambda number: f"Synthetic carpet tile flooring, part {number}", count=3))
                    job = {"type": "generate", "job_id": f"job-slow-maker-{name}", "payload": request}
                    with mock.patch.object(webapp, "GENERATOR_PATH", maker):
                        self.assertEqual(ask("POST", "/api/jobs", job)["status"], "running")
                        until = time.monotonic() + 60
                        while not starts.read_text(encoding="utf-8") and time.monotonic() < until:
                            time.sleep(0.05)
                        time.sleep(1.5)  # the old limit, 1 second here, has passed
                        self.assertEqual(ask("GET", f"/api/jobs/{job['job_id']}")["status"], "running")
                        # Asked for again meanwhile, it is the same run.
                        self.assertEqual(ask("POST", "/api/jobs", job)["status"], "running")
                        go.touch()
                        while (ended := ask("GET", f"/api/jobs/{job['job_id']}"))["status"] == "running" and time.monotonic() < until:
                            time.sleep(0.1)
                    self.assertEqual(starts.read_text(encoding="utf-8"), "started ")
                    result = ended["result"]
                    if name == "failed":
                        self.assertEqual((ended["status"], result["errors"]), ("failed", [f"{webapp.GENERIC_REFERENCED_FAILURE_MESSAGE} Reference: {result['error_reference']}."]))
                        continue
                    self.assertEqual((ended["status"], result["errors"]), ("completed", []))
                    [excel] = [each for each in result["files"] if each["name"] == "quotation.xlsx"]
                    status, content = existing.local_http_get_bytes(runner, excel["url"], headers=self.headers)
                    self.assertEqual((status, content[:2]), (200, b"PK"))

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
        amounts = [f"{round(number * CARPET_PRICE, 2):,.2f}" for number in range(1, ROWS + 1)]
        missing = [f"{number} sqm at {amount}" for number, amount in enumerate(amounts, 1)
                   if f" {number} sqm 14.40 {amount}" not in text]
        self.assertEqual(missing, [])
        self.assertIn("7,855,848.00", text)


class QuotationApiRowsTest(unittest.TestCase):
    def test_an_api_quote_at_its_own_line_limit_keeps_every_line_and_price(self):
        count = API_LIMITS["basis_lines"]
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
