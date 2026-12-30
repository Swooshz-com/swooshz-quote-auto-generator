"""Tests for scripts/score_quote_engine.py: offline, synthetic labels and quotes, no paid AI.

The golden set in tests/fixtures/golden_synthetic/ runs through the app's real draft path with a mocked
provider, its outcomes are scored against the labels, and every count is checked. The other tests build
small quotes by hand. A canary stands in every text a person or an engine could have typed.
"""

from __future__ import annotations

import collections
import contextlib
import hashlib
import io
import itertools
import json
import math
import random
import tempfile
import time
import unittest
from collections.abc import Callable, Collection, Iterator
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
                  files: list[dict] | None = None, digests: dict | None = None,
                  posted: str | None = None, only_these: tuple = ()) -> tuple[int, dict | None, str]:
        """(exit code, report, everything printed). `links` holds (job, engine, lines[, staff lines]), where the
        lines map each short line id to a label number, a tuple of them (like objects on one line) or None.
        `files` replaces the label files made from `jobs`; `posted` is the label digest posted before the run; `only_these` names lines
        a person says are for nothing else."""
        def label_id(number: int | tuple | None) -> str | list | None:
            return [f"label-{one}" for one in number] if isinstance(number, tuple) else f"label-{number}" if number else None

        def linked(lines: dict) -> list[dict]:
            return [{"line_id": f"{line_id}-{CANARY}", "label_id": label_id(number), **({"only_these": True} if line_id in only_these else {})}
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
        if posted is not None:
            argv += ["--posted-digest", posted]
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            code = score.main(argv, now=datetime(2026, 12, 16, tzinfo=timezone.utc))
        report = json.loads(self.out.read_text(encoding="utf-8")) if self.out.exists() else None
        for text in (printed.getvalue(), json.dumps(report)):
            self.assertNotIn(CANARY, text)
        return code, report, printed.getvalue()

    def score(self, labels: list[dict], lines: list[dict], links: dict | None = None, *, all_scope: bool = True,
              stages: tuple = score.STAGES, staff_links: dict | None = None, only_these: tuple = (), **extra: object) -> dict:
        """The one job's score."""
        code, report, printed = self.run_score(
            [job(*labels, all_scope=all_scope)], [result(*lines, **extra)],
            None if links is None else [("job-01", "one_stage", links, *([staff_links] if staff_links else []))], stages=stages,
            only_these=only_these)
        self.assertEqual(code, 0, printed)
        self.out.unlink()
        self.report, self.printed = report, printed
        return report["quotes"][0]

    def run_fresh(self, *args: object, **kwargs: object) -> tuple[int, dict | None, str]:
        """Another run in the same test: a report is never written over."""
        self.out.unlink()
        return self.run_score(*args, **kwargs)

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
        quote = self.score([label(1, row="syn-001", quantity=1, unit="nos"), label(2, row="syn-002", quantity=1, unit="nos")],
                           [line("a", "syn-001"), line("b", "syn-001"), line("c", "syn-002")], {"a": 1, "b": 1, "c": 2})
        self.assertEqual((quote["covered_matched"], quote["duplicated_lines"], quote["wrong_matches"]),
                         (measured(2, 2), measured(1, 3), measured(0, 3)))
        # The object is charged twice, so the quantity quoted for it is wrong too.
        self.assertEqual(quote["quantity_agrees"], measured(1, 2))
        self.assertEqual(quote["to_check"], [{"result": "duplicated_line", "label_id": "label-1", "line_number": 2},
                                             {"result": "wrong_size", "label_id": "label-1", "line_number": 1}])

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
        # 3 nos is not 3 lot, and the label with no line did not get its 9. Three labels name no unit, so they are not judged by it.
        self.assertEqual((quote["quantity_agrees"], quote["unit_agrees"]), (measured(3, 6), measured(2, 3)))
        self.assertEqual([entry for entry in quote["to_check"] if entry["result"] == "wrong_size"], [
            {"result": "wrong_size", "label_id": "label-2", "line_number": 2},
            {"result": "wrong_size", "label_id": "label-3", "line_number": 3}])

    def test_label_kinds_nobody_made_are_not_measured_never_zero(self) -> None:
        quote = self.score([label(1, row="syn-001"), label(2)], [line("a", "syn-001"), line("b", "syn-002")],
                           {"a": 1, "b": 2}, all_scope=False)
        self.assertEqual(quote["covered_matched"], partly(1, 1))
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

    def test_an_undecided_label_leaves_coverage_partly_measured(self) -> None:
        # One label is settled and right; three may well have a row, and nobody could say (PR 565 G2 M1).
        quote = self.score([label(1, row="syn-001"), label(2), label(3), label(4)],
                           [line("a", "syn-001"), line("b", None), line("c", None), line("d", None)],
                           {"a": 1, "b": 2, "c": 3, "d": 4})
        self.assertEqual([quote[key] for key in ("covered_matched", "missed", "left_out_with_match", "unpriced_with_match")],
                         [partly(1, 1), partly(0, 1), partly(0, 1), partly(0, 1)])
        self.assertIn("covered lines matched 1 of 1 (partly measured)", self.printed)
        self.assertIn("labels not settled 3 of 4", self.printed)
        # Any of them could turn out to have no row, or one to work out from, as well.
        quote = self.score([label(1, row=None), label(2, derived_from=["syn-002"]), label(3)],
                           [line("a", None), line("b", None)], {"a": 1, "b": 2})
        self.assertEqual((quote["abstained"], quote["derivation_unpriced"]), (partly(1, 1), partly(1, 1)))

    def test_figures_are_partly_measured_while_some_scope_is_not_listed(self) -> None:
        labels, lines = [label(1, row="syn-001", quantity=1, unit="nos")], [line("a", "syn-001")]
        figures = ("covered_matched", "missed", "left_out_with_match", "unpriced_with_match", "left_out", "quantity_agrees", "unit_agrees")
        for name, options, status in (("staff-final labels alone", {"stages": ("confirmed",)}, "partly_measured"),
                                      ("not all scope listed", {"all_scope": False}, "partly_measured"),
                                      ("everything settled", {}, "measured")):
            with self.subTest(name):
                quote = self.score(labels, lines, {"a": 1}, **options)
                self.assertEqual({key: quote[key]["status"] for key in figures}, dict.fromkeys(figures, status))

    def test_a_unit_reads_the_same_in_any_letter_case(self) -> None:
        # 24 SQM against 24 sqm and against 99 sqm was a tie at 0 of 1 (PR 565 G2 M6).
        for unit in ("sqm", "SQM", "Sqm", "SQM.", "M2", "Sq M"):
            for quantity, agrees in ((24, 1), (99, 0)):
                with self.subTest(unit=unit, quantity=quantity):
                    quote = self.score([label(1, row="syn-001", quantity=24, unit=unit)],
                                       [line("a", "syn-001", quantity, "sqm")], {"a": 1})
                    self.assertEqual((quote["quantity_agrees"], quote["unit_agrees"]), (measured(agrees, 1), measured(1, 1)))
        # The quote's unit too, and a unit the app has no other spelling for.
        quote = self.score([label(1, row="syn-001", quantity=2, unit="each")], [line("a", "syn-001", 2, "EACH")], {"a": 1})
        self.assertEqual(quote["quantity_agrees"], measured(1, 1))

    def test_every_spelling_of_a_unit_tells_a_right_size_from_a_wrong_one(self) -> None:
        # A label of 24 `sq. m` scored 0 of 1 for a right engine and for one with 99 (PR 565 G2 L12).
        for quoted, spellings in (("sqm", ("sq. m", "sq. m.", "SQ. M", "sq metre", "Sq Meters", "square metre", "m\u00b2")),
                                  ("nos", ("each", "ea", "Ea.", "pcs", "no.")),
                                  ("m run", ("m", "M", "metre", "metres", "mtr", "lm", "m. length", "linear metre"))):
            for unit in spellings:
                with self.subTest(unit):
                    found = [self.score([label(1, row="syn-001", quantity=24, unit=unit)], [line("a", "syn-001", quantity, quoted)], {"a": 1})
                             for quantity in (24, 99)]
                    self.assertEqual([(quote["quantity_agrees"], quote["unit_agrees"]) for quote in found],
                                     [(measured(1, 1), measured(1, 1)), (measured(0, 1), measured(1, 1))])
        # Units that count something else stay apart.
        for unit in ("lot", "sets", "sqft", "mm", "m2", "nos", "day"):
            quote = self.score([label(1, row="syn-001", quantity=24, unit=unit)], [line("a", "syn-001", 24, "m run")], {"a": 1})
            self.assertEqual(quote["unit_agrees"], measured(0, 1), unit)

    def test_lines_an_engine_made_up_are_counted_without_a_price_too(self) -> None:
        # Thirty made-up lines left unpriced showed nowhere but in the number of lines (PR 565 G2 L6).
        labels = [label(1, row="syn-001")]
        lines = [line("a", "syn-001"), line("made-up", None), line("priced", "syn-009"), line("note", None, None, "", billable=False)]
        links = {"a": 1, "made-up": None, "priced": None, "note": None}
        quote = self.score(labels, lines, links)
        # The priced one is a wrong match already, and a note is no line of the quote.
        self.assertEqual((quote["invented_unpriced"], quote["wrong_matches"]), (measured(1, 3), measured(1, 2)))
        self.assertIn({"result": "invented_line", "label_id": None, "line_number": 3}, quote["to_check"])
        self.assertIn("invented lines left unpriced 1 of 3", self.printed)
        # The renders may hold an object nobody listed.
        self.assertEqual(self.score(labels, lines, links, all_scope=False)["invented_unpriced"], partly(1, 3))
        self.assertEqual(self.score(labels, lines)["invented_unpriced"], NOT_MEASURED)

    def test_duplicates_are_partial_while_a_line_is_for_an_object_nobody_listed(self) -> None:
        lines, links = [line("a", "syn-001"), line("b", "syn-009")], {"a": 1, "b": None}
        for all_scope, expected in ((True, measured(0, 2)), (False, partly(0, 2))):
            self.assertEqual(self.score([label(1, row="syn-001")], lines, links, all_scope=all_scope)["duplicated_lines"], expected)

    def test_a_unit_agrees_only_when_every_line_of_the_object_has_it(self) -> None:
        quote = self.score([label(1, row="syn-001", quantity=2, unit="nos")], [line("a", "syn-001"), line("b", "syn-001", 1, "lot")], {"a": 1, "b": 1})
        self.assertEqual((quote["unit_agrees"], quote["quantity_agrees"]), (measured(0, 1), measured(0, 1)))

    def test_scope_an_engine_leaves_out_does_not_lift_its_size_score(self) -> None:
        # 9 of 10 sizes right read worse than 5 right with 5 objects left out (PR 565 G2 L3).
        labels = [label(number, row=None, quantity=number, unit="nos") for number in range(1, 11)]
        links = {str(number): number for number in range(1, 11)}
        every = self.score(labels, [line(key, None, number if number < 10 else 99) for key, number in links.items()], links)
        half = self.score(labels, [line(key, None, number) for key, number in links.items() if number < 6],
                          {key: number for key, number in links.items() if number < 6})
        self.assertEqual((every["quantity_agrees"], half["quantity_agrees"]), (measured(9, 10), measured(5, 10)))
        self.assertEqual((every["unit_agrees"], half["unit_agrees"]), (measured(10, 10), measured(5, 10)))

    def test_a_row_with_no_price_is_not_counted_as_priced(self) -> None:
        # The right row with no size cannot be priced (PR 565 G2 L7).
        quote = self.score([label(1, row="syn-001"), label(2, row="syn-002")],
                           [line("a", "syn-001", None, "", status="unresolved"), line("b", "syn-002")], {"a": 1, "b": 2})
        self.assertEqual((quote["quote_lines"], quote["priced_from_reference"]), (2, 1))


class LikeObjectTests(ScoreCase):
    """The owner accepts two like objects as two rows or as one row of 2 (INT-SQAG-202612040008), so both
    forms score the same however the person labelled the objects."""

    def pair(self, **second: object) -> list[dict]:
        return [label(1, row="syn-001", quantity=1, unit="nos"), label(2, quantity=1, unit="nos", **{"row": "syn-001", **second})]

    def each_form(self, labels: list[dict], forms: dict[str, tuple[list[dict], dict | None]], expected: dict) -> None:
        for name, (lines, links) in forms.items():
            with self.subTest(name):
                quote = self.score(labels, lines, links)
                self.assertEqual({key: quote[key] for key in expected}, expected)

    def test_one_row_of_two_and_two_rows_score_the_same(self) -> None:
        one, two = [line("a", "syn-001", 2)], [line("a", "syn-001"), line("b", "syn-001")]
        for labels, forms in (
            (self.pair(), {"one row": (one, {"a": (1, 2)}), "two rows, a label each": (two, {"a": 1, "b": 2}),
                           "two rows, both labels on each": (two, {"a": (1, 2), "b": (1, 2)})}),
            ([label(1, row="syn-001", quantity=2, unit="nos")],
             {"one row": (one, {"a": 1}), "two rows": (two, {"a": 1, "b": 1})}),
        ):
            count = len(labels)
            for name, (lines, links) in forms.items():
                with self.subTest(name, labels=count):
                    quote = self.score(labels, lines, links)
                    self.assertEqual([quote[key] for key in ("covered_matched", "quantity_agrees", "unit_agrees")],
                                     [measured(count, count)] * 3)
                    self.assertEqual([quote[key] for key in ("missed", "left_out", "left_out_with_match", "unpriced_with_match")],
                                     [measured(0, count)] * 4)
                    self.assertEqual((quote["duplicated_lines"], quote["wrong_matches"], quote["to_check"]),
                                     (measured(0, len(lines)), measured(0, len(lines)), []))

    def test_like_objects_cannot_turn_the_replacement_gate_round(self) -> None:
        # Five objects, three alike: one engine prices all five, the other leaves one out (PR 565 G2 M2).
        labels = [*(label(number, row="syn-001", quantity=1, unit="nos") for number in (1, 2, 3)),
                  label(4, row="syn-002", quantity=1, unit="nos"), label(5, row="syn-003", quantity=1, unit="nos")]
        code, report, printed = self.run_score([job(*labels)], [
            result(line("a", "syn-001", 3), line("b", "syn-002"), line("c", "syn-003")),
            result(line("a", "syn-001"), line("b", "syn-001"), line("c", "syn-001"), line("d", "syn-002"), engine="two_stage"),
        ], [("job-01", "one_stage", {"a": (1, 2, 3), "b": 4, "c": 5}), ("job-01", "two_stage", {"a": 1, "b": 2, "c": 3, "d": 4})])
        self.assertEqual(code, 0, printed)
        one, two = report["quotes"]
        self.assertEqual((one["covered_matched"], one["quantity_agrees"]), (measured(5, 5), measured(5, 5)))
        self.assertEqual((two["covered_matched"], two["quantity_agrees"]), (measured(4, 5), measured(4, 5)))

    def test_a_row_of_two_linked_to_only_one_like_object_is_refused_not_scored(self) -> None:
        # Scored as linked, the second counter would read as left out, and one row of 2 as worse than two rows.
        two, walls = [line("a", "syn-001", 2)], [label(1, row="syn-001", quantity=24, unit="sqm"), label(2, row="syn-001", quantity=12, unit="sqm")]
        for name, labels, lines, links in (
            ("one row of 2", self.pair(), two, {"a": 1}),
            ("two rows", self.pair(), [line("a", "syn-001"), line("b", "syn-001")], {"a": 1, "b": 1}),
            ("two of three, no sizes", [label(number, row="syn-001") for number in (1, 2, 3)], two, {"a": 1}),
            ("one row for two walls", walls, [line("a", "syn-001", 36, "sqm")], {"a": 1}),
        ):
            with self.subTest(name):
                self.assert_refused("links.quotes[0].lines[0].label_id must list every like object",
                                    [job(*labels)], [result(*lines)], [("job-01", "one_stage", links)])
        # A size that is merely wrong, or an object with another row, is scored as the person linked it.
        for name, labels, lines in (("a wall measured too large", walls, [line("a", "syn-001", 28, "sqm")]),
                                    ("an object with another row", self.pair(row="syn-002"), two),
                                    ("an object staff left out", self.pair(excluded=True), two)):
            with self.subTest(name):
                quote = self.score(labels, lines, {"a": 1})
                self.assertEqual(quote["to_check"][-1], {"result": "wrong_size", "label_id": "label-1", "line_number": 1})

    def test_a_row_too_large_for_its_wall_can_be_labelled_as_it_is(self) -> None:
        # The back wall of 24 quoted as 36, and the side wall of 12 left out: 36 is also both walls (PR 565 G2 L13).
        walls = [label(1, row="syn-001", quantity=24, unit="sqm"), label(2, row="syn-001", quantity=12, unit="sqm")]
        lines = [line("a", "syn-001", 36, "sqm")]
        self.assert_refused('add "only_these": true', [job(*walls)], [result(*lines)], [("job-01", "one_stage", {"a": 1})])
        quote = self.score(walls, lines, {"a": 1}, only_these=("a",))
        self.assertEqual((quote["covered_matched"], quote["quantity_agrees"], quote["left_out"]), (measured(1, 2), measured(0, 2), measured(1, 2)))

    def test_only_these_on_one_line_leaves_the_other_objects_asked_about(self) -> None:
        labels = [label(number, row=row, quantity=quantity, unit="sqm") for number, row, quantity in (
            (1, "syn-001", 24), (2, "syn-001", 12), (3, "syn-002", 24), (4, "syn-002", 12))]
        lines = [line("a", "syn-001", 36, "sqm"), line("b", "syn-002", 36, "sqm")]
        self.assert_refused("links.quotes[0].lines[1].label_id must list every like object", [job(*labels)], [result(*lines)],
                            [("job-01", "one_stage", {"a": 1, "b": 3})], only_these=("a",))

    def test_like_objects_a_row_holds_are_asked_for_whatever_their_sizes(self) -> None:
        walls = [label(number, row="syn-001", quantity=quantity, unit="sqm") for number, quantity in enumerate((10, 24, 12), start=1)]
        # 34 is the walls of 10 and 24; the wall of 12 in the list hid that. 46 is all three.
        for quoted in (34, 22, 46):
            self.assert_refused("links.quotes[0].lines[0].label_id must list every like object", [job(*walls)],
                                [result(line("a", "syn-001", quoted, "sqm"))], [("job-01", "one_stage", {"a": 1})])
        # A like object counted in another unit is not in a row of 2.
        counters = [label(1, row="syn-001", quantity=1, unit="nos"), label(2, row="syn-001", quantity=1, unit="lot")]
        self.assertEqual(self.score(counters, [line("a", "syn-001", 2)], {"a": 1})["left_out"], measured(1, 2))

    def test_quantity_beyond_every_object_shows_in_a_size(self) -> None:
        # A row of 10 for two counters fits neither them nor any one of them, so the person says which it is.
        for name, labels, count in (("two wanted", self.pair(), 2), ("one of them kept out", self.pair(excluded=True), 1)):
            for links, only_these, sizes in (({"a": (1, 2)}, ("a",), measured(0, count)), ({"a": 1}, (), measured(0, count))):
                with self.subTest(name, links=links):
                    quote = self.score(labels, [line("a", "syn-001", 10)], links, only_these=only_these)
                    self.assertEqual((quote["quantity_agrees"], quote["covered_matched"]["count"]), (sizes, count if only_these else 1))
                    self.assertIn({"result": "wrong_size", "label_id": "label-1", "line_number": 1}, quote["to_check"])

    def test_a_line_whose_size_settles_nothing_is_asked_about(self) -> None:
        # Walls of 24 and 12. Read one way such a quote looks better than it is, so nobody but a person decides.
        walls = [label(1, row="syn-001", quantity=24, unit="sqm"), label(2, row="syn-001", quantity=12, unit="sqm")]
        for name, quoted, links, asked in (
            ("one line between both", (26,), {"a": (1, 2)}, "a"),
            ("one line a little short of both", (35,), {"a": (1, 2)}, "a"),
            ("a line more than there are walls", (24, 12, 5), dict.fromkeys("abc", (1, 2)), None),
            ("two lines for one wall of a like pair", (14, 10), dict.fromkeys("ab", (1, 2)), "a"),
            ("a list beside a line for both", (36, 5), {"a": (1, 2), "b": (1, 2)}, "b"),
        ):
            labels = walls if "pair" not in name else [label(number, row="syn-001", quantity=24, unit="sqm") for number in (1, 2)]
            lines = [line(line_id, "syn-001", size, "sqm") for line_id, size in zip("abc", quoted)]
            only_these = ("a",) if name.startswith("a list beside") else ()
            with self.subTest(name):
                if asked is None:
                    self.assertEqual(self.score(labels, lines, links)["duplicated_lines"], measured(1, 3))
                    continue
                self.assert_refused(f"links.quotes[0].lines[{'abc'.index(asked)}].label_id names several objects, and the sizes do not settle",
                                    [job(*labels)], [result(*lines)], [("job-01", "one_stage", links)], only_these=only_these)
                # What the refusal asks for is always accepted: one object each, or all of them together.
                self.score(labels, lines, dict.fromkeys(links, 1), only_these=tuple(links))
                self.score(labels, lines, links, only_these=tuple(links))

    def test_only_these_settles_a_line_for_all_the_objects_it_names(self) -> None:
        walls = [label(1, row="syn-001", quantity=24, unit="sqm"), label(2, row="syn-001", quantity=12, unit="sqm")]
        for quoted, sizes in ((36, 2), (35, 0), (24, 0)):
            quote = self.score(walls, [line("a", "syn-001", quoted, "sqm")], {"a": (1, 2)}, only_these=("a",))
            self.assertEqual((quote["covered_matched"], quote["left_out"], quote["quantity_agrees"]), (measured(2, 2), measured(0, 2), measured(sizes, 2)))
        # Two such lines that share a wall are for the walls of both together, each only for those it names.
        walls.append(label(3, row="syn-001", quantity=6, unit="sqm"))
        lines = [line("a", "syn-001", 30, "sqm"), line("b", None, 12, "sqm")]
        quote = self.score(walls, lines, {"a": (1, 2), "b": (2, 3)}, only_these=("a", "b"))
        self.assertEqual((quote["covered_matched"], quote["unpriced_with_match"], quote["quantity_agrees"]), (measured(2, 3), measured(1, 3), measured(0, 3)))
        quote = self.score(walls, [lines[0], line("b", "syn-001", 12, "sqm")], {"a": (1, 2), "b": (2, 3)}, only_these=("a", "b"))
        self.assertEqual((quote["covered_matched"], quote["quantity_agrees"]), (measured(3, 3), measured(3, 3)))
        # A wall charged again beside such a line is paid for twice, with or without a price on the line for both.
        for row in ("syn-001", None):
            quote = self.score(walls[:2], [line("a", row, 36, "sqm"), line("b", "syn-001", 12, "sqm")], {"a": (1, 2), "b": 2}, only_these=("a",))
            self.assertEqual(quote["quantity_agrees"], measured(1, 2))

    def test_walls_of_different_sizes_cannot_turn_the_gate_by_their_order(self) -> None:
        # One engine quotes both walls, one a little short; the other leaves the small one out (PR 565 G2 M7).
        for small, large in ((1, 2), (2, 1)):
            walls = [label(small, row="syn-001", quantity=12, unit="sqm"), label(large, row="syn-001", quantity=24, unit="sqm")]
            code, report, printed = self.run_score([job(*sorted(walls, key=lambda wall: wall["size"]["label_id"]))], [
                result(line("a", "syn-001", 12, "sqm"), line("b", "syn-001", 20, "sqm")),
                result(line("a", "syn-001", 24, "sqm"), engine="two_stage"),
            ], [("job-01", "one_stage", {"a": (1, 2), "b": (1, 2)}), ("job-01", "two_stage", {"a": (1, 2)})])
            self.assertEqual(code, 0, printed)
            self.out.unlink()
            one, two = report["quotes"]
            self.assertEqual((one["covered_matched"], two["covered_matched"]), (measured(2, 2), measured(1, 2)))
            self.assertEqual([entry["label_id"] for entry in (*one["to_check"], *two["to_check"])], [f"label-{large}", f"label-{small}"])

    def test_a_wall_in_two_rows_one_of_them_named_cannot_turn_the_gate(self) -> None:
        # Both engines quote the wall of 24 right and leave the other out, one in two rows. The person could place only one of the
        # two, and the other has the size of what is left out (PR 579 G2 round 3 H3).
        for kept_out, right in ((True, measured(1, 1)), (False, measured(1, 2))):
            labels = [label(1, row="syn-001", quantity=24, unit="sqm"), label(2, row="syn-001", quantity=8, unit="sqm", excluded=kept_out)]
            results = [result(line("a", "syn-001", 24, "sqm")), result(line("a", "syn-001", 16, "sqm"), line("b", "syn-001", 8, "sqm"), engine="two_stage")]
            one = ("job-01", "one_stage", {"a": 1})
            self.assert_refused("links.quotes[1].lines[1].label_id names several objects", [job(*labels)], results, [one, ("job-01", "two_stage", {"a": 1, "b": (1, 2)})])
            code, report, printed = self.run_score([job(*labels)], results, [one, ("job-01", "two_stage", {"a": 1, "b": 1})])
            self.assertEqual(code, 0, printed)
            self.out.unlink()
            for quote in report["quotes"]:
                self.assertEqual((quote["covered_matched"], quote["quantity_agrees"]), (right, right))

    def test_what_staff_kept_out_takes_no_right_line_from_a_like_object(self) -> None:
        # Through the command: one quote in two accepted forms read covered 1 of 1 and 0 of 1 (PR 579 G2 round 2 H2).
        def counters(*kept_out: bool) -> list[dict]:
            return [label(number, row="syn-001", quantity=1, unit="nos", excluded=out) for number, out in enumerate(kept_out, 1)]

        for objects in (counters(False, True, True), counters(True, False, True), counters(False, False, True, True)):
            every, wanted = tuple(range(1, len(objects) + 1)), sum(not one.get("excluded") for one in objects)
            for lines in ([line("a", "syn-001", 2, "nos")], [line("a", "syn-001", 1, "nos"), line("b", "syn-001", 1, "nos")]):
                found = self.score(objects, lines, {name: every for name in "ab"[:len(lines)]})
                self.assertEqual([found[key] for key in ("covered_matched", "left_out", "quantity_agrees")],
                                 [measured(wanted, wanted), measured(0, wanted), measured(wanted, wanted)])
        walls = [label(1, row="syn-001", quantity=24, unit="sqm"), label(2, row="syn-001", quantity=24, unit="sqm", excluded=True)]
        for sizes in ((16, 8), (12, 12)):
            self.assert_refused("names several objects, and the sizes do not settle which of them the line is for", [job(*walls)],
                                [result(*(line(name, "syn-001", size, "sqm") for name, size in zip("ab", sizes)))], [("job-01", "one_stage", {"a": (1, 2), "b": (1, 2)})])

    def test_more_like_objects_than_the_sizes_can_tell_apart_are_refused_not_left_hanging(self) -> None:
        for count, size in ((14, lambda number: number), (14, lambda number: 10 + number / 7)):
            walls = [label(number, row="syn-001", quantity=size(number), unit="sqm") for number in range(1, count + 1)]
            lines = [line(str(number), "syn-001", size(number), "sqm") for number in range(1, count + 1)]
            every = {str(number): tuple(range(1, count + 1)) for number in range(1, count + 1)}
            self.assert_refused("links.quotes[0].lines: one list joins too many", [job(*walls)], [result(*lines)], [("job-01", "one_stage", every)])
            self.assert_refused("job-01 one_stage: too many different lines", [job(*walls)], [result(*lines)])
            # Linked each to its own, as the refusal says, they score.
            own = self.score(walls, lines, {str(number): number for number in range(1, count + 1)})
            self.assertEqual(own["quantity_agrees"], measured(count, count))
        # So are ten walls with one size wrong, where the ways to read them run out only later, and sixty lines for three walls.
        sizes = [24.1, 12.3, 8.7, 6.2, 30.4, 18.9, 9.6, 15.5, 21.8, 3.3]
        walls = [label(number, row="syn-001", quantity=size, unit="sqm") for number, size in enumerate(sizes, 1)]
        for labels, sizes in ((walls, [*sizes[:-1], 99.5]),
                              ([label(number, row="syn-001", quantity=100, unit="sqm") for number in (1, 2, 3)], [50.1 + number / 10 for number in range(60)])):
            lines = [line(str(number), "syn-001", size, "sqm") for number, size in enumerate(sizes)]
            self.assert_refused("links.quotes[0].lines: one list joins too many", [job(*labels)], [result(*lines)],
                                [("job-01", "one_stage", {str(number): tuple(range(1, len(labels) + 1)) for number in range(len(lines))})])
        # One line for more different walls than anyone could try is refused at once too, and can be said to be for them all.
        walls = [label(number, row="syn-001", quantity=number + number / 7, unit="sqm") for number in range(1, 41)]
        lines = [line("a", "syn-001", 820 + 820 / 7, "sqm")]
        self.assert_refused("links.quotes[0].lines: one list joins too many", [job(*walls)], [result(*lines)], [("job-01", "one_stage", {"a": tuple(range(1, 41))})])
        self.assertEqual(self.score(walls, lines, {"a": tuple(range(1, 41))}, only_these=("a",))["quantity_agrees"], measured(40, 40))
        # Ten that all differ and fit score, and so do fourteen that fit nothing and any number that look the same.
        for count, size, quoted, right in ((10, lambda number: 10 + number / 7, lambda number: 10 + number / 7, 10),
                                           (14, lambda number: 10 + number / 7, lambda number: 9.01 + number / 3, 0),
                                           (40, lambda number: 1, lambda number: 1, 40)):
            quote = self.score([label(number, row="syn-001", quantity=size(number), unit="sqm") for number in range(1, count + 1)],
                               [line(str(number), "syn-001", quoted(number), "sqm") for number in range(1, count + 1)],
                               {str(number): tuple(range(1, count + 1)) for number in range(1, count + 1)})
            self.assertEqual((quote["covered_matched"], quote["quantity_agrees"], quote["left_out"]),
                             (measured(count, count), measured(right, count), measured(0, count)))

    def test_a_row_stands_only_for_as_many_objects_as_its_quantity(self) -> None:
        # Two counters quoted where there are three: one is left out, however the two are written or linked.
        one, two = [line("a", "syn-001", 2)], [line("a", "syn-001"), line("b", "syn-001")]
        self.each_form([label(number, row="syn-001", quantity=1, unit="nos") for number in (1, 2, 3)], {
            "one row linked to all three": (one, {"a": (1, 2, 3)}), "one row linked to two": (one, {"a": (1, 2)}),
            "two rows": (two, {"a": 1, "b": 2}), "two rows linked to all three": (two, {"a": (1, 2, 3), "b": (1, 2, 3)}),
        }, {"covered_matched": measured(2, 3), "left_out_with_match": measured(1, 3), "quantity_agrees": measured(2, 3)})
        # Where nobody could size them the person says which two it is.
        unsized = [label(number, row="syn-001") for number in (1, 2, 3)]
        self.assert_refused("links.quotes[0].lines[0].label_id names several objects", [job(*unsized)], [result(*one)],
                            [("job-01", "one_stage", {"a": (1, 2, 3)})])
        quote = self.score(unsized, one, {"a": (1, 2)}, only_these=("a",))
        self.assertEqual((quote["covered_matched"], quote["left_out"], quote["quantity_agrees"]), (measured(2, 3), measured(1, 3), NOT_MEASURED))
        self.each_form(unsized, {
            "two rows, no sizes": (two, {"a": 1, "b": 2}),
        }, {"covered_matched": measured(2, 3), "left_out": measured(1, 3), "quantity_agrees": NOT_MEASURED})

    def test_a_real_duplicate_charge_still_shows(self) -> None:
        three = [line("a", "syn-001"), line("b", "syn-001"), line("c", "syn-001")]
        for name, labels, lines, links, sizes in (
            ("a third row for one label of 2", [label(1, row="syn-001", quantity=2, unit="nos")], three,
             {"a": 1, "b": 1, "c": 1}, measured(0, 1)),
            ("a third row for two labels of 1", self.pair(), three, {"a": (1, 2), "b": (1, 2), "c": (1, 2)}, measured(1, 2)),
            ("the row of 2 twice", self.pair(), [line("a", "syn-001", 2), line("b", "syn-001", 2)],
             {"a": (1, 2), "b": (1, 2)}, measured(1, 2)),
            ("the wall again in another unit", [label(1, row="syn-001", quantity=24, unit="sqm")],
             [line("a", "syn-001", 24, "sqm"), line("b", "syn-001", 1, "lot")], {"a": 1, "b": 1}, measured(0, 1)),
            ("the object again with a wrong row", [label(1, row="syn-001", quantity=1, unit="nos")],
             [line("a", "syn-001"), line("b", "syn-009")], {"a": 1, "b": 1}, measured(1, 1)),
            ("the object again without a price", [label(1, row="syn-001", quantity=1, unit="nos")],
             [line("a", "syn-001"), line("b", None)], {"a": 1, "b": 1}, measured(1, 1)),
        ):
            with self.subTest(name):
                quote = self.score(labels, lines, links)
                self.assertEqual((quote["duplicated_lines"], quote["quantity_agrees"], quote["covered_matched"]["count"]),
                                 (measured(1, len(lines)), sizes, len(labels)))
                self.assertIn("duplicated_line", [entry["result"] for entry in quote["to_check"]])
                self.assertIn(f"duplicated lines 1 of {len(lines)}", self.printed)

    def test_two_rows_for_an_object_nobody_sized_are_left_to_a_person(self) -> None:
        # Two counters, or one charged twice: without a size nobody can say, so it is neither counted nor hidden.
        quote = self.score([label(1, row="syn-001")], [line("a", "syn-001"), line("b", "syn-001")], {"a": 1, "b": 1})
        self.assertEqual((quote["duplicated_lines"], quote["covered_matched"]), (measured(0, 2), measured(1, 1)))
        self.assertEqual(quote["to_check"], [{"result": "possible_duplicate", "label_id": "label-1", "line_number": 2}])

    def test_each_object_on_a_shared_row_is_judged_by_its_own_label(self) -> None:
        # The second counter was never settled, so a row of 2 is right for one and unjudged for the other.
        quote = self.score([self.pair()[0], label(2, quantity=1, unit="nos")], [line("a", "syn-001", 2)], {"a": (1, 2)}, only_these=("a",))
        self.assertEqual((quote["covered_matched"], quote["unjudged_matches"], quote["wrong_matches"]),
                         (partly(1, 1), measured(1, 1), NOT_MEASURED))
        # A right row and an unpriced one for two objects: one is matched and one unpriced, as when linked apart.
        # The lines are in another order than the labels.
        lines = [line("a", None), line("b", "syn-001")]
        self.each_form(self.pair(), {"together": (lines, {"a": (1, 2), "b": (1, 2)}), "apart": (lines, {"a": 1, "b": 2})}, {
            "covered_matched": measured(1, 2), "unpriced_with_match": measured(1, 2), "left_out": measured(0, 2),
            "quantity_agrees": measured(2, 2), "duplicated_lines": measured(0, 2)})
        quote = self.score(self.pair(), [line("a", "syn-009", 2)], {"a": (1, 2)})
        self.assertEqual((quote["wrong_matches"], quote["covered_matched"]), (measured(1, 1), measured(0, 2)))
        # Staff left one of the two out of the quote.
        quote = self.score(self.pair(excluded=True), [line("a", "syn-001", 2)], {"a": (1, 2)})
        self.assertEqual((quote["covered_matched"], quote["excluded_scope_matches"], quote["wrong_matches"]),
                         (measured(1, 1), measured(1, 1), measured(0, 1)))

    def test_objects_with_different_valid_rows_that_nobody_sized_are_asked_about(self) -> None:
        # Both are right one way round. The other way round, label 2 has a wrong row, and no size tells which it is.
        labels, lines = [label(1, rows=["syn-001", "syn-002"]), label(2, row="syn-001")], [line("a", "syn-001"), line("b", "syn-002")]
        self.assert_refused("lines[0].label_id names several objects", [job(*labels)], [result(*lines)], [("job-01", "one_stage", {"a": (1, 2), "b": (1, 2)})])
        for links, covered, wrong in (({"a": 2, "b": 1}, 2, 0), ({"a": 1, "b": 2}, 1, 1)):
            quote = self.score(labels, lines, links)
            self.assertEqual((quote["covered_matched"], quote["wrong_matches"]), (measured(covered, 2), measured(wrong, 2)))

    def test_walls_are_shared_out_by_their_area(self) -> None:
        self.each_form([label(1, row="syn-001", quantity=24, unit="sqm"), label(2, row="syn-001", quantity=12, unit="sqm")], {
            "one row": ([line("a", "syn-001", 36, "sqm")], {"a": (1, 2)}),
            "two rows": ([line("a", "syn-001", 24, "sqm"), line("b", "syn-001", 12, "sqm")], {"a": 1, "b": 2}),
            "two rows split elsewhere": ([line("a", "syn-001", 20, "sqm"), line("b", "syn-001", 16, "sqm")], {"a": (1, 2), "b": (1, 2)}),
        }, {"covered_matched": measured(2, 2), "quantity_agrees": measured(2, 2)})

    def test_a_size_beside_an_object_nobody_could_size_counts_only_when_it_can_be_checked(self) -> None:
        walls = [label(1, row="syn-001", quantity=24, unit="sqm"), label(2, row="syn-001")]
        # The one of 24 alone, or in a line of its own, is right. Nobody can tell what 40 for both holds of it.
        for lines, links, only_these, covered, sizes in (
            ([line("a", "syn-001", 24, "sqm")], {"a": (1, 2)}, (), 1, 1),
            ([line("a", "syn-001", 24, "sqm"), line("b", "syn-001", 16, "sqm")], {"a": (1, 2), "b": (1, 2)}, (), 2, 1),
            ([line("a", "syn-001", 40, "sqm")], {"a": (1, 2)}, ("a",), 2, 0),
        ):
            quote = self.score(walls, lines, links, only_these=only_these)
            self.assertEqual((quote["covered_matched"], quote["left_out"], quote["quantity_agrees"]),
                             (measured(covered, 2), measured(2 - covered, 2), measured(sizes, 1)))

    def test_like_objects_score_the_same_without_links_too(self) -> None:
        for labels in (self.pair(), [label(1, row="syn-001", quantity=2, unit="nos")]):
            for lines in ([line("a", "syn-001", 2)], [line("a", "syn-001"), line("b", "syn-001")]):
                with self.subTest(labels=len(labels), lines=len(lines)):
                    quote = self.score(labels, lines)
                    self.assertEqual((quote["covered_matched"], quote["quantity_agrees"], quote["wrong_matches"]["count"]),
                                     (partly(len(labels), len(labels)), partly(len(labels), len(labels)), 0))

    def test_staff_lines_pair_with_a_row_for_several_objects(self) -> None:
        # The engine's one row of 2 and staff's two rows of 1 are worth the same, so nothing moved.
        quote = self.score(self.pair(), [line("a", "syn-001", 2)], {"a": (1, 2)}, staff_links={"x": 1, "y": 2}, staff_final={
            "same_draft": False, "outcome": outcome(line("x", "syn-001"), line("y", "syn-001"))})
        self.assertEqual(quote["line_value_difference"], {"status": "measured", "pct": 0.0})


class EveryOrderTests(unittest.TestCase):
    """The order labels and lines are listed in, and the numbers they got, never change a score (PR 565 G2 M7)."""

    KEYS = ("covered_matched", "left_out", "quantity_agrees", "wrong_matches", "duplicated_lines")

    @staticmethod
    def wall(quantity: float | None, *rows: str, mapping: str = "direct", excluded: bool = False) -> score.Label:
        return score.Label("", quantity, "sqm" if quantity else "", mapping, frozenset(rows or ("r1",)), excluded)

    @staticmethod
    def row(quantity: float | None, row_id: str | None = "r1", unit: str = "sqm") -> score.Line:
        return score.Line(0, "", row_id, quantity, unit, None, "priced" if row_id else "unresolved", True)

    @staticmethod
    def figures(labels: tuple, lines: tuple, links: list | None = None, *, only_these: Collection[int] = (), linked: bool = True,
                asked_by_place: bool = False) -> dict[str, score.Metric] | list:
        """The score with the labels and lines numbered in the order given; `links` holds each line's labels by their places (None:
        every line is linked to every label). When a person has to say more, the lines they are asked about."""
        labels = tuple(score.replace(label, label_id=f"label-{number}") for number, label in enumerate(labels))
        lines = tuple(score.replace(line, number=number, line_id=f"line-{number}") for number, line in enumerate(lines))
        scorer = score.Scorer(score.Job("job-01", None, True, labels), lines)
        if not linked:
            return scorer.by_row_ids().metrics
        links = [range(len(labels))] * len(lines) if links is None else links
        try:
            return scorer.by_links({line.line_id: tuple(f"label-{place}" for place in sorted(places)) for line, places in zip(lines, links)},
                                   only_these=[f"line-{place}" for place in only_these]).metrics
        except score.TooManyWays:
            return []
        except score.Unclear as exc:
            if asked_by_place:
                return [place for place, line in enumerate(lines) if line.line_id in exc.line_ids]
            return sorted((line.quantity or 0, line.row_id or "", len(places)) for line, places in zip(lines, links) if line.line_id in exc.line_ids)

    def test_each_row_goes_to_the_objects_it_fits_in_every_order(self) -> None:
        wall, row = self.wall, self.row

        def kept(quantity: float) -> score.Label:
            return wall(quantity, excluded=True)

        def unitless(quantity: float) -> score.Label:
            return score.replace(wall(quantity), unit="")

        # Covered, left out, sizes right, wrong matches and duplicates, worked out by hand (None: a person has to say).
        for name, labels, lines, expected in (
            ("only the large wall quoted", (wall(12), wall(24)), (row(24),), ((1, 2), (1, 2), (1, 2), (0, 1), (0, 1))),
            ("only the small wall quoted", (wall(12), wall(24)), (row(12),), ((1, 2), (1, 2), (1, 2), (0, 1), (0, 1))),
            ("only the large one, of three", (wall(12), wall(24), wall(6)), (row(24),), ((1, 3), (2, 3), (1, 3), (0, 1), (0, 1))),
            ("the large one read too large", (wall(12), wall(24)), (row(26),), None),
            # A dearer line hid the small one that nobody priced, or priced wrongly (PR 579 G2 H1).
            ("one too large, the other without a price", (wall(60), wall(8)), (row(65), row(8, None)), ((1, 2), (0, 2), (1, 2), (0, 1), (0, 2))),
            ("one too large, the other on a wrong row", (wall(60), wall(8)), (row(65), row(8, "r9")), ((1, 2), (0, 2), (1, 2), (1, 2), (0, 2))),
            # 66 and 5 are each nearer to 60 and 8 than to 68 (PR 579 G2 M1).
            ("both a wrong size", (wall(60), wall(8)), (row(66), row(5)), ((2, 2), (0, 2), (0, 2), (0, 2), (0, 2))),
            ("no size at all", (wall(60), wall(8)), (row(60), row(0)), ((2, 2), (0, 2), (1, 2), (0, 2), (0, 2))),
            ("a size and nothing", (wall(60), wall(8)), (row(0), row(None)), ((2, 2), (0, 2), (0, 2), (0, 2), (0, 2))),
            ("a wall again, much too large", (wall(24), wall(12)), (row(24), row(12), row(40)), ((2, 2), (0, 2), (1, 2), (0, 3), (1, 3))),
            ("a wall again at its size", (wall(24), wall(12)), (row(24), row(12), row(24)), ((2, 2), (0, 2), (1, 2), (0, 3), (1, 3))),
            ("a wall three times, with one kept out", (wall(24), wall(24, excluded=True)), (row(24), row(24), row(24), row(6, "r9")),
             ((1, 1), (0, 1), (0, 1), (1, 4), (2, 4))),
            ("two walls, each charged twice", (wall(24), wall(24)), (row(24),) * 4, ((2, 2), (0, 2), (0, 2), (0, 4), (2, 4))),
            # Which wall the 13 is on top of decides whether the 10 is right: it was taken for the 12 (PR 579 G2 round 4 H4).
            ("two walls of their own size, each charged twice", (wall(12), wall(10)), (row(12), row(12), row(10), row(10)), ((2, 2), (0, 2), (0, 2), (0, 4), (2, 4))),
            ("the same, one of them read too large the second time", (wall(12), wall(10)), (row(12), row(12), row(10), row(13)), None),
            ("the same, the second time the size of neither", (wall(12), wall(10)), (row(12), row(12), row(10), row(26)), None),
            ("two of three walls charged twice, one of them read wrong", (wall(24), wall(12), wall(8)), (row(24), row(12), row(8), row(24), row(26)), None),
            # A row in another unit never has a wall's size: the 12 lot could be on the 10 as well as the 13 lot (PR 579 G2 round 5 H5).
            ("a wall in another unit, charged again in it and read too large", (wall(12), wall(10)), (row(12, unit="lot"), row(10), row(13, unit="lot")), None),
            ("the same, of three walls", (wall(24), wall(12), wall(8)), (row(24, unit="lot"), row(12), row(8), row(26, unit="lot")), None),
            # Only the unit of the 12 depends on it.
            ("two rows in another unit beside a wall charged twice", (wall(12), wall(10)), (row(10), row(10), row(12, unit="lot"), row(13, unit="lot")), None),
            # Staff want no unit of the wall they kept out, so a row in another unit on top of it decides nothing.
            ("rows in another unit beside a wall kept out", (wall(3), kept(2)), (row(9, unit="lot"), row(2, None), row(5, unit="lot")),
             ((1, 1), (0, 1), (0, 1), (0, 2), (0, 3))),
            ("both walls at once, and again in two lines", (wall(24), wall(12)), (row(36), row(20), row(16)), None),
            ("both walls at once, and one of them again", (wall(24), wall(12)), (row(36), row(24)), None),
            # Or one wall without a price, and a wrong size for the other: as few lines out of place (PR 579 G2 round 3 H3).
            ("both walls at once, and one again without a price", (wall(24), wall(12)), (row(36), row(24, None)), None),
            ("a wall that two others make up too", (wall(24), wall(12)), (row(24), row(12), row(12)), None),
            ("right in total for two of three walls", (wall(24), wall(24), wall(12)), (row(20), row(16)), None),
            ("right in total, one on a wrong row", (wall(24), wall(12)), (row(20, "r9"), row(16)), ((1, 2), (0, 2), (0, 2), (1, 2), (0, 2))),
            ("one row for walls with a row each", (wall(24, "r2"), wall(12)), (row(36),), None),
            ("one row for two kept out, beside one nobody sized", (wall(24, excluded=True), wall(12, excluded=True), wall(None)), (row(36, None),), None),
            ("wrong sizes for walls with a row each", (wall(24, "r2"), wall(12)), (row(20, "r2"), row(10)), None),
            ("both walls in another unit", (wall(24), wall(12)), (row(36, unit="lot"),), None),
            ("a wall without a price, the other with a wrong row again", (wall(24), wall(6)), (row(24, None), row(6), row(6, "r9")),
             ((1, 2), (0, 2), (2, 2), (1, 2), (1, 3))),
            ("the large wall in two lines, the small one in another unit", (wall(24), wall(12)), (row(12), row(12), row(10, unit="lot")),
             ((2, 2), (0, 2), (1, 2), (0, 3), (0, 3))),
            ("a wall in two lines", (wall(24), wall(6)), (row(14), row(10), row(6)), ((2, 2), (0, 2), (2, 2), (0, 3), (0, 3))),
            ("two lines of a wall's size, one without a price", (wall(24), wall(6)), (row(14), row(10, None), row(6)), None),
            ("one row for both", (wall(12), wall(24)), (row(36),), ((2, 2), (0, 2), (2, 2), (0, 1), (0, 1))),
            ("one row for both, a little short", (wall(12), wall(24)), (row(35),), None),
            ("one row as close to one wall as to both", (wall(12), wall(24)), (row(30),), None),
            # One wall, or a right row for the two others: they leave out two walls, or one.
            ("a row of one wall's size that two others make up too", (wall(12), wall(24), wall(36)), (row(36),), None),
            ("two walls in two rows, the size of a third together", (wall(12), wall(24), wall(36)), (row(12), row(24)), None),
            ("the same, with the third quoted too", (wall(12), wall(24), wall(36)), (row(12), row(24), row(36)), ((3, 3), (0, 3), (3, 3), (0, 3), (0, 3))),
            ("a row for two small walls, or a small and a large one", (wall(10), wall(10), wall(10), wall(20)), (row(30, None), row(8), row(11)),
             ((2, 4), (0, 4), (2, 4), (0, 2), (0, 3))),
            ("two of three walls in one row", (wall(10), wall(12), wall(8)), (row(18),), ((2, 3), (1, 3), (2, 3), (0, 1), (0, 1))),
            ("one exact, one short", (wall(12), wall(24)), (row(12), row(20)), ((2, 2), (0, 2), (1, 2), (0, 2), (0, 2))),
            ("split elsewhere, right in total", (wall(12), wall(24)), (row(20), row(16)), ((2, 2), (0, 2), (2, 2), (0, 2), (0, 2))),
            ("both far off, each its own wall", (wall(12), wall(24)), (row(24), row(5)), ((2, 2), (0, 2), (1, 2), (0, 2), (0, 2))),
            ("one of two walls in two rows", (wall(24), wall(24)), (row(14), row(10)), None),
            ("three walls all short", (wall(24), wall(24), wall(24)), (row(20), row(20), row(20)), ((3, 3), (0, 3), (0, 3), (0, 3), (0, 3))),
            # Or a wrong size for each wall.
            ("both in one row, and a row on top", (wall(12), wall(24)), (row(36), row(5)), None),
            ("a wrong row of the large wall's size", (wall(12), wall(24)), (row(24, "r9"), row(18)), ((1, 2), (0, 2), (1, 2), (1, 2), (0, 2))),
            ("the right row nearest a wall a wrong row fits", (wall(12), wall(24)), (row(24, "r9"), row(22)), ((1, 2), (0, 2), (1, 2), (1, 2), (0, 2))),
            ("rows for walls with a row each", (wall(12), wall(24, "r2")), (row(24), row(12, "r2")), None),
            # Or a row each without a price, and one on top instead of two.
            ("a right row for both, and two unpriced ones", (wall(1), wall(1)), (row(2), row(1, None), row(1, None)), None),
            ("a wall staff kept out, quoted", (wall(24), wall(12, excluded=True)), (row(12),), ((0, 1), (1, 1), (0, 1), (0, 1), (0, 1))),
            ("a like wall staff kept out, one quoted", (wall(24), wall(24, excluded=True)), (row(24),), ((1, 1), (0, 1), (1, 1), (0, 1), (0, 1))),
            ("a like wall staff kept out, one quoted short", (wall(24), wall(24, excluded=True)), (row(20),), None),
            ("both quoted though one was kept out", (wall(24), wall(12, excluded=True)), (row(36),), ((1, 1), (0, 1), (1, 1), (0, 1), (0, 1))),
            # What staff kept out took a right row in other lines than its own (PR 579 G2 round 2 H2).
            ("one row for two counters, two like ones kept out", (wall(1), wall(1), kept(1), kept(1)), (row(2),), ((2, 2), (0, 2), (2, 2), (0, 1), (0, 1))),
            ("one counter of two, two like ones kept out", (wall(1), wall(1), kept(1), kept(1)), (row(1),), ((1, 2), (1, 2), (1, 2), (0, 1), (0, 1))),
            ("one row of 2 for one counter, two like ones kept out", (wall(1), kept(1), kept(1)), (row(2),), ((1, 1), (0, 1), (1, 1), (0, 1), (0, 1))),
            ("two walls in one row, two like ones kept out", (wall(24), wall(24), kept(24), kept(24)), (row(48),), ((2, 2), (0, 2), (2, 2), (0, 1), (0, 1))),
            ("a wall in two rows, a like one kept out", (wall(24), kept(24)), (row(16), row(8)), None),
            ("a wall in two equal rows, a like one kept out", (wall(24), kept(24)), (row(12), row(12)), None),
            ("two walls in three rows, a like one kept out", (wall(24), wall(12), kept(24)), (row(16), row(8), row(12)), None),
            ("a wall in two rows of the sizes of two kept out", (wall(12), kept(6), kept(6)), (row(6), row(6)), None),
            ("two walls in one row of the size of one kept out", (wall(24), wall(12), kept(36)), (row(36),), None),
            ("a wall in two rows, one the size of one kept out", (wall(24), kept(8)), (row(16), row(8)), None),
            ("a wall in one row or in two, and the one kept out twice", (wall(24), kept(12)), (row(24), row(12), row(12), row(12, "r2")), None),
            ("the one kept out, in two rows", (wall(24), kept(12)), (row(8), row(4)), None),
            # The total is right only with what staff kept out, and sizes differ from the third decimal on (PR 579 G2 round 2 L11).
            ("right in total with the one kept out", (wall(24), kept(12)), (row(20), row(16)), None),
            ("right in total for walls with other valid rows", (wall(24), wall(12, "r1", "r2", mapping="alternatives")), (row(20), row(16)),
             ((2, 2), (0, 2), (2, 2), (0, 2), (0, 2))),
            ("sqm and lots add up to nothing", tuple(score.replace(label, unit="") for label in (wall(12), wall(8), kept(24))), (row(16), row(4, unit="lot")), None),
            ("right in total in two units", tuple(score.replace(wall(size), unit="") for size in (24, 12)), (row(20), row(16, unit="lot")),
             ((2, 2), (0, 2), (0, 2), (0, 2), (0, 2))),
            ("a wall in one row, or two others kept out", (wall(36), wall(26), kept(26), kept(20), kept(16), kept(10)), (row(36),), None),
            ("a wall a few millimetres too large", (wall(24), wall(12)), (row(24.004),), None),
            ("both walls, one a few millimetres too large", (wall(24), wall(12)), (row(24.004), row(12)), ((2, 2), (0, 2), (1, 2), (0, 2), (0, 2))),
            ("three rows that hold what two walls need", (wall(2), wall(2)), (row(1), row(1), row(3)), None),
            # Ten times what both need is too large for the wall staff wanted (PR 565 G2 L9).
            ("far too much, with one kept out", (wall(24), wall(12, excluded=True)), (row(360),), None),
            # The rows could be the wrong way round, and no size says so.
            ("rows for two walls nobody sized", (wall(None), wall(None, "r2")), (row(10, "r2"), row(11)), None),
            ("right in total, beside a like one kept out", (wall(24), wall(12), kept(12)), (row(20), row(16)), ((2, 2), (0, 2), (2, 2), (0, 2), (0, 2))),
            ("two walls in one row, twice", (wall(2), wall(3), wall(2)), (row(36), row(5), row(5)), ((3, 3), (0, 3), (1, 3), (0, 3), (1, 3))),
            ("a wall, and a wrong size for one of two kept out", (wall(24), kept(12), kept(8)), (row(24), row(21)), ((1, 1), (0, 1), (1, 1), (0, 2), (0, 2))),
            # What is on top of the wall staff want makes its size wrong, of the one they kept out nothing.
            ("a wall short, a like one kept out, and a row on top", (wall(24), kept(12)), (row(12), row(5), row(48)), ((1, 1), (0, 1), (0, 1), (0, 3), (1, 3))),
            ("a wall and a like one kept out, and a row for both", (wall(24), kept(24)), (row(24), row(48), row(24)), None),
            ("a wall without a price, and a wrong row too many", (wall(24), wall(24)), (row(12, "r9"), row(20, "r9"), row(24, None)), None),
            # A total is not right beside a line left over: the 16 could be part of it (PR 579 G2 round 3 L12).
            ("right in total beside a line on top", (wall(3), wall(2)), (row(1.1), row(3.9), row(16, "r9")), None),
            # Only units tell these readings apart: the 11 sqm on the 12 sqm wall or on the one with no unit (PR 579 G2 L17).
            ("a wrong size each, one in another unit, beside a wall with no unit", (wall(12), unitless(10)), (row(11), row(9, unit="lot")), None),
            # A row of a wall's number is that wall's size when the wall has no unit (PR 579 G2 L21).
            ("two walls with no unit, each charged twice", (unitless(12), unitless(10)), (row(12), row(12), row(10), row(10)),
             ((2, 2), (0, 2), (0, 2), (0, 4), (2, 4))),
            # A row without a price charges nothing, so its unit is no unit of the wall it is on top of (PR 579 G2 L21).
            ("a row in another unit without a price on top", (wall(10), unitless(12)), (row(10), row(12), row(7, None, unit="lot")),
             ((2, 2), (0, 2), (2, 2), (0, 2), (1, 3))),
            # A row of a wall's size goes on a wall before one that fits nothing: both walls and the 6 on top of one, not one wall
            # charged twice and the other read as 6 (PR 579 G2 L20, a pick the guide states).
            ("two like walls, one charged twice and a row of neither's size", (wall(5), wall(5)), (row(5), row(5), row(6)),
             ((2, 2), (0, 2), (1, 2), (0, 3), (1, 3))),
            # A row that fits nothing is the like wall staff kept out read wrong, not a second charge for the one they want (PR 579
            # G2 M2, a pick the guide states).
            ("a wall, a like one kept out, and a row of neither's size", (wall(30), kept(60)), (row(30), row(15)), ((1, 1), (0, 1), (1, 1), (0, 2), (0, 2))),
        ):
            for labels_listed, lines_listed in itertools.product(itertools.permutations(labels), itertools.permutations(lines)):
                with self.subTest(name, labels=[label.quantity for label in labels_listed], lines=[line.quantity for line in lines_listed]):
                    metrics = self.figures(labels_listed, lines_listed)
                    self.assertEqual(None if isinstance(metrics, list) else tuple((metrics[key].count, metrics[key].of) for key in self.KEYS), expected)

    def test_no_order_changes_any_figure(self) -> None:
        # Every mix of two or three objects and one or two lines: sizes that differ, like ones, one staff kept out, one
        # with no size, one with a second valid row and one nobody settled.
        labels = (self.wall(24), self.wall(12), self.wall(12, excluded=True), self.wall(None), self.wall(12, "r1", "r2", mapping="alternatives"),
                  self.wall(6, mapping="uncertain"))
        lines = (self.row(24), self.row(12), self.row(30), self.row(12, None), self.row(18, "r2"), self.row(1, unit="lot"))
        mixes = itertools.product(
            [mix for count in (2, 3) for mix in itertools.combinations_with_replacement(range(len(labels)), count)],
            [mix for count in (1, 2) for mix in itertools.combinations_with_replacement(range(len(lines)), count)])
        for label_mix, line_mix in mixes:
            for linked in (True, False):
                found = {str(self.figures(tuple(labels[index] for index in listed), tuple(lines[index] for index in quoted), linked=linked))
                         for listed in set(itertools.permutations(label_mix)) for quoted in set(itertools.permutations(line_mix))}
                self.assertEqual(len(found), 1, (label_mix, line_mix, linked))

    def test_no_order_changes_any_figure_when_lines_are_linked_to_some_objects_only(self) -> None:
        # Objects and lines that look the same are told apart by their links, never by their numbers.
        wall, row = self.wall, self.row
        some = [chosen for count in (1, 2, 3) for chosen in itertools.combinations(range(3), count)]
        for labels, lines in (
            ((wall(12), wall(12), wall(12, excluded=True)), (row(24), row(5))),
            ((wall(12), wall(24), wall(12)), (row(12), row(30))),
            ((wall(None), wall(None), wall(12)), (row(10), row(10, None))),
            ((wall(None), wall(None), wall(None, "r2")), (row(10), row(10, "r2"))),
            ((wall(1), wall(1), wall(1)), (row(12), row(5, "r9", "lot"))),
        ):
            for links in itertools.product(some, repeat=len(lines)):
                found = set()
                for listed in itertools.permutations(range(3)):
                    for quoted in itertools.permutations(range(len(lines))):
                        found.add(str(self.figures(tuple(labels[index] for index in listed), tuple(lines[index] for index in quoted),
                                                   [{listed.index(place) for place in links[index]} for index in quoted])))
                self.assertEqual(len(found), 1, (labels, lines, links))

    def test_a_line_that_names_fewer_objects_than_the_others_is_asked_about_where_they_could_change_places(self) -> None:
        wall, row = self.wall, self.row
        for labels, lines, links in (
            # Right in total for the 24 and the 12, but the other 24 is left out.
            ((wall(24), wall(24), wall(12)), (row(16), row(20)), [{0, 1, 2}, {0, 2}]),
            # One line for both, and one more for the first alone.
            ((wall(24), wall(12)), (row(36), row(5)), [{0, 1}, {0}]),
        ):
            for quoted in itertools.permutations(range(2)):
                self.assertIsInstance(self.figures(labels, tuple(lines[place] for place in quoted), [links[place] for place in quoted]), list)

    def test_without_links_lines_that_are_all_right_are_right_in_total_whatever_other_rows_are_valid(self) -> None:
        labels = (self.wall(24), self.wall(12, "r1", "r2", mapping="alternatives"))
        for sizes, right in (((20, 16), 2), ((20, 15), 0)):
            for listed in itertools.permutations(labels):
                self.assertEqual(self.figures(listed, tuple(map(self.row, sizes)), linked=False)["quantity_agrees"],
                                 score.Metric.measured(right, 2, partly=True))

    def test_a_line_on_top_of_one_of_two_walls_is_asked_about(self) -> None:
        # Two lines too many, one of them for the second wall only. The other makes the first wall's size wrong too, or not:
        # the scorer took it for the first until PR 579 G2 round 3 H3.
        wall, row = self.wall, self.row
        for size in (2, 977.77, 0.713):
            for named, right in (({0, 1}, None), ({0}, 0), ({1}, 1)):
                for listed in itertools.permutations(range(2)):
                    for quoted in itertools.permutations(range(4)):
                        lines, links = (row(size, None), row(2, "r2"), row(2, None), row(14, None)), [named, {0}, {1}, {1}]
                        figures = self.figures((wall(2), wall(2)), tuple(lines[at] for at in quoted), [{listed.index(place) for place in links[at]} for at in quoted])
                        found = None if isinstance(figures, list) else figures["quantity_agrees"].count
                        self.assertEqual(found, right, (size, named, listed, quoted))

    def every_order(self, labels: tuple, lines: tuple) -> list[dict[str, score.Metric] | list]:
        """The figures of every order of these, each line linked to every label."""
        return [self.figures(listed, quoted) for listed in itertools.permutations(labels) for quoted in itertools.permutations(lines)]

    def test_a_row_for_a_wall_staff_want_is_never_settled_on_one_they_kept_out(self) -> None:
        # Walls of 30 and, kept out, 60 with another row or none, quoted 30 and 15 with the first one's row: the 15 went on the
        # kept-out wall as a wrong match, without asking. It can as well be the 30 charged twice (PR 612 G2 L2).
        wall, row = self.wall, self.row
        for kept_out in (wall(60, "r2", excluded=True), wall(60, "", mapping="no_row", excluded=True), wall(60, "r1", mapping="derivation_only", excluded=True)):
            for found in self.every_order((wall(30), kept_out), (row(30), row(15))):
                self.assertEqual(found, [(15, "r1", 2), (30, "r1", 2)], kept_out)
        # It is asked about as well where the row only may be right for the wall they want, because that one is undecided.
        for found in self.every_order((wall(30, mapping="uncertain"), wall(60, "r2", excluded=True)), (row(30), row(15))):
            self.assertEqual(found, [(15, "r1", 2), (30, "r1", 2)])
        # Where the row says nothing against the kept-out wall it goes there still: a like wall, its own row, a wrong row or none.
        for kept_out, second, excluded in ((wall(60, excluded=True), row(15), 1), (wall(60, "r2", excluded=True), row(15, "r2"), 1),
                                           (wall(60, "r2", excluded=True), row(15, "r9"), 0), (wall(60, "r2", excluded=True), row(15, None), 0),
                                           # And so it does where the size is the kept-out wall's own.
                                           (wall(60, "r2", excluded=True), row(60), 0)):
            for found in self.every_order((wall(30), kept_out), (row(30), second)):
                self.assertIsInstance(found, dict, (kept_out, second))
                self.assertEqual([found[key].count for key in ("covered_matched", "quantity_agrees", "excluded_scope_matches")], [1, 1, excluded], (kept_out, second))

    def test_whether_anyone_can_judge_a_row_never_follows_a_pick(self) -> None:
        # With an undecided wall in the list, the pick of a wall for a row too many settled whether `wrong_matches` was measured
        # or only partly (PR 612 G2 delta L6 and L7).
        wall, row = self.wall, self.row

        def unsure(quantity: float, **kept: bool) -> score.Label:
            return wall(quantity, mapping="uncertain", **kept)

        for name, labels, lines in (
            ("an undecided wall beside one with a row", (unsure(6), wall(5)), (row(6, None), row(5), row(24))),
            ("two walls of 10 kept out, one undecided", (unsure(10, excluded=True), wall(10, excluded=True)), (row(10, None), row(10), row(7))),
            ("two walls of 13 kept out, one undecided", (unsure(13, excluded=True), wall(13, excluded=True)), (row(10), row(5), row(13, None))),
            # No row is too many: only which wall has the one with a price decides it.
            ("a row of a wrong size for each wall", (unsure(30, excluded=True), wall(15, excluded=True)), (row(8), row(24, None))),
        ):
            with self.subTest(name):
                for found in self.every_order(labels, lines):
                    self.assertIsInstance(found, list, name)
                    self.assertTrue(found)
        # A quote where no pick decides it is not asked about: every wall at its size, and one charged again at its own.
        for name, labels, lines, judged in (
            ("each wall at its size", (unsure(6), wall(5)), (row(6), row(5)), 1),
            ("two undecided walls alike", (unsure(6), unsure(6)), (row(6), row(6)), 0),
            ("an undecided wall as large as two others", (unsure(12), wall(8), wall(4)), (row(12), row(8), row(4)), 2),
            ("a wall charged twice", (unsure(6), wall(5)), (row(6), row(5), row(5)), 2),
        ):
            with self.subTest(name):
                for found in self.every_order(labels, lines):
                    self.assertIsInstance(found, dict)
                    self.assertEqual((found["wrong_matches"].count, found["wrong_matches"].of or 0, found["quantity_agrees"].count),
                                     (0 if judged else None, judged, len(labels) - (len(lines) > len(labels))))

    def test_rows_that_make_up_fewer_walls_in_total_are_asked_about(self) -> None:
        # Walls of 24, 12 and 30 quoted 8, 20 and 8 read as three walls of a wrong size, none left out. The 8, 20 and 8 are as well
        # exactly the 24 and the 12 in three rows, with the 30 left out (PR 579 G2 L14, PR 612 G2 L3).
        wall, row = self.wall, self.row
        for sizes, quoted in (((24, 12, 30), (8, 20, 8)), ((24, 12, 30, 7), (8, 20, 8, 7)), ((2.4, 1.2, 3), (0.8, 2, 0.8)),
                              # Read one by one, a row is too many here.
                              ((24, 12, 7), (8, 20, 8, 6.5))):
            for found in self.every_order(tuple(map(wall, sizes)), tuple(map(row, quoted))):
                self.assertIsInstance(found, list, sizes)
                self.assertTrue(found)
        for name, labels, lines, right in (
            ("no walls have that size together", (wall(24), wall(12), wall(30)), (row(8), row(20), row(9)), (3, 0, 0)),
            ("one of the rows is not right", (wall(24), wall(12), wall(30)), (row(8), row(20), row(8, "r9")), (2, 0, 0)),
            # The guide names this pick: as many rows as walls, so no wall is left out either way.
            ("they make up as many walls", (wall(24), wall(12), wall(30)), (row(20), row(16), row(9)), (3, 0, 0)),
            ("they make up every wall, which is right in total", (wall(24), wall(12)), (row(20), row(16)), (2, 0, 2)),
            ("they make up walls that staff kept out", (wall(24, excluded=True), wall(12, excluded=True), wall(30)), (row(8), row(20), row(8)), (1, 0, 0)),
        ):
            with self.subTest(name):
                for found in self.every_order(labels, lines):
                    self.assertIsInstance(found, dict)
                    self.assertEqual(tuple(found[key].count for key in ("covered_matched", "left_out", "quantity_agrees")), right)

    def test_many_rows_of_wrong_sizes_are_read_at_once(self) -> None:
        # The totals that many rows can make are weighed by what they add up to: trying each choice of rows took minutes for ten.
        walls, rows = [self.wall(10 + number) for number in range(14)], [self.row(10.25 + number + number % 3) for number in range(14)]
        started = time.monotonic()
        self.assertIsInstance(self.figures(tuple(walls[:12]), tuple(rows[:12])), list)
        self.assertLess(time.monotonic() - started, 20)

    def test_a_row_too_many_is_never_on_top_of_a_wall_it_does_not_name(self) -> None:
        # One row for both walls, as a person said, and a further one of the other wall's size for one of them only.
        for named, right in ((0, 1), (1, 0)):
            figures = self.figures((self.wall(24, excluded=True), self.wall(12)), (self.row(36), self.row(12)), [{0, 1}, {named}], only_these=(0,))
            self.assertEqual(figures["quantity_agrees"].count, right, named)

    def test_rows_too_many_never_leave_more_sizes_right_than_they_do_in_truth(self) -> None:
        # Every wall quoted, and some charged again at their size or at one that fits nothing; then the same with some rows in another
        # unit. A row too many of a wall's size, in its unit, is on top of that wall; any other could be on top of every wall it names. The
        # scorer answers only where the same number of sizes and of units is right whichever it is, so the answer is the truth: the
        # figures with every row named for its own wall (PR 579 G2 rounds 4 and 5, H4 and H5).
        seen, keys = collections.Counter(), (*self.KEYS, "unit_agrees")
        for other_unit, chance in ((False, random.Random(581)), (True, random.Random(585))):
            for _ in range(1500):
                sizes = [chance.choice((chance.randint(2, 40), round(chance.uniform(2, 40), 1))) for _ in range(chance.randint(2, 4))]
                again = [chance.randrange(len(sizes)) for _ in range(chance.randint(1, 3))]
                lines = [*((size, {place}) for place, size in enumerate(sizes)),
                         *((chance.choice((sizes[place], round(sizes[place] * chance.choice((0.8, 1.1, 1.3, 2.2)) + 0.013, 3))), {place}) for place in again)]
                chance.shuffle(lines)
                every = set(range(len(sizes)))
                # Walls of one size can change places: what counts is how many of them were charged again.
                links = [named if chance.random() < 0.1 else every for _size, named in lines]
                rows = tuple(self.row(size, unit="lot" if other_unit and chance.random() < 0.3 else "sqm") for size, _named in lines)
                walls = tuple(map(self.wall, sizes))
                # Two picks the guide states read these otherwise than as charged: a row of a wall's size in its unit goes on that wall
                # before one in another unit, and rows in its unit that add up to a wall are that wall.
                in_sqm = [row.quantity for row in rows if row.unit == "sqm"]
                if other_unit and (any(row.unit == "lot" and row.quantity in in_sqm for row in rows) or any(
                        math.isclose(math.fsum(chosen), size) for count in range(2, len(in_sqm) + 1) for chosen in itertools.combinations(in_sqm, count) for size in sizes)):
                    seen["a stated pick"] += 1
                    continue
                truth = self.figures(walls, rows, [named for _size, named in lines])
                if not other_unit:
                    self.assertEqual([truth[key].count for key in keys], [len(sizes), 0, len(sizes) - len(set(again)), 0, len(again), len(sizes)], (sizes, lines))
                figures = self.figures(walls, rows, links)
                seen[isinstance(figures, list), len(again), other_unit] += 1
                if not isinstance(figures, list):
                    self.assertEqual([figures[key].count for key in keys], [truth[key].count for key in keys], (sizes, lines, rows, links))
        for count in (1, 2, 3):
            self.assertGreater(seen[False, count, False], 50, seen)
        # In another unit most lists with two or three rows too many are asked about.
        self.assertGreater(seen[False, 1, True], 50, seen)
        self.assertGreater(seen[False, 2, True] + seen[False, 3, True], 10, seen)

    def test_a_row_too_many_that_could_be_on_either_wall_changes_no_gate_figure(self) -> None:
        # Where no size or unit depends on which wall a row too many is on, the scorer puts it on one without asking. The figures a
        # gate reads are the same whichever it is; duplicated_lines and unpriced_with_match may differ, as the guide says (PR 579 G2 L18).
        wall, row = self.wall, self.row
        gates = ("covered_matched", "left_out", "quantity_agrees", "unit_agrees", "wrong_matches")
        others = ("duplicated_lines", "unpriced_with_match")
        for name, labels, lines, taken in (
            # The 13 or the 12 is a duplicate on the wall of 10 and a possible one on the wall nobody sized; it goes on the first.
            ("a wall of 10 and one nobody sized", (wall(10), wall(None)), (row(10), row(13, "r9"), row(12, "r9")), 0),
            # The 7 on the wall with only an unpriced line would leave none of the two unpriced; it goes on the other.
            ("two walls nobody sized, one unpriced", (wall(None), wall(None)), (row(10, "r9"), row(10, None), row(7, "r9", "lot")), 0),
        ):
            with self.subTest(name):
                read = {place: self.figures(labels, lines, [{0}, {1}, {place}]) for place in (0, 1)}
                self.assertNotEqual(*({key: read[place][key] for key in others} for place in (0, 1)))
                for listed, quoted in itertools.product(itertools.permutations(range(2)), itertools.permutations(range(3))):
                    found = self.figures(tuple(labels[place] for place in listed), tuple(lines[at] for at in quoted))
                    for place in (0, 1):
                        self.assertEqual({key: found[key] for key in gates}, {key: read[place][key] for key in gates}, (listed, quoted))
                    self.assertEqual({key: found[key] for key in others}, {key: read[taken][key] for key in others}, (listed, quoted))

    def test_objects_nobody_sized_each_get_the_line_that_can_only_be_theirs(self) -> None:
        labels = tuple(score.replace(self.wall(None), label_id=f"label-{number}") for number in (1, 2))
        lines = tuple(score.replace(self.row(10), number=number, line_id=f"line-{number}") for number in (1, 2))
        for either, only in (("line-1", "line-2"), ("line-2", "line-1")):
            for own in ("label-1", "label-2"):
                metrics = score.Scorer(score.Job("job-01", None, True, labels), lines).by_links({either: ("label-1", "label-2"), only: (own,)}).metrics
                self.assertEqual((metrics["covered_matched"], metrics["duplicated_lines"]), (score.Metric.measured(2, 2), score.Metric.measured(0, 2)))

    def test_a_line_a_person_named_for_one_object_can_be_part_of_it(self) -> None:
        # One row of the list names only its own object and has not its size. With the other row it makes up that object exactly,
        # or the other is a like one quoted too: only a person knows. The scorer took the second, so a right quote lost its size
        # and one that left an object out covered it (PR 579 G2 round 3 H3).
        wall, row = self.wall, self.row
        for labels, lines, settled in (
            ((wall(24), wall(8, excluded=True)), (row(16), row(8)), ((1, 1), (0, 1), (1, 1))),
            ((wall(3), wall(1, excluded=True)), (row(2), row(1)), ((1, 1), (0, 1), (1, 1))),
            ((wall(24), wall(12)), (row(12), row(12)), ((1, 2), (1, 2), (1, 2))),
            # Together they hold both walls, the second row a part of each: it stays 20 and 16 for the 24 when named so.
            ((wall(24), wall(12)), (row(20), row(16)), ((1, 2), (1, 2), (0, 2))),
            ((wall(24), wall(8)), (row(16), row(8)), ((1, 2), (1, 2), (1, 2))),
        ):
            for listed, quoted in itertools.product(itertools.permutations(range(2)), repeat=2):
                def found(links: list) -> dict | list:
                    return self.figures(tuple(labels[place] for place in listed), tuple(lines[at] for at in quoted),
                                        [{listed.index(place) for place in links[at]} for at in quoted])

                # Only the row that names both is asked about.
                self.assertEqual(found([{0}, {0, 1}]), [(lines[1].quantity, "r1", 2)], (labels, listed, quoted))
                figures = found([{0}, {0}])
                self.assertEqual(tuple((figures[key].count, figures[key].of) for key in self.KEYS[:3]), settled)

    def test_a_line_that_names_one_object_is_asked_about_only_where_it_decides_something(self) -> None:
        wall, row = self.wall, self.row
        for name, labels, lines, links, covered, left_out, sizes in (
            ("both named", (wall(24), wall(8)), (row(16), row(8)), [{0}, {1}], 2, 0, 1),
            ("one named, and all three quoted", (wall(24), wall(8)), (row(16), row(8), row(8)), [{0}, {0, 1}, {0, 1}], 2, 0, 2),
            ("one named that cannot be for the wall left out", (wall(1), wall(1), wall(2)), (row(2, "r9"), row(2, "r9")), [{0, 1, 2}, {0}], 0, 1, 1),
            ("the one kept out named, not the like one staff want", (wall(24), wall(24, excluded=True)), (row(5.77), row(24)), [{0, 1}, {1}], 1, 0, 0),
            ("rows of the walls' size, one named, none right", (wall(24), wall(24)), (row(24, "r9"), row(24, None), row(24, "r9")), [{0}, {0, 1}, {0, 1}], 0, 0, 1),
            ("a wall twice, beside a row named for the one kept out", (wall(12), wall(8, excluded=True)), (row(24), row(12), row(12)), [{1}, {0, 1}, {0, 1}], 1, 0, 0),
            # Which wall the second 36 is on top of, if any, makes the size of the other right or wrong.
            ("one of two rows of no wall's size named", (wall(24), wall(24)), (row(36, None), row(24), row(36, None)), [{0}, {0, 1}, {0, 1}], None, None, None),
        ):
            for listed, quoted in itertools.product(itertools.permutations(range(len(labels))), itertools.permutations(range(len(lines)))):
                with self.subTest(name, listed=listed, quoted=quoted):
                    figures = self.figures(tuple(labels[place] for place in listed), tuple(lines[at] for at in quoted),
                                           [{listed.index(place) for place in links[at]} for at in quoted])
                    found = (None,) * 3 if isinstance(figures, list) else tuple(figures[key].count for key in self.KEYS[:3])
                    self.assertEqual(found, (covered, left_out, sizes))


class WorseQuoteTests(unittest.TestCase):
    """No change that makes a quote worse raises a figure (PR 579 G2 H1, M1): leaving out a price, a wrong row, a size that fits
    nothing, a line dropped or one too many. Where the scorer asks a person instead, it has no figure to raise."""

    FITS_NOTHING = (0.713, 977.77, None)

    @staticmethod
    def right(line: score.Line, labels: tuple, places: Collection[int]) -> bool:
        """The line has a row that is right for every object it names."""
        return line.row_id is not None and all(line.row_id in labels[place].rows for place in places)

    def worse_quotes(self, labels: tuple, lines: tuple, links: list) -> Iterator[tuple[str, int, tuple, list]]:
        for at, line in enumerate(lines):
            sizes = (*self.FITS_NOTHING, *((line.quantity * 1.0371 + 0.011,) if line.quantity else ()))
            changed = [("size", score.replace(line, quantity=quantity)) for quantity in sizes]
            if self.right(line, labels, links[at]):
                changed += [("no price", score.replace(line, row_id=None)), ("wrong row", score.replace(line, row_id="r9"))]
            for kind, now in changed:
                yield kind, at, (*lines[:at], now, *lines[at + 1:]), links
            yield "dropped", at, (*lines[:at], *lines[at + 1:]), [*links[:at], *links[at + 1:]]
        every = set(range(len(labels)))
        for line in (EveryOrderTests.row(0.713), EveryOrderTests.row(977.77, "r9"), EveryOrderTests.row(0.713, None)):
            yield "one too many", len(lines), (*lines, line), [*links, every]

    def assert_never_better(self, labels: tuple, lines: tuple, links: list, only_these: frozenset = frozenset(), shuffle: Callable | None = None) -> int:
        """The worse quotes compared with this one."""
        def figures(lines: tuple, links: list, only_these: Collection[int]) -> dict | list:
            objects, quoted = list(range(len(labels))), list(range(len(lines)))
            if shuffle:
                shuffle(objects)
                shuffle(quoted)
            return EveryOrderTests.figures(tuple(labels[place] for place in objects), tuple(lines[place] for place in quoted),
                                           [{objects.index(place) for place in links[at]} for at in quoted],
                                           only_these=[now for now, at in enumerate(quoted) if at in only_these])

        def beside_a_said_one(at: int) -> bool:
            """Two lines share an object and a person said what one is for: without either, the other can be right for its own."""
            return any(links[at] & links[other] and only_these & {at, other} for other in range(len(lines)) if other != at)

        def half_of_one_kept_out(at: int) -> bool:
            """With others it makes up an object staff kept out: without it, one of those can be right for an object they want."""
            others = [line.quantity or 0 for place, line in enumerate(lines) if place != at]
            return any(label.excluded and label.quantity and any(math.isclose((lines[at].quantity or 0) + math.fsum(chosen), label.quantity)
                       for count in range(1, len(others) + 1) for chosen in itertools.combinations(others, count)) for label in labels)

        before, compared = figures(lines, links, only_these), 0
        if isinstance(before, list):
            return 0
        charged_twice: dict[int, bool] = {}
        for kind, at, worse, named in self.worse_quotes(labels, lines, links):
            said = {place - (place > at) for place in only_these if place != at} if kind == "dropped" else only_these
            after = figures(worse, named, said)
            if isinstance(after, list):
                continue
            never_up, never_down = ["covered_matched", "quantity_agrees", "unit_agrees"], ["left_out"]
            if kind in ("no price", "wrong row", "dropped"):
                if at not in charged_twice:
                    less = figures((*lines[:at], *lines[at + 1:]), [*links[:at], *links[at + 1:]], {place - (place > at) for place in only_these if place != at})
                    charged_twice[at] = before["duplicated_lines"].count > (0 if isinstance(less, list) else less["duplicated_lines"].count)
                # Without a line the report itself calls charged on top, or one of two for the same object, the other's size can be right.
                if charged_twice[at] or beside_a_said_one(at) or half_of_one_kept_out(at):
                    del never_up[1:]
            if kind in ("wrong row", "size"):
                never_down.append("wrong_matches")
            if kind == "one too many":
                # For an object that had no line, or none with a right row, the added line is not one too many: the object is no longer
                # left out, or now has its row. The guide says so. Its unit can be right, but its size fits nothing.
                if before["left_out"].count:
                    never_down.remove("left_out")
                    never_up.remove("unit_agrees")
                if worse[at].row_id == "r1" and before["covered_matched"].count != before["covered_matched"].of:
                    never_up.remove("covered_matched")
            compared += 1
            for key, sign in (*((key, 1) for key in never_up), *((key, -1) for key in never_down)):
                was, now = before[key].count, after[key].count
                if None not in (was, now) and (now - was) * sign > 0:
                    self.fail(f"{kind} at {at} moved {key} from {was} to {now}: {labels} {lines} {links} {only_these} -> {worse}")
        return compared

    def test_a_worse_quote_never_scores_better_in_any_order(self) -> None:
        # Every pair of these objects with every one or two of these lines, each order of both, linked to both.
        wall, row = EveryOrderTests.wall, EveryOrderTests.row
        compared = 0
        for labels in itertools.product((wall(24), wall(12), wall(12, "r2"), wall(None), wall(24, excluded=True)), repeat=2):
            for count in (1, 2):
                for lines in itertools.product((row(24), row(12), row(36), row(20), row(8, None), row(24, None), row(24, "r9")), repeat=count):
                    compared += self.assert_never_better(labels, lines, [{0, 1}] * count)
        self.assertGreater(compared, 3000)

    def test_a_worse_quote_never_scores_better_in_many_mixes(self) -> None:
        # Two or three objects and up to four lines, some linked to a few of them only and some for all they name.
        wall, row = EveryOrderTests.wall, EveryOrderTests.row
        chance = random.Random(579)
        mixes = ((wall(24), wall(12)), (wall(24), wall(24)), (wall(24), wall(12), wall(8)), (wall(36), wall(24), wall(12)), (wall(1), wall(1), wall(2)),
                 (wall(24), wall(None)), (wall(None), wall(None)), (wall(24), wall(12), wall(None)), (wall(24), wall(24, excluded=True)),
                 (wall(24), wall(12, excluded=True)), (wall(24), wall(12), wall(12, excluded=True)), (wall(24), wall(12, "r2")),
                 (wall(24), wall(12, "r1", "r2", mapping="alternatives")), (wall(24), wall(12, mapping="uncertain")), (wall(24), wall(24), wall(12)),
                 # What staff kept out, like one they want, once and twice, and sizes that add up in more than one way.
                 (wall(24), wall(24, excluded=True), wall(24, excluded=True)), (wall(1), wall(1), wall(1, excluded=True), wall(1, excluded=True)),
                 (wall(24), wall(12), wall(24, excluded=True)), (wall(12), wall(6, excluded=True), wall(6, excluded=True)),
                 (wall(24), wall(12), wall(36, excluded=True)), (wall(10), wall(10), wall(10), wall(20)), (wall(20), wall(10), wall(10, excluded=True)),
                 (wall(2), wall(2)), (wall(12), wall(24, excluded=True)),
                 # A line could move off an object that has a size but no unit (PR 579 G2 round 3 L13).
                 (score.replace(wall(1), unit=""), wall(4), wall(3)), (wall(12), score.replace(wall(6), unit=""), wall(6, "r2"), wall(12)))
        compared = 0
        for _ in range(5000):
            labels = chance.choice(mixes)
            every = range(len(labels))
            sizes = [label.quantity for label in labels if label.quantity]
            # Sizes of objects, of some together and of parts of one come up most: there the scorer has most to settle.
            sizes = [*sizes * 3, math.fsum(sizes), *(math.fsum(sizes[:2]) for _ in "ab"), 8, 16, 20, 10, 14, 5.77, 66.1]
            lines = tuple(row(chance.choice(sizes), chance.choice(("r1", "r1", "r1", None, None, "r2", "r9"))) for _ in range(chance.randint(1, 4)))
            links = [set(every) if chance.random() < 0.7 else set(chance.sample(every, chance.randint(1, len(every)))) for _ in lines]
            only_these = frozenset(place for place in range(len(lines)) if chance.random() < 0.15)
            compared += self.assert_never_better(labels, lines, links, only_these, chance.shuffle)
        self.assertGreater(compared, 8000)

    def test_a_worse_quote_never_scores_better_where_walls_are_charged_twice(self) -> None:
        # Two or three walls whose sizes do not add up to each other, each quoted right, two or three of them charged again
        # (PR 579 G2 round 4 H4). With walls of 24 and 12 the scorer asks, which hides a wrong answer.
        wall, row = EveryOrderTests.wall, EveryOrderTests.row
        chance, compared = random.Random(582), 0
        for sizes in ((12, 10), (3, 2), (24, 10), (60, 8), (10.5, 7.25)):
            compared += self.assert_never_better(tuple(map(wall, sizes)), tuple(map(row, (*sizes, *sizes))), [{0, 1}] * 4, shuffle=chance.shuffle)
        for _ in range(745):
            sizes = [chance.choice((chance.randint(2, 30), round(chance.uniform(2, 30), 1))) for _ in range(chance.randint(2, 3))]
            labels = tuple(wall(size, excluded=place > 0 and chance.random() < 0.15) for place, size in enumerate(sizes))
            again = [size if chance.random() < 0.7 else round(size * chance.choice((0.8, 1.1, 1.3, 2.2)), 2) for size in chance.choices(sizes, k=chance.randint(1, 3))]
            lines = (*(row(label.quantity) for label in labels if not label.excluded), *(row(size, chance.choice(("r1", "r1", "r1", "r1", None, "r9"))) for size in again))
            links = [set(range(len(sizes))) if chance.random() < 0.85 else {chance.randrange(len(sizes))} for _ in lines]
            compared += self.assert_never_better(labels, lines, links, shuffle=chance.shuffle)
        self.assertGreater(compared, 4000)
        # The same with some rows in another unit: that row has no wall's size, so it could be on top of either (PR 579 G2 round 5 H5).
        chance, compared = random.Random(584), 0
        for first, second in ((12, 10), (3, 2), (24, 10), (60, 8), (10.5, 7.25), (24, 12)):
            for lines in ((row(first, unit="lot"), row(second), row(second, unit="lot")), (row(second), row(second), row(first, unit="lot"), row(second, unit="lot"))):
                self.assert_never_better((wall(first), wall(second)), lines, [{0, 1}] * len(lines), shuffle=chance.shuffle)
        for _ in range(400):
            sizes = [chance.choice((chance.randint(2, 30), round(chance.uniform(2, 30), 1))) for _ in range(chance.randint(2, 3))]
            again = [size if chance.random() < 0.7 else round(size * chance.choice((0.8, 1.1, 1.3)), 2) for size in chance.choices(sizes, k=chance.randint(1, 2))]
            lines = tuple(row(size, unit=chance.choice(("sqm", "sqm", "lot"))) for size in (*sizes, *again))
            compared += self.assert_never_better(tuple(map(wall, sizes)), lines, [set(range(len(sizes)))] * len(lines), shuffle=chance.shuffle)
        self.assertGreater(compared, 1000)

    def test_a_right_quote_scores_as_right_in_any_lines(self) -> None:
        # Objects staff want, each with its right row and size: in a line each, some in one line together, one in several. Some lines
        # name only what they are for, and what the scorer asks is answered as its refusal says (PR 579 G2 rounds 2 and 3, H2 and H3).
        # Two like objects in two rows or in one row of 2 score the same (INT-SQAG-202612040008), whatever staff kept out.
        wall, row = EveryOrderTests.wall, EveryOrderTests.row
        chance, seen = random.Random(580), collections.Counter()
        for _ in range(8000):
            sizes = chance.choice(((24,), (1,), (24, 12), (1, 2), (24, 12, 36), (24, 12, 8), (24, 12, None), (10, 20, 30), (6, 12)))
            labels = [wall(chance.choice(sizes), excluded=chance.random() < 0.4) for _ in range(chance.randint(1, 5))]
            quoted = [place for place, label in enumerate(labels) if label.quantity and not label.excluded and chance.random() < 0.85]
            if not quoted:
                continue
            left, lines = chance.sample(quoted, len(quoted)), []
            while left:
                held, way = {left.pop()}, chance.random()
                if way < 0.3 and left:
                    held |= {left.pop() for _ in range(chance.randint(1, min(2, len(left))))}
                size = math.fsum(labels[place].quantity for place in held)
                if 0.3 <= way < 0.6:
                    part = chance.choice([size / 2, size / 3, *(one for one in (*sizes, 4, 8, 16) if one and one < size)])
                    lines.append((part, held))
                    size -= part
                lines.append((size, held))
            chance.shuffle(lines)
            every = set(range(len(labels)))
            links, only_these, figures = [held if chance.random() < 0.3 else every for _size, held in lines], set(), []
            for asked in range(len(lines) + 1):
                figures = EveryOrderTests.figures(tuple(labels), tuple(row(size) for size, _held in lines), links, only_these=only_these, asked_by_place=True)
                if not isinstance(figures, list) or not figures:
                    break
                links[figures[0]] = lines[figures[0]][1]
                only_these |= {figures[0]} if len(links[figures[0]]) > 1 else set()
            if isinstance(figures, list):
                # The list holds too many sizes.
                self.assertEqual(figures, [])
                continue
            seen.update(scored=1, asked=asked > 0, beside_kept_out=any(label.excluded for label in labels), named=any(len(named) < len(every) for named in links))
            wanted = sum(not label.excluded for label in labels)
            self.assertEqual([figures[key].count for key in ("covered_matched", "left_out", "quantity_agrees", "unit_agrees", "wrong_matches", "duplicated_lines")],
                             [len(quoted), wanted - len(quoted), len(quoted), len(quoted), 0, 0], (labels, lines, links, only_these))
        for kind, least in (("scored", 6000), ("asked", 1500), ("beside_kept_out", 4000), ("named", 3000)):
            self.assertGreater(seen[kind], least, kind)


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
            "status": "measured", "quote_lines": 6, "note_lines": 0, "lines_corrected": 5, "row_replaced": 1, "row_added": 1,
            "row_removed": 1, "priced_by_hand": 0, "marked_included": 0, "left_to_price_later": 1,
            "quantity_changed": 1, "unit_changed": 1, "line_removed": 1, "line_added": 1})
        self.assertIn("not proof", self.report["how_to_read"]["staff_corrections"])

    def app_outcome(self, variant: str | None) -> dict:
        """Five lines and two notes through the app's own outcome builder: as the AI left them (None), or after
        staff priced every line by hand (`manual`) or marked it Included. A note never goes to Output."""
        authority = {"version": 1, "variant": variant or "none",
                     **({"price": 500.0 if variant == "manual" else 0.0, "currency": "SGD"} if variant else {})}
        lines = [{"id": f"l{number}", "text": f"object {number} {CANARY}", "tag": "Custom" if variant else "Confirm",
                  "custom_pricing": True, "custom_confirmed": variant is not None, "quantity": 2, "unit": "nos"}
                 for number in range(1, 6)]
        notes = [{"id": f"n{number}", "text": f"to confirm {CANARY}", "tag": "Confirm", "note": True} for number in (1, 2)]
        rows = [{"source_basis_line_id": entry["id"], "section": "S", "description": entry["text"], "quantity": 2,
                 "unit": "nos", "pricing_keyword": "", "pricing_authority": authority} for entry in lines]
        return webapp.draft_quote_outcome({"project": {}, "line_items": rows, "quote_basis_sections": [
            {"id": "s", "title": "S", "lines": [*notes, *lines]}]}, frozenset(ROWS))

    def test_lines_staff_priced_by_hand_are_corrections_and_untouched_notes_are_not(self) -> None:
        # Staff priced all five by hand and the report said 0 of 5 corrected, with 2 removed (PR 565 G2 M4).
        for variant, key in (("manual", "priced_by_hand"), ("included", "marked_included"), (None, "line_removed")):
            with self.subTest(variant):
                code, report, printed = self.run_score([], [{**result(), "outcome": self.app_outcome(None), "staff_final": {
                    "same_draft": True, "outcome": self.app_outcome(variant)}}])
                self.assertEqual(code, 0, printed)
                self.out.unlink()
                corrections = report["quotes"][0]["staff_corrections"]
                self.assertEqual({name: count for name, count in corrections.items() if count},
                                 {"status": "measured", "quote_lines": 5, "note_lines": 2, "lines_corrected": 5, key: 5})

    def test_an_unpriced_line_with_a_row_that_staff_dropped_is_a_removal_not_a_note(self) -> None:
        quote = self.score([label(1, row="syn-001")], [line("a", "syn-001"), line("n", "syn-002", None, "", billable=False, status="unresolved")],
                           staff_final=self.staff_final(line("a", "syn-001")))
        self.assertEqual({key: count for key, count in quote["staff_corrections"].items() if count},
                         {"status": "measured", "quote_lines": 2, "lines_corrected": 1, "line_removed": 1})

    def test_a_hand_price_in_place_of_a_row_and_a_note_staff_sized_are_corrections(self) -> None:
        quote = self.score([label(1, row="syn-001")], [line("a", "syn-001"), line("n", None, None, "", billable=False)],
                           staff_final=self.staff_final(line("a", None, status="priced"), line("n", None, 3, "nos")))
        self.assertEqual({key: count for key, count in quote["staff_corrections"].items() if count}, {
            "status": "measured", "quote_lines": 2, "lines_corrected": 2, "row_removed": 1, "priced_by_hand": 1,
            "quantity_changed": 1, "unit_changed": 1})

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
        for said in ("job-01: one_stage 40 s, 0.25 USD", "job-02: one_stage 90.5 s, 0.5 USD",
                     "job-03: one_stage 10 s, cost not measured", "read the paired runs"):
            self.assertIn(said, printed)
        self.assertEqual(report["paired_runs"][2], {"job_id": "job-03", "runs": [
            {"engine": "one_stage", "draft": "drafted", "usd": None, "seconds": 10},
            {"engine": "two_stage", "draft": "missing", "usd": None, "seconds": None}]})

    def test_a_failed_draft_never_flatters_cost_time_or_sizes(self) -> None:
        # Every job both engines drafted costs more and takes longer on two_stage, which fails the dearest job
        # at once and for nothing (PR 565 G2 L2).
        costs = {"job-01": (0.1, 60), "job-02": (0.1, 60), "job-03": (0.1, 60), "job-04": (0.5, 200)}
        results = []
        for job_id, (usd, seconds) in costs.items():
            two = result(line("a", "syn-001"), job_id=job_id, engine="two_stage", ai={"cost_usd": usd + 0.01, "seconds": seconds + 10})
            results += [result(line("a", "syn-001"), job_id=job_id, ai={"cost_usd": usd, "seconds": seconds}),
                        two if job_id != "job-04" else {**two, "outcome": None, "ai": {"cost_usd": 0.02, "seconds": 0}}]
        code, report, printed = self.run_score(
            [job(label(1, row="syn-001", quantity=1, unit="nos"), job_id=job_id) for job_id in costs], results,
            [(job_id, engine, {"a": 1}) for job_id in costs for engine in score.ENGINES if (job_id, engine) != ("job-04", "two_stage")])
        self.assertEqual(code, 0, printed)
        one, two = report["engines"]
        # What the failed draft cost stays in the total, never in a mean.
        self.assertEqual(two["ai_cost"], {"status": "partly_measured", "quotes": 3, "usd_total": 0.35, "usd_mean": 0.11})
        self.assertEqual(two["ai_time"], {"status": "partly_measured", "quotes": 3, "seconds_mean": 70.0, "seconds_p95": 70})
        self.assertEqual(two["quantity_agrees"], {**measured(3, 4), "quotes": 4})
        self.assertEqual((one["ai_cost"]["status"], one["ai_time"]["status"]), ("measured", "measured"))
        # Like for like: only the three jobs both engines drafted, so the dear job two_stage failed flatters nobody.
        self.assertEqual(report["paired_cost"], {"status": "partly_measured", "jobs": 3, "engines": [
            {"engine": "one_stage", "usd_mean": 0.1}, {"engine": "two_stage", "usd_mean": 0.11}]})
        self.assertEqual(report["paired_time"], {"status": "partly_measured", "jobs": 3, "engines": [
            {"engine": "one_stage", "seconds_mean": 60.0, "seconds_p95": 60},
            {"engine": "two_stage", "seconds_mean": 70.0, "seconds_p95": 70}]})
        self.assertIn("mean cost on the 3 of 4 jobs both engines drafted: one_stage 0.1 USD; two_stage 0.11 USD", printed)
        self.assertIn("p95 time on the 3 of 4 jobs both engines drafted: one_stage 60 s; two_stage 70 s", printed)
        self.assertIn("job-04: one_stage 200 s, 0.5 USD; two_stage failed", printed)

    def test_a_finished_draft_that_cost_or_took_nothing_is_refused(self) -> None:
        for key in ("cost_usd", "seconds"):
            with self.subTest(key):
                quote = result(line("a", "syn-001"), ai={"cost_usd": 0.1, "seconds": 5, key: 0})
                self.assert_refused(f"results.results[0].ai.{key}", [job(label(1, row="syn-001"))], [quote])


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
        for said in ("two_stage: 3 jobs, 1 failed, 1 missing",
                     "job-01: one_stage 30 s, cost not measured; two_stage time not measured, cost not measured",
                     "job-02: one_stage 31 s, cost not measured; two_stage failed",
                     "job-03: one_stage 32 s, cost not measured; two_stage missing"):
            self.assertIn(said, printed)

    def test_an_engine_that_returned_nothing_is_named_and_counts_as_failed(self) -> None:
        # two_stage stopped before it wrote any result, and nothing in the report said so (PR 565 G2 L1).
        job_ids = ("job-01", "job-02", "job-03")
        code, report, printed = self.run_score([job(label(1, row="syn-001"), job_id=job_id) for job_id in job_ids],
                                               [result(line("a", "syn-001"), job_id=job_id) for job_id in job_ids],
                                               [(job_id, "one_stage", {"a": 1}) for job_id in job_ids])
        self.assertEqual(code, 0, printed)
        self.assertEqual([(entry["engine"], entry["no_results"], entry["missing"], entry["covered_matched"]) for entry in report["engines"]],
                         [("one_stage", False, 0, {**measured(3, 3), "quotes": 3}), ("two_stage", True, 3, {**measured(0, 3), "quotes": 3})])
        self.assertIn("two_stage: returned nothing, so all 3 jobs count as failed", printed)

    def test_a_total_over_only_some_of_the_jobs_says_so(self) -> None:
        # The first job has an object with a row. The second has none so far, but somebody still has to say what its reference
        # holds for the one object, or whether there are more.
        for second in (job(label(1), job_id="job-02"), job(label(1, row=None), job_id="job-02", all_scope=False)):
            with self.subTest(all_scope=second["all_scope"]):
                code, report, printed = self.run_score([job(label(1, row="syn-001")), second], [
                    result(line("a", "syn-001")), result(line("a", None), job_id="job-02")], [
                    ("job-01", "one_stage", {"a": 1}), ("job-02", "one_stage", {"a": 1})])
                self.assertEqual(code, 0, printed)
                self.out.unlink()
                self.assertEqual(report["engines"][0]["covered_matched"], {**partly(1, 1), "quotes": 1})
                self.assertNotIn("No object to be quoted has a row of its own", printed)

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

    def test_labels_changed_after_the_run_do_not_match_the_posted_digest(self) -> None:
        # Label 2 is rewritten to the row the engine chose, then the chain and links are made again (PR 565 G2 M5).
        answer, links = [result(line("a", "syn-001"), line("b", "syn-009"))], [("job-01", "one_stage", {"a": 1, "b": 2})]
        before, after = ([job(label(1, row="syn-001"), label(2, row=row))] for row in ("syn-002", "syn-009"))
        code, report, printed = self.run_score(before, answer, links)
        self.assertEqual(code, 0, printed)
        # Without a posted digest the score says that it proves no freeze, and prints the digest to compare.
        self.assertEqual(report["labels_frozen"], "not_checked")
        self.assertIn("not checked against a digest posted before the run", printed)
        posted = report["label_files"][-1]["digest"]
        self.assertIn(posted, printed)
        self.out.unlink()
        self.assert_refused("--posted-digest is not the digest of the last label file", after, answer, links, posted=posted)
        self.assert_refused("--posted-digest must be sha256:", before, answer, links, posted=f"digest {CANARY}")
        code, report, printed = self.run_score(before, answer, links, posted=posted)
        self.assertEqual((code, report["labels_frozen"], report["quotes"][0]["wrong_matches"]),
                         (0, "matches_posted_digest", measured(1, 2)), printed)

    def test_only_the_last_label_file_s_digest_proves_the_labels_final(self) -> None:
        # The scope file stays the same however its objects' rows are rewritten later.
        jobs, answer = [job(label(1, row="syn-001"))], [result(line("a", "syn-001"))]
        files = self.label_files([stage_file(stage, jobs) for stage in score.STAGES])
        for path in files[:-1]:
            self.assert_refused("--posted-digest is not the digest of the last label file", jobs, answer, posted=digest_of(path))
        self.assertEqual(self.run_score(jobs, answer, posted=digest_of(files[-1]))[0], 0)

    def checked(self, jobs: list[dict]) -> str:
        """What a check of the label files alone prints, before any engine ran."""
        files = self.label_files([stage_file(stage, jobs) for stage in score.STAGES])
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.assertEqual(score.main(["--labels", *map(str, files), "--reference", str(REFERENCE_FILE)]), 0)
        return printed.getvalue()

    def test_what_would_leave_a_gate_without_an_answer_is_named_before_the_run(self) -> None:
        jobs = [job(label(1, row="syn-001", quantity=1, unit="nos"), label(2, row="syn-003", excluded=True), job_id=f"job-{number:02d}")
                for number in range(1, 4)]
        self.assertNotIn("Still open", self.checked(jobs))
        jobs[1]["labels"][0] = label(1, quantity=1, unit="nos")
        jobs[2]["all_scope"] = False
        said = ("Still open, so some figures stay partly measured and cannot answer a gate: undecided (uncertain): job-02 label-1; "
                "not every object listed: job-03.")
        self.assertIn(said, self.checked(jobs))
        code, report, printed = self.run_score(jobs, [result(line("a", "syn-001"), job_id=one["job_id"]) for one in jobs],
                                               [(one["job_id"], "one_stage", {"a": 1}) for one in jobs])
        self.assertEqual((code, report["open_points"], report["unsized"]), (0, [
            {"job_id": "job-02", "label_id": "label-1", "point": "undecided"}, {"job_id": "job-03", "label_id": None, "point": "scope_not_listed"}], []), printed)
        self.assertIn(said, printed)
        self.assertEqual(report["engines"][0]["covered_matched"]["status"], "partly_measured")

    def test_objects_nobody_could_size_are_named_and_left_out_of_the_size_figures_for_both_engines(self) -> None:
        # The owner's answer (INT-SQAG-202612170001): one such object no longer keeps every size figure partly measured (PR 565 G2 L14).
        labels = [label(1, row="syn-001", quantity=1, unit="nos"), label(2, row="syn-002"), label(3, row="syn-003", quantity=2),
                  label(4, row="syn-004", unit="sqm"), label(5, row="syn-005", excluded=True)]
        jobs = [job(*labels), job(label(1, row="syn-001", quantity=3, unit="nos"), job_id="job-02")]
        unsized = [{"job_id": "job-01", "label_id": f"label-{number}", "missing": missing}
                   for number, missing in ((2, "quantity_and_unit"), (3, "unit"), (4, "quantity"))]
        said = ("Nobody could size these, so the quantity or unit figures leave them out, for both engines alike: no quantity: job-01 label-4; "
                "no unit: job-01 label-3; no quantity and no unit: job-01 label-2.")
        self.assertIn(said, self.checked(jobs))
        # One engine quotes them all, with any size; the other leaves all three out. Only what needs no size tells them apart.
        every, few = {"a": 1, "b": 2, "c": 3, "d": 4}, {"a": 1}
        code, report, printed = self.run_score(jobs, [
            result(line("a", "syn-001"), line("b", "syn-002", 7, "lot"), line("c", "syn-003", 2, "nos"), line("d", "syn-004", 9, "sqm")),
            result(line("a", "syn-001"), engine="two_stage"),
            *(result(line("a", "syn-001", 3), job_id="job-02", engine=engine) for engine in score.ENGINES),
        ], [("job-01", "one_stage", every), ("job-01", "two_stage", few), *(("job-02", engine, {"a": 1}) for engine in score.ENGINES)])
        self.assertEqual((code, report["unsized"], report["open_points"]), (0, unsized, []), printed)
        self.assertIn(said, printed)
        self.assertNotIn("Still open", printed)
        one, two = report["engines"]
        self.assertEqual([one[key] for key in ("quantity_agrees", "unit_agrees", "covered_matched", "left_out")],
                         [{**figure, "quotes": 2} for figure in (measured(3, 3), measured(3, 3), measured(5, 5), measured(0, 5))])
        # The object with a quantity but no unit is judged by its quantity, and the one with only a unit by that.
        self.assertEqual([two[key] for key in ("quantity_agrees", "unit_agrees", "covered_matched", "left_out")],
                         [{**figure, "quotes": 2} for figure in (measured(2, 3), measured(2, 3), measured(2, 5), measured(3, 5))])
        self.assertTrue(all(one[key]["of"] == two[key]["of"] for key in ("quantity_agrees", "unit_agrees")))
        self.assertNotIn("sized", report["how_to_read"]["partly_measured"])

    def test_a_job_where_nobody_could_size_anything_leaves_the_size_figures_measured(self) -> None:
        # Such a job kept them partly measured for every job and both engines, without a word (PR 579 G2 round 2 L8).
        jobs = [job(label(1, row="syn-001", quantity=3, unit="sqm")), job(label(1, row="syn-001"), label(2, row="syn-002", quantity=4, unit="sqm", excluded=True), job_id="job-02"),
                job(label(1, row="syn-001", quantity=2), job_id="job-03")]
        quotes = [result(line("a", "syn-001", size, "sqm"), job_id=one["job_id"], engine=engine)
                  for one, size in zip(jobs, (3, 9, 2)) for engine in score.ENGINES]
        links = [(one["job_id"], engine, {"a": 1}) for one in jobs for engine in score.ENGINES]
        code, report, printed = self.run_score(jobs, quotes, links)
        self.assertEqual(code, 0, printed)
        for engine in report["engines"]:
            self.assertEqual([engine[key] for key in ("quantity_agrees", "unit_agrees", "covered_matched")],
                             [{**measured(2, 2), "quotes": 2}, {**measured(1, 1), "quotes": 1}, {**measured(3, 3), "quotes": 3}])
        # With no size in any job there is nothing to say, which is never a zero or a full score.
        code, report, printed = self.run_fresh(jobs[1:2], [quote for quote in quotes if quote["job_id"] == "job-02"], links[2:4])
        self.assertEqual((code, report["engines"][0]["quantity_agrees"]), (0, {**NOT_MEASURED, "quotes": 0}), printed)

    def test_a_job_without_any_row_leaves_the_covered_figures_measured(self) -> None:
        # One such job kept them partly measured for every job and both engines, so no gate could be answered (PR 579 G2 L15).
        said = ("No object to be quoted has a row of its own in these jobs, so the covered figures leave them out, for both engines "
                "alike: job-02, job-03.")
        jobs = [job(label(1, row="syn-001"), label(2, row="syn-002")),
                job(label(1, row=None), label(2, row="syn-001", excluded=True), label(3, excluded=True), job_id="job-02"),
                job(label(1, derived_from=["syn-003", "syn-004"]), job_id="job-03")]
        self.assertIn(said, self.checked(jobs))
        quotes = [result(*lines, job_id=one["job_id"], engine=engine) for engine in score.ENGINES for one, lines in zip(
            jobs, ([line("a", "syn-001"), line("b", "syn-009" if engine == "two_stage" else "syn-002")], [line("a", None)], [line("a", None)]))]
        links = [(one["job_id"], engine, {"a": 1, "b": 2} if one is jobs[0] else {"a": 1}) for engine in score.ENGINES for one in jobs]
        code, report, printed = self.run_score(jobs, quotes, links)
        self.assertEqual(code, 0, printed)
        self.assertIn(said, printed)
        for engine, right in zip(report["engines"], (2, 1)):
            self.assertEqual([engine[key] for key in ("covered_matched", "missed", "left_out_with_match", "unpriced_with_match")],
                             [{**measured(count, 2), "quotes": 1} for count in (right, 2 - right, 0, 0)])
            self.assertEqual([engine[key] for key in ("abstained", "derivation_unpriced", "left_out")],
                             [{**measured(1, 1), "quotes": 1}, {**measured(1, 1), "quotes": 1}, {**measured(0, 4), "quotes": 3}])
        # With no such object in any job there is nothing to say, which is never a zero or a full score.
        code, report, printed = self.run_fresh(jobs[1:], [quote for quote in quotes if quote["job_id"] != "job-01"],
                                               [link for link in links if link[0] != "job-01"])
        self.assertEqual((code, report["engines"][0]["covered_matched"]), (0, {**NOT_MEASURED, "quotes": 0}), printed)

    def test_a_size_too_small_to_compare_is_refused_with_its_place(self) -> None:
        # It ended the scoring in `error: ZeroDivisionError`, after the digest was posted (PR 579 G2 round 2 L10).
        objects, lines = [label(1, row="syn-001", quantity=24, unit="sqm"), label(2, row="syn-001", quantity=12, unit="sqm")], [line("a", "syn-001", 36, "sqm"), line("b", "syn-001", 5, "sqm")]
        links = [("job-01", "one_stage", {"a": (1, 2), "b": (1, 2)})]
        said = ".quantity is too small to be a size: it must be at least 0.000001"
        tiny = [objects[0], label(2, row="syn-001", quantity=0.0000004, unit="sqm")]
        self.assert_refused(f"scope labels.jobs[0].labels[1]{said}", [job(*tiny)], [result(*lines)], links)
        self.assert_refused(f"confirmed labels.jobs[0].labels[1]{said}", [job(*tiny)], [result(*lines)], links, stages=score.STAGES[2:])
        self.assert_refused(f"]{said}", [job(*objects)], [result(lines[0], line("b", "syn-001", 0.0000004, "sqm"))], links)
        self.assertEqual(self.score(objects, [line("a", "syn-001", 24, "sqm"), line("b", "syn-001", 0.000001, "sqm")], links[0][2])["covered_matched"], measured(2, 2))

    def test_jobs_the_owner_has_not_confirmed_are_said(self) -> None:
        _code, _report, printed = self.run_score(
            [job(label(1, row="syn-001")), job(label(1, row="syn-001"), job_id="job-02", owner_confirmed=False)],
            [result(line("a", "syn-001"))])
        self.assertIn("The owner confirmed 1 of 2 jobs", printed)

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
            ("a link that is no label", "links.quotes[0].lines[0].label_id[0]",
             [good], [quote], [("job-01", "one_stage", {"a": (CANARY,)})]),
            ("one label twice on a line", "links.quotes[0].lines[0].label_id[1]",
             [good], [quote], [("job-01", "one_stage", {"a": (1, 1)})]),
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

    def test_a_refusal_says_where_and_what_in_plain_words(self) -> None:
        good = stage_file("scope", [job(label(1, row="syn-001", quantity=2, unit="nos"), label(2, row=None))])
        lines = json.dumps({"previous_digest": None, **good}, indent=1).split("\n")
        second = next(index for index, text in enumerate(lines) if "label-2" in text)
        entry = good["jobs"][0]["labels"][0]

        def changed(**fields: object) -> bytes:
            return json.dumps({"previous_digest": None, **good, "jobs": [{**good["jobs"][0], "labels": [{**entry, **fields}]}]}).encode()

        comma = [*lines[:second], lines[second].replace(",", ""), *lines[second + 1:]]
        # A field typed twice: JSON keeps the last one silently, so a second size or labels list would replace the first (PR 579 G2 L7).
        size = next(index for index, text in enumerate(lines) if '"quantity"' in text)
        size_twice = [*lines[:size + 1], lines[size].replace("2", "3"), *lines[size + 1:]]
        end = lines.index("   ]")
        labels_twice = [*lines[:end], "   ],", '   "labels": []', *lines[end + 1:]]
        named_twice = [*lines[:second + 1], *[f'     "{CANARY}": 1,'] * 2, *lines[second + 1:]]
        # An empty { } or [ ] on the way to the second one, with and without space inside it (PR 612 G2 L4).
        after_empty = {shown: [*lines[:size], f'     "{CANARY}": {shown},', *size_twice[size:]] for shown in ("{}", "[]", "{ }", "[ ]", "[[], {}]")}
        twice = "--labels file 1 holds one field twice in the same { } group, the second time at line"
        for name, content, said in (
            ("a missing comma", "\n".join(comma).encode(), f"--labels file 1 stops making sense as JSON at line {second + 2}, column"),
            ("a size typed twice", "\n".join(size_twice).encode(), f"{twice} {size + 2}, column 6: keep one of them"),
            ("a second labels list", "\n".join(labels_twice).encode(), f"{twice} {end + 2}, column 4: keep one of them"),
            ("a field nobody knows, typed twice", "\n".join(named_twice).encode(), f"{twice} {second + 3}, column 6: keep one of them"),
            ("a size typed twice in UTF-16", "\n".join(size_twice).encode("utf-16"), f"{twice} {size + 2}, column 6: keep one of them"),
            *((f"a size typed twice after an empty {shown}", "\n".join(typed).encode(), f"{twice} {size + 3}, column 6: keep one of them")
              for shown, typed in after_empty.items()),
            ("another encoding", "\n".join([*lines[:3], f'"{CANARY} caf\u00e9"']).encode("latin-1"), "--labels file 1 holds a character it cannot read at line 4"),
            ("no such file", None, "--labels file 1 cannot be opened"),
            ("a quantity of nothing", changed(quantity=0), "scope labels.jobs[0].labels[0].quantity must be a number above 0"),
            ("a made-up label id", changed(label_id=CANARY), "scope labels.jobs[0].labels[0].label_id must be label-<number>"),
            ("a field of another stage", changed(**{CANARY: 1}), "scope labels.jobs[0].labels[0] holds a field that does not belong there: field 5 of 5"),
            ("a field left out", json.dumps({**good, "jobs": [{"job_id": "job-01", "labels": []}], "previous_digest": None}).encode(),
             "scope labels.jobs[0] lacks all_scope_listed"),
        ):
            with self.subTest(name):
                path = self.dir / "typed.json"
                path.write_bytes(content) if content is not None else path.unlink()
                printed = io.StringIO()
                with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
                    code = score.main(["--labels", str(path), "--reference", str(REFERENCE_FILE)])
                self.assertEqual(code, 2)
                self.assertIn(said, printed.getvalue())
                self.assertNotIn(CANARY, printed.getvalue())

    def test_an_unreadable_file_prints_no_content(self) -> None:
        broken = self.dir / "broken.json"
        broken.write_text(f'{{"{CANARY}', encoding="utf-8")
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            code = score.main(["--labels", str(broken), "--results", str(broken), "--reference", str(REFERENCE_FILE),
                               "--out", str(self.out)])
        self.assertEqual((code, self.out.exists()), (2, False))
        self.assertNotIn(CANARY, printed.getvalue())


class GuideExampleTests(unittest.TestCase):
    """The labelling guide's made-up example, through the very commands the guide gives (PR 565 G2 L8)."""

    GUIDE = existing.ROOT / "docs" / "quote-engine-score.md"
    EXAMPLE = existing.ROOT / "docs" / "examples" / "quote-engine-score"
    COMMAND = "python ../../../scripts/score_quote_engine.py "

    def test_every_command_of_the_guide_works_on_the_example(self) -> None:
        guide = self.GUIDE.read_text(encoding="utf-8")
        commands = [entry.strip() for entry in guide.splitlines() if entry.strip().startswith(self.COMMAND)]
        self.assertEqual((self.EXAMPLE / self.COMMAND.split()[1]).resolve(), Path(score.__file__).resolve())
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for path in self.EXAMPLE.iterdir():
            (folder / path.name).write_bytes(path.read_bytes())
        digests = {path.stem: digest_of(path) for path in folder.iterdir()}
        digests["reference"] = webapp.pricing_reference_catalog_digest(
            json.loads((folder / "pricing-reference.json").read_text(encoding="utf-8")))
        # One command per step: after each label file, after the run, after linking, then the score.
        shown = [("reference",), ("scope",), ("mapped",), ("confirmed",), ("results",), ()]
        self.assertEqual(len(commands), len(shown))
        for command, names in zip(commands, shown):
            with self.subTest(command):
                printed = io.StringIO()
                arguments = command.removeprefix(self.COMMAND).split()
                with contextlib.chdir(folder), contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
                    code = score.main(arguments)
                self.assertEqual(code, 0, printed.getvalue())
                for name in names:
                    self.assertIn(digests[name], printed.getvalue())
                self.assertEqual((folder / "score.json").exists(), "--out" in arguments)
        self.assertEqual(arguments[arguments.index("--posted-digest") + 1], digests["confirmed"])
        self.assertEqual(json.loads((folder / "score.json").read_text(encoding="utf-8"))["labels_frozen"], "matches_posted_digest")
        # The guide shows what the last command prints about each engine.
        for entry in printed.getvalue().splitlines():
            if entry.startswith(("one_stage:", "two_stage:")):
                self.assertIn(entry, guide)

    def test_the_guide_names_a_reported_figure_for_each_owner_gate(self) -> None:
        gates = self.GUIDE.read_text(encoding="utf-8").split("## Which figure answers which gate")[1].split("\n## ")[0]
        for figure in ("covered_matched", "wrong_matches", "quantity_agrees", "unit_agrees", "paired_cost", "paired_time"):
            self.assertIn(f"`{figure}`", gates)
            self.assertTrue(figure in score.METRICS or figure in score.REPORT.shape, figure)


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
                          "derivation_unpriced": (0, 1), "uncertain_labels": (0, 10), "left_out": (1, 9), "duplicated_lines": (1, 11), "invented_unpriced": (0, 11),
                          "quantity_agrees": (4, 6), "unit_agrees": (6, 6)},
            "two_stage": {"covered_matched": (6, 6), "missed": (0, 6), "left_out_with_match": (0, 6), "unpriced_with_match": (0, 6),
                          "wrong_matches": (0, 6), "unjudged_matches": (0, 6), "excluded_scope_matches": (0, 1), "abstained": (2, 2),
                          "derivation_unpriced": (1, 1), "uncertain_labels": (0, 10), "left_out": (0, 9), "duplicated_lines": (0, 9), "invented_unpriced": (0, 9),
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
