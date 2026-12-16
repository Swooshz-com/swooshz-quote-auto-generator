"""Tests for scripts/score_quote_engine.py: offline, synthetic labels and quotes, no paid AI.

The golden set in tests/fixtures/golden_synthetic/ runs through the app's real draft path with a mocked
provider, its outcomes are scored against the labels, and every count is checked. The other tests build
small quotes by hand. A canary stands in every text a person or an engine could have typed.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tests import test_pricing_id_containment as containment
from tests import test_webapp as existing

from scripts import measure_pricing_matches as measure
from scripts import score_quote_engine as score

webapp = existing.webapp
quote_engine = measure.quote_engine
CANARY = "CANARY-7f3a91"
GOLDEN = existing.ROOT / "tests" / "fixtures" / "golden_synthetic"
REFERENCE_FILE = GOLDEN / "pricing-catalog.json"
REFERENCE = json.loads(REFERENCE_FILE.read_text(encoding="utf-8"))
ROWS = {row["id"]: row for row in REFERENCE["items"]}
DIGEST = webapp.pricing_reference_catalog_digest(REFERENCE)
GOLDEN_JOBS = json.loads((GOLDEN / "cases.json").read_text(encoding="utf-8"))["jobs"]
NO_DIGEST = "sha256:" + "0" * 64
NOT_MEASURED = {"status": "not_measured", "count": None, "of": None, "pct": None}


def measured(count: int, of: int, status: str = "measured") -> dict:
    return {"status": status, "count": count, "of": of, "pct": int(count * 1000 / of) / 10 if of else None}


def partly(count: int, of: int) -> dict:
    return measured(count, of, "partly_measured")


def line(line_id: str, row: str | None, quantity: float | None = 1, unit: str = "nos", *, price: float = 10.0,
         billable: bool = True, status: str | None = None) -> dict:
    """One quote outcome line (`webapp/quote_outcome.py`)."""
    status = status or ("priced" if row else "unresolved")
    return {"line_id": f"{line_id}-{CANARY}", "section_id": "synthetic", "bucket": "matched" if row else "unmatched",
            "billable": billable, "price_ref_id": row, "quantity": quantity, "unit": unit, "quantity_rule": "stated",
            "evidence_refs": [], "confidence": 80, "price_status": status, "unit_price": price if row else None,
            "amount": price * (quantity or 0) if status == "priced" else None}


def outcome(*lines: dict, currency: str | None = "SGD") -> dict:
    return {"detected": {"line_ids": []}, "matched": [entry for entry in lines if entry["bucket"] == "matched"], "review": [],
            "unmatched": [entry for entry in lines if entry["bucket"] == "unmatched"], "totals": {"currency": currency}}


def label(number: int, *, quantity: float | None = None, unit: str | None = None, excluded: bool = False, **found: object) -> dict:
    """One object, with what the reference holds for it: `row` (None: no row), `rows` (any of them is right),
    `derived_from` (rows a price must be worked out from), or nothing at all when that stayed uncertain."""
    rows = found.get("rows") or found.get("derived_from") or ([found["row"]] if found.get("row") else [])
    mapping = ("alternatives" if "rows" in found else "derivation_only" if "derived_from" in found
               else "uncertain" if "row" not in found else "direct" if rows else "no_row")
    size = {key: value for key, value in (("quantity", quantity), ("unit", unit)) if value is not None}
    return {"size": {"label_id": f"label-{number}", "seen_as": f"object {number} {CANARY}", **size},
            "mapping": {"mapping": mapping, "rows": rows}, "excluded": excluded}


def job(*labels: dict, job_id: str = "job-01", all_scope: bool = True, owner_confirmed: bool = True) -> dict:
    return {"job_id": job_id, "all_scope": all_scope, "owner_confirmed": owner_confirmed, "labels": list(labels)}


def stage_file(stage: str, jobs: list[dict]) -> dict:
    """The jobs' labels as one stage's file, without the digest of the file before it."""
    def entry(one: dict) -> dict:
        if stage == "scope":
            return {"all_scope_listed": one["all_scope"], "labels": [found["size"] for found in one["labels"]]}
        if stage == "mapped":
            return {"reference_digest": DIGEST, "labels": [
                {"label_id": found["size"]["label_id"], **found["mapping"]} for found in one["labels"]]}
        return {"reference_digest": DIGEST, "owner_confirmed": one["owner_confirmed"], "labels": [
            {**found["size"], **found["mapping"], "excluded": found["excluded"]} for found in one["labels"]]}

    return {"schema": score.LABELS_SCHEMA, "stage": stage, "jobs": [{"job_id": one["job_id"], **entry(one)} for one in jobs]}


def digest_of(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def result(*lines: dict, job_id: str = "job-01", engine: str = "one_stage", **extra: object) -> dict:
    return {"job_id": job_id, "engine": engine, "reference_digest": DIGEST, "outcome": outcome(*lines), **extra}


class ScoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.dir / "score.json"

    def write(self, name: str, value: dict) -> Path:
        path = self.dir / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def label_files(self, files: list[dict]) -> list[Path]:
        """Writes the stage files, each naming the one before it unless the test already did."""
        paths: list[Path] = []
        for index, value in enumerate(files):
            paths.append(self.write(f"labels-{index}.json", {"previous_digest": digest_of(paths[-1]) if paths else None, **value}))
        return paths

    def run_score(self, jobs: list[dict], results: list[dict], links: list[tuple] | None = None, *, stages: tuple = score.STAGES,
                  files: list[dict] | None = None, digests: dict | None = None) -> tuple[int, dict | None, str]:
        """(exit code, report, everything printed). `links` holds (job, engine, lines[, staff lines]), where the
        lines map each short line id to a label number or None. `files` replaces the label files made from `jobs`."""
        def linked(lines: dict) -> list[dict]:
            return [{"line_id": f"{line_id}-{CANARY}", "label_id": f"label-{number}" if number else None}
                    for line_id, number in lines.items()]

        paths = self.label_files([stage_file(stage, jobs) for stage in stages] if files is None else files)
        results_file = self.write("results.json", {"schema": score.RESULTS_SCHEMA, "results": results})
        argv = ["--labels", *map(str, paths), "--results", str(results_file), "--reference", str(REFERENCE_FILE), "--out", str(self.out)]
        if links is not None:
            argv += ["--links", str(self.write("links.json", {
                "schema": score.LINKS_SCHEMA, "labels_digest": digest_of(paths[-1]), "results_digest": digest_of(results_file),
                **(digests or {}),
                "quotes": [{"job_id": job_id, "engine": engine, "lines": linked(lines),
                            **({"staff_lines": linked(staff[0])} if staff else {})} for job_id, engine, lines, *staff in links]}))]
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            code = score.main(argv, now=datetime(2026, 12, 16, tzinfo=timezone.utc))
        report = json.loads(self.out.read_text(encoding="utf-8")) if self.out.exists() else None
        for text in (printed.getvalue(), json.dumps(report)):
            self.assertNotIn(CANARY, text)
        return code, report, printed.getvalue()

    def score(self, labels: list[dict], lines: list[dict], links: dict | None = None, *, all_scope: bool = True,
              stages: tuple = score.STAGES, staff_links: dict | None = None, **extra: object) -> dict:
        """The one job's score."""
        code, report, printed = self.run_score(
            [job(*labels, all_scope=all_scope)], [result(*lines, **extra)],
            None if links is None else [("job-01", "one_stage", links, *([staff_links] if staff_links else []))], stages=stages)
        self.assertEqual(code, 0, printed)
        self.out.unlink()
        self.report = report
        return report["quotes"][0]

    def assert_refused(self, reason: str, *args: object, **kwargs: object) -> None:
        code, report, printed = self.run_score(*args, **kwargs)
        self.assertEqual((code, report), (2, None), printed)
        self.assertIn(reason, printed)


class LinkedScoreTests(ScoreCase):
    """A person linked every quote line to a label, so each count is about a line."""

    def test_each_outcome_of_a_label_is_counted_once(self) -> None:
        quote = self.score(
            [label(1, row="syn-001"), label(2, row="syn-002"), label(3, row="syn-003"), label(4, row="syn-004"),
             label(5, row=None), label(6, row=None), label(7, row=None)],
            [line("a", "syn-001"), line("b", "syn-012"), line("c", None), line("e", None), line("f", "syn-006")],
            {"a": 1, "b": 2, "c": 3, "e": 5, "f": 6})
        self.assertEqual(quote["alignment"], "links")
        # Left out, unpriced and wrongly priced are counted apart, and all three are missed coverage.
        expected = {"covered_matched": measured(1, 4), "missed": measured(3, 4), "left_out_with_match": measured(1, 4),
                    "unpriced_with_match": measured(1, 4), "wrong_matches": measured(2, 3), "left_out": measured(2, 7),
                    "abstained": measured(1, 3), "duplicated_lines": measured(0, 5), "unjudged_matches": measured(0, 3),
                    "uncertain_labels": measured(0, 7)}
        self.assertEqual({key: quote[key] for key in expected}, expected)
        self.assertEqual(quote["to_check"], [
            {"result": "wrong_match", "label_id": "label-2", "line_number": 2},
            {"result": "wrong_match", "label_id": "label-6", "line_number": 3},
            {"result": "unpriced_with_match", "label_id": "label-3", "line_number": 4},
            {"result": "left_out", "label_id": "label-4", "line_number": None},
            {"result": "left_out", "label_id": "label-7", "line_number": None},
        ])

    def test_a_wrong_line_beside_an_unpriced_one_is_wrong_not_unpriced(self) -> None:
        quote = self.score([label(1, row="syn-001"), label(2, row=None)],
                           [line("a", "syn-009"), line("b", None), line("c", "syn-009"), line("d", None)],
                           {"a": 1, "b": 1, "c": 2, "d": 2})
        self.assertEqual((quote["wrong_matches"], quote["unpriced_with_match"], quote["abstained"], quote["missed"]),
                         (measured(2, 2), measured(0, 1), measured(0, 1), measured(1, 1)))

    def test_any_of_several_valid_rows_is_right(self) -> None:
        for row, wrong in (("syn-001", 0), ("syn-002", 0), ("syn-003", 1)):
            with self.subTest(row):
                quote = self.score([label(1, rows=["syn-001", "syn-002"])], [line("a", row)], {"a": 1})
                self.assertEqual((quote["covered_matched"], quote["wrong_matches"]), (measured(1 - wrong, 1), measured(wrong, 1)))

    def test_a_row_the_price_must_be_worked_out_from_is_no_match(self) -> None:
        quote = self.score([label(1, derived_from=["syn-001"]), label(2, derived_from=["syn-002"])],
                           [line("a", "syn-001"), line("b", None)], {"a": 1, "b": 2})
        self.assertEqual((quote["wrong_matches"], quote["derivation_unpriced"]), (measured(1, 1), measured(1, 2)))
        # Not an object the reference prices, and not one it has nothing for.
        self.assertEqual((quote["covered_matched"], quote["abstained"]), (NOT_MEASURED, NOT_MEASURED))

    def test_an_uncertain_label_judges_nothing(self) -> None:
        for row, unjudged, wrong in (("syn-001", measured(1, 1), NOT_MEASURED), (None, measured(0, 0), measured(0, 0))):
            with self.subTest(row):
                quote = self.score([label(1)], [line("a", row)], {"a": 1})
                self.assertEqual((quote["uncertain_labels"], quote["unjudged_matches"], quote["wrong_matches"]),
                                 (measured(1, 1), unjudged, wrong))
                self.assertEqual((quote["covered_matched"], quote["abstained"]), (NOT_MEASURED, NOT_MEASURED))

    def test_one_object_on_two_lines_is_duplicated_scope_not_a_second_match(self) -> None:
        quote = self.score([label(1, row="syn-001"), label(2, row="syn-002")],
                           [line("a", "syn-001"), line("b", "syn-001"), line("c", "syn-002")], {"a": 1, "b": 1, "c": 2})
        self.assertEqual((quote["covered_matched"], quote["duplicated_lines"], quote["wrong_matches"]),
                         (measured(2, 2), measured(1, 3), measured(0, 3)))

    def test_a_row_priced_for_nothing_in_the_renders_is_wrong_only_when_all_scope_is_labelled(self) -> None:
        for all_scope, wrong, unjudged in ((True, measured(1, 2), measured(0, 2)), (False, partly(0, 1), measured(1, 2))):
            with self.subTest(all_scope=all_scope):
                quote = self.score([label(1, row="syn-001")], [line("a", "syn-001"), line("b", "syn-009")],
                                   {"a": 1, "b": None}, all_scope=all_scope)
                self.assertEqual((quote["wrong_matches"], quote["unjudged_matches"]), (wrong, unjudged))

    def test_scope_staff_left_out_is_neither_covered_nor_wrong(self) -> None:
        labels = [label(1, row="syn-001"), label(2, row="syn-002", excluded=True)]
        quote = self.score(labels, [line("a", "syn-001"), line("b", "syn-002")], {"a": 1, "b": 2})
        self.assertEqual((quote["covered_matched"], quote["wrong_matches"], quote["excluded_scope_matches"], quote["left_out"]),
                         (measured(1, 1), measured(0, 2), measured(1, 2), measured(0, 1)))
        # The wrong row for left-out scope is still a wrong row.
        quote = self.score(labels, [line("a", "syn-001"), line("b", "syn-003")], {"a": 1, "b": 2})
        self.assertEqual((quote["wrong_matches"], quote["excluded_scope_matches"]), (measured(1, 2), measured(0, 2)))

    def test_quantity_and_unit_agreement(self) -> None:
        quote = self.score(
            [label(1, row="syn-001", quantity=24, unit="m2"), label(2, row="syn-002", quantity=3, unit="nos"),
             label(3, row="syn-003", quantity=5), label(4, row=None, quantity=2, unit="nos"), label(5, row="syn-005", quantity=9),
             label(6, row="syn-006", quantity=3.6)],
            [line("a", "syn-001", 24, "sqm"), line("b", "syn-002", 3, "lot"), line("c", "syn-003", 6, "nos"),
             line("d", None, 2, "pcs"), line("f", "syn-006", 3 * 1.2, "sqm")],
            {"a": 1, "b": 2, "c": 3, "d": 4, "f": 6})
        # 3 nos is not 3 lot; the label with no line has nothing to compare.
        self.assertEqual((quote["quantity_agrees"], quote["unit_agrees"]), (measured(3, 5), measured(2, 3)))

    def test_label_kinds_nobody_made_are_not_measured_never_zero(self) -> None:
        quote = self.score([label(1, row="syn-001"), label(2)], [line("a", "syn-001"), line("b", "syn-002")],
                           {"a": 1, "b": 2}, all_scope=False)
        self.assertEqual(quote["covered_matched"], measured(1, 1))
        for metric in ("abstained", "quantity_agrees", "unit_agrees", "excluded_scope_matches"):
            self.assertEqual(quote[metric], NOT_MEASURED, metric)
        # Label 2 stayed uncertain, so its match is not called right or wrong.
        self.assertEqual((quote["wrong_matches"], quote["unjudged_matches"]), (partly(0, 1), measured(1, 2)))
        self.assertEqual(quote["left_out"], partly(0, 2))
        for figure in ("staff_corrections", "value_difference", "line_value_difference", "ai_cost", "ai_time"):
            values = dict(quote[figure])
            self.assertEqual((values.pop("status"), set(values.values())), ("not_measured", {None}), figure)
        self.assertNotIn('"count": 0', json.dumps(self.report["engines"][0]["abstained"]))

    def test_labels_nobody_looked_up_yet_measure_scope_and_sizes_but_no_match(self) -> None:
        quote = self.score([label(1, row="syn-001", quantity=2, unit="nos"), label(2, row="syn-002")], [line("a", "syn-001", 2)],
                           {"a": 1}, stages=("scope",))
        for metric in ("covered_matched", "missed", "left_out_with_match", "wrong_matches", "uncertain_labels"):
            self.assertEqual(quote[metric], NOT_MEASURED, metric)
        self.assertEqual((quote["quantity_agrees"], quote["left_out"], quote["unjudged_matches"], quote["label_stage"]),
                         (measured(1, 1), measured(1, 2), measured(1, 1), "scope"))


class RowIdScoreTests(ScoreCase):
    """Nobody linked the lines yet: rows are compared as a set, and the report says how little that proves."""

    def test_swapped_rows_look_right_until_a_person_links_the_lines(self) -> None:
        labels = [label(1, row="syn-001"), label(2, row="syn-002")]
        swapped = [line("a", "syn-002"), line("b", "syn-001")]
        quote = self.score(labels, swapped)
        self.assertEqual((quote["alignment"], quote["covered_matched"], quote["wrong_matches"]),
                         ("row_ids", partly(2, 2), partly(0, 2)))
        self.assertIsNone(quote["to_check"])
        for metric in ("left_out", "unpriced_with_match", "abstained", "duplicated_lines"):
            self.assertEqual(quote[metric], NOT_MEASURED, metric)
        quote = self.score(labels, swapped, {"a": 1, "b": 2})
        self.assertEqual((quote["covered_matched"], quote["wrong_matches"]), (measured(0, 2), measured(2, 2)))

    def test_rows_are_matched_as_a_set_with_repeats(self) -> None:
        quote = self.score(
            [label(1, row="syn-001", quantity=2, unit="nos"), label(2, row="syn-001", quantity=3, unit="nos"),
             label(3, row="syn-002", quantity=4, unit="nos"), label(4, row="syn-005", excluded=True)],
            [line("a", "syn-001", 2), line("b", "syn-002", 4), line("c", "syn-002", 4), line("d", "syn-005"), line("e", None)])
        self.assertEqual((quote["covered_matched"], quote["missed"], quote["wrong_matches"], quote["excluded_scope_matches"]),
                         (partly(2, 3), partly(1, 3), partly(1, 4), partly(1, 4)))
        # Rows on both sides more than once cannot be paired, so no size is compared.
        self.assertEqual((quote["quantity_agrees"], quote["unit_agrees"]), (NOT_MEASURED, NOT_MEASURED))

    def test_labels_with_several_valid_rows_share_the_lines_out(self) -> None:
        # Label 1 could take the only line label 2 can have: both still count.
        quote = self.score([label(1, rows=["syn-001", "syn-002"]), label(2, row="syn-001")],
                           [line("a", "syn-001"), line("b", "syn-002")])
        self.assertEqual((quote["covered_matched"], quote["wrong_matches"]), (partly(2, 2), partly(0, 2)))

    def test_a_leftover_row_is_wrong_only_when_the_labels_settle_everything(self) -> None:
        lines = [line("a", "syn-001"), line("b", "syn-009")]
        for name, labels, all_scope in (("some scope is not listed", [label(1, row="syn-001")], False),
                                        ("a label is uncertain", [label(1, row="syn-001"), label(2)], True)):
            with self.subTest(name):
                quote = self.score(labels, lines, all_scope=all_scope)
                self.assertEqual((quote["wrong_matches"], quote["unjudged_matches"]), (NOT_MEASURED, partly(1, 2)))
        quote = self.score([label(1, row="syn-001")], lines)
        self.assertEqual((quote["wrong_matches"], quote["unjudged_matches"]), (partly(1, 2), partly(0, 2)))

    def test_a_row_used_once_on_each_side_compares_sizes(self) -> None:
        quote = self.score([label(1, row="syn-001", quantity=2, unit="nos")], [line("a", "syn-001", 3, "nos")])
        self.assertEqual((quote["quantity_agrees"], quote["unit_agrees"]), (partly(0, 1), partly(1, 1)))


class StaffAndCostTests(ScoreCase):
    def staff_final(self, *lines: dict, same_draft: bool = True, currency: str = "SGD") -> dict:
        return {"same_draft": same_draft, "outcome": outcome(*lines, currency=currency)}

    def test_staff_corrections_are_counted_line_by_line(self) -> None:
        quote = self.score([label(1, row="syn-001")], [
            line("kept", "syn-001"), line("replaced", "syn-002"), line("added", None), line("removed", "syn-003"),
            line("size", "syn-004", 2, "nos"), line("gone", "syn-005"),
        ], staff_final=self.staff_final(
            line("kept", "syn-001"), line("replaced", "syn-012"), line("added", "syn-006"), line("removed", None, status="deferred"),
            line("size", "syn-004", 3, "lot"), line("gone", "syn-005", billable=False), line("new", "syn-007"),
        ))
        self.assertEqual(quote["staff_corrections"], {
            "status": "measured", "quote_lines": 6, "lines_corrected": 5, "row_replaced": 1, "row_added": 1, "row_removed": 1,
            "quantity_changed": 1, "unit_changed": 1, "line_removed": 1, "line_added": 1})
        self.assertIn("not proof", self.report["how_to_read"]["staff_corrections"])

    def test_a_final_quote_from_another_draft_measures_value_but_no_corrections(self) -> None:
        # 120 against 100: the engine's lines are not staff's lines, but the totals compare.
        quote = self.score([label(1, row="syn-001")], [line("a", "syn-001", 12, billable=False)],
                           staff_final=self.staff_final(line("z", "syn-001", 10), same_draft=False))
        self.assertEqual(quote["staff_corrections"]["status"], "not_measured")
        self.assertEqual(quote["value_difference"], {"status": "measured", "pct": 20.0})
        # Nobody said which staff line is which engine line.
        self.assertEqual(quote["line_value_difference"], {"status": "not_measured", "pct": None})

    def test_line_differences_do_not_cancel_the_way_totals_do(self) -> None:
        # Engine 150 + 50 against staff's 100 + 100: the totals agree, the lines are 100 apart on 200.
        labels = [label(1, row="syn-001"), label(2, row="syn-002"), label(3, row="syn-003")]
        lines = [line("a", "syn-001", 15), line("b", "syn-002", 5)]
        expected = {"value_difference": {"status": "measured", "pct": 0.0},
                    "line_value_difference": {"status": "measured", "pct": 50.0}}
        quote = self.score(labels, lines, staff_final=self.staff_final(line("a", "syn-001", 10), line("b", "syn-002", 10)))
        self.assertEqual({key: quote[key] for key in expected}, expected)
        # Another draft's lines pair by the label both were linked to, however the lines were split.
        quote = self.score(labels, lines, {"a": 1, "b": 2}, staff_links={"x": 2, "y": 1, "z": 1}, staff_final=self.staff_final(
            line("x", "syn-002", 10), line("y", "syn-001", 4), line("z", "syn-001", 6), same_draft=False))
        self.assertEqual({key: quote[key] for key in expected}, expected)
        self.assertEqual(self.report["engines"][0]["line_value_difference"], {"status": "measured", "quotes": 1, "mean_pct": 50.0})

    def test_a_line_only_one_side_has_counts_in_full(self) -> None:
        # Both have 100. The engine adds 20 for nothing in the renders; staff have 50 it left out and 50 of their own.
        quote = self.score([label(1, row="syn-001"), label(2, row="syn-002")], [line("a", "syn-001", 10), line("b", "syn-009", 2)],
                           {"a": 1, "b": None}, staff_links={"x": 1, "y": 2, "z": None}, staff_final=self.staff_final(
                               line("x", "syn-001", 10), line("y", "syn-002", 5), line("z", "syn-008", 5), same_draft=False))
        self.assertEqual((quote["value_difference"]["pct"], quote["line_value_difference"]["pct"]), (-40.0, 60.0))

    def test_value_difference_needs_two_comparable_values(self) -> None:
        final = line("a", "syn-001", 10)
        cases = {
            "a final line with no price": ([line("a", "syn-001")], self.staff_final(final, line("b", None))),
            "another currency": ([line("a", "syn-001")], self.staff_final(final, currency="USD")),
            "an engine that priced nothing": ([line("a", None)], self.staff_final(final)),
            "a final worth nothing": ([line("a", "syn-001")], self.staff_final(line("a", "syn-001", price=0.0))),
        }
        for name, (lines, staff_final) in cases.items():
            with self.subTest(name):
                quote = self.score([label(1, row="syn-001")], lines, staff_final=staff_final)
                self.assertEqual(quote["value_difference"], {"status": "not_measured", "pct": None})
                self.assertEqual(quote["line_value_difference"], {"status": "not_measured", "pct": None})

    def test_cost_and_time_total_only_the_quotes_that_carry_them(self) -> None:
        jobs = [job(label(1, row="syn-001"), job_id=f"job-{number:02d}") for number in range(1, 4)]
        results = [result(line("a", "syn-001"), job_id="job-01", ai={"cost_usd": 0.25, "seconds": 40}),
                   result(line("a", "syn-001"), job_id="job-02", ai={"cost_usd": 0.5, "seconds": 90.5}),
                   result(line("a", "syn-001"), job_id="job-03", ai={"seconds": 10})]
        code, report, printed = self.run_score(jobs, results)
        self.assertEqual(code, 0, printed)
        engine = report["engines"][0]
        self.assertEqual(engine["ai_cost"], {"status": "partly_measured", "quotes": 2, "usd_total": 0.75, "usd_mean": 0.375})
        self.assertEqual(engine["ai_time"], {"status": "measured", "quotes": 3, "seconds_mean": 46.833, "seconds_p95": 90.5})
        self.assertEqual(report["quotes"][2]["ai_cost"], {"status": "not_measured", "usd": None})
        # The p95 of three times is the slowest, so each job's own time is printed and reported.
        for said in ("job-01: one_stage 40 s", "job-02: one_stage 90.5 s", "job-03: one_stage 10 s", "read the paired runs"):
            self.assertIn(said, printed)
        self.assertEqual(report["paired_runs"][2], {"job_id": "job-03", "runs": [
            {"engine": "one_stage", "draft": "drafted", "usd": None, "seconds": 10}]})


class EngineTotalTests(ScoreCase):
    def test_a_failed_or_missing_job_counts_against_the_engine_and_is_shown(self) -> None:
        numbers = ("job-01", "job-02", "job-03")
        jobs = [job(label(1, row="syn-001"), label(2, row=None), job_id=job_id) for job_id in numbers]
        drafted, linked = [line("a", "syn-001"), line("b", None)], {"a": 1, "b": 2}
        results = [*(result(*drafted, job_id=job_id, ai={"seconds": 30 + index}) for index, job_id in enumerate(numbers)),
                   result(*drafted, job_id="job-01", engine="two_stage"),
                   {**result(job_id="job-02", engine="two_stage", ai={"cost_usd": 0.1, "seconds": 300}), "outcome": None}]
        code, report, printed = self.run_score(jobs, results, [
            *((job_id, "one_stage", linked) for job_id in numbers), ("job-01", "two_stage", linked)])
        self.assertEqual(code, 0, printed)
        one, two = report["engines"]
        self.assertEqual([(entry["engine"], entry["quotes"], entry["drafted"], entry["failed"], entry["missing"]) for entry in (one, two)],
                         [("one_stage", 3, 3, 0, 0), ("two_stage", 3, 1, 1, 1)])
        expected = {"covered_matched": measured(1, 3), "left_out_with_match": measured(2, 3), "left_out": measured(4, 6),
                    "abstained": measured(1, 3), "wrong_matches": measured(0, 1)}
        self.assertEqual({key: two[key] for key in expected}, {key: {**value, "quotes": 3} for key, value in expected.items()})
        self.assertEqual(one["covered_matched"], {**measured(3, 3), "quotes": 3})
        self.assertEqual([(quote["draft"], quote["alignment"], quote["reference_digest"]) for quote in report["quotes"][3:]],
                         [("drafted", "links", DIGEST), ("failed", "no_quote", DIGEST), ("missing", "no_quote", None)])
        self.assertEqual([run["draft"] for entry in report["paired_runs"] for run in entry["runs"] if run["engine"] == "two_stage"],
                         ["drafted", "failed", "missing"])
        for said in ("two_stage: 3 jobs, 1 failed, 1 missing", "job-01: one_stage 30 s; two_stage time not measured",
                     "job-02: one_stage 31 s; two_stage failed", "job-03: one_stage 32 s; two_stage missing"):
            self.assertIn(said, printed)

    def test_a_total_over_only_some_of_the_jobs_says_so(self) -> None:
        jobs = [job(label(1, row="syn-001")), job(label(1, row=None), job_id="job-02")]
        code, report, printed = self.run_score(jobs, [result(line("a", "syn-001")), result(line("a", None), job_id="job-02")], [
            ("job-01", "one_stage", {"a": 1}), ("job-02", "one_stage", {"a": 1})])
        self.assertEqual(code, 0, printed)
        engine = report["engines"][0]
        self.assertEqual((engine["covered_matched"], engine["abstained"], engine["left_out"]),
                         ({**partly(1, 1), "quotes": 1}, {**partly(1, 1), "quotes": 1}, {**measured(0, 2), "quotes": 2}))

    def test_a_quote_nobody_labelled_still_reports_staff_and_cost(self) -> None:
        code, report, printed = self.run_score([], [result(line("a", "syn-001"), ai={"cost_usd": 1, "seconds": 2})])
        self.assertEqual(code, 0, printed)
        quote = report["quotes"][0]
        self.assertEqual((quote["alignment"], quote["label_stage"], quote["wrong_matches"]), ("no_labels", None, NOT_MEASURED))
        self.assertEqual(quote["ai_cost"], {"status": "measured", "usd": 1})

    def test_a_share_is_never_rounded_up_to_a_target(self) -> None:
        # 949 of 999 is 94.99 per cent: below 95.
        self.assertEqual(score.Metric.measured(949, 999).as_report()["pct"], 94.9)
        self.assertEqual(score.Metric.measured(19, 20).as_report()["pct"], 95.0)


class LabelStageTests(ScoreCase):
    """Objects are listed before anyone opens the reference, looked up, then reconciled with staff's quote."""

    def test_the_report_names_every_stage_and_counts_what_reconciling_changed(self) -> None:
        before = [job(label(1, row="syn-001"), label(2, row=None), label(3, row="syn-003"))]
        after = [job(label(1, row="syn-001"), label(2, row="syn-002"), label(3, row="syn-003", excluded=True), label(4, row="syn-004"))]
        code, report, printed = self.run_score([], [result(line("a", "syn-001"))], files=[
            stage_file("scope", before), stage_file("mapped", before), stage_file("confirmed", after)])
        self.assertEqual(code, 0, printed)
        self.assertEqual(report["label_files"], [
            {"stage": stage, "digest": digest_of(self.dir / f"labels-{index}.json")} for index, stage in enumerate(score.STAGES)])
        self.assertEqual((report["reconciled"], report["owner_confirmed_jobs"], report["quotes"][0]["owner_confirmed"]),
                         ({"labels_added": 1, "labels_changed": 2}, 1, True))
        self.assertEqual(report["quotes"][0]["covered_matched"], partly(1, 3))

    def test_labels_before_reconciling_say_so(self) -> None:
        quote = self.score([label(1, row="syn-001", quantity=2, unit="nos")], [line("a", "syn-001", 2)], stages=("scope", "mapped"))
        self.assertEqual((self.report["reconciled"], self.report["owner_confirmed_jobs"], quote["label_stage"], quote["owner_confirmed"]),
                         (None, 0, "mapped", False))
        # The sizes come from the first file, the row from the second.
        self.assertEqual((quote["covered_matched"], quote["quantity_agrees"]), (partly(1, 1), partly(1, 1)))

    def test_staff_final_labels_alone_never_claim_all_scope(self) -> None:
        quote = self.score([label(1, row="syn-001")], [line("a", "syn-001"), line("b", "syn-009")], {"a": 1, "b": None},
                           stages=("confirmed",))
        self.assertEqual((quote["left_out"], quote["wrong_matches"], quote["unjudged_matches"]),
                         (partly(0, 1), partly(0, 1), measured(1, 2)))

    def test_a_stage_that_could_hide_a_change_is_refused(self) -> None:
        one, two = label(1, row="syn-001"), label(2, row="syn-002")
        scope, mapped, confirmed = (stage_file(stage, [job(one, two)]) for stage in score.STAGES)
        row_in_scope = stage_file("scope", [job({**one, "size": {**one["size"], "rows": ["syn-001"]}})])
        cases = [
            ("stages out of order", "labels must be given in the order", [mapped, scope]),
            ("the scope stage left out", "labels must be given in the order", [mapped, confirmed]),
            ("the mapped stage left out", "labels must be given in the order", [scope, confirmed]),
            ("no such stage", "labels name no known stage", [{**scope, "stage": f"final-{CANARY}"}]),
            ("another scope file", "mapped labels.previous_digest", [scope, {**mapped, "previous_digest": NO_DIGEST}]),
            ("a first file with one before it", "scope labels.previous_digest", [{**scope, "previous_digest": NO_DIGEST}]),
            ("a row in the scope stage", "scope labels.jobs[0].labels[0]", [row_in_scope]),
            ("an object nobody mapped", "mapped labels.jobs[0].labels must map exactly", [scope, stage_file("mapped", [job(one)])]),
            ("an object added while mapping", "mapped labels.jobs[0].labels must map exactly",
             [scope, stage_file("mapped", [job(one, two, label(3, row=None))])]),
            ("an object dropped while reconciling", "confirmed labels.jobs[0].labels drops an object",
             [scope, mapped, stage_file("confirmed", [job(one)])]),
            ("a job dropped while mapping", "mapped labels.jobs must be the jobs", [scope, stage_file("mapped", [])]),
            ("a job added while reconciling", "confirmed labels.jobs must be the jobs",
             [scope, mapped, stage_file("confirmed", [job(one, two), job(one, job_id="job-02")])]),
        ]
        for name, reason, files in cases:
            with self.subTest(name):
                self.assert_refused(reason, [], [result(line("a", "syn-001"))], files=files)

    def test_a_mapping_must_fit_its_rows(self) -> None:
        for mapping, rows in (("direct", []), ("direct", ["syn-001", "syn-002"]), ("alternatives", ["syn-001"]),
                              ("derivation_only", []), ("no_row", ["syn-001"])):
            with self.subTest(mapping=mapping, rows=rows):
                self.assert_refused("mapped labels.jobs[0].labels[0].rows does not fit its mapping", [
                    job({**label(1), "mapping": {"mapping": mapping, "rows": rows}})], [result()], stages=("scope", "mapped"))


class RefusalTests(ScoreCase):
    def test_bad_input_is_refused_with_its_place_and_nothing_is_written(self) -> None:
        good = job(label(1, row="syn-001"))
        quote = result(line("a", "syn-001"))
        linked = [("job-01", "one_stage", {"a": 1})]
        final = {"same_draft": False, "outcome": outcome(line("z", "syn-001"))}
        cases = [
            ("a label row outside the reference", "mapped labels.jobs[0].labels[0].rows",
             [job(label(1, row=f"syn-999-{CANARY}"))], [quote], None),
            ("a quote row outside the reference", "results.results[0].outcome.matched[0].price_ref_id",
             [good], [result(line("a", f"made-up-{CANARY}"))], None),
            ("labels and quote on different references", "results.results[0].reference_digest",
             [good], [{**quote, "reference_digest": NO_DIGEST}], None),
            ("a job id that could hold a name", "scope labels.jobs[0].job_id", [{**good, "job_id": "acme-expo"}], [quote], None),
            ("a zero label quantity", "scope labels.jobs[0].labels[0].quantity",
             [job(label(1, row="syn-001", quantity=0))], [quote], None),
            ("a result that does not say its draft failed", "results.results[0]",
             [good], [{key: value for key, value in quote.items() if key != "outcome"}], None),
            ("one label twice", "scope labels.jobs[0].labels[1].label_id",
             [job(label(1, row="syn-001"), label(1, row="syn-002"))], [quote], None),
            ("one job twice", "scope labels.jobs[1].job_id", [good, good], [quote], None),
            ("one quote twice", "results.results[1]", [good], [quote, quote], None),
            ("one line twice", "results.results[0].outcome.matched[1].line_id",
             [good], [result(line("a", "syn-001"), line("a", "syn-001"))], None),
            ("a quote line nobody linked", "links.quotes[0].lines", [good], [result(line("a", "syn-001"), line("b", None))], linked),
            ("a link to no such line", "links.quotes[0].lines[1].line_id", [good], [quote], [("job-01", "one_stage", {"a": 1, "q": 1})]),
            ("a link to no such label", "links.quotes[0].lines[0].label_id", [good], [quote], [("job-01", "one_stage", {"a": 7})]),
            ("a link to no such quote", "links.quotes[0]", [good], [quote], [("job-01", "two_stage", {"a": 1})]),
            ("a link to a failed draft", "links.quotes[0]", [good], [{**quote, "outcome": None}], linked),
            ("staff lines with no staff quote", "links.quotes[0].staff_lines",
             [good], [quote], [("job-01", "one_stage", {"a": 1}, {"z": 1})]),
            ("a staff line nobody linked", "links.quotes[0].staff_lines",
             [good], [{**quote, "staff_final": final}], [("job-01", "one_stage", {"a": 1}, {})]),
        ]
        for name, place, jobs, results, links in cases:
            with self.subTest(name):
                self.assert_refused(place, jobs, results, links)
        with self.subTest("a reference nobody gave"):
            scope, mapped = (stage_file(stage, [good]) for stage in ("scope", "mapped"))
            mapped["jobs"][0]["reference_digest"] = NO_DIGEST
            self.assert_refused("mapped labels.jobs[0].reference_digest", [], [quote], files=[scope, mapped])

    def test_no_report_shape_can_hold_free_text(self) -> None:
        def leaves(shape: object) -> set[str]:
            if isinstance(shape, dict):
                return set().union(*map(leaves, shape.values()))
            if isinstance(shape, (list, tuple)):
                return set() if shape[0] in ("const", "enum") else leaves(shape[-1])
            return {shape.rstrip("?")}

        numbers = {"count", "bool", "pct", "number", "amount"}
        self.assertLessEqual(leaves(score.REPORT.shape), numbers | {"job", "label", "digest", "stamp"})
        self.assertLessEqual(leaves(measure.REPORT.shape), numbers | set(measure.LEAF_PATTERNS))

    def test_links_count_only_for_the_labels_and_quotes_they_were_made_for(self) -> None:
        # Labels changed after someone saw the AI's answer prove nothing about it.
        for name in ("labels_digest", "results_digest"):
            with self.subTest(name):
                self.assert_refused(f"links.{name}", [job(label(1, row="syn-001"))], [result(line("a", "syn-001"))],
                                    [("job-01", "one_stage", {"a": 1})], digests={name: NO_DIGEST})

    def test_an_existing_report_is_never_overwritten(self) -> None:
        self.out.write_text("{}", encoding="utf-8")
        code, report, printed = self.run_score([job(label(1, row="syn-001"))], [result(line("a", "syn-001"))])
        self.assertEqual((code, report), (2, {}), printed)

    def test_an_unreadable_file_prints_no_content(self) -> None:
        broken = self.dir / "broken.json"
        broken.write_text(f'{{"{CANARY}', encoding="utf-8")
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            code = score.main(["--labels", str(broken), "--results", str(broken), "--reference", str(REFERENCE_FILE),
                               "--out", str(self.out)])
        self.assertEqual((code, self.out.exists()), (2, False))
        self.assertNotIn(CANARY, printed.getvalue())


class GoldenSetTest(ScoreCase):
    """The synthetic golden set, through the real draft path with a mocked provider, scored end to end."""

    answer = containment.PricingIdContainmentTest.answer

    def setUp(self) -> None:
        super().setUp()
        # The containment test's patches, with the golden reference in place of its own two rows.
        with existing.mock.patch.object(containment, "REFERENCE_ROWS", REFERENCE["items"]):
            containment.PricingIdContainmentTest.setUp(self)

    def draft_outcome(self, golden: dict, engine: str) -> dict:
        basis, rows = {}, []
        for entry in golden["engines"][engine]:
            row = ROWS.get(entry["row"])
            title = row["section"] if row else "Synthetic furniture"
            text = f"[ {row['description']} ] - {entry['text']}" if row else entry["text"]
            basis.setdefault(title, []).append(containment.basis_line(
                entry["line_id"], text, entry["quantity"], entry["unit"], entry["row"] or ""))
            rows.append({**containment.provider_row(entry["line_id"], text, entry["quantity"], entry["unit"], entry["row"] or ""),
                         "section": title})
        self.reply = {"project": {"booth_width": 6, "booth_depth": 6}, "line_items": rows, "quote_basis_sections": [
            {"id": title.lower().replace(" ", "-"), "title": title, "lines": lines} for title, lines in basis.items()]}
        payload = containment.PricingIdContainmentTest.payload(self)
        draft = webapp.draft_quote_basis(payload)
        self.assertEqual(draft["status"], "drafted")
        digests = {row["pricing_authority"].get("catalog_digest") for row in draft["line_items"]} - {None, ""}
        self.assertEqual(digests, {DIGEST}, "the scorer reads the same reference digest the draft recorded")
        return webapp.draft_quote_outcome(draft, frozenset(ROWS))

    def test_the_golden_set_scores_exactly(self) -> None:
        def found(entry: dict) -> dict:
            return {"size": {key: entry[key] for key in ("label_id", "seen_as", "quantity", "unit") if key in entry},
                    "mapping": {"mapping": entry["mapping"], "rows": entry["rows"]}, "excluded": entry.get("excluded", False)}

        jobs = [job(*map(found, golden["labels"]), job_id=golden["job_id"]) for golden in GOLDEN_JOBS]
        labels = self.label_files([stage_file(stage, jobs) for stage in score.STAGES])
        results = self.write("results.json", {"schema": score.RESULTS_SCHEMA, "results": [
            {"job_id": golden["job_id"], "engine": engine, "reference_digest": DIGEST, "outcome": self.draft_outcome(golden, engine)}
            for golden in GOLDEN_JOBS for engine in golden["engines"]]})
        links = self.write("links.json", {
            "schema": score.LINKS_SCHEMA, "labels_digest": digest_of(labels[-1]), "results_digest": digest_of(results),
            "quotes": [{"job_id": golden["job_id"], "engine": engine, "lines": [
                {"line_id": entry["line_id"], "label_id": entry["label"]} for entry in lines]}
                for golden in GOLDEN_JOBS for engine, lines in golden["engines"].items()]})
        with contextlib.redirect_stdout(io.StringIO()):
            code = score.main(["--labels", *map(str, labels), "--results", str(results), "--links", str(links),
                               "--reference", str(REFERENCE_FILE), "--out", str(self.out)])
        self.assertEqual(code, 0)
        text = self.out.read_text(encoding="utf-8")
        report = json.loads(text)
        engines = {entry["engine"]: entry for entry in report["engines"]}
        expected = {
            "one_stage": {"covered_matched": (3, 6), "missed": (3, 6), "left_out_with_match": (1, 6), "unpriced_with_match": (1, 6),
                          "wrong_matches": (4, 9), "unjudged_matches": (0, 9), "excluded_scope_matches": (1, 6), "abstained": (1, 2),
                          "derivation_unpriced": (0, 1), "uncertain_labels": (0, 10), "left_out": (1, 9), "duplicated_lines": (1, 11),
                          "quantity_agrees": (5, 6), "unit_agrees": (6, 6)},
            "two_stage": {"covered_matched": (6, 6), "missed": (0, 6), "left_out_with_match": (0, 6), "unpriced_with_match": (0, 6),
                          "wrong_matches": (0, 6), "unjudged_matches": (0, 6), "excluded_scope_matches": (0, 1), "abstained": (2, 2),
                          "derivation_unpriced": (1, 1), "uncertain_labels": (0, 10), "left_out": (0, 9), "duplicated_lines": (0, 9),
                          "quantity_agrees": (6, 6), "unit_agrees": (6, 6)},
        }
        self.assertEqual([set(metrics) for metrics in expected.values()], [set(score.METRICS)] * 2)
        for engine, metrics in expected.items():
            for metric, (count, of) in metrics.items():
                with self.subTest(engine=engine, metric=metric):
                    self.assertEqual((engines[engine][metric]["count"], engines[engine][metric]["of"]), (count, of))
        for word in ("synthetic", "counter", "sculpture", "plinth", "syn-", "wall"):
            self.assertNotIn(word, text)

    def test_the_golden_reference_exercises_what_the_plan_names(self) -> None:
        self.assertEqual(len(ROWS), 250)
        used = {entry["row"] for golden in GOLDEN_JOBS for lines in golden["engines"].values() for entry in lines if entry["row"]}
        self.assertTrue(any(list(ROWS).index(row) >= 180 for row in used), "a row past the first 180")
        self.assertEqual(ROWS["syn-031"]["description"].split()[:3], ROWS["syn-032"]["description"].split()[:3])

    def test_the_word_search_keeps_every_row_the_engine_would_let_pass(self) -> None:
        # The measurement's search of unpriced lines must not be stricter than the engine itself.
        reference = measure.Reference(REFERENCE)
        for text in ("white wall", "tall acrylic display beside the lounge area", "leather chair for meeting corner", "bespoke sculpture"):
            words = quote_engine.catalog_inference_tokens(text)
            passed = {number for number, item in enumerate(reference.items, start=1)
                      if words & measure.item_tokens(item) and not quote_engine.catalog_line_contradicts_item(text, item)}
            with self.subTest(text):
                self.assertLessEqual(passed, set(reference.plausible_rows(text)))


if __name__ == "__main__":
    unittest.main()
