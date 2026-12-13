#!/usr/bin/env python3
"""Measure how well the AI analysis matched quote rows to pricing reference rows (read-only).

For every quote drafted since --since (default 2026-11-26, the Alpha2 go-live), it compares
what the analysis matched (the analysis seal, else the analysis rows' own catalogue claims)
with each row's grant in the quote's pricing ledger, and counts:

- rows the analysis matched that staff kept (ai_kept), pre-ledger grants (ai_legacy);
- misses staff caught: a staff pick on a row the analysis left unmatched (staff_added), a
  staff pick that replaced a different analysis match (staff_replaced), a staff pick of the
  same row the analysis chose (staff_same);
- analysis matches whose grant ended with no staff pick (ai_dropped), rows left without any
  reference price (unpriced), rows staff excluded (excluded);
- miss reasons for each staff pick, from stored data: past_prompt_cap (the picked row sat
  past the first --prompt-row-cap rows the draft prompt carried), unit_mismatch,
  attribute_variant (shape, material or colour words conflict), low_word_overlap,
  reference_changed (the reference's digest is not the grant's, so its row position is not
  checked), item_not_in_reference, unexplained (none of these); no_row for unpriced rows;
- duplicates by origin: rows the analysis matched to the same reference row (and with the
  same quantity and unit), analysis rows with the same text, and current rows granted the
  same reference row by the analysis (pre-ledger grants count as analysis), by staff, or mixed;
- quotes whose saved pricing ledger is damaged (ledger_readable false): the app grants nothing
  from such a ledger, so their rows count as unpriced, and they are counted apart;
- the forensic draft counts each draft run stored (code_demoted: rows whose pricing keyword
  was a real reference id but that code did not trust).

The report is ids, counts, dates and digests only: check_report refuses any key it does not
list and any string that is not a quote id, a Neon endpoint or branch id, the copy branch's name,
a date or a sha256 digest, so no customer, line, note or reference text can reach it. Pricing
references are numbered per report (a reference id can be a slug of the name an admin typed);
each one's row count and digest identify it. Text is compared in memory only.

It reads a guarded copy of live only: the production-branch guard's passing result (at most
12 hours old, checked with Neon's API), the URL re-checked against it with the guard
(scripts/rehearsal_database_url.py), and the branch must be the rehearsal map's data copy
(rehearsal-copy-<run id>). The connection is read-only. URLs are never printed or stored.

    node <toolkit>/repo/scripts/toolkit-env.cjs run --names NEONDB_SWOOSHZ_SQAG_API_KEY -- \\
      python scripts/measure_pricing_matches.py --guard-result <db-guard-copy.json> \\
        --database-url-env <NAME> --since 2026-11-26 --out <evidence path>.json

Exit codes: 0 report written; 2 refused before any database call (or an existing --out);
1 any other error, printed as its type name only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import neon_branch_guard as guard  # noqa: E402
from scripts import rehearsal_database_url as dburl  # noqa: E402
from webapp import quote_engine  # noqa: E402
from webapp import server  # noqa: E402

REPORT_SCHEMA = "sqag-pricing-match-measure/v1"
DEFAULT_SINCE = dt.date(2026, 11, 26)
# The draft prompt carried at most this many reference rows when the measured quotes were drafted
# (webapp/server.py MAX_PROMPT_CATALOG_ROWS); a later release may lift it, so it is an option here.
DEFAULT_PROMPT_ROW_CAP = 180
# A staff pick shares fewer than this share of the line's words: the wording did not lead to it.
LOW_OVERLAP_SHARE = 0.25
DATA_COPY_RESOURCE_ID = "neon-data-branch"

STATUSES = ("ai_kept", "ai_legacy", "staff_added", "staff_replaced", "staff_same", "ai_dropped", "unpriced", "excluded")
MISS_REASONS = ("past_prompt_cap", "unit_mismatch", "attribute_variant", "low_word_overlap",
                "reference_changed", "item_not_in_reference", "unexplained", "no_row")
ORIGIN_GROUPS = ("analysis", "operator", "mixed")


class ReportRefused(Exception):
    """The report holds something outside its schema; nothing is written."""


# Default-deny report schema: a key maps to a leaf kind, a nested schema, or a one-item list of one.
# Each id kind has its own pattern, so no free slug passes: a pricing reference id can be a slug of
# the name an admin typed, so the report numbers references instead (reference_number, per report).
DIGEST_RE = re.compile(r"sha256:[a-f0-9]{64}")
LEAF_PATTERNS = {
    "session": re.compile(r"quote-[A-Za-z0-9_-]{3,64}"),
    "endpoint": guard.ENDPOINT_ID_RE,
    "branch": re.compile(r"br-[a-z0-9]+(?:-[a-z0-9]+)*"),
    "copy_branch": re.compile(r"rehearsal-copy-[A-Za-z0-9-]{1,64}"),
    "digest": DIGEST_RE,
    "date": re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}"),
    "stamp": re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"),
}
COUNTS_SCHEMA: dict[str, Any] = {
    "rows": "count", "rows_without_source_id": "count", "analysis_rows": "count", "ai_matched_rows": "count",
    **{status: "count" for status in STATUSES},
    "miss_reasons": {reason: "count" for reason in MISS_REASONS},
    "duplicates": {
        "analysis_same_item": "count", "analysis_same_item_same_measure": "count", "analysis_same_text": "count",
        "current_same_item": {origin: "count" for origin in ORIGIN_GROUPS},
        "current_same_item_same_measure": "count",
    },
    "forensics": {"runs_with_counts": "count", "raw_provider_rows": "count", "exact_id_matches": "count",
                  "trusted_after_canonicalisation": "count", "code_demoted": "count"},
}
REPORT_SCHEMA_SHAPE: dict[str, Any] = {
    "schema": ("const", REPORT_SCHEMA), "since": "date", "generated_at": "stamp", "prompt_row_cap": "count",
    "source": {"kind": ("enum", {"postgres", "sqlite"}), "endpoint_id": "endpoint?", "branch_id": "branch?",
               "branch_name": "copy_branch?"},
    "sessions_read": "count", "sessions_before_since": "count", "sessions_undated": "count",
    "sessions_without_draft": "count", "sessions_measured": "count", "sessions_ledger_unreadable": "count",
    "totals": COUNTS_SCHEMA,
    "references": [{"reference_number": "count", "found": "bool", "row_count": "count", "digest": "digest?"}],
    "sessions": [{
        "session_id": "session", "created_on": "date", "reference_number": "count?", "reference_found": "bool",
        "ledger_readable": "bool",
        "reference_row_count": "count", "reference_digest": "digest?", **COUNTS_SCHEMA,
    }],
}


def _check(value: Any, shape: Any, path: str) -> None:
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            raise ReportRefused(f"{path} must be an object")
        unknown = set(value) - set(shape)
        missing = {key for key, kind in shape.items() if not (isinstance(kind, str) and kind.endswith("?"))} - set(value)
        if unknown or missing:
            raise ReportRefused(f"{path} has unlisted or missing keys")
        for key, item in value.items():
            _check(item, shape[key], f"{path}.{key}")
        return
    if isinstance(shape, list):
        if not isinstance(value, list):
            raise ReportRefused(f"{path} must be a list")
        for index, item in enumerate(value):
            _check(item, shape[0], f"{path}[{index}]")
        return
    if isinstance(shape, tuple):
        allowed = {shape[1]} if shape[0] == "const" else shape[1]
        if value not in allowed:
            raise ReportRefused(f"{path} is not an allowed value")
        return
    kind = shape.rstrip("?")
    if shape.endswith("?") and value is None:
        return
    if kind == "count":
        if type(value) is not int or value < 0:
            raise ReportRefused(f"{path} must be a count")
    elif kind == "bool":
        if type(value) is not bool:
            raise ReportRefused(f"{path} must be true or false")
    elif not isinstance(value, str) or LEAF_PATTERNS[kind].fullmatch(value) is None:
        raise ReportRefused(f"{path} must be a {kind}")


def check_report(report: Any) -> None:
    """Refuse a report holding any key the schema does not list or any value that is not an id, count, date or digest."""
    _check(report, REPORT_SCHEMA_SHAPE, "report")


class Source(Protocol):
    """A read-only view of the app's tables; table names are the app's own."""

    def rows(self, sql: str) -> list[dict[str, Any]]: ...

    def close(self) -> None: ...


class SqliteSource:
    """The app's local SQLite store (and the tests' synthetic one)."""

    prefix = ""

    def __init__(self, connection: Any) -> None:
        self.connection = connection

    def rows(self, sql: str) -> list[dict[str, Any]]:
        cursor = self.connection.execute(sql.format(p=self.prefix))
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]

    def close(self) -> None:
        self.connection.close()


class PostgresSource:
    """A guarded copy of live, through one read-only transaction."""

    prefix = "public."

    def __init__(self, connection: Any) -> None:
        self.connection = connection

    def rows(self, sql: str) -> list[dict[str, Any]]:
        with self.connection.cursor() as cursor:
            cursor.execute(sql.format(p=self.prefix))
            names = [column.name for column in cursor.description]
            return [dict(zip(names, row)) for row in cursor.fetchall()]

    def close(self) -> None:
        self.connection.rollback()
        self.connection.close()


def connect_postgres(database_url: str) -> PostgresSource:
    import psycopg

    connection = psycopg.connect(database_url, autocommit=False, connect_timeout=20)
    # Every statement runs in a READ ONLY transaction: the server refuses any write.
    connection.read_only = True
    with connection.cursor() as cursor:
        cursor.execute("set local statement_timeout = '120s'")
    return PostgresSource(connection)


def _json(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value) if isinstance(value, (str, bytes)) else None
    except ValueError:
        return None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _created_on(value: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


class Reference:
    """One stored pricing reference, ordered as the draft prompt read it."""

    def __init__(self, payload: dict[str, Any]) -> None:
        detail = server.DatabaseSqagStorage._company_pricing_reference_detail(payload)
        self.digest = str(detail.get("digest_sha256") or "")
        self.items = [item for item in _list(detail.get("items")) if isinstance(item, dict)]
        self.positions: dict[str, int] = {}
        self.by_id: dict[str, dict[str, Any]] = {}
        for index, item in enumerate(self.items):
            key = server.clean_text(item.get("id"))
            if key and key not in self.by_id:
                self.positions[key] = index
                self.by_id[key] = item


def load_references(source: Source) -> dict[tuple[str, str], Reference]:
    references = {}
    for row in source.rows("select workspace_id, reference_id, payload_json from {p}sqag_pricing_references"):
        payload = _json(row.get("payload_json"))
        reference_id = server.safe_resource_id(row.get("reference_id"), "")
        if isinstance(payload, dict) and isinstance(payload.get("items"), list) and reference_id:
            references[(str(row.get("workspace_id")), reference_id)] = Reference(payload)
    return references


FORENSIC_FIELDS = (
    ("raw_provider_rows", "raw_provider_row_count"),
    ("exact_id_matches", "exact_authoritative_selector_match_count"),
    ("trusted_after_canonicalisation", "trusted_count_after_canonicalization"),
)


def load_forensic_counts(source: Source) -> dict[tuple[str, str], dict[str, int]]:
    """Per quote session: the draft counts every result summary stored (counts only)."""
    totals: dict[tuple[str, str], dict[str, int]] = {}
    rows = source.rows(
        "select r.workspace_id, r.quote_session_id, e.evidence_json from {p}sqag_generation_evidence e "
        "join {p}sqag_generation_runs r on r.run_id = e.run_id and r.workspace_id = e.workspace_id "
        "where e.evidence_type = 'result_summary'"
    )
    for row in rows:
        counts = _dict(_dict(_json(row.get("evidence_json"))).get("pricing_draft_counts"))
        if not counts:
            continue
        values = {name: counts.get(field) for name, field in FORENSIC_FIELDS}
        if not all(type(value) is int and value >= 0 for value in values.values()):
            continue
        entry = totals.setdefault((str(row.get("workspace_id")), str(row.get("quote_session_id"))), empty_forensics())
        entry["runs_with_counts"] += 1
        for name, value in values.items():
            entry[name] += value
        entry["code_demoted"] += max(0, values["exact_id_matches"] - values["trusted_after_canonicalisation"])
    return totals


def empty_forensics() -> dict[str, int]:
    return {key: 0 for key in COUNTS_SCHEMA["forensics"]}


def empty_counts() -> dict[str, Any]:
    def build(shape: dict[str, Any]) -> dict[str, Any]:
        return {key: build(kind) if isinstance(kind, dict) else 0 for key, kind in shape.items()}

    return build(COUNTS_SCHEMA)


def add_counts(total: dict[str, Any], part: Mapping[str, Any]) -> None:
    for key, value in part.items():
        if isinstance(value, dict):
            add_counts(total[key], value)
        elif key in total:
            total[key] += value


def _extra_rows(groups: Iterable[list[Any]]) -> int:
    return sum(len(group) - 1 for group in groups if len(group) > 1)


def _measure_key(quantity: Any, unit: Any) -> tuple[float | None, str]:
    """A row's quantity and unit, as the pricing ledger compares them."""
    return (server.pricing_ledger_quantity(quantity),
            server.canonical_pricing_authority_unit(quote_engine.normalize_pricing_unit(unit)))


class SessionMeasure:
    """One quote session's counts, read from its saved draft, analysis snapshot and pricing ledger."""

    def __init__(self, metadata: dict[str, Any], reference: Reference | None, prompt_row_cap: int) -> None:
        self.metadata = metadata
        self.reference = reference
        self.prompt_row_cap = prompt_row_cap
        self.draft = _dict(metadata.get("draft_state"))
        self.snapshot = _dict(self.draft.get("originalAnalysisSnapshot"))
        self.views = server.pricing_ledger_draft_rows(self.draft)
        self.ledger = server.effective_pricing_ledger(metadata)
        self.analysis_rows = self._analysis_rows()

    def has_draft(self) -> bool:
        return bool(self.views or self.analysis_rows)

    def _analysis_rows(self) -> dict[str, dict[str, Any]]:
        """Each analysed row: its text, unit, quantity and the reference row the analysis matched."""
        rows: dict[str, dict[str, Any]] = {}
        for item in _list(self.snapshot.get("line_items")):
            row_id = server.safe_resource_id(_dict(item).get("source_basis_line_id"), "")
            if not row_id or row_id in rows:
                continue
            claim = _dict(item.get("pricing_authority"))
            rows[row_id] = {
                "text": server.clean_text(item.get("description")),
                "unit": item.get("unit"), "quantity": item.get("quantity"),
                "item": server.clean_text(claim.get("catalog_item_id")) if claim.get("variant") == "catalog" else "",
            }
        seal = _dict(self.snapshot.get("pricing_analysis_seal"))
        if isinstance(seal.get("rows"), list):
            # The seal is the server's own record of what this analysis matched; it wins over row claims.
            for entry in seal["rows"]:
                row_id = server.safe_resource_id(_dict(entry).get("id"), "")
                if not row_id:
                    continue
                row = rows.setdefault(row_id, {"text": "", "unit": entry.get("unit"), "quantity": entry.get("quantity")})
                row["item"] = server.clean_text(entry.get("catalog_item_id"))
                if server.clean_text(entry.get("unit")):
                    row["unit"] = entry.get("unit")
        return rows

    def _line_text(self, row_id: str) -> str:
        text = self.analysis_rows.get(row_id, {}).get("text") or ""
        if text:
            return text
        view = self.views.get(row_id) or {}
        return server.clean_text(_dict(view.get("row")).get("description") or _dict(view.get("line")).get("text"))

    def _row_unit(self, row_id: str, entry: dict[str, Any]) -> Any:
        return self.analysis_rows.get(row_id, {}).get("unit") or entry.get("source_unit") or _dict((self.views.get(row_id) or {}).get("row")).get("unit")

    def _excluded(self, row_id: str) -> bool:
        line = (self.views.get(row_id) or {}).get("line")
        return isinstance(line, dict) and server.normalize_basis_tag(line.get("tag")) == "Exclude"

    def miss_reasons(self, row_id: str, grant: dict[str, Any], entry: dict[str, Any]) -> list[str]:
        """Why the analysis did not land on the row staff picked, as far as stored data shows."""
        if self.reference is None:
            return ["item_not_in_reference"]
        item = self.reference.by_id.get(grant["catalog_item_id"])
        if item is None:
            return ["item_not_in_reference"]
        reasons = []
        if grant["catalog_digest"] != self.reference.digest:
            reasons.append("reference_changed")
        elif self.reference.positions[grant["catalog_item_id"]] >= self.prompt_row_cap:
            reasons.append("past_prompt_cap")
        row_unit = self._row_unit(row_id, entry)
        item_unit = quote_engine.catalog_item_unit_hint(item) or grant.get("catalog_unit")
        if server.clean_text(row_unit) and item_unit and not server.pricing_units_share_quantity_basis(row_unit, item_unit):
            reasons.append("unit_mismatch")
        line_tokens = quote_engine.catalog_inference_tokens(self._line_text(row_id))
        item_tokens: set[str] = set()
        for value in quote_engine.catalog_inference_values(item):
            item_tokens.update(quote_engine.catalog_inference_tokens(value))
        if quote_engine.catalog_attribute_conflicts(line_tokens, item_tokens):
            reasons.append("attribute_variant")
        if line_tokens and len(line_tokens & item_tokens) < LOW_OVERLAP_SHARE * len(line_tokens):
            reasons.append("low_word_overlap")
        return reasons or ["unexplained"]

    def counts(self) -> dict[str, Any]:
        counts = empty_counts()
        draft_rows = [row for row in _list(self.draft.get("lineItems")) if isinstance(row, dict)]
        counts["rows"] = len(self.views)
        counts["rows_without_source_id"] = sum(
            1 for row in draft_rows if not server.safe_resource_id(row.get("source_basis_line_id"), ""))
        counts["analysis_rows"] = len(self.analysis_rows)
        counts["ai_matched_rows"] = sum(1 for row in self.analysis_rows.values() if row.get("item"))
        current_items: dict[str, list[tuple[str, tuple[float | None, str]]]] = {}
        for row_id in self.views:
            entry = self.ledger["rows"].get(row_id) or server.pricing_ledger_new_row()
            grant = entry.get("grant") if isinstance(entry.get("grant"), dict) else None
            live = grant if grant and grant["state"] == "live" else None
            ai_item = self.analysis_rows.get(row_id, {}).get("item") or ""
            if self._excluded(row_id):
                counts["excluded"] += 1
                continue
            if live is None:
                status = "ai_dropped" if ai_item else "unpriced"
                if status == "unpriced":
                    counts["miss_reasons"]["no_row"] += 1
            elif live["origin"] == "analysis":
                status = "ai_kept"
            elif live["origin"] == "legacy":
                status = "ai_legacy"
            else:
                status = ("staff_same" if ai_item == live["catalog_item_id"]
                          else "staff_replaced" if ai_item else "staff_added")
                if status != "staff_same":
                    for reason in self.miss_reasons(row_id, live, entry):
                        counts["miss_reasons"][reason] += 1
            counts[status] += 1
            if live is not None:
                row = _dict((self.views.get(row_id) or {}).get("row"))
                current_items.setdefault(live["catalog_item_id"], []).append(
                    ("operator" if live["origin"] == "operator" else "analysis",
                     _measure_key(row.get("quantity"), row.get("unit"))))
        duplicates = counts["duplicates"]
        analysis_items: dict[str, list[tuple[float | None, str]]] = {}
        texts: dict[str, list[str]] = {}
        for row_id, row in self.analysis_rows.items():
            if row.get("item"):
                analysis_items.setdefault(row["item"], []).append(_measure_key(row.get("quantity"), row.get("unit")))
            text = " ".join(sorted(quote_engine.catalog_inference_tokens(row.get("text"))))
            if text:
                texts.setdefault(text, []).append(row_id)
        duplicates["analysis_same_item"] = _extra_rows(analysis_items.values())
        duplicates["analysis_same_item_same_measure"] = sum(
            _extra_rows([[key] * count for key, count in Counter(group).items()]) for group in analysis_items.values())
        duplicates["analysis_same_text"] = _extra_rows(texts.values())
        for group in current_items.values():
            if len(group) < 2:
                continue
            origins = {origin for origin, _measure in group}
            duplicates["current_same_item"][origins.pop() if len(origins) == 1 else "mixed"] += len(group) - 1
            duplicates["current_same_item_same_measure"] += _extra_rows(
                [[key] * count for key, count in Counter(measure for _origin, measure in group).items()])
        return counts


def measure(source: Source, *, since: dt.date, prompt_row_cap: int, source_facts: Mapping[str, Any],
            now: dt.datetime | None = None) -> dict[str, Any]:
    """Read the store and return the report (ids, counts, dates and digests only)."""
    references = load_references(source)
    forensics = load_forensic_counts(source)
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA, "since": since.isoformat(),
        "generated_at": (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "prompt_row_cap": prompt_row_cap,
        "source": {"kind": source_facts.get("kind"), **{key: source_facts.get(key) for key in ("endpoint_id", "branch_id", "branch_name") if key in source_facts}},
        "sessions_read": 0, "sessions_before_since": 0, "sessions_undated": 0,
        "sessions_without_draft": 0, "sessions_measured": 0, "sessions_ledger_unreadable": 0,
        "totals": empty_counts(), "references": [], "sessions": [],
    }
    numbers: dict[tuple[str, str], int] = {}
    rows = source.rows("select workspace_id, session_id, created_at, metadata_json from {p}sqag_quote_sessions")
    for row in sorted(rows, key=lambda item: (str(item.get("created_at") or ""), str(item.get("session_id") or ""))):
        report["sessions_read"] += 1
        session_id = server.safe_quote_session_id(row.get("session_id"), "")
        created_on = _created_on(row.get("created_at"))
        metadata = _json(row.get("metadata_json"))
        if created_on is None or not session_id or not isinstance(metadata, dict):
            report["sessions_undated"] += 1
            continue
        if created_on < since:
            report["sessions_before_since"] += 1
            continue
        workspace = str(row.get("workspace_id"))
        draft = _dict(metadata.get("draft_state"))
        reference_id = server.safe_resource_id(
            _dict(metadata.get("pricing_reference")).get("id") or draft.get("pricingReferenceId"), "")
        reference = references.get((workspace, reference_id)) if reference_id else None
        session = SessionMeasure(metadata, reference, prompt_row_cap)
        if not session.has_draft():
            report["sessions_without_draft"] += 1
            continue
        counts = session.counts()
        counts["forensics"] = forensics.get((workspace, session_id), empty_forensics())
        report["sessions_measured"] += 1
        ledger_readable = session.ledger["origin"] != "invalid"
        report["sessions_ledger_unreadable"] += 0 if ledger_readable else 1
        add_counts(report["totals"], counts)
        key = (workspace, reference_id)
        if reference_id and key not in numbers:
            numbers[key] = len(numbers) + 1
            report["references"].append({
                "reference_number": numbers[key], "found": reference is not None,
                "row_count": len(reference.items) if reference else 0,
                "digest": reference.digest if reference and DIGEST_RE.fullmatch(reference.digest) else None,
            })
        number = numbers.get(key) if reference_id else None
        report["sessions"].append({
            "session_id": session_id, "created_on": created_on.isoformat(),
            "reference_number": number, "reference_found": reference is not None, "ledger_readable": ledger_readable,
            "reference_row_count": len(reference.items) if reference else 0,
            "reference_digest": reference.digest if reference and DIGEST_RE.fullmatch(reference.digest) else None,
            **counts,
        })
    check_report(report)
    return report


def guarded_copy_url(args: argparse.Namespace, env: Mapping[str, str]) -> tuple[str, dict[str, Any]]:
    """The copy's URL, refused unless the guard passed it and it is the map's data copy of live."""
    rehearsal_map = guard.load_map(args.map)
    resources = rehearsal_map.get("resources") if isinstance(rehearsal_map.get("resources"), list) else []
    names = [str(item.get("name") or "") for item in resources
             if isinstance(item, Mapping) and item.get("id") == DATA_COPY_RESOURCE_ID and item.get("kind") == "neon_branch"]
    prefix = names[0].split("<", 1)[0] if len(names) == 1 else ""
    if not prefix.startswith("rehearsal-") or prefix == "rehearsal-":
        raise guard.GuardRefusal("the rehearsal map names no data copy branch (neon-data-branch)")
    guarded = dburl.load_guard_result(args.guard_result, dt.datetime.now(dt.timezone.utc))
    value, checked = dburl.guarded_url(env, args.database_url_env, guarded, rehearsal_map)
    for result in (guarded, checked):
        if not str(result.get("branch_name") or "").startswith(prefix):
            raise guard.GuardRefusal(f"the branch is not a data copy of live ({prefix}<run id>)")
    return value, checked


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Measure AI pricing matches on a guarded copy of live (read-only).")
    parser.add_argument("--guard-result", type=Path, required=True, help="the production-branch guard's result for the copy")
    parser.add_argument("--database-url-env", required=True, help="name of the environment variable holding the copy's URL")
    parser.add_argument("--out", type=Path, required=True, help="report file to create (never overwritten)")
    parser.add_argument("--since", type=dt.date.fromisoformat, default=DEFAULT_SINCE, help="first creation date (UTC) to count")
    parser.add_argument("--prompt-row-cap", type=int, default=DEFAULT_PROMPT_ROW_CAP)
    parser.add_argument("--map", type=Path, default=guard.DEFAULT_MAP)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None,
         connect: Callable[[str], Source] = connect_postgres) -> int:
    args = parse_args(argv)
    env = os.environ if env is None else env
    try:
        if args.out.exists():
            raise guard.GuardRefusal("--out already exists: a report is never overwritten")
        if args.prompt_row_cap < 1:
            raise guard.GuardRefusal("--prompt-row-cap must be 1 or more")
        value, checked = guarded_copy_url(args, env)
        source = connect(value)
        try:
            report = measure(source, since=args.since, prompt_row_cap=args.prompt_row_cap, source_facts={
                "kind": "postgres", "endpoint_id": checked.get("endpoint_id"),
                "branch_id": checked.get("branch_id"), "branch_name": checked.get("branch_name"),
            })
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
    totals = report["totals"]
    print(f"measured {report['sessions_measured']} quotes, {totals['rows']} rows: "
          f"{totals['ai_kept']} kept, {totals['staff_added']} added by staff, {totals['staff_replaced']} replaced by staff")
    return 0


if __name__ == "__main__":
    sys.exit(main())
