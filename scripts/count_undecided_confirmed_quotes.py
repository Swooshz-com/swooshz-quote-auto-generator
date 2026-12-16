#!/usr/bin/env python3
"""Count past quotes the Confirm bug (#569) may have under-quoted (read-only, ids and counts only).

Until #569, Confirm on a quote that already had an Excel, a PDF or Output rows left its undecided
lines out of Output without a message. For every quote in a copy of live this reads the saved quote
(`draft_state` in `sqag_quote_sessions.metadata_json`) and lists:

- maybe_under_quoted: confirmed quotes with an undecided line whose id no Output row carries;
- text_only_basis: quotes with Output rows or a file, whose Quote Basis is saved only as text and
  still holds an undecided line (the fixed Confirm refuses them, and no line can be ticked). `confirmed`
  says whether the quote is confirmed; such a quote is listed here only, not under unsure;
- unsure: confirmed quotes with an undecided line that cannot be matched to an Output row: it has no
  id, or its id is also another line's. A quote can be here and in maybe_under_quoted, for different lines.

Each listed quote has its id, how many lines put it there, whether it has an Excel or a PDF, and how
many of its Output rows carry no line id (`unlinked_rows`: one of them may be the line that looks missing).

"Undecided" is the app's own rule: scripts/lib/undecided-basis-lines.mjs runs `unresolvedConfirmLines` from the
app.js named by --app-js (the release candidate's), and the report holds that file's sha256.

It cannot tell whether a price was wrong or the customer got the file: staff may have left a line out
on purpose. A quote whose lines were decided later is not listed, even if an older Excel went out.

A quote that cannot be read (damaged record, or a basis the app cannot open) is counted as unreadable
and listed, and the run says so and exits 3. An id the app did not make itself (quote-<24 hex>) is not
printed: that quote is listed with a null id.

It reads a guarded copy of live only, as scripts/measure_pricing_matches.py does: the production-branch
guard's passing result, the URL checked again with Neon's API, and a rehearsal-copy-<run id> branch, in
one read-only transaction. The report (counts_report shape) and the output hold ids, counts and the copy's
branch ids only; quote text stays in memory, and an error prints its type only. Run it before anything
writes quotes to the copy.

    node <toolkit>/repo/scripts/toolkit-env.cjs run --names NEONDB_SWOOSHZ_SQAG_API_KEY -- \\
      python scripts/count_undecided_confirmed_quotes.py --guard-result <db-guard-copy.json> \\
        --database-url-env <NAME> --app-js <the candidate's app.js> --out <evidence path>.json

Exit codes: 0 report written; 3 report written, but some quotes could not be read; 2 refused before any
database call; 1 any other error, with no report.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import counts_report  # noqa: E402
from scripts import measure_pricing_matches as copy_of_live  # noqa: E402 (the guarded, read-only copy connection)
from scripts import neon_branch_guard as guard  # noqa: E402

REPORT_SCHEMA = "sqag-undecided-confirmed-quotes/v1"
RULE_SCRIPT = ROOT / "scripts" / "lib" / "undecided-basis-lines.mjs"
RULE_TIMEOUT_S = 600
# The ids the app makes (webapp/server.py new_quote_session_id). Any other id could be typed text.
QUOTE_ID_RE = re.compile(r"quote-[0-9a-f]{24}")
GROUPS = ("maybe_under_quoted", "text_only_basis", "unsure")
QUOTES_SQL = "select session_id, metadata_json from {p}sqag_quote_sessions order by session_id, workspace_id"

GROUP_SHAPE = {
    "quotes": "count", "with_excel": "count", "with_pdf": "count", "with_excel_or_pdf": "count",
    "listed": [{"quote_id": "quote?", "lines": "count", "unlinked_rows": "count", "confirmed": "bool",
                "has_excel": "bool", "has_pdf": "bool"}],
}
REPORT = counts_report.Shape({
    "schema": ("const", REPORT_SCHEMA), "status": ("enum", {"complete", "incomplete"}), "generated_at": "stamp",
    "app_js_sha256": "sha256",
    "source": {"endpoint_id": "endpoint", "branch_id": "branch", "branch_name": "copy_branch"},
    "quotes_read": "count", "quotes_without_saved_quote": "count", "confirmed_quotes": "count",
    **{group: GROUP_SHAPE for group in GROUPS},
    "unreadable": {"quotes": "count", "listed": ["quote?"]},
}, {**copy_of_live.LEAF_PATTERNS, "quote": QUOTE_ID_RE, "sha256": re.compile(r"[0-9a-f]{64}")})


class Unreadable(Exception):
    """One quote's saved record is damaged. It holds no text from the quote."""


class RuleFailed(Exception):
    """The app's rule could not be run, so nothing can be counted."""


def _refuse_constant(_name: str) -> None:
    raise ValueError  # NaN and Infinity: the app never saves them


def _rows(draft: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    rows = draft.get(key)
    if rows is None:
        return []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise Unreadable
    return rows


class SavedQuote:
    """One saved quote: the facts the count needs, read as the app reads them when it opens the quote."""

    def __init__(self, draft: Mapping[str, Any]) -> None:
        confirmed = draft.get("basisConfirmed")
        sections = draft.get("quoteBasisSections")
        if confirmed not in (None, True, False) or not isinstance(sections, (list, type(None))):
            raise Unreadable
        self.confirmed = bool(confirmed)
        self.basis = {"quoteBasis": draft.get("quoteBasis"), "quoteBasisSections": sections}
        row_ids = [str(row.get("source_basis_line_id") or "").strip() for row in _rows(draft, "outputRows")]
        self.row_ids = set(row_ids) - {""}
        self.unlinked_rows = row_ids.count("")
        self.has_excel, self.has_pdf = bool(draft.get("downloadFile")), bool(draft.get("pdfFile"))
        self.has_output = bool(row_ids or _rows(draft, "originalOutputRows") or self.has_excel or self.has_pdf)

    @classmethod
    def from_metadata(cls, text: Any) -> "SavedQuote | None":
        """The saved quote, or None when the record never had one."""
        try:
            metadata = json.loads(text, parse_constant=_refuse_constant)
        except (TypeError, ValueError, RecursionError):
            raise Unreadable from None
        if not isinstance(metadata, dict):
            raise Unreadable
        draft = metadata.get("draft_state")
        if draft is None or draft == {}:
            return None
        if not isinstance(draft, dict):
            raise Unreadable
        return cls(draft)

    def groups(self, answer: Mapping[str, Any]) -> dict[str, int]:
        """The groups this quote belongs to, each with how many undecided lines put it there."""
        undecided = [line for line in answer["lines"] if line["undecided"]]
        if answer["text_only"] and self.has_output:
            return {"text_only_basis": sum(line["undecided"] for line in undecided)} if undecided else {}
        if not self.confirmed:
            return {}
        lines_with_id = Counter()
        for line in answer["lines"]:
            lines_with_id.update({line_id: line["parts"] for line_id in line["ids"]})
        found: Counter[str] = Counter()
        for line in undecided:
            in_output = self.row_ids.intersection(line["ids"])
            if not line["ids"] or (in_output and all(lines_with_id[line_id] > 1 for line_id in in_output)):
                found["unsure"] += line["undecided"]
            elif not in_output:
                found["maybe_under_quoted"] += line["undecided"]
        return dict(found)


class AppRule:
    """The app's own undecided-line rule, run by Node from one app.js."""

    def __init__(self, app_js: Path) -> None:
        self.app_js = app_js
        try:
            self.sha256 = hashlib.sha256(app_js.read_bytes()).hexdigest()
        except OSError:
            raise guard.GuardRefusal("--app-js is unreadable") from None
        self.node = shutil.which("node")
        if not self.node:
            raise guard.GuardRefusal("node is not installed")
        try:
            self.ask([])  # Runs the rule's own check, before any database call.
        except RuleFailed:
            raise guard.GuardRefusal("--app-js does not hold the app's undecided-line rule, or node could not run it") from None

    def ask(self, bases: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # Node gets no setting it does not need: the database URL and the Neon key stay here.
        env = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT") if name in os.environ}
        done = subprocess.run([self.node, str(RULE_SCRIPT), str(self.app_js)], input=json.dumps(bases).encode("ascii"),
                              capture_output=True, env=env, timeout=RULE_TIMEOUT_S, check=False)
        answers = json.loads(done.stdout) if done.returncode == 0 else None
        if not isinstance(answers, list) or len(answers) != len(bases):
            raise RuleFailed
        return answers


def count_quotes(source: copy_of_live.Source, rule: AppRule, branch: Mapping[str, Any]) -> dict[str, Any]:
    rows = source.rows(QUOTES_SQL)
    quotes: list[tuple[str | None, SavedQuote]] = []
    unreadable: list[str | None] = []
    without_saved_quote = 0
    for row in rows:
        quote_id = row["session_id"] if QUOTE_ID_RE.fullmatch(str(row["session_id"])) else None
        try:
            quote = SavedQuote.from_metadata(row["metadata_json"])
        except Unreadable:
            unreadable.append(quote_id)
            continue
        if quote is None:
            without_saved_quote += 1
        else:
            quotes.append((quote_id, quote))
    listed: dict[str, list[dict[str, Any]]] = {group: [] for group in GROUPS}
    confirmed = 0
    for (quote_id, quote), answer in zip(quotes, rule.ask([quote.basis for _quote_id, quote in quotes]), strict=True):
        if not answer["readable"]:
            unreadable.append(quote_id)
            continue
        confirmed += quote.confirmed
        for group, lines in quote.groups(answer).items():
            listed[group].append({"quote_id": quote_id, "lines": lines, "unlinked_rows": quote.unlinked_rows,
                                  "confirmed": quote.confirmed, "has_excel": quote.has_excel, "has_pdf": quote.has_pdf})
    report = {
        "schema": REPORT_SCHEMA, "status": "incomplete" if unreadable else "complete",
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "app_js_sha256": rule.sha256,
        "source": {key: branch.get(key) for key in ("endpoint_id", "branch_id", "branch_name")},
        "quotes_read": len(rows), "quotes_without_saved_quote": without_saved_quote, "confirmed_quotes": confirmed,
        **{group: {
            "quotes": len(entries),
            "with_excel": sum(entry["has_excel"] for entry in entries),
            "with_pdf": sum(entry["has_pdf"] for entry in entries),
            "with_excel_or_pdf": sum(entry["has_excel"] or entry["has_pdf"] for entry in entries),
            "listed": entries,
        } for group, entries in listed.items()},
        "unreadable": {"quotes": len(unreadable), "listed": unreadable},
    }
    REPORT.check(report)
    return report


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Count confirmed quotes with undecided lines on a guarded copy of live (read-only).")
    parser.add_argument("--guard-result", type=Path, required=True, help="the production-branch guard's result for the copy")
    parser.add_argument("--database-url-env", required=True, help="name of the environment variable holding the copy's URL")
    parser.add_argument("--app-js", type=Path, required=True, help="the release candidate's webapp/static/app.js")
    parser.add_argument("--out", type=Path, required=True, help="report file to create (never overwritten)")
    parser.add_argument("--map", type=Path, default=guard.DEFAULT_MAP)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None,
         connect: Callable[[str], copy_of_live.Source] = copy_of_live.connect_postgres) -> int:
    args = parse_args(argv)
    env = os.environ if env is None else env
    try:
        if args.out.exists():
            raise guard.GuardRefusal("--out already exists: a report is never overwritten")
        value, branch = copy_of_live.guarded_copy_url(args, env)
        rule = AppRule(args.app_js)
        source = connect(value)
        try:
            report = count_quotes(source, rule, branch)
        finally:
            source.close()
        with args.out.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
    except guard.GuardRefusal as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # any other failure: type name only, never the message
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"read {report['quotes_read']} quotes: {report['confirmed_quotes']} confirmed, "
          f"{report['quotes_without_saved_quote']} with no saved quote, {report['unreadable']['quotes']} unreadable")
    for group in GROUPS:
        part = report[group]
        print(f"{group}: {part['quotes']} quotes, {part['with_excel_or_pdf']} with an Excel or PDF")
        for entry in part["listed"]:
            print(f"  {entry['quote_id'] or 'id not shown'}: {entry['lines']} lines")
    if report["unreadable"]["quotes"]:
        print("INCOMPLETE: the unreadable quotes are in no group above")
        for quote_id in report["unreadable"]["listed"]:
            print(f"  {quote_id or 'id not shown'}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
