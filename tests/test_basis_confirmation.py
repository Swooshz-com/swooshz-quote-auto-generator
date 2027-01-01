"""The server refuses a Confirm while a Quote Basis line is undecided (#334, `webapp/basis_confirmation.py`).

The page checks this too, but a page opened before an update does not, so every route that can save a Confirm
is driven here over HTTP as such a page sends it, on local file storage and on database storage (SQLite).
What counts as undecided is run through the page's own rule and the server's. Synthetic quotes only: no live
system, provider or paid AI.
"""
from __future__ import annotations

import copy
import functools
import json
import os
import subprocess
import unittest
from unittest import mock

from tests import test_quote_line_decisions as line_decisions
from tests import test_webapp as existing
from webapp import server as webapp

MESSAGE = "Resolve all review lines before confirming quotation basis."
SAVE = "/api/quote-sessions"


def line(line_id, tag, text, **fields):
    return {"id": line_id, "tag": tag, "text": text, **fields}


def sections(*lines):
    return [{"id": "synthetic-section", "title": "Synthetic section", "lines": list(lines)}]


# One saved line each, and how many undecided lines the Quote Basis shows for it.
LINE_CASES = {
    "ticked": (line("a", "Include", "Synthetic wall"), 0),
    "ticked under its older name": (line("a", "matched", "Synthetic wall"), 0),
    "excluded": (line("a", "Exclude", "Synthetic wall"), 0),
    "excluded with its price never accepted": (line("a", "Exclude", "Synthetic wall", custom_pricing=True), 0),
    "waiting for staff": (line("a", "Confirm", "Synthetic wall"), 1),
    "no tag": ({"id": "a", "text": "Synthetic wall"}, 1),
    "an unknown tag": (line("a", "Approved", "Synthetic wall"), 1),
    "typed price accepted": (line("a", "Custom", "Synthetic wall", custom_pricing=True, custom_confirmed=True), 0),
    "typed price, never accepted": (line("a", "Custom", "Synthetic wall", custom_pricing=True), 1),
    "typed price, accepted is false": (line("a", "Custom", "Synthetic wall", custom_confirmed=False), 1),
    "typed price under another name": (line("a", "Needs Pricing", "Synthetic wall"), 1),
    "typed price, put back to review": (line("a", "Confirm", "Synthetic wall", custom_pricing=True, custom_confirmed=True), 1),
    "ticked with a typed price": (line("a", "Include", "Synthetic wall", custom_pricing=True), 0),
    "a size is kept": (line("a", "Confirm", "12 sqm synthetic carpet", quantity=12, unit="sqm"), 1),
    "a note": (line("a", "Confirm", "36 sqm floor area assumed", note=True), 1),
    "a ticked note": (line("a", "Include", "36 sqm floor area assumed", note=True), 0),
    "two lines in one": (line("a", "Include", "Include: synthetic door; Confirm: synthetic lamp"), 1),
    "words before a tag": (line("a", "Confirm", "synthetic door; Exclude: synthetic lamp"), 1),
    "the booth's size": (line("a", "Confirm", "Booth footprint 6m x 3m"), 0),
    # A line that opens with the booth's size is the booth's own fact only while it holds no quantity (#446 row 28).
    "a floor line with the booth's size in it": (line("a", "Confirm", "Booth floor area 6m x 6m carpet", quantity=36, unit="sqm"), 1),
    "the same line, ticked": (line("a", "Include", "Booth floor area 6m x 6m carpet", quantity=36, unit="sqm"), 0),
    "the same line, with no size": (line("a", "Confirm", "Booth floor area 6m x 6m carpet"), 0),
    "the same line, marked by the draft": (line("a", "Confirm", "Booth floor area 6m x 6m carpet", quantity=36, booth_profile=True), 0),
    "the booth's size with a price": (line("a", "Confirm", "Booth footprint 6m x 3m", pricing_keyword="synthetic-floor"), 1),
    "the booth profile": (line("a", "Confirm", "Corner booth", booth_profile=True), 0),
    "a line of words only": ("Confirm: synthetic lamp", 1),
    "a ticked line of words only": ("Include: synthetic lamp", 0),
    "no words": (line("a", "Confirm", "  "), 0),
}
# A line whose size the AI left open: whether staff still have to type it.
ASKED = {"quantity": 5, "unit": "nos", "asked": True}
SIZE_CASES = {
    "asked": (line("a", "Include", "Synthetic stool", quantity="5", unit="nos", quantity_estimate=ASKED), True),
    "asked, a price typed": (line("a", "Custom", "Synthetic stool", quantity=5, unit="nos", custom_confirmed=True, quantity_estimate=ASKED), True),
    "asked, in the unit's other name": (line("a", "Include", "Synthetic stool", quantity=5, unit="pcs", quantity_estimate=ASKED), True),
    "asked in another script": (line("a", "Include", "Synthetic stool", quantity=5, unit="\u5f20", quantity_estimate={**ASKED, "unit": "\u5f20"}), True),
    "left out": (line("a", "Exclude", "Synthetic stool", quantity=5, unit="nos", quantity_estimate=ASKED), False),
    "another number typed": (line("a", "Include", "Synthetic stool", quantity=6, unit="nos", quantity_estimate=ASKED), False),
    "another unit typed": (line("a", "Include", "Synthetic stool", quantity=5, unit="sets", quantity_estimate=ASKED), False),
    "typed, the mark gone": (line("a", "Include", "Synthetic stool", quantity=5, unit="nos"), False),
    "a predicted size": (line("a", "Include", "Synthetic stool", quantity=5, unit="nos", quantity_estimate={"quantity": 5, "unit": "nos"}), False),
    "a mark that is not true": (line("a", "Include", "Synthetic stool", quantity=5, unit="nos", quantity_estimate={**ASKED, "asked": "yes"}), False),
}
# What str.splitlines() also takes for a new line, and the page does not.
ODD_BREAKS = "\v\f\x1c\x1d\x1e\x85\u2028\u2029"
QUOTE_CASES = {
    "no basis": ({"quoteBasis": {}, "quoteBasisSections": []}, 0),
    "a section without lines": ({"quoteBasisSections": [{"id": "a", "title": "A", "lines": []}]}, 0),
    "text boxes only": ({"quoteBasis": {"surfaces": "Include: wall\nConfirm: door", "furniture": "Custom: stool"}}, 2),
    "text boxes, all decided": ({"quoteBasis": {"surfaces": "Include: wall", "furniture": "Exclude: stool"}}, 0),
    # Where the page starts a new line, the server does too.
    **{f"text boxes, a new line at {name}": ({"quoteBasis": {"surfaces": f"Include: wall{cut}Confirm: door"}}, 1)
       for name, cut in {"LF": "\n", "CRLF": "\r\n", "CR": "\r", "a written \\n": "\\n"}.items()},
    # And where the page does not, neither does the server: these stay inside the ticked line (#334).
    **{f"text boxes, U+{ord(odd):04X} inside a ticked line": ({"quoteBasis": {"surfaces": f"Include: wall{odd}Confirm: door"}}, 0)
       for odd in ODD_BREAKS},
    "text boxes, a line of only an invisible mark": ({"quoteBasis": {"surfaces": "Include: wall\n\ufeff\nExclude: door"}}, 0),
}


class OneMeaningOfUndecidedTest(unittest.TestCase):
    """The page and the server count the same undecided lines."""

    def test_the_page_and_the_server_agree_on_every_case(self):
        cases = {f"line: {name}": ({"quoteBasisSections": sections(value)}, expected)
                 for name, (value, expected) in LINE_CASES.items()}
        cases.update({f"quote: {name}": value for name, value in QUOTE_CASES.items()})
        node = existing.require_node(self)
        completed = subprocess.run(
            [node, "scripts/lib/undecided-basis-lines.mjs", "webapp/static/app.js"], cwd=str(existing.ROOT), text=True,
            input=json.dumps([quote for quote, _expected in cases.values()]), capture_output=True, check=False, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        page = json.loads(completed.stdout)
        rule = webapp.BASIS_CONFIRMATION
        for (name, (quote, expected)), seen in zip(cases.items(), page, strict=True):
            with self.subTest(case=name):
                self.assertTrue(seen["readable"])
                self.assertEqual(sum(entry["undecided"] for entry in seen["lines"]), expected, "the page")
                self.assertEqual(sum(map(rule.line_is_undecided, rule.lines(quote))), expected, "the server")

    def test_the_page_and_the_server_ask_for_the_same_sizes(self):
        node = existing.require_node(self)
        completed = subprocess.run(
            [node, "tests/quote_truth_harness.cjs", "askedLines"], cwd=str(existing.ROOT), text=True, encoding="utf-8",
            input=json.dumps([value for value, _expected in SIZE_CASES.values()]), capture_output=True, check=False, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        rule = webapp.BASIS_CONFIRMATION
        for (name, (value, expected)), page in zip(SIZE_CASES.items(), json.loads(completed.stdout), strict=True):
            with self.subTest(case=name):
                self.assertIs(page, expected, "the page")
                [read] = rule.lines({"quoteBasisSections": sections(value)})
                self.assertIs(rule.line_is_undecided(read), expected, "the server")


def on_each_storage(check):
    @functools.wraps(check)
    def test(self):
        for backend_class in (line_decisions.LocalBackend, line_decisions.DatabaseBackend):
            with self.subTest(storage=backend_class.name), backend_class(self).running() as backend:
                check(self, backend)
    return test


class ConfirmRoutesTest(unittest.TestCase):
    DECIDED = sections(
        line("carpet", "Include", "synthetic carpet tile", quantity=36, unit="sqm"),
        line("door", "Custom", "synthetic storage door", quantity=1, unit="nos", custom_pricing=True, custom_confirmed=True),
        line("strip", "Exclude", "synthetic vinyl strip", quantity=4, unit="m"),
        line("lamp", "Include", "synthetic lamp", quantity=8, unit="nos"),
    )

    @staticmethod
    def undecided(**changes):
        """The decided basis with some lines put back: {"lamp": "Confirm"} or {"door": {...}}."""
        basis = copy.deepcopy(ConfirmRoutesTest.DECIDED)
        for entry in basis[0]["lines"]:
            change = changes.get(entry["id"])
            if change is not None:
                entry.update(change if isinstance(change, dict) else {"tag": change})
        return basis

    @staticmethod
    def rows(*line_ids):
        return [{"source_basis_line_id": line_id, "section": "Synthetic section", "description": f"synthetic {line_id}",
                 "quantity": 1, "unit": "nos", "price_mode": "Priced", "unit_price_override": 25} for line_id in line_ids]

    def quote(self, backend, session_id, basis, *, confirmed, output=(), **draft):
        """What a page sends when it saves the whole quote."""
        payload = line_decisions.QuoteLineDecisionsTest().base_payload(backend, session_id)
        payload["draft_state"].update(
            quoteBasisSections=copy.deepcopy(basis), lineItems=self.rows(*output), outputRows=self.rows(*output),
            originalOutputRows=self.rows(*output), basisConfirmed=confirmed, **draft)
        return payload

    def save(self, backend, payload, version=None):
        existing.WebappServerTest().reset_rate_limit_state()
        body = payload if version is None else {**payload, "expected_draft_version": version}
        return backend.call("POST", SAVE, copy.deepcopy(body))

    def accepted(self, answer):
        status, body = answer
        self.assertEqual((status, body.get("status")), (200, "saved"), body)
        return body["quote_session"]["draft_version"]

    def assert_refused(self, answer):
        status, body = answer
        self.assertEqual(status, 409, body)
        # What a page opened before an update needs to stop at once and ask staff to reopen the quote.
        self.assertEqual((body["status"], body["reason_code"]), ("conflict", "quote_draft_stale"))
        self.assertIs(body["basis_undecided"], True)
        self.assertEqual(body["errors"], [MESSAGE])
        # The same code as the page's own check, not that the quote changed.
        self.assertEqual(body["error_code"], "NEEDS_INPUT")

    def saved_by_an_earlier_release(self, backend, session_id, **draft):
        """A confirmed quote whose saved lines look undecided: live 83309d9 accepted such a Confirm."""
        payload = self.quote(backend, session_id, self.undecided(lamp="Confirm", door={"custom_confirmed": False}),
                             confirmed=True, output=("carpet", "door", "lamp"), **draft)
        with mock.patch.object(webapp.BASIS_CONFIRMATION, "refuses_save", return_value=False):
            return payload, self.accepted(self.save(backend, payload, ""))

    @on_each_storage
    def test_a_confirm_with_an_undecided_line_is_refused_and_nothing_is_saved(self, backend):
        draft = self.quote(backend, "quote-bc-first", self.undecided(lamp="Confirm"), confirmed=False)
        version = self.accepted(self.save(backend, draft, ""))
        saved = backend.raw("quote-bc-first")
        attempts = {
            "a line waits for staff": self.undecided(lamp="Confirm"),
            # The tag says Custom and the page sends a typed price for it, but nobody accepted the line.
            "a typed price nobody accepted": self.undecided(door={"custom_confirmed": False}),
            "a tag the server does not know": self.undecided(lamp="Approved"),
            # Ticked, but the AI gave two sizes and nobody typed the right one (#446).
            "a size staff have not typed": self.undecided(lamp={"quantity_estimate": {"quantity": 8, "unit": "nos", "asked": True}}),
            # A Confirm that brings no Quote Basis is judged by the saved one.
            "no basis sent": [],
        }
        for name, basis in attempts.items():
            for kept in (("carpet",), ("carpet", "door", "lamp")):
                with self.subTest(case=name, rows=kept):
                    confirm = self.quote(backend, "quote-bc-first", basis, confirmed=True, output=kept)
                    if not basis:
                        confirm["draft_state"].pop("quoteBasis", None)
                    self.assert_refused(self.save(backend, confirm, version))
                    self.assert_refused(self.save(backend, confirm))
                    self.assertEqual(backend.raw("quote-bc-first"), saved, "a refused Confirm changed the quote")
        # The refused page's version is still the current one: once staff decide, the same Confirm is accepted.
        decided = self.quote(backend, "quote-bc-first", self.DECIDED, confirmed=True, output=("carpet", "door", "lamp"))
        self.accepted(self.save(backend, decided, version))
        self.assertIs(backend.metadata("quote-bc-first")["draft_state"]["basisConfirmed"], True)

    @on_each_storage
    def test_a_quote_saved_as_text_confirms_when_the_page_shows_nothing_to_decide(self, backend):
        # An old quote without sections. The page reads its one text line as ticked, so its Confirm goes through (#334).
        for number, odd in enumerate(ODD_BREAKS):
            with self.subTest(character=f"U+{ord(odd):04X}"):
                quote_id = f"quote-bc-text-{number}"
                text = f"Include: synthetic carpet tile{odd}Confirm: with its edge trim"
                draft = self.quote(backend, quote_id, [], confirmed=False, output=("carpet",), quoteBasis={"platform": text})
                version = self.accepted(self.save(backend, draft, ""))
                draft["draft_state"]["basisConfirmed"] = True
                self.accepted(self.save(backend, draft, version))
                saved = backend.metadata(quote_id)["draft_state"]
                self.assertIs(saved["basisConfirmed"], True)
                self.assertEqual(saved["quoteBasis"], {"platform": text})
        # A line of its own that waits for staff still stops the Confirm, also when the page alone would start it there.
        for number, cut in enumerate(("\n", "\r", "\\n")):
            with self.subTest(new_line=repr(cut)):
                quote_id = f"quote-bc-text-open-{number}"
                draft = self.quote(backend, quote_id, [], confirmed=False, output=("carpet",),
                                   quoteBasis={"platform": f"Include: synthetic carpet tile{cut}Confirm: edge trim"})
                version = self.accepted(self.save(backend, draft, ""))
                saved = backend.raw(quote_id)
                draft["draft_state"]["basisConfirmed"] = True
                self.assert_refused(self.save(backend, draft, version))
                self.assertEqual(backend.raw(quote_id), saved)

    @on_each_storage
    def test_a_confirm_over_confirmed_output_cannot_drop_a_line(self, backend):
        quote_id = "quote-bc-again"
        confirmed = self.quote(backend, quote_id, self.DECIDED, confirmed=True, output=("carpet", "door", "lamp"))
        version = self.accepted(self.save(backend, confirmed, ""))
        saved = backend.raw(quote_id)
        # Re-Analyse put lines back to review; a page opened before the update confirms over the kept Output.
        dropped = self.quote(backend, quote_id, self.undecided(lamp="Confirm"), confirmed=True, output=("carpet", "door"))
        self.assert_refused(self.save(backend, dropped, version))
        self.assertEqual(backend.raw(quote_id), saved)
        # Also on a quote an earlier release confirmed with undecided lines: same basis, fewer rows.
        older, version = self.saved_by_an_earlier_release(backend, quote_id + "-older")
        saved = backend.raw(quote_id + "-older")
        dropped = copy.deepcopy(older)
        for key in ("outputRows", "originalOutputRows", "lineItems"):
            dropped["draft_state"][key] = self.rows("carpet")
        self.assert_refused(self.save(backend, dropped, version))
        # Same rows, another decision put back.
        other = copy.deepcopy(older)
        other["draft_state"]["quoteBasisSections"] = self.undecided(lamp="Confirm", carpet="Confirm", door={"custom_confirmed": False})
        self.assert_refused(self.save(backend, other, version))
        self.assertEqual(backend.raw(quote_id + "-older"), saved)

    @on_each_storage
    def test_a_new_quote_cannot_arrive_confirmed_with_an_undecided_line(self, backend):
        new = self.quote(backend, "quote-bc-new", self.undecided(lamp="Confirm"), confirmed=True, output=("carpet",))
        for version in ("", None):
            self.assert_refused(self.save(backend, new, version))
        # Nor by naming a source that does not exist, is not confirmed, or holds other decisions or rows.
        self.accepted(self.save(backend, self.quote(
            backend, "quote-bc-draft", self.undecided(lamp="Confirm"), confirmed=False, output=("carpet",)), ""))
        self.accepted(self.save(backend, self.quote(
            backend, "quote-bc-decided", self.DECIDED, confirmed=True, output=("carpet",)), ""))
        self.saved_by_an_earlier_release(backend, "quote-bc-rows")
        for source in ("quote-bc-missing", "quote-bc-draft", "quote-bc-decided", "quote-bc-rows", "quote-bc-new"):
            with self.subTest(source=source):
                self.assert_refused(self.save(backend, {**new, "copied_from_session_id": source}, ""))
        self.assertEqual(backend.call("GET", SAVE + "/quote-bc-new")[0], 404)

    @on_each_storage
    def test_drafts_decided_quotes_and_quotes_without_a_basis_save_as_before(self, backend):
        cases = {
            "an unfinished draft": self.quote(backend, "quote-bc-a", self.undecided(lamp="Confirm"), confirmed=False),
            "an unfinished draft that keeps its Output": self.quote(
                backend, "quote-bc-b", self.undecided(lamp="Confirm"), confirmed=False, output=("carpet", "door")),
            "excluded lines": self.quote(
                backend, "quote-bc-c", self.undecided(lamp="Exclude", door={"tag": "Exclude", "custom_confirmed": False}),
                confirmed=True, output=("carpet",)),
            "no basis": self.quote(backend, "quote-bc-d", [], confirmed=True, output=("carpet",)),
            "booth facts only wait": self.quote(
                backend, "quote-bc-e", sections(line("size", "Confirm", "Booth footprint 6m x 3m"), *self.DECIDED[0]["lines"]),
                confirmed=True, output=("carpet", "door", "lamp")),
        }
        for name, payload in cases.items():
            with self.subTest(case=name):
                version = self.accepted(self.save(backend, payload, ""))
                payload["draft_state"]["outputRevision"] = 9
                self.accepted(self.save(backend, payload, version))
                saved = backend.metadata(payload["session_id"])["draft_state"]
                self.assertEqual(saved["outputRevision"], 9)
                self.assertEqual(saved["basisConfirmed"], payload["draft_state"]["basisConfirmed"])

    @on_each_storage
    def test_an_older_confirmed_quote_keeps_its_output_edits(self, backend):
        older, version = self.saved_by_an_earlier_release(backend, "quote-bc-older")
        draft = older["draft_state"]
        # Output edits: a typed price, then a row deleted. The first Output stays what Reset goes back to.
        draft["outputRows"][0].update(quantity=40, unit_price_override=9.5)
        version = self.accepted(self.save(backend, older, version))
        del draft["outputRows"][2]
        version = self.accepted(self.save(backend, older, version))
        self.assertEqual([row["source_basis_line_id"] for row in backend.metadata("quote-bc-older")["draft_state"]["outputRows"]],
                         ["carpet", "door"])
        # Reset Output.
        draft["outputRows"] = copy.deepcopy(draft["originalOutputRows"])
        version = self.accepted(self.save(backend, older, version))
        # 36 is one quantity, however a page or an earlier release writes it: the same Confirm, saved over each other (#334).
        for quantity in ("36", 36.0, "36.0", 36):
            draft["quoteBasisSections"][0]["lines"][0]["quantity"] = quantity
            version = self.accepted(self.save(backend, older, version))
        draft["quoteBasisSections"][0]["lines"][0]["quantity"] = 36.5
        self.assert_refused(self.save(backend, older, version))
        # A tick on one line takes the Confirm back, as any change of the basis does; Output stays.
        status, body = backend.call("POST", SAVE + "/line-decisions", {
            "session_id": "quote-bc-older", "expected_draft_version": version, "line_items": [],
            "lines": [{"section_id": "synthetic-section", "id": "carpet", "source_line_item_id": "", "tag": "Exclude",
                       "custom_confirmed": False}],
            "draft": {"basisConfirmed": False, "outputRevision": 12}})
        self.assertEqual((status, body.get("status")), (200, "saved"), body)
        saved = backend.metadata("quote-bc-older")["draft_state"]
        self.assertIs(saved["basisConfirmed"], False)
        self.assertEqual(len(saved["outputRows"]), 3)

    @on_each_storage
    def test_a_quote_confirmed_while_the_page_hid_a_floor_line_keeps_its_output_edits(self, backend):
        # #446 row 28: earlier releases showed the line as the booth's size, so Confirm went through without it.
        hidden = line("floor", "Confirm", "Booth floor area 6m x 6m needle punch carpet", quantity=36, unit="sqm")
        older = self.quote(backend, "quote-bc-floor", sections(hidden, *self.DECIDED[0]["lines"]), confirmed=True,
                           output=("carpet", "door", "lamp"))
        with mock.patch.object(webapp.BASIS_CONFIRMATION, "refuses_save", return_value=False):
            version = self.accepted(self.save(backend, older, ""))
        draft = older["draft_state"]
        draft["outputRows"][0].update(quantity=40, unit_price_override=9.5)
        version = self.accepted(self.save(backend, older, version))
        del draft["outputRows"][2]
        version = self.accepted(self.save(backend, older, version))
        saved = backend.metadata("quote-bc-floor")["draft_state"]
        self.assertEqual([(row["source_basis_line_id"], row["quantity"]) for row in saved["outputRows"]], [("carpet", 40), ("door", 1)])
        self.assertIs(saved["basisConfirmed"], True)
        # A new Confirm of it waits for staff to decide the line.
        draft["basisConfirmed"] = False
        version = self.accepted(self.save(backend, older, version))
        draft["basisConfirmed"] = True
        self.assert_refused(self.save(backend, older, version))
        draft["quoteBasisSections"][0]["lines"][0]["tag"] = "Exclude"
        self.accepted(self.save(backend, older, version))

    @on_each_storage
    def test_a_copy_of_an_older_confirmed_quote_is_its_sources_confirm(self, backend):
        # Live 83309d9 does not name the source, and its copy keeps the source's Customer step.
        older, _version = self.saved_by_an_earlier_release(
            backend, "quote-bc-source", customerStepCheckpoint={"version": 1, "sessionId": "quote-bc-source"})
        page_before_update = {**copy.deepcopy(older), "session_id": "quote-bc-copy-a"}
        version = self.accepted(self.save(backend, page_before_update, ""))
        self.accepted(self.save(backend, page_before_update, version))
        page = {**copy.deepcopy(older), "session_id": "quote-bc-copy-b", "copied_from_session_id": "quote-bc-source"}
        page["draft_state"]["customerStepCheckpoint"]["sessionId"] = "quote-bc-copy-b"
        version = self.accepted(self.save(backend, page, ""))
        self.accepted(self.save(backend, page, version))
        self.assertEqual(len(backend.metadata("quote-bc-copy-b")["draft_state"]["outputRows"]), 3)

    def test_a_copy_cannot_name_a_quote_the_user_cannot_open(self):
        with line_decisions.DatabaseBackend(self).running() as backend:
            older, _version = self.saved_by_an_earlier_release(backend, "quote-bc-theirs")
            copied = {**copy.deepcopy(older), "session_id": "quote-bc-mine", "copied_from_session_id": "quote-bc-theirs"}
            with mock.patch.object(webapp.DatabaseSqagStorage, "_quote_session_visible_to_current_user", return_value=False):
                self.assert_refused(self.save(backend, copied, ""))
            self.accepted(self.save(backend, copied, ""))


class GenerateRouteTest(unittest.TestCase):
    """Excel is refused for a quote whose request confirms an undecided line, and made for one confirmed before."""

    def test_generate_cannot_save_the_confirm_and_still_serves_an_older_quote(self):
        with line_decisions.DatabaseBackend(self).running() as backend:
            case = backend.fixture
            draft = case.payload["quote_session"]["draft_state"]
            draft.update(basisConfirmed=False, quoteBasisSections=ConfirmRoutesTest.undecided(lamp="Confirm"),
                         originalOutputRows=copy.deepcopy(draft["outputRows"]))
            case.storage.create_or_update_quote_session(copy.deepcopy(case.payload))
            saved = case.metadata()["draft_state"]
            draft["basisConfirmed"] = True
            _job, job, _content = case.attempt("undecided", pdf=False)
            self.assertEqual(job["status"], "failed", job)
            self.assertEqual(job["errors"], [MESSAGE])
            self.assertEqual(webapp.error_codes.coded_answer(job)["error_code"], "NEEDS_INPUT")
            self.assertEqual(case.metadata()["draft_state"], saved)
            self.assertNotEqual((case.metadata().get("publication") or {}).get("state"), "published")

            with mock.patch.object(webapp.BASIS_CONFIRMATION, "refuses_save", return_value=False):
                case.storage.create_or_update_quote_session(copy.deepcopy(case.payload))
            _job, job, content = case.attempt("older", pdf=False)
            case.assert_downloads(job, content, pdf=False)

    ASKED_LAMP = {"quantity": 8, "unit": "nos", "quantity_estimate": {"quantity": 8, "unit": "nos", "asked": True}}

    def saved_quote(self, case, basis, *, confirmed=False):
        """The case's quote saved with this Quote Basis, as an earlier release would save it; the draft a request then sends."""
        draft = case.payload["quote_session"]["draft_state"]
        draft.update(basisConfirmed=confirmed, quoteBasisSections=basis, originalOutputRows=copy.deepcopy(draft["outputRows"]))
        with mock.patch.object(webapp.BASIS_CONFIRMATION, "refuses_save", return_value=False):
            case.storage.create_or_update_quote_session(copy.deepcopy(case.payload))
        return draft

    def test_files_are_refused_for_an_unconfirmed_quote_with_an_undecided_line(self):
        """No page asks for files before Confirm; a hand-made request did get them (#445)."""
        undecided = ConfirmRoutesTest.undecided
        cases = {
            "a line to confirm": (undecided(lamp="Confirm"), True),
            "a typed price never accepted": (undecided(door={"custom_confirmed": False}), True),
            "a size still asked": (undecided(lamp=self.ASKED_LAMP), True),
            "a draft sent without its lines, such a quote saved": (undecided(lamp="Confirm"), "no lines"),
            "no draft sent, such a quote saved": (undecided(lamp="Confirm"), False),
        }
        with line_decisions.DatabaseBackend(self).running() as backend:
            case = backend.fixture
            for index, (name, (basis, sent)) in enumerate(cases.items()):
                with self.subTest(name):
                    draft = self.saved_quote(case, basis)
                    saved = case.metadata()
                    if sent == "no lines":
                        case.payload["quote_session"]["draft_state"] = {**draft, "quoteBasisSections": []}
                    elif not sent:
                        del case.payload["quote_session"]["draft_state"]
                    made = case.generator.call_count
                    _job, job, _content = case.attempt(f"unconfirmed-{index}", pdf=False)
                    case.payload["quote_session"]["draft_state"] = draft
                    self.assertEqual((job["status"], job.get("errors")), ("failed", [MESSAGE]), job)
                    self.assertIs(job["result"]["basis_undecided"], True)
                    self.assertEqual(webapp.generation_result_http_status(job["result"]), 409)
                    self.assertEqual(webapp.error_codes.coded_answer(job)["error_code"], "NEEDS_INPUT")
                    self.assertEqual(case.generator.call_count, made, "a file was made")
                    self.assertEqual(case.metadata()["draft_state"], saved["draft_state"])
                    self.assertEqual(case.metadata().get("publication"), saved.get("publication"))

            # Nothing undecided, and a quote an earlier release confirmed with such a line: both get their files.
            self.saved_quote(case, copy.deepcopy(ConfirmRoutesTest.DECIDED))
            _job, job, content = case.attempt("nothing-undecided", pdf=False)
            case.assert_downloads(job, content, pdf=False)
            self.saved_quote(case, undecided(lamp="Confirm"), confirmed=True)
            del case.payload["quote_session"]["draft_state"]
            _job, job, content = case.attempt("confirmed-earlier", pdf=False)
            case.assert_downloads(job, content, pdf=False)


class PricingSelectionsRouteTest(unittest.TestCase):
    """Confirm first asks for the prices of matched lines; that request is refused too, before it saves anything."""

    ROWS = (
        ("carpet-row", "Floors", "Synthetic carpet tile flooring across the full booth footprint", 36, "sqm", None),
        ("lamp-row", "Lighting", "Synthetic lamp beside the counter", 2, "nos", None),
    )

    def test_prices_for_a_confirm_with_an_undecided_line_are_refused(self):
        ledger = existing.WebappServerTest()
        ledger.setUp()
        self.addCleanup(ledger.doCleanups)
        with mock.patch.dict(os.environ, ledger._ledger_env(), clear=False), existing.LocalRunnerServer() as runner:
            headers = ledger._ledger_runner_headers(runner)
            request, _draft = ledger._ledger_analysis(self.ROWS)
            session_id = request["quote_session"]["session_id"]
            ledger._ledger_click(request, "carpet-row", ledger.LEDGER_CARPET)
            answer = ledger._ledger_select(runner, headers, request, "carpet-row", ledger.LEDGER_CARPET, 0)
            ConfirmRoutesTest.assert_refused(self, (answer["status"], answer["body"]))
            self.assertEqual(webapp.read_quote_session_metadata(session_id), {}, "a refused request saved the quote")

            # Output asks for one row's price the same way; on a quote that has Output it goes on.
            with_output = copy.deepcopy(request)
            with_output["quote_session"]["draft_state"]["outputRows"] = copy.deepcopy(request["line_items"])
            answer = ledger._ledger_select(runner, headers, with_output, "carpet-row", ledger.LEDGER_CARPET, 0)
            self.assertEqual(answer["status"], 200, answer["text"][-800:])
            self.assertEqual(answer["body"]["selections"][0]["status"], "selected")

            # Once the other line is decided, the first Confirm gets its price.
            ledger._ledger_line(request, "lamp-row")["tag"] = "Include"
            ledger._ledger_sync(request)
            request["quote_session"]["session_id"] = session_id + "-decided"
            answer = ledger._ledger_select(runner, headers, request, "carpet-row", ledger.LEDGER_CARPET, 0)
            self.assertEqual(answer["status"], 200, answer["text"][-800:])


if __name__ == "__main__":
    unittest.main()
