"""Tests for scripts/count_undecided_confirmed_quotes.py (#569): made-up quotes, fake Neon API, no AI.

The quotes go through the app's own save step, and the undecided rule runs from the repository's app.js in
Node. Every text a person could have typed carries a planted canary that must never reach the report or the
output. The last class runs on CI's disposable PostgreSQL 17.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import count_undecided_confirmed_quotes as count  # noqa: E402
from scripts import measure_pricing_matches as measure  # noqa: E402
from scripts import neon_branch_guard as guard  # noqa: E402
from tests.neon_guard_fakes import COPY_BRANCH, KEY, REHEARSAL_BRANCH, FakeNeon, fake_client_from_env, hidden_host_urls  # noqa: E402
from tests.test_measure_pricing_matches import (  # noqa: E402
    CANARY, COPY_ENDPOINT, PASSWORD, PRODUCTION_ENDPOINT, REGION, guard_result, url, write_map,
)
from webapp import server  # noqa: E402

APP_JS = ROOT / "webapp" / "static" / "app.js"
WORKSPACE = "workspace-synthetic-569"
BRANCH = {"endpoint_id": COPY_ENDPOINT, "branch_id": REHEARSAL_BRANCH, "branch_name": COPY_BRANCH}
EXCEL = {"name": f"{CANARY}.xlsx", "url": f"/files/{CANARY}.xlsx"}
PDF = {"name": f"{CANARY}.pdf", "url": f"/files/{CANARY}.pdf"}
POSTGRES_SERVICE_NAMES = ("SQAG_TEST_POSTGRES_HOST", "SQAG_TEST_POSTGRES_PORT", "SQAG_TEST_POSTGRES_USER")


def quote_id(number: int) -> str:
    return f"quote-{number:024x}"


def line(line_id: str | None, tag: str, **fields: Any) -> dict:
    return {**({"id": line_id} if line_id else {}), "tag": tag, "text": f"Made-up {line_id or 'thing'} {CANARY}",
            "quantity": 1, "unit": "nos", **fields}


def row(line_id: str | None) -> dict:
    return {"source_basis_line_id": line_id or "", "description": f"Made-up row {CANARY}", "quantity": 1, "unit": "nos",
            "price_mode": "Priced"}


def draft(lines: list[dict] | None = None, rows: list[dict] | None = None, *, confirmed: bool = True, **fields: Any) -> dict:
    return {
        "version": 1, "basisConfirmed": confirmed, "quoteDetails": {"client": {"name": f"Customer {CANARY}"}},
        "quoteBasis": {}, "quoteBasisSections": [{"id": "structures", "title": f"Structures {CANARY}", "lines": lines}] if lines else [],
        "outputRows": rows or [], "originalOutputRows": rows or [], "downloadFile": None, "pdfFile": None, **fields,
    }


def exports(*kinds: str) -> dict:
    """The record's own list of the files it published, with one of each kind named. It outlives the draft's files."""
    blank = server.blank_quote_session_metadata(quote_id(0), "x")["exports"]
    return {**blank, **{kind: {"filename": server.QUOTE_SESSION_EXPORT_KINDS[kind], "stale": True} for kind in kinds}}


def saved(state: dict | None, *published: str) -> str:
    """The record as the app's own save step writes it."""
    return json.dumps({"draft_state": server.quote_session_draft_state({"draft_state": state}) if state else {},
                       "exports": exports(*published), "customer_summary": {"customer_name": f"Customer {CANARY}"}})


def sqlite_source(records: dict[str, Any], workspaces: dict[str, str] | None = None) -> measure.SqliteSource:
    connection = sqlite3.connect(":memory:")
    connection.execute("create table sqag_quote_sessions (workspace_id text, session_id text, metadata_json text)")
    connection.executemany("insert into sqag_quote_sessions values (?, ?, ?)",
                           [((workspaces or {}).get(session_id, WORKSPACE), session_id, text) for session_id, text in records.items()])
    return measure.SqliteSource(connection)


def require_node() -> None:
    if not shutil.which("node"):
        if os.getenv("CI", "").strip().lower() == "true":
            raise AssertionError("CI must provide node for the undecided-line rule")
        raise unittest.SkipTest("node is not installed here; CI runs this test")


def count_records(records: dict[str, Any], app_js: Path = APP_JS, workspaces: dict[str, str] | None = None) -> dict:
    source = sqlite_source(records, workspaces)
    try:
        return count.count_quotes(source, count.AppRule(app_js), BRANCH)
    finally:
        source.close()


def groups_of(report: dict, session_id: str) -> dict[str, int]:
    return {group: entry["lines"] for group in count.GROUPS for entry in report[group]["listed"] if entry["quote_id"] == session_id}


UNCONFIRMED_PRICE = {"custom_pricing": True}
CONFIRMED_PRICE = {"custom_pricing": True, "custom_confirmed": True}
BOOTH_SIZE = {"tag": "Confirm", "text": "Booth size 6m x 6m"}
TEXT_BASIS = {"platform": f"Include: Platform {CANARY}\nConfirm: Finish {CANARY}"}
# Saved only as text under a heading outside the app's six: the app shows none of it (PR 580 G2 L5).
OTHER_HEADING_BASIS = {"stand-notes": f"Include: Platform {CANARY}\nConfirm: Finish {CANARY}"}
HIT_LINES = [line("a", "Include"), line("b", "Confirm"), line("c", "Custom", **UNCONFIRMED_PRICE)]
# (case, the saved quote, the groups it belongs to with the number of lines)
CASES: list[tuple[str, dict, dict[str, int]]] = [
    ("an undecided line missing from Output", draft([line("a", "Include"), line("b", "Confirm")], [row("a")], downloadFile=EXCEL),
     {"maybe_under_quoted": 1}),
    # What release 83309d9 saved after a silent Confirm (PR 571's review): counter is tagged Custom and still undecided.
    ("the record of a silent Confirm", draft(
        [line("carpet", "Confirm"), dict(BOOTH_SIZE), line("door", "Custom", **CONFIRMED_PRICE), line("counter", "Custom", **UNCONFIRMED_PRICE),
         line("spotlight", "Confirm"), line("standard-project-management-fee", "Include"), line("standard-waste-disposal", "Include")],
        [row("door"), row("standard-project-management-fee"), row("standard-waste-disposal")], downloadFile=EXCEL),
     {"maybe_under_quoted": 3}),
    ("confirmed, an undecided line and no Output rows left", draft([line("a", "Confirm")], [], downloadFile=EXCEL), {"maybe_under_quoted": 1}),
    ("an undecided line with its row", draft([line("a", "Confirm")], [row("a")]), {}),
    ("a row linked by the line's source id", draft([line("a", "Confirm", source_line_item_id="src-a")], [row("src-a")]), {}),
    ("all decided", draft([line("a", "Include"), line("b", "Custom", **CONFIRMED_PRICE)], [row("a"), row("b")]), {}),
    ("a decided line missing from Output", draft([line("a", "Include"), line("b", "Include")], [row("a")]), {}),
    ("a line taken off", draft([line("a", "Include"), line("b", "Exclude")], [row("a")]), {}),
    ("only the booth size undecided", draft([line("a", "Include"), dict(BOOTH_SIZE)], [row("a")]), {}),
    # What 83309d9 saves once staff touch a quote the bug hit: any tick or X clears `basisConfirmed` and keeps the short
    # Output and the Excel; an edit that clears Output keeps at most the Excel.
    ("a hit quote, one more line ticked or taken off", draft(HIT_LINES, [row("a")], confirmed=False, downloadFile=EXCEL),
     {"maybe_not_confirmed_now": 2}),
    ("a hit quote with no file, one more line ticked or taken off", draft(HIT_LINES, [row("a")], confirmed=False),
     {"maybe_not_confirmed_now": 2}),
    ("a hit quote analysed again", draft([line("a", "Confirm"), line("b", "Confirm")], [], confirmed=False, downloadFile=EXCEL),
     {"cannot_tell": 2}),
    ("a PDF and no Output rows", draft([line("a", "Confirm")], [], confirmed=False, pdfFile=PDF), {"cannot_tell": 1}),
    ("not confirmed now, an undecided line with no id", draft([line("a", "Include"), line(None, "Confirm")], [row("a")], confirmed=False),
     {"unsure": 1}),
    ("not confirmed now, every undecided line has its row", draft([line("a", "Confirm")], [row("a")], confirmed=False, downloadFile=EXCEL), {}),
    ("not confirmed now, all decided", draft([line("a", "Include")], [], confirmed=False, downloadFile=EXCEL), {}),
    ("a draft never confirmed", draft([line("a", "Confirm")], [], confirmed=False), {}),
    ("no basis at all", draft(None, [row("a")], downloadFile=EXCEL), {}),
    ("a text-only basis with an undecided line", draft(None, [row(None)], quoteBasis=TEXT_BASIS), {"text_only_basis": 1}),
    ("a text-only basis, not confirmed, with a PDF", draft(None, None, confirmed=False, quoteBasis=TEXT_BASIS, pdfFile=PDF), {"text_only_basis": 1}),
    ("a text-only basis, only the first Output left", draft(None, None, confirmed=False, quoteBasis=TEXT_BASIS, originalOutputRows=[row(None)]),
     {"text_only_basis": 1}),
    ("a text-only basis under another heading", draft(None, [row(None)], quoteBasis=OTHER_HEADING_BASIS), {"text_only_basis": 2}),
    ("a text-only basis under another heading beside an app heading", draft(None, [row(None)], quoteBasis={**TEXT_BASIS, **OTHER_HEADING_BASIS}),
     {"text_only_basis": 3}),
    ("a text-only basis, all decided", draft(None, [row(None)], quoteBasis={"platform": "Include: Platform"}), {}),
    ("a text-only draft under another heading, with no Output", draft(None, None, confirmed=False, quoteBasis=OTHER_HEADING_BASIS), {}),
    ("a text-only draft with no Output", draft(None, None, confirmed=False, quoteBasis=TEXT_BASIS), {}),
    ("an undecided line with no id", draft([line("a", "Include"), line(None, "Confirm")], [row("a")]), {"unsure": 1}),
    ("no id on one line and a missing row for another", draft([line("a", "Confirm"), line(None, "Confirm")], [row("c")]),
     {"maybe_under_quoted": 1, "unsure": 1}),
    ("an id two lines share, with one row", draft([line("a", "Include"), line("a", "Confirm")], [row("a")]), {"unsure": 1}),
    ("a saved line the app shows as two, with one row", draft([line("a", "Include", text="Include: Made-up wall; Confirm: made-up door")], [row("a")]),
     {"unsure": 1}),
    ("an id two lines share, with no row", draft([line("a", "Include"), line("a", "Confirm")], [row("b")]), {"maybe_under_quoted": 1}),
]


class CountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        require_node()
        cls.report = count_records({quote_id(number): saved(state) for number, (_case, state, _groups) in enumerate(CASES)})

    def test_each_quote_is_in_the_groups_it_belongs_to(self) -> None:
        for number, (case, _state, groups) in enumerate(CASES):
            with self.subTest(case):
                self.assertEqual(groups_of(self.report, quote_id(number)), groups)

    def test_the_totals_add_up(self) -> None:
        self.assertEqual(self.report["status"], "complete")
        self.assertEqual(self.report["quotes_read"], len(CASES))
        confirmed = sum(state["basisConfirmed"] for _case, state, _groups in CASES)
        self.assertEqual((self.report["confirmed_quotes"], self.report["not_confirmed_quotes"]), (confirmed, len(CASES) - confirmed))
        under, text_only = self.report["maybe_under_quoted"], self.report["text_only_basis"]
        self.assertEqual((under["quotes"], under["with_excel"], under["with_pdf"], under["with_excel_or_pdf"]), (5, 3, 0, 3))
        self.assertEqual((text_only["quotes"], text_only["with_excel"], text_only["with_pdf"], text_only["with_excel_or_pdf"]), (5, 0, 1, 1))
        self.assertEqual([entry["confirmed"] for entry in text_only["listed"]], [True, False, False, True, True])

    def test_a_text_only_basis_counts_each_undecided_line(self) -> None:
        # PR 609 G2 L3: a text-only basis comes back as one entry holding all its undecided lines, so counting entries
        # instead of lines would print 1 for both quotes below.
        two_undecided = {"platform": f"Confirm: Wall {CANARY}\nConfirm: Floor {CANARY}\nInclude: Lamp {CANARY}"}
        for case, basis, lines in (
            ("two undecided lines", two_undecided, 2),
            ("two undecided lines and one under a heading the app does not show", {**two_undecided, "stand-notes": f"Include: Platform {CANARY}"}, 3),
        ):
            with self.subTest(case):
                report = count_records({quote_id(1): saved(draft(None, [row(None)], quoteBasis=basis))})
                self.assertEqual(groups_of(report, quote_id(1)), {"text_only_basis": lines})

    def test_a_published_file_counts_when_the_draft_no_longer_holds_it(self) -> None:
        # A quantity edit, a possible match or Reset Draft clears Output and the draft's files; the record keeps the published Excel.
        cleared = draft([line("a", "Include"), line("b", "Confirm")], [], confirmed=False)
        wiped = draft(None, [], confirmed=False)  # A failed analysis or a changed reference empties the basis too.
        copied = draft([line("a", "Include"), line("b", "Confirm")], [row("a")], confirmed=False)
        for case, state, published, groups, files in (
            ("cleared, Excel published", cleared, ["xlsx"], {"cannot_tell": 1}, (True, False)),
            ("cleared, PDF published", cleared, ["pdf"], {"cannot_tell": 1}, (False, True)),
            ("basis wiped, Excel published", wiped, ["xlsx"], {"cannot_tell": 0}, (True, False)),
            ("text-only, Excel published", draft(None, None, confirmed=False, quoteBasis=TEXT_BASIS), ["xlsx"], {"text_only_basis": 1}, (True, False)),
            ("Output kept, Excel published", copied, ["xlsx"], {"maybe_not_confirmed_now": 1}, (True, False)),
            ("cleared, nothing published", cleared, [], {}, None),
            ("an empty quote", wiped, [], {}, None),
        ):
            with self.subTest(case):
                report = count_records({quote_id(1): saved(state, *published)})
                self.assertEqual(groups_of(report, quote_id(1)), groups)
                if files:
                    entry = report[next(iter(groups))]["listed"][0]
                    self.assertEqual((entry["has_excel"], entry["has_pdf"], entry["confirmed"]), (*files, False))

    def test_every_quote_of_every_workspace_is_read(self) -> None:
        record = saved(draft([line("a", "Confirm")], [row("b")]))
        ids = [quote_id(number) for number in range(260)]
        report = count_records(dict.fromkeys(ids, record), workspaces=dict.fromkeys(ids[200:], "another-workspace"))
        self.assertEqual([entry["quote_id"] for entry in report["maybe_under_quoted"]["listed"]], ids)

    def test_output_rows_with_no_line_id_are_shown_beside_a_missing_line(self) -> None:
        report = count_records({quote_id(1): saved(draft([line("a", "Confirm")], [row(None), row("b")]))})
        self.assertEqual(report["maybe_under_quoted"]["listed"][0]["unlinked_rows"], 1)

    def test_a_quote_that_cannot_be_read_is_counted_and_named(self) -> None:
        good = draft([line("a", "Confirm")], [row("b")])
        two_same_sections = {**good, "quoteBasisSections": good["quoteBasisSections"] * 2}
        damaged = [
            "{not json", None, "[]", json.dumps({"draft_state": [CANARY]}), json.dumps({"draft_state": {**good, "outputRows": CANARY}}),
            json.dumps({"draft_state": {**good, "outputRows": [CANARY]}}), json.dumps({"draft_state": {**good, "quoteBasisSections": CANARY}}),
            json.dumps({"draft_state": {**good, "basisConfirmed": CANARY}}), json.dumps({"draft_state": {**good, "quoteBasis": CANARY}}),
            json.dumps({"draft_state": {**good, "boothDimensions": float("nan")}}), json.dumps({"draft_state": two_same_sections}),
            json.dumps({"draft_state": good, "exports": CANARY}), json.dumps({"draft_state": good, "exports": {"xlsx": CANARY}}),
        ]
        for number, text in enumerate(damaged, start=1):
            with self.subTest(number):
                report = count_records({quote_id(0): saved(good), quote_id(number): text})
                self.assertEqual(report["status"], "incomplete")
                self.assertEqual(report["unreadable"], {"quotes": 1, "listed": [quote_id(number)]})
                self.assertEqual(report["quotes_read"], 2)
                self.assertEqual(groups_of(report, quote_id(0)), {"maybe_under_quoted": 1})

    def test_a_record_with_no_saved_quote_is_listed_apart(self) -> None:
        report = count_records({quote_id(1): json.dumps({"status": CANARY}), quote_id(2): saved(None, "xlsx"), f"quote-{CANARY}": saved(None)})
        self.assertEqual((report["confirmed_quotes"], report["not_confirmed_quotes"], report["status"]), (0, 0, "complete"))
        self.assertEqual(report["no_saved_quote"], {"quotes": 3, "with_excel_or_pdf": 1, "listed": [
            {"quote_id": quote_id(1), "has_excel": False, "has_pdf": False}, {"quote_id": quote_id(2), "has_excel": True, "has_pdf": False},
            {"quote_id": None, "has_excel": False, "has_pdf": False}]})

    def test_an_id_the_app_did_not_make_is_not_shown(self) -> None:
        report = count_records({f"quote-acme-{CANARY}": saved(draft([line("a", "Confirm")], [row("b")])), f"quote-bad-{CANARY}": "{"})
        self.assertEqual([entry["quote_id"] for entry in report["maybe_under_quoted"]["listed"]], [None])
        self.assertEqual(report["unreadable"], {"quotes": 1, "listed": [None]})
        self.assertNotIn(CANARY, json.dumps(report))


class AppRuleTests(unittest.TestCase):
    """The rule comes from the app.js it is given, never from a copy."""

    def setUp(self) -> None:
        require_node()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app_js = Path(tmp.name) / "app.js"
        self.source = APP_JS.read_text(encoding="utf-8")

    def changed(self, old: str, new: str) -> Path:
        self.assertEqual(self.source.count(old), 1, old)
        self.app_js.write_text(self.source.replace(old, new), encoding="utf-8")
        return self.app_js

    def test_a_rule_changed_in_the_given_app_js_changes_the_count(self) -> None:
        state = draft([line("a", "Include"), line("b", "Later")], [row("a")])
        records = {quote_id(1): json.dumps({"draft_state": state})}
        self.assertEqual(count_records(records)["maybe_under_quoted"]["quotes"], 1)
        changed = self.changed('  if (normalized === "exclude") return "Exclude";\n',
                               '  if (normalized === "exclude" || normalized === "later") return "Exclude";\n')
        report = count_records(records, changed)
        self.assertEqual(report["maybe_under_quoted"]["quotes"], 0)
        self.assertNotEqual(report["app_js_sha256"], count.AppRule(APP_JS).sha256)

    def test_an_app_js_without_a_working_rule_is_refused(self) -> None:
        for case, old, new in (
            ("the function is gone", "function unresolvedConfirmLines(", "function renamedRule("),
            ("the rule finds nothing", "function unresolvedConfirmLines(sections = state.quoteBasisSections) {\n",
             "function unresolvedConfirmLines(sections = state.quoteBasisSections) {\n  return [];\n"),
        ):
            with self.subTest(case), self.assertRaisesRegex(guard.GuardRefusal, "does not hold the app's undecided-line rule"):
                count.AppRule(self.changed(old, new))

    def test_a_rule_that_does_not_add_up_stops_the_run(self) -> None:
        # Counted line by line it finds one line more than for the whole quote: no number from it can be trusted.
        changed = self.changed("function unresolvedConfirmLines(sections = state.quoteBasisSections) {\n",
                               "function unresolvedConfirmLines(sections = state.quoteBasisSections) {\n"
                               "  if (sections[0]?.lines.length === 1 && sections[0].lines[0].id === \"odd\") return [\"x\", \"y\"];\n")
        with self.assertRaises(count.RuleFailed):
            count_records({quote_id(1): saved(draft([line("a", "Include"), line("odd", "Confirm")], [row("a")]))}, changed)

    def test_node_gets_the_saved_basis_and_no_setting(self) -> None:
        with mock.patch.dict(os.environ, {"COPY_URL": url(COPY_ENDPOINT), guard.NEON_KEY_ENV: KEY}), \
                mock.patch.object(count.subprocess, "run", wraps=count.subprocess.run) as run:
            count_records({quote_id(1): saved(draft([line("a", "Confirm")], [row("a")]))})
        self.assertGreaterEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assertLessEqual(set(call.kwargs["env"]), {"PATH", "SYSTEMROOT"})


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        require_node()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.out = self.dir / "count.json"
        self.records: dict[str, Any] = {quote_id(1): saved(draft([line("a", "Confirm")], [row("b")], downloadFile=EXCEL, pdfFile=PDF))}
        self.connects: list[str] = []
        self.neon = FakeNeon()
        patcher = mock.patch.object(guard, "neon_client_from_env", fake_client_from_env(self.neon))
        patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self, value: str) -> measure.SqliteSource:
        self.connects.append(value)
        return sqlite_source(self.records)

    def run_main(self, value: str | None = None, *, guard_data: dict | None = None, neon_key: bool = True, connect: Any = None,
                 app_js: Path = APP_JS) -> tuple[int, str, str]:
        guard_file = self.dir / "db-guard.json"
        guard_file.write_text(json.dumps(guard_data or guard_result()), encoding="utf-8")
        env = {"COPY_URL": value or url(COPY_ENDPOINT), **({guard.NEON_KEY_ENV: KEY} if neon_key else {})}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = count.main(["--guard-result", str(guard_file), "--database-url-env", "COPY_URL", "--app-js", str(app_js),
                               "--out", str(self.out), "--map", str(write_map(self.dir))], env=env, connect=connect or self.connect)
        for text in (out.getvalue(), err.getvalue()):
            for planted in (CANARY, PASSWORD, KEY):
                self.assertNotIn(planted, text)
        return code, out.getvalue(), err.getvalue()

    def test_a_guarded_copy_is_counted_and_nothing_a_person_typed_is_written(self) -> None:
        code, out, err = self.run_main()
        self.assertEqual(code, 0, err)
        text = self.out.read_text(encoding="utf-8")
        for planted in (CANARY, PASSWORD, KEY, "Made-up", "structures"):
            self.assertNotIn(planted, text)
        report = json.loads(text)
        self.assertEqual(report["source"], BRANCH)
        self.assertEqual(report["maybe_under_quoted"]["listed"], [
            {"quote_id": quote_id(1), "lines": 1, "unlinked_rows": 0, "confirmed": True, "has_excel": True, "has_pdf": True}])
        self.assertIn("maybe_under_quoted: 1 quotes, 1 with an Excel or PDF", out)
        self.assertIn(quote_id(1), out)
        self.assertNotIn("INCOMPLETE", out)

    def test_the_output_and_the_report_say_what_the_count_cannot_find(self) -> None:
        # M2 of PR 580's review: an all-clear count must not read as "nothing else was under-quoted".
        self.records = {quote_id(1): saved(draft([line("a", "Include")], [row("a")], downloadFile=EXCEL), "xlsx")}
        code, out, _err = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("maybe_under_quoted: 0 quotes", out)
        how_to_read = json.loads(self.out.read_text(encoding="utf-8"))["how_to_read"]
        for text in how_to_read.values():
            self.assertIn(text, out)
        self.assertIn("not that every under-quoted quote was found", how_to_read["complete"])
        self.assertEqual(set(how_to_read), {"complete", *count.GROUPS, "not_found_decided_later", "not_found_deleted", "not_found_cleared", "lines"})

    def test_every_group_lists_every_quote_on_screen_and_in_the_report(self) -> None:
        # PR 580 G2 L8: a group left off the screen, or a list cut short, must fail. 25 quotes per group, more than a screen.
        shapes = {
            "maybe_under_quoted": draft([line("a", "Confirm")], [row("b")]),
            "maybe_not_confirmed_now": draft([line("a", "Confirm")], [row("b")], confirmed=False),
            "cannot_tell": draft([line("a", "Confirm")], [], confirmed=False, downloadFile=EXCEL),
            "text_only_basis": draft(None, [row(None)], quoteBasis=TEXT_BASIS),
            "unsure": draft([line(None, "Confirm")], [row("b")]),
        }
        self.assertEqual(set(shapes), set(count.GROUPS))
        ids = {group: [quote_id(100 * number + index) for index in range(25)] for number, group in enumerate(count.GROUPS, start=1)}
        self.records = {quote_id: saved(shapes[group]) for group in count.GROUPS for quote_id in ids[group]}
        code, out, _err = self.run_main()
        self.assertEqual(code, 0)
        report = json.loads(self.out.read_text(encoding="utf-8"))
        lines = out.splitlines()
        for group in count.GROUPS:
            with self.subTest(group):
                self.assertEqual([entry["quote_id"] for entry in report[group]["listed"]], ids[group])
                self.assertEqual(report[group]["quotes"], 25)
                heading = lines.index(f"{group}: 25 quotes, {25 if group == 'cannot_tell' else 0} with an Excel or PDF")
                self.assertEqual(lines[heading + 1:heading + 26], [f"  {quote_id}: 1 lines" for quote_id in ids[group]])

    def test_the_limits_are_worded_as_reviewed(self) -> None:
        # PR 580 G2 L8: "maybe" must not become "were under-quoted", and no limit may say the opposite. Owner-facing wording;
        # change it only with a review of what it now means.
        self.assertEqual(count.HOW_TO_READ, {
            "complete": "Exit 0 means every saved quote was read, not that every under-quoted quote was found.",
            "maybe_under_quoted": "maybe_under_quoted: confirmed, and an undecided line has no Output row. "
                                  "Maybe, because staff may have left it out on purpose.",
            "maybe_not_confirmed_now": "maybe_not_confirmed_now: the same, but not confirmed now. "
                                       "Maybe, because the line may also have been added later, or the quote may be a copy nobody confirmed.",
            "cannot_tell": "cannot_tell: has an Excel or PDF, but its Output rows are gone, so the count cannot tell what they held. "
                           "Open the file to see.",
            "text_only_basis": "text_only_basis: the basis is saved only as text, with an undecided line or with lines under headings "
                               "the app does not show, so no line can be matched to Output.",
            "unsure": "unsure: an undecided line cannot be matched to an Output row for certain.",
            "not_found_decided_later": "Not found: a quote whose undecided lines were all decided or taken off later, confirmed again "
                                       "or not, even if a short Excel or PDF went out.",
            "not_found_deleted": "Not found: a quote deleted since.",
            "not_found_cleared": "Not found: a quote whose Output was cleared and that has no Excel or PDF on record.",
            "lines": "Lines are those undecided now, and for text_only_basis also every line under a heading the app does not show, "
                     "decided or not: more may have been missing. An Excel or PDF may be older or newer than the missing line.",
        })

    def test_the_text_only_number_is_what_the_output_says_it_counts(self) -> None:
        # PR 609 G2 L1, the reviewer's probe: only Include lines under a heading the app does not show still print a number,
        # so the output must say that for text_only_basis the number counts every such line, decided or not.
        self.records = {
            quote_id(1): saved(draft(None, [row(None)], quoteBasis={"stand-notes": "Include: Platform\nInclude: Wall"})),
            quote_id(2): saved(draft(None, [row(None)], quoteBasis={"stand-notes": "Include: Platform", "platform": "Confirm: Finish"})),
        }
        code, out, _err = self.run_main()
        self.assertEqual(code, 0)
        lines = out.splitlines()
        heading = lines.index("text_only_basis: 2 quotes, 0 with an Excel or PDF")
        # Quote 1: no undecided line, two hidden lines. Quote 2: one undecided line, one hidden line.
        self.assertEqual(lines[heading + 1:heading + 3], [f"  {quote_id(1)}: 2 lines", f"  {quote_id(2)}: 2 lines"])
        meaning = [line for line in lines if line.startswith("Lines are ")]
        self.assertEqual(len(meaning), 1, lines)
        self.assertIn("for text_only_basis also every line under a heading the app does not show, decided or not", meaning[0])

    def test_a_record_with_no_saved_quote_is_named_on_screen(self) -> None:
        self.records = {quote_id(7): saved(None, "xlsx")}
        code, out, _err = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("no_saved_quote: 1 quotes, 1 with an Excel or PDF", out)
        self.assertIn(quote_id(7), out)

    def test_the_run_says_when_a_quote_could_not_be_read(self) -> None:
        self.records[quote_id(2)] = "{" + CANARY
        code, out, _err = self.run_main()
        self.assertEqual(code, 3)
        self.assertIn("1 unreadable", out)
        self.assertIn("INCOMPLETE", out)
        self.assertIn(quote_id(2), out)
        self.assertEqual(json.loads(self.out.read_text(encoding="utf-8"))["status"], "incomplete")

    def test_anything_but_a_confirmed_copy_of_live_is_refused_before_connecting(self) -> None:
        for case, options, reason in (
            ("live's own URL", {"value": url(PRODUCTION_ENDPOINT)}, "recorded production endpoint"),
            ("an address Neon did not confirm", {"neon_key": False}, "did not check the branch"),
            ("a guard result Neon did not confirm", {"guard_data": guard_result(neon_api="not_checked")}, "did not check the branch"),
            ("another endpoint", {"value": url("ep-fake-other-000001")}, "not on the guarded branch"),
            *((label, {"value": value}, "unknown host")
              for label, value in hidden_host_urls(url(COPY_ENDPOINT), f"{PRODUCTION_ENDPOINT}.{REGION}").items()),
            ("a branch that is no copy of live", {"guard_data": guard_result(branch_name="rehearsal-abc1234")}, "not a data copy of live"),
            ("no app.js", {"app_js": self.dir / "missing.js"}, "--app-js is unreadable"),
        ):
            with self.subTest(case):
                code, _out, err = self.run_main(**options)
                self.assertEqual(code, 2, err)
                self.assertIn(reason, err)
                self.assertEqual(self.connects, [])
                self.assertFalse(self.out.exists())

    def test_live_by_neons_answer_is_refused(self) -> None:
        self.neon.default = True
        code, _out, _err = self.run_main()
        self.assertEqual((code, self.connects), (2, []))

    def test_an_existing_report_is_never_overwritten(self) -> None:
        self.out.write_text("earlier run", encoding="utf-8")
        code, _out, _err = self.run_main()
        self.assertEqual((code, self.connects), (2, []))
        self.assertEqual(self.out.read_text(encoding="utf-8"), "earlier run")

    def test_a_failure_prints_its_type_only(self) -> None:
        def failing(_value: str) -> measure.SqliteSource:
            raise RuntimeError(f"connection failed for {url(COPY_ENDPOINT)} {CANARY}")

        code, _out, err = self.run_main(connect=failing)
        self.assertEqual(code, 1)
        self.assertIn("error: RuntimeError", err)
        self.assertFalse(self.out.exists())

    def test_text_in_the_report_is_refused_and_nothing_is_written(self) -> None:
        with mock.patch.object(count.SavedQuote, "groups", lambda _quote, _answer: {"unsure": f"line {CANARY}"}):
            code, _out, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("ReportRefused", err)
        self.assertFalse(self.out.exists())


class RunbookTests(unittest.TestCase):
    """The release runbook runs the count, and the steps that need the newer guard, from a main checkout (PR 580 G2 L6, L7)."""

    runbook = (ROOT / "docs" / "internal-uat-coolify-deploy.md").read_text(encoding="utf-8")

    def test_the_count_uses_the_full_output_path_from_a_main_checkout(self) -> None:
        step = self.runbook.split("**Count the past quotes the Confirm bug may have under-quoted**", 1)[1].split("\n   - On the branch,", 1)[0]
        block = step.split("```powershell\n", 1)[1].split("```", 1)[0].splitlines()
        commands = [text.strip() for text in block if text.strip()]
        self.assertTrue(commands[0].startswith('$out = (Resolve-Path "_tmp\\deploy-$short-out").Path'), commands[0])
        self.assertEqual(commands[1], "Push-Location <a checkout of main>")
        self.assertIn("python scripts\\count_undecided_confirmed_quotes.py", commands[3])
        self.assertEqual(commands[-1], "Pop-Location")
        # No step sets the output folder as a relative path, which a second checkout would not find.
        self.assertNotIn('$out = "_tmp', self.runbook)

    def test_the_steps_that_need_the_newer_guard_are_named(self) -> None:
        note = self.runbook.split("- **A candidate with older guard scripts**", 1)[1].split("\n### ", 1)[0]
        # PR 609 G2 L2: only the list itself, not the note's `git diff` command, which names two of the scripts too.
        main_part, candidate_part = note.split("Then run these from a checkout of `main`", 1)[1].split("Run `run-migrator --step pre-apply`", 1)
        for step in ("scripts/neon_branch_guard.py", "set-service", "run-migrator --step check", "scripts/copy_live_objects_to_rehearsal.py",
                     "past-quotes count"):
            self.assertIn(step, " ".join(main_part.split()))
        self.assertIn("only\n  from the candidate's own checkout", candidate_part)


class PostgresTests(unittest.TestCase):
    """The real query and connection on CI's disposable PostgreSQL 17, as the app's own database role."""

    @classmethod
    def setUpClass(cls) -> None:
        if not all(os.getenv(name, "").strip() for name in POSTGRES_SERVICE_NAMES):
            if os.getenv("CI", "").strip().lower() == "true":
                raise AssertionError("CI must provide the disposable PostgreSQL service for the count's query test")
            raise unittest.SkipTest("the disposable PostgreSQL service is not configured here; CI runs this test")
        require_node()
        from tests import disposable_database_mode as disposable

        cls.database = disposable.DisposableDatabase(disposable.bootstrap_settings()).create()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.database.drop()

    def test_the_quotes_are_counted_and_the_session_cannot_write(self) -> None:
        import psycopg

        insert = ("insert into public.sqag_quote_sessions (workspace_id, session_id, metadata_json, created_at, updated_at) "
                  "values (%s, %s, %s, 'x', 'x')")
        record = saved(draft([line("a", "Include"), line("b", "Confirm")], [row("a")]))
        with psycopg.connect(self.database.runtime_url, autocommit=True) as connection:
            for number in range(1, 121):
                connection.execute(insert, (WORKSPACE if number <= 60 else f"{WORKSPACE}-b", quote_id(number), record))
        source = measure.connect_postgres(self.database.runtime_url)
        try:
            report = count.count_quotes(source, count.AppRule(APP_JS), BRANCH)
            self.assertEqual([entry["quote_id"] for entry in report["maybe_under_quoted"]["listed"]], [quote_id(number) for number in range(1, 121)])
            with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction):
                source.connection.execute(insert, (WORKSPACE, quote_id(121), record))
        finally:
            source.close()


if __name__ == "__main__":
    unittest.main()
