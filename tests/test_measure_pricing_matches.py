"""Tests for scripts/measure_pricing_matches.py: offline, synthetic SQLite store, fake Neon API.

The store holds a 250-row synthetic pricing reference, quote sessions with known analysis and
staff grants in their pricing ledgers, duplicate rows and forensic draft counts. Every text a
person could have typed (customer, project, line, note and reference text) carries a planted
canary that must never reach the report, stdout or stderr. No network and no database server.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import measure_pricing_matches as measure  # noqa: E402
from scripts import neon_branch_guard as guard  # noqa: E402
from tests.neon_guard_fakes import COPY_BRANCH, KEY, REHEARSAL_BRANCH, FakeNeon, fake_client_from_env, hidden_host_urls  # noqa: E402
from webapp import server  # noqa: E402
from webapp.forensics import ForensicStore  # noqa: E402

CANARY = "CANARY-7f3a91"
WORKSPACE = "workspace-synthetic-446"
ACTOR = "pid-v1-synthetic-446"
# A new price list's id is a slug of the name an admin typed: it must never reach the report.
REFERENCE_ID = f"acme-expo-holdings-price-list-{CANARY}"
REGION = "c-0.fake-region-1.aws.neon.tech"
PRODUCTION_ENDPOINT = "ep-fake-production-000001"
COPY_ENDPOINT = "ep-fake-copy-000001"
PASSWORD = "fake-password-planted"
PLANTED = (CANARY, CANARY.lower(), PASSWORD, KEY)


def item_id(number: int) -> str:
    return f"syn.item-{number:03d}"


def reference_payload() -> dict:
    items = []
    for number in range(1, 251):
        description = f"Synthetic gadget {number:03d}"
        if number == 11:
            description = f"Square synthetic gadget {number:03d}"
        items.append({
            "id": item_id(number),
            "section": "Synthetic",
            "category_order": 1,
            "item_order": number,
            "description": f"{description} {CANARY}" if number % 50 == 0 else description,
            "unit_hint": "sqm" if number == 20 else "nos",
            "internal_cost": 10.0,
            "markup_multiplier": 1.5,
        })
    return {"id": REFERENCE_ID, "label": f"Synthetic price list {CANARY}", "description": CANARY,
            "currency": "SGD", "items": items}


@functools.lru_cache(maxsize=None)
def reference_digest() -> str:
    return server.pricing_reference_catalog_digest(reference_payload())


def grant(origin: str, number: int, *, state: str = "live", digest: str | None = None) -> dict:
    return {"state": state, "origin": origin, "catalog_item_id": item_id(number), "catalog_unit": "sqm" if number == 20 else "nos",
            "catalog_source": "company", "catalog_digest": digest or reference_digest(), "reference_id": REFERENCE_ID}


def ledger_entry(row_grant: dict | None) -> dict:
    return {"rev": 1, "changed_at": 1.0, "fingerprint": "", "source_unit": "nos", "grant": row_grant}


class Row:
    """One quote row: what the analysis saw and matched, and where staff left it."""

    def __init__(self, row_id: str, text: str, *, ai_item: int | None = None, quantity: float = 1, unit: str = "nos",
                 tag: str = "Confirm", row_grant: dict | None = None) -> None:
        self.row_id, self.text, self.ai_item = row_id, text, ai_item
        self.quantity, self.unit, self.tag, self.grant = quantity, unit, tag, row_grant

    def line_item(self) -> dict:
        return {"source_basis_line_id": self.row_id, "description": self.text, "quantity": self.quantity,
                "unit": self.unit, "pricing_keyword": item_id(self.ai_item) if self.ai_item else "",
                "notes": f"staff note {CANARY}"}

    def seal_row(self) -> dict:
        entry = {"id": self.row_id, "unit": self.unit, "quantity": self.quantity}
        if self.ai_item:
            entry.update(catalog_item_id=item_id(self.ai_item), catalog_unit="nos")
        return entry

    def basis_line(self) -> dict:
        return {"id": self.row_id, "text": self.text, "tag": self.tag, "quantity": self.quantity, "unit": self.unit}


def session_metadata(session_id: str, created_at: str, rows: list[Row], *, seal: bool = True) -> dict:
    snapshot = {"line_items": [row.line_item() for row in rows],
                "quote_basis_sections": [{"title": f"Booth {CANARY}", "lines": [row.basis_line() for row in rows]}]}
    if seal:
        snapshot["pricing_analysis_seal"] = {
            "schema": server.PRICING_ANALYSIS_SEAL_SCHEMA, "analysis_id": "analysis-" + "a" * 24, "issued_at": 1.0,
            "session_id": session_id, "reference": {"source": "company", "id": REFERENCE_ID, "digest": reference_digest(),
                                                    "currency": "SGD"},
            "rows": [row.seal_row() for row in rows], "mac": "v1.planted",
        }
    return {
        "session_id": session_id,
        "created_at": created_at,
        "customer_summary": {"customer_name": f"Customer {CANARY}", "project_name": f"Project {CANARY}"},
        "pricing_reference": {"source": "company", "id": REFERENCE_ID},
        "commercials": {"payment_terms": f"Terms {CANARY}"},
        "draft_state": {
            "pricingReferenceSource": "company", "pricingReferenceId": REFERENCE_ID,
            "lineItems": [row.line_item() for row in rows],
            "quoteBasisSections": [{"title": f"Booth {CANARY}", "lines": [row.basis_line() for row in rows]}],
            "originalAnalysisSnapshot": snapshot,
        },
        "pricing_ledger": {
            "schema": server.PRICING_LEDGER_SCHEMA, "revision": 3, "origin": "new",
            "analysis": {"issued_at": 1.0}, "analyses": ["analysis-" + "a" * 24],
            "rows": {row.row_id: ledger_entry(row.grant) for row in rows},
        },
    }


# Session A, measured: one row per outcome, plus duplicates.
SESSION_A = "quote-synthetic-a446"
ROWS_A = [
    Row("r1", f"synthetic gadget 001 {CANARY}", ai_item=1, row_grant=grant("analysis", 1)),
    Row("r2", "synthetic gadget 002", ai_item=2, row_grant=grant("analysis", 2)),
    # Staff picked row 230: past the 180 rows the draft prompt carried.
    Row("r3", f"synthetic gadget 230 {CANARY}", row_grant=grant("operator", 230)),
    # The analysis matched 010; staff replaced it with 011, whose shape contradicts the line.
    Row("r4", f"curved synthetic gadget 011 {CANARY}", ai_item=10, row_grant=grant("operator", 11)),
    # Staff picked 020, counted per sqm; the analysis measured the line in pieces.
    Row("r5", f"synthetic gadget 020 {CANARY}", row_grant=grant("operator", 20)),
    # Staff picked 030, which shares no word with the line.
    Row("r6", f"carpet runner {CANARY}", row_grant=grant("operator", 30)),
    # Never priced, and no reference row shares a word with it.
    Row("r7", "bespoke sculpture", tag="Custom"),
    # The analysis matched 040; its grant ended and staff picked nothing.
    Row("r8", f"synthetic gadget 040 {CANARY}", ai_item=40, row_grant=grant("analysis", 40, state="superseded")),
    # Excluded by staff.
    Row("r9", f"synthetic gadget 050 {CANARY}", ai_item=50, tag="Exclude", row_grant=grant("analysis", 50, state="superseded")),
    # One module listed twice by the analysis, same item, same measure.
    Row("r10", f"synthetic gadget 060 {CANARY}", ai_item=60, quantity=2, row_grant=grant("analysis", 60)),
    Row("r11", f"synthetic gadget 060 {CANARY}", ai_item=60, quantity=2, row_grant=grant("analysis", 60)),
    # Staff picked 001 again for another row, a different quantity: a mixed-origin pair with r1.
    Row("r12", f"synthetic gadget 001 {CANARY}", quantity=3, row_grant=grant("operator", 1)),
]

# Session D, measured: the reference changed since staff picked a row past the cap.
SESSION_D = "quote-synthetic-d446"
ROWS_D = [Row("d1", f"synthetic gadget 200 {CANARY}", row_grant=grant("operator", 200, digest="sha256:" + "0" * 64))]

# Session B: before --since. Session C: no draft.
SESSION_B = "quote-synthetic-b446"
SESSION_C = "quote-synthetic-c446"


def build_store(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.executescript(server.SQAG_STORAGE_SQL)
    connection.executescript((ROOT / "migrations" / "004_generation_forensics_feedback_retention.sql").read_text(encoding="utf-8"))
    connection.executescript((ROOT / "migrations" / "009_telemetry_events.sql").read_text(encoding="utf-8"))
    connection.execute(
        "insert into sqag_pricing_references (workspace_id, reference_id, payload_json, created_at, updated_at) values (?, ?, ?, ?, ?)",
        (WORKSPACE, REFERENCE_ID, json.dumps(reference_payload()), "2026-11-01T00:00:00Z", "2026-11-01T00:00:00Z"),
    )
    sessions = [
        (SESSION_A, "2026-12-01T03:00:00.000000Z", session_metadata(SESSION_A, "2026-12-01T03:00:00.000000Z", ROWS_A)),
        (SESSION_D, "2026-12-03T03:00:00.000000Z", session_metadata(SESSION_D, "2026-12-03T03:00:00.000000Z", ROWS_D)),
        (SESSION_B, "2026-11-20T03:00:00.000000Z", session_metadata(SESSION_B, "2026-11-20T03:00:00.000000Z", ROWS_A)),
        (SESSION_C, "2026-12-02T03:00:00.000000Z", {"session_id": SESSION_C, "customer_summary": {"customer_name": CANARY},
                                                   "draft_state": {"lineItems": []}}),
    ]
    for session_id, created_at, metadata in sessions:
        connection.execute(
            "insert into sqag_quote_sessions (workspace_id, session_id, metadata_json, draft_files_json, created_at, updated_at) values (?, ?, ?, ?, ?, ?)",
            (WORKSPACE, session_id, json.dumps(metadata), "[]", created_at, created_at),
        )
    connection.commit()
    store = ForensicStore(connection, WORKSPACE, ACTOR)
    when = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
    run_id = store.record_run_started("generate", {"image_count": 1, "payload_shape_sha256": "0" * 64}, now=when)
    store.finish_run(run_id, "completed", quote_session_id=SESSION_A, now=when, result_summary={
        "schema": "swooshz.sqag.generation-result-evidence.v1", "status": "completed",
        "pricing_draft_counts": {"raw_provider_row_count": 12, "rows_carrying_pricing_keyword": 7,
                                 "exact_authoritative_selector_match_count": 7,
                                 "trusted_count_before_canonicalization": 6, "trusted_count_after_canonicalization": 5},
    })
    connection.close()


TEMPLATE = tempfile.TemporaryDirectory()


def tearDownModule() -> None:
    TEMPLATE.cleanup()


def fresh_store(path: Path) -> None:
    """A copy of the synthetic store, built once per run (building it is the slow part)."""
    template = Path(TEMPLATE.name) / "store.sqlite3"
    if not template.exists():
        build_store(template)
    shutil.copyfile(template, path)


EXPECTED_A = {
    "rows": 12, "rows_without_source_id": 0, "analysis_rows": 12, "ai_matched_rows": 7,
    "ai_kept": 4, "ai_legacy": 0, "staff_added": 4, "staff_replaced": 1, "staff_same": 0,
    "ai_dropped": 1, "unpriced": 1, "excluded": 1,
    "miss_reasons": {"past_prompt_cap": 1, "unit_mismatch": 1, "attribute_variant": 1, "low_word_overlap": 1,
                     "reference_changed": 0, "item_not_in_reference": 0, "unexplained": 1},
    "unpriced_check": {"no_plausible_row": 1, "plausible_rows": 0, "plausible_only_conflicting": 0, "not_checkable": 0},
    "not_checkable_reasons": {"ledger_unreadable": 0, "reference_missing": 0, "reference_not_recorded": 0,
                              "reference_changed": 0, "no_line_words": 0},
    # Staff picked 030 for a line it shares no word with, so this word search cannot find every row. The lines the
    # analysis matched hold their row's name and nothing else (r2), or one word the row does not have.
    "known_row_search": {"analysis": {"known": 4, "found": 0, "no_own_words": 1}, "staff": {"known": 5, "found": 4, "no_own_words": 0}},
    "unpriced_lines": [{"line_number": 7, "result": "no_plausible_row", "row_count": 0, "row_numbers": []}],
    "duplicates": {"analysis_same_item": 1, "analysis_same_item_same_measure": 1, "analysis_same_text": 2,
                   "current_same_item": {"analysis": 1, "operator": 0, "mixed": 1},
                   "current_same_item_same_measure": 1},
    "forensics": {"runs_with_counts": 1, "raw_provider_rows": 12, "exact_id_matches": 7,
                  "trusted_after_canonicalisation": 5, "code_demoted": 2},
}


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "store.sqlite3"
        fresh_store(self.db)

    def measure(self, since: dt.date = dt.date(2026, 11, 26)) -> dict:
        connection = sqlite3.connect(self.db)
        self.addCleanup(connection.close)
        return measure.measure(measure.SqliteSource(connection), since=since, prompt_row_cap=180,
                               source_facts={"kind": "sqlite"}, now=datetime(2026, 12, 13, tzinfo=timezone.utc))

    def test_exact_counts_per_category_for_a_synthetic_store(self) -> None:
        report = self.measure()
        sessions = {entry["session_id"]: entry for entry in report["sessions"]}
        self.assertEqual(sorted(sessions), [SESSION_A, SESSION_D])
        a = sessions[SESSION_A]
        for key, value in EXPECTED_A.items():
            with self.subTest(key):
                self.assertEqual(a[key], value)
        self.assertEqual((a["reference_number"], a["reference_found"], a["reference_row_count"], a["reference_digest"]),
                         (1, True, 250, reference_digest()))
        self.assertEqual((report["sessions_read"], report["sessions_measured"], report["sessions_before_since"],
                          report["sessions_without_draft"], report["sessions_undated"]), (4, 2, 1, 1, 0))
        self.assertEqual(report["references"], [{"reference_number": 1, "found": True, "row_count": 250, "digest": reference_digest()}])

    def test_a_changed_reference_is_not_counted_as_past_the_prompt_cap(self) -> None:
        d = {entry["session_id"]: entry for entry in self.measure()["sessions"]}[SESSION_D]
        self.assertEqual((d["rows"], d["staff_added"]), (1, 1))
        self.assertEqual(d["miss_reasons"]["reference_changed"], 1)
        self.assertEqual(d["miss_reasons"]["past_prompt_cap"], 0)

    def test_totals_add_up_the_measured_sessions(self) -> None:
        totals = self.measure()["totals"]
        self.assertEqual((totals["rows"], totals["staff_added"], totals["ai_kept"]), (13, 5, 4))
        self.assertEqual(totals["miss_reasons"]["past_prompt_cap"], 1)
        self.assertEqual(totals["miss_reasons"]["reference_changed"], 1)
        self.assertEqual(totals["duplicates"]["current_same_item"], {"analysis": 1, "operator": 0, "mixed": 1})
        self.assertEqual(totals["forensics"]["code_demoted"], 2)

    def test_since_moves_the_window(self) -> None:
        report = self.measure(since=dt.date(2026, 11, 1))
        self.assertEqual(report["sessions_measured"], 3)
        self.assertEqual(report["totals"]["rows"], 25)

    def test_a_ledger_without_a_seal_reads_the_analysis_matches_from_its_rows(self) -> None:
        connection = sqlite3.connect(self.db)
        metadata = session_metadata(SESSION_A, "2026-12-01T03:00:00.000000Z", ROWS_A, seal=False)
        for row, entry in zip(ROWS_A, metadata["draft_state"]["originalAnalysisSnapshot"]["line_items"]):
            if row.ai_item:
                entry["pricing_authority"] = {"variant": "catalog", "catalog_item_id": item_id(row.ai_item)}
        connection.execute("update sqag_quote_sessions set metadata_json = ? where session_id = ?", (json.dumps(metadata), SESSION_A))
        connection.commit()
        connection.close()
        a = {entry["session_id"]: entry for entry in self.measure()["sessions"]}[SESSION_A]
        self.assertEqual((a["ai_matched_rows"], a["staff_replaced"], a["staff_added"]), (7, 1, 4))

    def test_cap_boundary_legacy_same_pick_and_missing_item_are_each_counted(self) -> None:
        rows = [
            # Position 180 (item 181) is the first row the prompt did not carry; position 179 was carried.
            Row("d1", "synthetic gadget 181", row_grant=grant("operator", 181)),
            Row("d2", "synthetic gadget 180", row_grant=grant("operator", 180)),
            # A price kept from before the ledger existed.
            Row("d3", "synthetic gadget 005", row_grant=grant("legacy", 5)),
            # Staff picked the same row the analysis chose (after its grant ended).
            Row("d4", "synthetic gadget 006", ai_item=6, row_grant=grant("operator", 6)),
            # Staff picked a row the stored reference no longer has.
            Row("d5", "synthetic gadget 999", row_grant=grant("operator", 999)),
        ]
        connection = sqlite3.connect(self.db)
        metadata = session_metadata(SESSION_D, "2026-12-03T03:00:00.000000Z", rows)
        connection.execute("update sqag_quote_sessions set metadata_json = ? where session_id = ?", (json.dumps(metadata), SESSION_D))
        connection.commit()
        connection.close()
        d = {entry["session_id"]: entry for entry in self.measure()["sessions"]}[SESSION_D]
        self.assertEqual(
            {key: d[key] for key in ("rows", "ai_kept", "ai_legacy", "staff_added", "staff_replaced", "staff_same",
                                     "ai_dropped", "unpriced", "excluded")},
            {"rows": 5, "ai_kept": 0, "ai_legacy": 1, "staff_added": 3, "staff_replaced": 0, "staff_same": 1,
             "ai_dropped": 0, "unpriced": 0, "excluded": 0},
        )
        self.assertEqual(d["miss_reasons"], {"past_prompt_cap": 1, "unit_mismatch": 0, "attribute_variant": 0,
                                             "low_word_overlap": 0, "reference_changed": 0, "item_not_in_reference": 1,
                                             "unexplained": 1})

    def test_a_reference_that_is_gone_is_numbered_and_its_picks_are_counted_as_missing_items(self) -> None:
        connection = sqlite3.connect(self.db)
        metadata = session_metadata(SESSION_D, "2026-12-03T03:00:00.000000Z", ROWS_D)
        metadata["pricing_reference"]["id"] = metadata["draft_state"]["pricingReferenceId"] = "gone-price-list"
        connection.execute("update sqag_quote_sessions set metadata_json = ? where session_id = ?", (json.dumps(metadata), SESSION_D))
        connection.commit()
        connection.close()
        report = self.measure()
        d = {entry["session_id"]: entry for entry in report["sessions"]}[SESSION_D]
        self.assertEqual((d["reference_number"], d["reference_found"], d["reference_row_count"], d["reference_digest"]),
                         (2, False, 0, None))
        self.assertEqual(d["miss_reasons"]["item_not_in_reference"], 1)
        self.assertEqual(report["references"][1], {"reference_number": 2, "found": False, "row_count": 0, "digest": None})
        self.assertNotIn("gone-price-list", json.dumps(report))

    def test_a_damaged_ledger_is_counted_apart_not_silently_unpriced(self) -> None:
        connection = sqlite3.connect(self.db)
        metadata = session_metadata(SESSION_D, "2026-12-03T03:00:00.000000Z", ROWS_D)
        metadata["pricing_ledger"]["schema"] = "planted-unknown-schema"
        connection.execute("update sqag_quote_sessions set metadata_json = ? where session_id = ?", (json.dumps(metadata), SESSION_D))
        connection.commit()
        connection.close()
        report = self.measure()
        d = {entry["session_id"]: entry for entry in report["sessions"]}[SESSION_D]
        self.assertEqual((d["ledger_readable"], d["unpriced"], d["staff_added"]), (False, 1, 0))
        # Nothing shows whether the line was priced, so it is no evidence of a missing row.
        self.assertEqual(d["unpriced_check"]["not_checkable"], 1)
        self.assertEqual(d["not_checkable_reasons"]["ledger_unreadable"], 1)
        self.assertEqual(report["sessions_ledger_unreadable"], 1)
        a = {entry["session_id"]: entry for entry in report["sessions"]}[SESSION_A]
        self.assertTrue(a["ledger_readable"])

    def test_the_report_holds_ids_counts_and_hashes_only(self) -> None:
        report = self.measure()
        text = json.dumps(report)
        for planted in PLANTED:
            self.assertNotIn(planted, text)
        for word in ("gadget", "carpet", "sculpture", "Customer", "Project", "Terms", "Synthetic price list", "acme-expo", REFERENCE_ID):
            self.assertNotIn(word, text)
        measure.check_report(report)

    def test_the_schema_check_refuses_anything_it_does_not_list(self) -> None:
        report = self.measure()
        cases = {
            "an unknown key": lambda r: r["totals"].__setitem__("line_text", "x"),
            "text in an id field": lambda r: r["sessions"][0].__setitem__("session_id", "Customer name here"),
            "text in a count": lambda r: r["totals"].__setitem__("rows", "twelve"),
            "a negative count": lambda r: r["totals"].__setitem__("rows", -1),
            "an unknown reason": lambda r: r["totals"]["miss_reasons"].__setitem__("free_text", 1),
            "a non-hex digest": lambda r: r["references"][0].__setitem__("digest", CANARY),
            "a raw reference id": lambda r: r["sessions"][0].__setitem__("reference_number", "acme-expo-holdings-price-list"),
            "a raw reference id in the list": lambda r: r["references"][0].__setitem__("reference_id", "acme-expo-holdings"),
            "a slug as a session id": lambda r: r["sessions"][0].__setitem__("session_id", "acme-expo-holdings"),
            "text in a row number": lambda r: r["sessions"][0]["unpriced_lines"][0]["row_numbers"].append("synthetic-gadget"),
            "an edited reading note": lambda r: r["how_to_read"].__setitem__("staff_replaced", "Every match is right."),
            "a slug as a branch name": lambda r: r["source"].__setitem__("branch_name", "acme-expo-holdings"),
        }
        for label, plant in cases.items():
            with self.subTest(label):
                bad = json.loads(json.dumps(report))
                plant(bad)
                with self.assertRaises(measure.ReportRefused):
                    measure.check_report(bad)


# A small reference whose rows share few words, for the search of unpriced lines.
CHECK_ITEMS = [
    ("Synthetic wall panel", "sqm"), ("Square display pedestal", "nos"), ("Lamp 3", "nos"), ("Timber ramp", "nos"),
]


def check_reference() -> dict:
    return {"id": REFERENCE_ID, "label": f"Synthetic price list {CANARY}", "currency": "SGD", "items": [
        {"id": f"acme-expo.{description.lower().replace(' ', '-')}", "section": "Synthetic", "category_order": 1,
         "item_order": number, "description": description, "unit_hint": unit, "internal_cost": 10.0,
         "markup_multiplier": 1.5} for number, (description, unit) in enumerate(CHECK_ITEMS, start=1)]}


class UnpricedLineTests(unittest.TestCase):
    """An unpriced line is searched for in the whole reference the analysis read, not called a missing row."""

    LINES = [
        Row("u1", f"back wall panel {CANARY}", unit="sqm"),
        # Only a row of another shape shares its words: a person decides, the search does not.
        Row("u2", "curved pedestal"),
        Row("u3", "bespoke sculpture"),
        # A bare number is no shared word.
        Row("u4", "3 ornaments"),
        Row("u5", "of"),
    ]

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "store.sqlite3"
        fresh_store(self.db)
        self.digest = server.pricing_reference_catalog_digest(check_reference())

    def measure(self, rows: list[Row], *, captured: str | None = "", change=None) -> dict:
        """One session of `rows` whose analysis read the reference with digest `captured` (None: none recorded)."""
        metadata = session_metadata(SESSION_D, "2026-12-03T03:00:00.000000Z", rows, seal=captured is not None)
        if captured is not None:
            metadata["draft_state"]["originalAnalysisSnapshot"]["pricing_analysis_seal"]["reference"]["digest"] = (
                captured or self.digest)
        if change:
            change(metadata)
        connection = sqlite3.connect(self.db)
        self.addCleanup(connection.close)
        connection.execute("update sqag_pricing_references set payload_json = ?", (json.dumps(check_reference()),))
        connection.execute("update sqag_quote_sessions set metadata_json = ? where session_id = ?",
                           (json.dumps(metadata), SESSION_D))
        connection.commit()
        self.report = measure.measure(measure.SqliteSource(connection), since=dt.date(2026, 12, 3), prompt_row_cap=180,
                                      source_facts={"kind": "sqlite"}, now=datetime(2026, 12, 16, tzinfo=timezone.utc))
        return self.report["sessions"][0]

    def test_an_unpriced_line_is_not_called_a_missing_row_without_looking(self) -> None:
        session = self.measure(self.LINES)
        self.assertEqual(session["unpriced"], 5)
        self.assertNotIn("no_row", session["miss_reasons"])
        self.assertEqual(session["unpriced_check"], {"no_plausible_row": 2, "plausible_rows": 2,
                                                     "plausible_only_conflicting": 1, "not_checkable": 1})
        self.assertEqual(session["not_checkable_reasons"]["no_line_words"], 1)
        self.assertEqual(session["unpriced_lines"], [
            {"line_number": 1, "result": "plausible_rows", "row_count": 1, "row_numbers": [1]},
            {"line_number": 2, "result": "plausible_rows", "row_count": 1, "row_numbers": [2]},
            {"line_number": 3, "result": "no_plausible_row", "row_count": 0, "row_numbers": []},
            {"line_number": 4, "result": "no_plausible_row", "row_count": 0, "row_numbers": []},
            {"line_number": 5, "result": "not_checkable", "row_count": 0, "row_numbers": []},
        ])
        self.assertEqual(self.report["totals"]["unpriced_check"], session["unpriced_check"])
        text = json.dumps(self.report)
        for word in (*PLANTED, "acme", "pedestal", "panel", "sculpture"):
            self.assertNotIn(word, text)

    def test_a_row_at_the_end_of_a_long_reference_is_found_and_named_first(self) -> None:
        connection = sqlite3.connect(self.db)
        self.addCleanup(connection.close)
        metadata = session_metadata(SESSION_D, "2026-12-03T03:00:00.000000Z", [Row("u1", "gadget 237")])
        connection.execute("update sqag_quote_sessions set metadata_json = ? where session_id = ?",
                           (json.dumps(metadata), SESSION_D))
        report = measure.measure(measure.SqliteSource(connection), since=dt.date(2026, 12, 3), prompt_row_cap=180,
                                 source_facts={"kind": "sqlite"})
        line = report["sessions"][0]["unpriced_lines"][0]
        self.assertEqual((line["result"], line["row_numbers"][0], line["row_count"]), ("plausible_rows", 237, 250))
        self.assertEqual(len(line["row_numbers"]), measure.MAX_LISTED_ROWS)

    def test_two_shared_words_are_enough_however_long_both_texts_are(self) -> None:
        def words(letter: str) -> str:
            return " ".join(letter * 3 + ending for ending in ("ado", "ebo", "ifo", "ogo", "uko", "ylo", "amo", "eno", "ipo", "oro"))

        reference = measure.Reference({"items": [
            {"id": "both", "description": f"velvet curtain {words('b')}"}, {"id": "one", "description": f"velvet {words('d')}"}]})
        self.assertEqual(list(reference.plausible_rows(f"velvet curtain {words('g')}")), [1])

    def test_words_staff_changed_are_searched_too(self) -> None:
        def reworded(metadata: dict) -> None:
            metadata["draft_state"]["lineItems"][0]["description"] = "timber ramp at the front"

        session = self.measure([Row("u1", "bespoke sculpture")], change=reworded)
        self.assertEqual(session["unpriced_lines"][0]["row_numbers"], [4])

    def test_a_line_is_not_checkable_without_the_reference_the_analysis_read(self) -> None:
        def gone(metadata: dict) -> None:
            metadata["pricing_reference"]["id"] = metadata["draft_state"]["pricingReferenceId"] = "gone-price-list"

        for reason, options in {
            "reference_changed": {"captured": "sha256:" + "0" * 64},
            "reference_not_recorded": {"captured": None},
            "reference_missing": {"change": gone},
        }.items():
            with self.subTest(reason):
                session = self.measure(self.LINES[:1], **options)
                self.assertEqual(session["unpriced_check"], {"no_plausible_row": 0, "plausible_rows": 0,
                                                             "plausible_only_conflicting": 0, "not_checkable": 1})
                self.assertEqual(session["not_checkable_reasons"][reason], 1)

    def test_a_grant_records_the_reference_when_no_seal_does(self) -> None:
        priced = {**grant("operator", 1, digest=self.digest), "catalog_item_id": check_reference()["items"][0]["id"]}
        session = self.measure([Row("u1", "timber ramp"), Row("u2", "wall panel", row_grant=priced)], captured=None)
        self.assertEqual(session["unpriced_lines"], [
            {"line_number": 1, "result": "plausible_rows", "row_count": 1, "row_numbers": [4]}])
        self.assertEqual(session["known_row_search"]["staff"], {"known": 1, "found": 1, "no_own_words": 0})

    def test_a_known_row_is_never_found_through_the_name_the_app_copied(self) -> None:
        # The draft and a staff pick both write the row's own name into the line, with or without brackets
        # (PR 565 G2 M3). k1 and k2 share no other word with their rows, k3 does, and k4 holds only the name.
        items = check_reference()["items"]

        def priced(origin: str, index: int) -> dict:
            return {**grant(origin, 1, digest=self.digest), "catalog_item_id": items[index]["id"]}

        for form in ("[ {} ] - {}", "{} - {}"):
            with self.subTest(form):
                def text(index: int, words: str) -> str:
                    return form.format(items[index]["description"], words).removesuffix(" - ")

                def as_the_app_saves_it(metadata: dict) -> None:
                    sealed = metadata["draft_state"]["originalAnalysisSnapshot"]["pricing_analysis_seal"]["rows"]
                    for entry, index in zip(sealed, (0, None, 1, 3)):
                        if index is not None:
                            entry["catalog_item_id"] = items[index]["id"]
                    # Staff picked the row of k2, and the pick wrote its name into the saved row and line.
                    metadata["draft_state"]["lineItems"][1]["description"] = text(2, "round thing")
                    metadata["draft_state"]["quoteBasisSections"][0]["lines"][1]["text"] = text(2, "round thing")

                session = self.measure([
                    Row("k1", text(0, "tall thing by the door"), row_grant=priced("analysis", 0)),
                    Row("k2", "round thing", row_grant=priced("operator", 2)),
                    Row("k3", text(1, "low square thing"), row_grant=priced("analysis", 1)),
                    Row("k4", text(3, ""), row_grant=priced("analysis", 3)),
                ], change=as_the_app_saves_it)
                self.assertEqual((session["ai_kept"], session["staff_added"]), (3, 1))
                self.assertEqual(session["known_row_search"], {"analysis": {"known": 3, "found": 1, "no_own_words": 1},
                                                               "staff": {"known": 1, "found": 0, "no_own_words": 0}})

    def known_row(self, row: Row, *, item: int, change=None) -> dict:
        """What the search made of one line priced from row `item`: by the analysis, or by staff where `change` says so."""
        chosen = check_reference()["items"][item]["id"]
        row.grant = {**grant("operator" if change else "analysis", 1, digest=self.digest), "catalog_item_id": chosen}

        def matched(metadata: dict) -> None:
            metadata["draft_state"]["originalAnalysisSnapshot"]["pricing_analysis_seal"]["rows"][0]["catalog_item_id"] = chosen

        return self.measure([row], change=change or matched)["known_row_search"]["staff" if change else "analysis"]

    def test_words_that_are_only_part_of_the_row_s_name_are_the_line_s_own(self) -> None:
        # Four such lines read as holding no words of their own (PR 565 G2 L10). Only the whole name is a copied one.
        found, no_words = {"known": 1, "found": 1, "no_own_words": 0}, {"known": 1, "found": 0, "no_own_words": 1}
        name = check_reference()["items"][1]["description"]
        for text, expected in ((f"[ {name} ] - display pedestal", found), (f"[ {name} ] - square pedestal", found), ("display pedestal", found),
                               (f"[ {name} ] - {name}", no_words), (f"[ {name} ]", no_words), (name.upper(), no_words)):
            with self.subTest(text):
                self.assertEqual(self.known_row(Row("k1", text), item=1), expected)

    def test_the_basis_line_s_own_words_are_searched_beside_the_row_s(self) -> None:
        def reworded_line(metadata: dict) -> None:
            snapshot = metadata["draft_state"]["originalAnalysisSnapshot"]
            snapshot["pricing_analysis_seal"]["rows"][0]["catalog_item_id"] = check_reference()["items"][1]["id"]
            snapshot["quote_basis_sections"][0]["lines"][0]["text"] = "square pedestal by the door"

        row = Row("k1", "round thing", row_grant={**grant("analysis", 1, digest=self.digest),
                                                 "catalog_item_id": check_reference()["items"][1]["id"]})
        self.assertEqual(self.measure([row], change=reworded_line)["known_row_search"]["analysis"], {"known": 1, "found": 1, "no_own_words": 0})

    def test_the_name_a_staff_pick_copied_is_not_searched_on_a_line_the_analysis_never_had(self) -> None:
        def added_by_staff(metadata: dict) -> None:
            snapshot = metadata["draft_state"]["originalAnalysisSnapshot"]
            snapshot["line_items"], snapshot["quote_basis_sections"], snapshot["pricing_analysis_seal"]["rows"] = [], [], []

        self.assertEqual(self.known_row(Row("k1", "Square display pedestal - round thing"), item=1, change=added_by_staff),
                         {"known": 1, "found": 0, "no_own_words": 0})

    def test_a_name_in_brackets_is_no_word_of_the_line_even_when_it_is_not_the_whole_row_name(self) -> None:
        # The AI may shorten the row's name in the brackets: still a copied name, not what the line says.
        item = check_reference()["items"][0]
        short = " ".join(item["description"].split()[1:])

        def matched(metadata: dict) -> None:
            metadata["draft_state"]["originalAnalysisSnapshot"]["pricing_analysis_seal"]["rows"][0]["catalog_item_id"] = item["id"]

        session = self.measure([Row("k1", f"[ {short} ] - tall thing by the door", row_grant={
            **grant("analysis", 1, digest=self.digest), "catalog_item_id": item["id"]})], change=matched)
        self.assertEqual(session["known_row_search"]["analysis"], {"known": 1, "found": 0, "no_own_words": 0})

    def test_a_line_is_named_by_its_place_in_the_saved_quote(self) -> None:
        # A row with no source id still takes a place (PR 565 G2 L5).
        def by_hand(metadata: dict) -> None:
            metadata["draft_state"]["lineItems"].insert(0, {"description": "added by hand", "quantity": 1, "unit": "nos"})

        session = self.measure([Row("u1", "back wall panel"), Row("u2", "bespoke sculpture")], change=by_hand)
        self.assertEqual([(line["line_number"], line["result"]) for line in session["unpriced_lines"]],
                         [(2, "plausible_rows"), (3, "no_plausible_row")])

    def test_one_shared_word_of_many_is_not_said_to_be_none(self) -> None:
        # "acrylic" is in both texts, under a fifth of either (PR 565 G2 L4).
        reference = measure.Reference({"items": [{"id": "r", "description": "shelf acrylic lockable storage curved corner pedestal"}]})
        self.assertEqual(reference.plausible_rows("freestanding reception acrylic illuminated logo panel brushed steel kickplate"), {})
        self.assertIn("No reference row shares enough of the line's words", measure.HOW_TO_READ["no_plausible_row"])

    def test_the_same_measure_is_read_in_any_letter_case(self) -> None:
        # The scorer's unit rule (PR 565 G2 M6) holds here too.
        session = self.measure([Row(row_id, "wall panel", unit=unit, ai_item=1) for row_id, unit in (("d1", "sqm"), ("d2", "SQM"))])
        self.assertEqual(session["duplicates"]["analysis_same_item_same_measure"], 1)

    def test_the_report_says_what_its_numbers_do_not_prove(self) -> None:
        self.measure(self.LINES)
        self.assertIn("not proof", self.report["how_to_read"]["staff_replaced"])
        self.assertIn("not proof", self.report["how_to_read"]["no_plausible_row"])


def write_map(folder: Path, *, data_branch: bool = True) -> Path:
    resources = [{"id": "coolify-service", "kind": "coolify_service", "name": "quote-rehearsal"}]
    if data_branch:
        resources.append({"id": "neon-data-branch", "kind": "neon_branch", "name": "rehearsal-copy-<run id>"})
    path = folder / "map.json"
    path.write_text(json.dumps({
        "resources": resources,
        "production_guard": {
            "neon_project": "swooshz-sqag", "branch_prefix": "rehearsal-",
            "forbidden_endpoints": [{"name": "fake live compute", "endpoint_id": PRODUCTION_ENDPOINT,
                                     "branch_id": "br-fake-production-000001"}],
            "source": "test fixture",
        },
    }), encoding="utf-8")
    return path


def url(endpoint: str) -> str:
    return f"postgresql://fake-user:{PASSWORD}@{endpoint}.{REGION}/neondb?sslmode=require"


def guard_result(endpoint: str = COPY_ENDPOINT, *, age: timedelta = timedelta(minutes=5), status: str = "pass",
                 neon_api: str = "checked", branch_name: str = COPY_BRANCH) -> dict:
    return {"schema": guard.RESULT_SCHEMA, "status": status, "host": f"{endpoint}.{REGION}", "endpoint_id": endpoint,
            "branch_id": REHEARSAL_BRANCH, "branch_name": branch_name, "branch_default": False, "neon_api": neon_api,
            "checked_at": (datetime.now(timezone.utc) - age).strftime("%Y-%m-%dT%H:%M:%SZ"), "reason": None}


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "store.sqlite3"
        fresh_store(self.db)
        self.guard_file = self.dir / "db-guard.json"
        self.out = self.dir / "m1.json"
        self.connects: list[str] = []
        self.neon = FakeNeon()
        patcher = mock.patch.object(guard, "neon_client_from_env", fake_client_from_env(self.neon))
        patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self, value: str) -> measure.SqliteSource:
        # Stands in for the read-only Postgres connection: the synthetic store answers the same queries.
        self.connects.append(value)
        connection = sqlite3.connect(self.db)
        self.addCleanup(connection.close)
        return measure.SqliteSource(connection)

    def run_main(self, value: str, *, guard_data: dict | None = None, neon_key: bool = True,
                 map_path: Path | None = None) -> tuple[int, str, str]:
        self.guard_file.write_text(json.dumps(guard_data or guard_result()), encoding="utf-8")
        env = {"COPY_URL": value, **({guard.NEON_KEY_ENV: KEY} if neon_key else {})}
        argv = ["--guard-result", str(self.guard_file), "--database-url-env", "COPY_URL", "--out", str(self.out),
                "--map", str(map_path or write_map(self.dir))]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = measure.main(argv, env=env, connect=self.connect)
        return code, out.getvalue(), err.getvalue()

    def assert_clean(self, *texts: str) -> None:
        for text in texts:
            for planted in PLANTED:
                self.assertNotIn(planted, text)

    def test_a_guarded_copy_is_measured_and_written(self) -> None:
        code, out, err = self.run_main(url(COPY_ENDPOINT))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.connects), 1)
        text = self.out.read_text(encoding="utf-8")
        report = json.loads(text)
        self.assertEqual(report["schema"], measure.REPORT_SCHEMA)
        self.assertEqual(report["since"], "2026-11-26")
        self.assertEqual(report["source"], {"kind": "postgres", "endpoint_id": COPY_ENDPOINT,
                                            "branch_id": REHEARSAL_BRANCH, "branch_name": COPY_BRANCH})
        self.assertEqual(report["totals"]["rows"], 13)
        self.assertIn("1 with no plausible row, 0 with plausible rows to check, 0 not checkable", out)
        self.assertIn("not proof", out)
        self.assert_clean(text, out, err)

    def test_anything_but_a_guarded_copy_of_live_is_refused_before_connecting(self) -> None:
        cases = [
            ("live's own URL", url(PRODUCTION_ENDPOINT), {}, "recorded production endpoint"),
            ("a URL off the guarded branch", url("ep-fake-other-000001"), {}, "not on the guarded branch"),
            ("not a Neon host", "postgresql://u:p@db.example.test/neondb", {}, "unknown host"),
            *((label, value, {}, "unknown host")
              for label, value in hidden_host_urls(url(COPY_ENDPOINT), f"{PRODUCTION_ENDPOINT}.{REGION}").items()),
            ("a guard that refused", url(COPY_ENDPOINT), {"guard_data": guard_result(status="refused")}, "did not pass"),
            ("a stale guard", url(COPY_ENDPOINT), {"guard_data": guard_result(age=timedelta(hours=13))}, "older than 12 hours"),
            ("no Neon key", url(COPY_ENDPOINT), {"neon_key": False}, "did not check the branch"),
            ("a schema-only rehearsal branch", url(COPY_ENDPOINT),
             {"guard_data": guard_result(branch_name="rehearsal-abc1234")}, "not a data copy of live"),
            ("a map with no data copy branch", url(COPY_ENDPOINT), {"map_path": "no-data-branch"}, "names no data copy"),
        ]
        for label, value, options, reason in cases:
            with self.subTest(label):
                if options.get("map_path") == "no-data-branch":
                    options = {"map_path": write_map(self.dir, data_branch=False)}
                self.connects.clear()
                self.out.unlink(missing_ok=True)
                code, out, err = self.run_main(value, **options)
                self.assertEqual(code, 2, err)
                self.assertIn(reason, err)
                self.assertEqual(self.connects, [])
                self.assertFalse(self.out.exists())
                self.assert_clean(out, err)

    def test_the_fresh_check_must_also_name_a_copy_branch(self) -> None:
        self.neon.name = "rehearsal-abc1234"
        code, _out, err = self.run_main(url(COPY_ENDPOINT))
        self.assertEqual(code, 2, err)
        self.assertIn("not a data copy of live", err)
        self.assertEqual(self.connects, [])

    def test_an_existing_report_is_never_overwritten(self) -> None:
        self.out.write_text("earlier run", encoding="utf-8")
        code, _out, err = self.run_main(url(COPY_ENDPOINT))
        self.assertEqual(code, 2, err)
        self.assertEqual(self.out.read_text(encoding="utf-8"), "earlier run")
        self.assertEqual(self.connects, [])

    def test_text_in_a_count_is_refused_and_nothing_is_written(self) -> None:
        original = measure.SessionMeasure.counts

        def planted(session: measure.SessionMeasure) -> dict:
            counts = original(session)
            # Totals skip keys they do not hold, so only the report check stands between this and the file.
            counts["line_text"] = f"line text {CANARY}"
            return counts

        with mock.patch.object(measure.SessionMeasure, "counts", planted):
            code, out, err = self.run_main(url(COPY_ENDPOINT))
        self.assertEqual(code, 1)
        self.assertIn("ReportRefused", err)
        self.assertFalse(self.out.exists())
        self.assert_clean(out, err)

    def test_a_failure_while_reading_prints_the_error_type_only(self) -> None:
        def failing(_value: str) -> measure.SqliteSource:
            raise RuntimeError(f"connection failed for {url(COPY_ENDPOINT)} {CANARY}")

        self.guard_file.write_text(json.dumps(guard_result()), encoding="utf-8")
        argv = ["--guard-result", str(self.guard_file), "--database-url-env", "COPY_URL", "--out", str(self.out),
                "--map", str(write_map(self.dir))]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = measure.main(argv, env={"COPY_URL": url(COPY_ENDPOINT), guard.NEON_KEY_ENV: KEY}, connect=failing)
        self.assertEqual(code, 1)
        self.assertIn("RuntimeError", err.getvalue())
        self.assertFalse(self.out.exists())
        self.assert_clean(out.getvalue(), err.getvalue())


class FakeCursor:
    def __init__(self, connection: "FakeConnection") -> None:
        self.connection = connection

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def execute(self, sql: str) -> None:
        self.connection.events.append(("execute", sql, self.connection.read_only, self.connection.autocommit))


class FakeConnection:
    def __init__(self, autocommit: bool) -> None:
        self.events: list[tuple] = []
        self.autocommit = autocommit
        self.read_only = None

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)


class PostgresConnectionTests(unittest.TestCase):
    def test_the_connection_is_read_only_and_in_a_transaction_before_its_first_statement(self) -> None:
        calls: list[dict] = []

        def connect(value: str, **options: object) -> FakeConnection:
            calls.append({"value": value, **options})
            return FakeConnection(bool(options.get("autocommit", True)))

        fake = type(sys)("psycopg")
        fake.connect = connect
        with mock.patch.dict(sys.modules, {"psycopg": fake}):
            source = measure.connect_postgres(url(COPY_ENDPOINT))
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0]["autocommit"], False)
        events = source.connection.events
        self.assertTrue(events)
        # Every statement runs with read_only on and autocommit off, so psycopg opens BEGIN READ ONLY first.
        self.assertTrue(all(read_only is True and autocommit is False for _kind, _sql, read_only, autocommit in events))


if __name__ == "__main__":
    unittest.main()
