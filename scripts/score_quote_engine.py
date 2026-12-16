#!/usr/bin/env python3
"""Score AI quotes against labels a person made (offline; no database, no AI call).

It reads, per job and per draft engine, the quote outcome the engine produced
(`webapp/quote_outcome.py`) and labels a person made in three frozen stages: the objects seen in the
renders, each object's row in the full pricing reference, and the list reconciled with staff's final
quote. It counts matches, misses, wrong matches, abstentions, scope left out, duplicated scope, sizes,
staff corrections, value difference, AI cost and time. File formats and the meaning of every figure:
docs/quote-engine-score.md.

A figure whose labels or inputs are missing is `not_measured` with null values, never zero, and one that
rests on labels nobody settled is `partly_measured`. A failed or missing draft is scored as a quote with
nothing in it, never dropped, and an engine that returned nothing is named. Matches are judged line by
line only when a person has linked the quote's lines to the labels (--links); without links the matched
rows are compared as a set, and those figures are `partly_measured`.

Labels must be final before the run: --posted-digest takes the last label file's digest as it was posted
then, and labels that do not match it are refused. Without --out the command only checks the files it is
given and prints their digests.

The report is ids, counts, digests, percentages, and AI cost and time only: its shape refuses
anything else, and refusals name the place in the file, never the value.

    python scripts/score_quote_engine.py --labels scope.json mapped.json confirmed.json \\
      --results results.json --reference pricing-reference.json [--links links.json] \\
      [--posted-digest sha256:<digest>] --out <evidence path>.json

Exit codes: 0 report written, or the files checked; 2 an input was refused (or --out exists); 1 any other
error, printed as its type name only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import counts_report  # noqa: E402
from webapp import quote_engine  # noqa: E402
from webapp import quote_outcome  # noqa: E402
from webapp import server  # noqa: E402

LABELS_SCHEMA = "sqag-quote-labels/v1"
RESULTS_SCHEMA = "sqag-quote-results/v1"
LINKS_SCHEMA = "sqag-quote-links/v1"
REPORT_SCHEMA = "sqag-quote-engine-score/v1"

ENGINES = ("one_stage", "two_stage")
# The label files, in the order they are made; each names the digest of the one before it.
STAGES = ("scope", "mapped", "confirmed")
# What a person found in the full reference for an object. A match to the source row of a derivation_only
# object is wrong: that row prices something else until a worked-out price exists.
MAPPINGS = ("direct", "alternatives", "derivation_only", "no_row", "uncertain")
DRAFTS = ("drafted", "failed", "missing")
ALIGNMENTS = ("links", "row_ids", "no_quote", "no_labels")
STATUSES = ("measured", "partly_measured", "not_measured")
TO_CHECK = ("wrong_match", "unjudged_match", "unpriced_with_match", "left_out", "duplicated_line", "possible_duplicate", "wrong_size")
# What staff put in place of a reference price, by the final line's price status.
STAFF_PRICES = {"priced": "priced_by_hand", "included": "marked_included", "deferred": "left_to_price_later"}
CORRECTIONS = ("row_replaced", "row_added", "row_removed", *STAFF_PRICES.values(), "quantity_changed", "unit_changed",
               "line_removed", "line_added")
CORRECTION_COUNTS = ("quote_lines", "note_lines", "lines_corrected", *CORRECTIONS)
FREEZE = ("matches_posted_digest", "not_checked")
METRICS = ("covered_matched", "missed", "left_out_with_match", "unpriced_with_match", "wrong_matches", "unjudged_matches",
           "excluded_scope_matches", "abstained", "derivation_unpriced", "uncertain_labels", "left_out", "duplicated_lines",
           "quantity_agrees", "unit_agrees")
HOW_TO_READ = {
    "not_measured": "Not measured means unknown, never zero: a label kind, a link or an input is missing.",
    "partly_measured": "Partly measured counts rest on labels that are not all settled, listed or sized, cover only some "
                       "jobs, or compare rows as a set without links, where two swapped rows look right. They prove no target.",
    "staff_corrections": "Staff correcting nothing is not proof of no wrong matches.",
    "seconds_p95": "With fewer than 20 times the nearest-rank p95 is the slowest one: read the paired runs.",
}

PATTERNS = {
    # Both id shapes are neutral: a slug could hold a customer's name.
    "job": re.compile(r"job-[0-9]{1,4}|quote-[0-9a-f]{24}"),
    "label": re.compile(r"label-[0-9]{1,4}"),
    "digest": re.compile(r"sha256:[a-f0-9]{64}"),
    "stamp": re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"),
    "text": re.compile(r"[^\r\n]{1,300}"),
}
SIZE_SHAPE = {"label_id": "label", "seen_as": "text?", "quantity": "positive?", "unit": "text?"}
MAPPING_SHAPE = {"mapping": ("enum", set(MAPPINGS)), "rows": ["text"]}


def _stage_shape(stage: str, job: dict[str, Any], label: dict[str, Any]) -> counts_report.Shape:
    return counts_report.Shape({
        "schema": ("const", LABELS_SCHEMA), "stage": ("const", stage), "previous_digest": "digest?",
        "jobs": [{"job_id": "job", **job, "labels": [label]}]}, PATTERNS, f"{stage} labels")


STAGE_SHAPES = {
    # Made before anyone opens the reference, so this file has no place for a row.
    "scope": _stage_shape("scope", {"all_scope_listed": "bool"}, SIZE_SHAPE),
    "mapped": _stage_shape("mapped", {"reference_digest": "digest"}, {"label_id": "label", **MAPPING_SHAPE}),
    "confirmed": _stage_shape("confirmed", {"reference_digest": "digest", "owner_confirmed": "bool"},
                              {**SIZE_SHAPE, **MAPPING_SHAPE, "excluded": "bool?"}),
}
# Read with every `label_id` as a list: none, one, or the like objects the line stands for together.
LINE_LINKS = [{"line_id": "text", "label_id": ["label"]}]
LINKS_SHAPE = counts_report.Shape({
    "schema": ("const", LINKS_SCHEMA), "labels_digest": "digest", "results_digest": "digest",
    "quotes": [{"job_id": "job", "engine": ("enum", set(ENGINES)), "lines": LINE_LINKS,
                # The staff-final quote's lines, when its value is to be compared line by line.
                "staff_lines": ("nullable", LINE_LINKS)}],
}, PATTERNS, "links")
RESULT_SHAPE = counts_report.Shape({
    "job_id": "job", "engine": ("enum", set(ENGINES)), "reference_digest": "digest",
    # null: the draft failed. An outcome is read with LINE_SHAPE below.
    "outcome": "any",
    "ai": ("nullable", {"cost_usd": "amount?", "seconds": "amount?"}),
    "staff_final": ("nullable", {"same_draft": "bool", "outcome": "any"}),
}, PATTERNS)
# The fields the scorer uses of one quote outcome line; the line may hold more.
LINE_SHAPE = counts_report.Shape({
    "line_id": "text", "price_ref_id": "text?", "quantity": "number?", "unit": "any", "amount": "number?",
    "price_status": ("enum", set(quote_outcome.PRICE_STATUSES)), "billable": "bool",
}, PATTERNS)

METRIC_SHAPE = {"status": ("enum", set(STATUSES)), "count": "count?", "of": "count?", "pct": "pct?"}
CORRECTIONS_SHAPE = {"status": ("enum", set(STATUSES)), **{key: "count?" for key in CORRECTION_COUNTS}}
REPORT = counts_report.Shape({
    "schema": ("const", REPORT_SCHEMA), "generated_at": "stamp",
    "label_files": [{"stage": ("enum", set(STAGES)), "digest": "digest"}],
    "labels_frozen": ("enum", set(FREEZE)), "results_digest": "digest", "links_digest": "digest?",
    "how_to_read": {key: ("const", text) for key, text in HOW_TO_READ.items()},
    "references": [{"digest": "digest", "row_count": "count"}],
    "labelled_jobs": "count", "owner_confirmed_jobs": "count",
    # What changed after the objects were listed and looked up; null without all three stages.
    "reconciled": ("nullable", {"labels_added": "count", "labels_changed": "count"}),
    # Every job beside every engine, failures included.
    "paired_runs": [{"job_id": "job", "runs": [{"engine": ("enum", set(ENGINES)), "draft": ("enum", set(DRAFTS)),
                                                "usd": "amount?", "seconds": "amount?"}]}],
    # Like for like: only the jobs every engine drafted with the figure known.
    "paired_cost": {"status": ("enum", set(STATUSES)), "jobs": "count", "engines": [
        {"engine": ("enum", set(ENGINES)), "usd_mean": "amount?"}]},
    "paired_time": {"status": ("enum", set(STATUSES)), "jobs": "count", "engines": [
        {"engine": ("enum", set(ENGINES)), "seconds_mean": "amount?", "seconds_p95": "amount?"}]},
    "engines": [{
        "engine": ("enum", set(ENGINES)), "no_results": "bool", "quotes": "count", **{draft: "count" for draft in DRAFTS},
        **{key: {**METRIC_SHAPE, "quotes": "count"} for key in METRICS},
        "staff_corrections": {**CORRECTIONS_SHAPE, "quotes": "count"},
        "value_difference": {"status": ("enum", set(STATUSES)), "quotes": "count", "mean_abs_pct": "amount?"},
        "line_value_difference": {"status": ("enum", set(STATUSES)), "quotes": "count", "mean_pct": "amount?"},
        "ai_cost": {"status": ("enum", set(STATUSES)), "quotes": "count", "usd_total": "amount?", "usd_mean": "amount?"},
        "ai_time": {"status": ("enum", set(STATUSES)), "quotes": "count", "seconds_mean": "amount?", "seconds_p95": "amount?"},
    }],
    "quotes": [{
        "job_id": "job", "engine": ("enum", set(ENGINES)), "draft": ("enum", set(DRAFTS)), "reference_digest": "digest?",
        "alignment": ("enum", set(ALIGNMENTS)), "label_stage": ("nullable", ("enum", set(STAGES))), "owner_confirmed": "bool",
        "quote_lines": "count", "priced_from_reference": "count",
        **{key: METRIC_SHAPE for key in METRICS},
        "to_check": ("nullable", [{"result": ("enum", set(TO_CHECK)), "label_id": "label?", "line_number": "count?"}]),
        "staff_corrections": CORRECTIONS_SHAPE,
        "value_difference": {"status": ("enum", set(STATUSES)), "pct": "number?"},
        "line_value_difference": {"status": ("enum", set(STATUSES)), "pct": "amount?"},
        "ai_cost": {"status": ("enum", set(STATUSES)), "usd": "amount?"},
        "ai_time": {"status": ("enum", set(STATUSES)), "seconds": "amount?"},
    }],
}, PATTERNS)


class InputRefused(Exception):
    """An input file is not what the scorer reads; the message names a place, never a value."""


@dataclass(frozen=True)
class Metric:
    """A count out of a base, or unknown."""

    status: str
    count: int | None = None
    of: int | None = None

    @classmethod
    def measured(cls, count: int, of: int, *, partly: bool = False) -> "Metric":
        return cls("partly_measured" if partly else "measured", count, of)

    @classmethod
    def total(cls, parts: Iterable["Metric"]) -> tuple["Metric", int]:
        """The sum over the quotes that measured it, and how many did."""
        parts = list(parts)
        known = [part for part in parts if part.status != "not_measured"]
        if not known:
            return NOT_MEASURED, 0
        partly = len(known) < len(parts) or any(part.status == "partly_measured" for part in known)
        return cls.measured(sum(part.count for part in known), sum(part.of for part in known), partly=partly), len(known)

    def as_report(self) -> dict[str, Any]:
        # Rounded down, so 94.99 per cent never reads as a met target of 95.
        pct = self.count * 1000 // self.of / 10 if self.of else None
        return {"status": self.status, "count": self.count, "of": self.of, "pct": pct}


NOT_MEASURED = Metric("not_measured")


def total_status(known: int, quotes: int) -> str:
    return "not_measured" if not known else "measured" if known == quotes else "partly_measured"


@dataclass(frozen=True)
class Reference:
    """One captured pricing reference: the ids a label or a quote line may name."""

    digest: str
    row_ids: frozenset[str]
    currency: str

    @classmethod
    def read(cls, path: Path, name: str) -> "Reference":
        _digest, value = read_json(path, name)
        digest = server.pricing_reference_catalog_digest(value) if isinstance(value.get("items"), list) else ""
        if not digest:
            raise InputRefused(f"{name} holds no pricing reference rows")
        ids = frozenset(str(item["id"]) for item in value["items"] if isinstance(item, dict) and item.get("id"))
        return cls(digest, ids, server.normalize_currency_label(value.get("currency")))


def same_quantity(left: float | None, right: float | None) -> bool:
    """Equal sizes, whether typed or worked out (3 x 1.2 is 3.6)."""
    return left == right if left is None or right is None else math.isclose(left, right, rel_tol=1e-9)


def same_size_unit(unit: Any) -> str:
    """A typed unit as the app spells it, whatever its letter case or last dot: the app keeps `SQM` as typed."""
    return server.canonical_pricing_authority_unit(quote_engine.normalize_pricing_unit(unit)).lower().strip(". ")


@dataclass(frozen=True)
class Label:
    """One object a person found, and what the full reference holds for it (None: nobody has looked yet)."""

    label_id: str
    quantity: float | None
    unit: str
    mapping: str | None = None
    rows: frozenset[str] = frozenset()
    excluded: bool = False

    @property
    def has_row(self) -> bool:
        """The reference holds its own row, or several that are each right."""
        return self.mapping in ("direct", "alternatives")

    @property
    def covered(self) -> bool:
        return self.has_row and not self.excluded

    @property
    def judgeable(self) -> bool:
        return self.mapping not in (None, "uncertain")

    def takes(self, line: "Line") -> bool:
        """The line holds what this object should get: one of its rows, or no row when the reference has none."""
        return line.row_id in self.rows if self.has_row else self.judgeable and line.row_id is None


@dataclass(frozen=True)
class Job:
    """One labelled job. `all_scope`: every object in the renders was listed before anyone saw a quote."""

    job_id: str
    reference_digest: str | None
    all_scope: bool
    labels: tuple[Label, ...]
    owner_confirmed: bool = False


@dataclass(frozen=True)
class LabelSet:
    """The labels of the last stage given, with what reconciling changed."""

    stage: str
    files: tuple[tuple[str, str], ...]
    jobs: Mapping[str, Job]
    reconciled: Mapping[str, int] | None = None


@dataclass(frozen=True)
class Line:
    """One quote line as the outcome holds it; `number` is its place in the outcome (from 1)."""

    number: int
    line_id: str
    row_id: str | None
    quantity: float | None
    unit: str
    amount: float | None
    price_status: str
    billable: bool


@dataclass(frozen=True)
class Quote:
    """One engine's quote for one job. `lines` is None when the draft failed or the results lack it."""

    job_id: str
    engine: str
    draft: str
    reference: Reference | None
    lines: tuple[Line, ...] | None
    cost_usd: float | None = None
    seconds: float | None = None
    staff_lines: tuple[Line, ...] | None = None
    staff_currency: str | None = None
    staff_same_draft: bool = False


def read_json(path: Path, name: str) -> tuple[str, dict[str, Any]]:
    try:
        raw = path.read_bytes()
        value = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise InputRefused(f"{name} cannot be read as JSON ({type(exc).__name__})") from None
    if not isinstance(value, dict):
        raise InputRefused(f"{name} must be an object")
    return "sha256:" + hashlib.sha256(raw).hexdigest(), value


def shaped(shape: counts_report.Shape, value: Any, place: str = "") -> None:
    try:
        shape.check(value, place)
    except counts_report.ReportRefused as exc:
        raise InputRefused(str(exc)) from None


def once(key: Any, seen: set[Any], place: str) -> None:
    if key in seen:
        raise InputRefused(f"{place} is listed twice")
    seen.add(key)


class LabelReader:
    """Reads the label files in the order they were made. Each stage names the file before it by digest, so
    nothing an earlier stage fixed can change unseen: objects come first, then their rows, then reconciling."""

    def __init__(self, references: Mapping[str, Reference]) -> None:
        self.references = references

    def read(self, files: list[tuple[str, dict[str, Any]]]) -> LabelSet:
        stages: list[str] = []
        previous = None
        for digest, value in files:
            stage = value.get("stage")
            if not isinstance(stage, str) or stage not in STAGES:
                raise InputRefused("labels name no known stage")
            shaped(STAGE_SHAPES[stage], value)
            if value.get("previous_digest") != previous:
                raise InputRefused(f"{stage} labels.previous_digest is not the label file given before it")
            stages.append(stage)
            previous = digest
        # Staff-final labels may stand alone; they cannot show scope that quote lacks.
        if tuple(stages) not in (STAGES[:1], STAGES[:2], STAGES, STAGES[2:]):
            raise InputRefused("labels must be given in the order scope, mapped, confirmed, or confirmed alone")
        read_stage = {"scope": self._scope, "mapped": self._mapped, "confirmed": self._confirmed}
        history: list[dict[str, Job]] = [{}]
        for stage, (_digest, value) in zip(stages, files):
            history.append(read_stage[stage](value["jobs"], history[-1]))
        return LabelSet(stages[-1], tuple((stage, digest) for stage, (digest, _value) in zip(stages, files)), history[-1],
                        self._reconciled(*history[-2:]) if len(stages) == len(STAGES) else None)

    def _scope(self, entries: list[dict[str, Any]], _before: Mapping[str, Job]) -> dict[str, Job]:
        return self._jobs("scope", entries, lambda entry, _place: Job(
            entry["job_id"], None, entry["all_scope_listed"], tuple(
                Label(label["label_id"], label.get("quantity"), same_size_unit(label.get("unit"))) for label in entry["labels"])))

    def _mapped(self, entries: list[dict[str, Any]], before: Mapping[str, Job]) -> dict[str, Job]:
        def job(entry: dict[str, Any], place: str) -> Job:
            listed = before[entry["job_id"]]
            index_of = {label["label_id"]: index for index, label in enumerate(entry["labels"])}
            if set(index_of) != {label.label_id for label in listed.labels}:
                raise InputRefused(f"{place}.labels must map exactly the objects the scope stage listed")
            reference = self._reference(entry, place)
            return replace(listed, reference_digest=reference.digest, labels=tuple(
                replace(label, **self._mapping(entry["labels"][index_of[label.label_id]], reference,
                                               f"{place}.labels[{index_of[label.label_id]}]"))
                for label in listed.labels))

        return self._jobs("mapped", entries, job, before)

    def _confirmed(self, entries: list[dict[str, Any]], before: Mapping[str, Job]) -> dict[str, Job]:
        def job(entry: dict[str, Any], place: str) -> Job:
            earlier = before.get(entry["job_id"])
            if earlier is not None and {label.label_id for label in earlier.labels} - {label["label_id"] for label in entry["labels"]}:
                raise InputRefused(f"{place}.labels drops an object of the scope stage: keep it, marked excluded")
            reference = self._reference(entry, place)
            return Job(entry["job_id"], reference.digest, earlier is not None and earlier.all_scope, tuple(
                Label(label["label_id"], label.get("quantity"), same_size_unit(label.get("unit")),
                      excluded=label.get("excluded") is True, **self._mapping(label, reference, f"{place}.labels[{index}]"))
                for index, label in enumerate(entry["labels"])), entry["owner_confirmed"])

        return self._jobs("confirmed", entries, job, before)

    @staticmethod
    def _jobs(stage: str, entries: list[dict[str, Any]], build: Callable[[dict[str, Any], str], Job],
              before: Mapping[str, Job] | None = None) -> dict[str, Job]:
        seen: set[str] = set()
        for index, entry in enumerate(entries):
            place = f"{stage} labels.jobs[{index}]"
            once(entry["job_id"], seen, f"{place}.job_id")
            labels: set[str] = set()
            for number, label in enumerate(entry["labels"]):
                once(label["label_id"], labels, f"{place}.labels[{number}].label_id")
        if before and seen != set(before):
            raise InputRefused(f"{stage} labels.jobs must be the jobs of the stage before")
        return {entry["job_id"]: build(entry, f"{stage} labels.jobs[{index}]") for index, entry in enumerate(entries)}

    def _reference(self, entry: dict[str, Any], place: str) -> Reference:
        reference = self.references.get(entry["reference_digest"])
        if reference is None:
            raise InputRefused(f"{place}.reference_digest names no --reference file")
        return reference

    @staticmethod
    def _mapping(label: dict[str, Any], reference: Reference, place: str) -> dict[str, Any]:
        rows = frozenset(label["rows"])
        if not rows <= reference.row_ids:
            raise InputRefused(f"{place}.rows names a row outside the job's pricing reference")
        fits = {"direct": len(rows) == 1, "alternatives": len(rows) >= 2, "derivation_only": len(rows) >= 1,
                "no_row": not rows, "uncertain": True}
        if not fits[label["mapping"]]:
            raise InputRefused(f"{place}.rows does not fit its mapping")
        return {"mapping": label["mapping"], "rows": rows}

    @staticmethod
    def _reconciled(mapped: Mapping[str, Job], confirmed: Mapping[str, Job]) -> dict[str, int]:
        before, after = ({(job.job_id, label.label_id): label for job in jobs.values() for label in job.labels}
                         for jobs in (mapped, confirmed))
        return {"labels_added": len(set(after) - set(before)),
                "labels_changed": sum(after[key] != label for key, label in before.items())}


class ResultReader:
    """Reads engine quotes; an outcome may hold more than the scorer needs, so only used fields are checked."""

    def __init__(self, references: Mapping[str, Reference], jobs: Mapping[str, Job]) -> None:
        self.references, self.jobs = references, jobs

    def every_run(self, value: dict[str, Any]) -> list[Quote]:
        """Every job beside every engine: a job an engine has no result for is shown as missing, not dropped, and so
        is an engine with no result at all."""
        quotes = {(quote.job_id, quote.engine): quote for quote in self.read(value)}
        job_ids = sorted({*self.jobs, *(job_id for job_id, _engine in quotes)})
        return [quotes.get((job_id, engine)) or Quote(job_id, engine, "missing", None, None)
                for engine in ENGINES for job_id in job_ids]

    def read(self, value: dict[str, Any]) -> list[Quote]:
        if value.get("schema") != RESULTS_SCHEMA or not isinstance(value.get("results"), list) or len(value) != 2:
            raise InputRefused("results must hold its schema and a list of results only")
        seen: set[tuple[str, str]] = set()
        quotes = []
        for index, entry in enumerate(value["results"]):
            place = f"results.results[{index}]"
            shaped(RESULT_SHAPE, {"ai": None, "staff_final": None, **entry} if isinstance(entry, dict) else entry, place)
            once((entry["job_id"], entry["engine"]), seen, place)
            quotes.append(self._quote(entry, place))
        return quotes

    def _quote(self, entry: dict[str, Any], place: str) -> Quote:
        reference = self.references.get(entry["reference_digest"])
        job = self.jobs.get(entry["job_id"])
        if reference is None or (job is not None and job.reference_digest not in (None, reference.digest)):
            raise InputRefused(f"{place}.reference_digest is not the pricing reference the job was labelled from")
        ai = entry.get("ai") or {}
        final = entry.get("staff_final") or {}
        outcome = entry.get("outcome")
        for key in ("cost_usd", "seconds"):
            if outcome is not None and ai.get(key) == 0:
                raise InputRefused(f"{place}.ai.{key} is 0 for a finished draft: leave it out when nobody measured it")
        return Quote(
            entry["job_id"], entry["engine"], "failed" if outcome is None else "drafted", reference,
            None if outcome is None else self._lines(outcome, reference, f"{place}.outcome"),
            ai.get("cost_usd"), ai.get("seconds"),
            # Staff's quote is the lines they kept for Output.
            tuple(line for line in self._lines(final["outcome"], reference, f"{place}.staff_final.outcome") if line.billable)
            if final else None,
            final["outcome"]["totals"].get("currency") if final else None, final.get("same_draft") is True)

    @staticmethod
    def _lines(outcome: Any, reference: Reference, place: str) -> tuple[Line, ...]:
        if not isinstance(outcome, dict) or not isinstance(outcome.get("totals"), dict):
            raise InputRefused(f"{place} must be a quote outcome")
        lines: list[Line] = []
        seen: set[str] = set()
        for bucket in quote_outcome.BUCKETS:
            if not isinstance(outcome.get(bucket), list):
                raise InputRefused(f"{place}.{bucket} must be a list")
            for index, entry in enumerate(outcome[bucket]):
                here = f"{place}.{bucket}[{index}]"
                used = {key: entry[key] for key in LINE_SHAPE.shape if key in entry} if isinstance(entry, dict) else entry
                shaped(LINE_SHAPE, used, here)
                once(used["line_id"], seen, f"{here}.line_id")
                row_id = used.get("price_ref_id")
                if row_id is not None and row_id not in reference.row_ids:
                    raise InputRefused(f"{here}.price_ref_id is not a row of the job's pricing reference")
                lines.append(Line(len(lines) + 1, used["line_id"], row_id, used.get("quantity"), same_size_unit(used["unit"]),
                                  used.get("amount"), used["price_status"], used["billable"]))
        return tuple(lines)


@dataclass(frozen=True)
class Links:
    """The labels each quote line stands for (none: nothing in the renders), and each staff-final line's when a
    person linked those too."""

    lines: Mapping[str, tuple[str, ...]]
    staff_lines: Mapping[str, tuple[str, ...]] | None


class LinkReader:
    """Reads who-is-who between quote lines and labels, made after both files were final."""

    def __init__(self, jobs: Mapping[str, Job], quotes: Iterable[Quote]) -> None:
        self.jobs = jobs
        self.quotes = {(quote.job_id, quote.engine): quote for quote in quotes}

    def read(self, value: dict[str, Any], *, labels_digest: str, results_digest: str) -> dict[tuple[str, str], Links]:
        if isinstance(value.get("quotes"), list):
            value = {**value, "quotes": [
                {"staff_lines": None, **entry, **{key: self._listed(entry[key]) for key in ("lines", "staff_lines") if key in entry}}
                if isinstance(entry, dict) else entry for entry in value["quotes"]]}
        shaped(LINKS_SHAPE, value)
        for name, digest in (("labels_digest", labels_digest), ("results_digest", results_digest)):
            if value[name] != digest:
                raise InputRefused(f"links.{name} is another file's: labels and quotes must not change after linking")
        links: dict[tuple[str, str], Links] = {}
        for index, entry in enumerate(value["quotes"]):
            place = f"links.quotes[{index}]"
            key = (entry["job_id"], entry["engine"])
            quote, job = self.quotes.get(key), self.jobs.get(entry["job_id"])
            if quote is None or quote.lines is None or job is None:
                raise InputRefused(f"{place} names no labelled quote")
            once(key, set(links), place)
            if entry["staff_lines"] is not None and quote.staff_lines is None:
                raise InputRefused(f"{place}.staff_lines has no staff-final quote")
            labels = {label.label_id for label in job.labels}
            links[key] = linked = Links(
                self._lines(entry["lines"], quote.lines, labels, f"{place}.lines"),
                None if entry["staff_lines"] is None
                else self._lines(entry["staff_lines"], quote.staff_lines, labels, f"{place}.staff_lines"))
            line_number = self._missing_like_objects(job, quote.lines, linked.lines)
            if line_number is not None:
                index = [line["line_id"] for line in entry["lines"]].index(quote.lines[line_number - 1].line_id)
                raise InputRefused(f"{place}.lines[{index}].label_id must list every like object the line stands for: it quotes "
                                   "more than its own object needs, just enough for a like one no line is linked to")
        return links

    @staticmethod
    def _missing_like_objects(job: Job, lines: tuple[Line, ...], links: Mapping[str, tuple[str, ...]]) -> int | None:
        """The place of a line that quotes exactly what its own objects and some like ones (same rows) need together,
        while nobody linked those. Scored like that, one row of 2 would read worse than two rows."""
        scopes = scopes_of(job.labels, lines, links, linked=True)
        unlinked = [label for scope in scopes if not scope.lines for label in scope.labels if label.covered]
        for scope in scopes:
            rows = {label.rows for label in scope.labels if label.has_row}
            needs = [scope.needs(label) for label in scope.labels]
            like = [scope.needs(label) for label in unlinked if label.rows in rows and label.unit in ("", scope.unit)]
            if not scope.countable or None in needs or None in like:
                continue
            spare = math.fsum(line.quantity for line in scope.countable) - math.fsum(needs)
            if any(same_quantity(spare, math.fsum(sorted(like)[:count])) for count in range(1, len(like) + 1)):
                return scope.countable[0].number
        return None

    @staticmethod
    def _listed(entries: Any) -> Any:
        """A person writes one label, a list of like ones, or null; every form reads as a list."""
        def listed(label_id: Any) -> Any:
            return [] if label_id is None else [label_id] if isinstance(label_id, str) else label_id

        return [{**entry, "label_id": listed(entry["label_id"])} if isinstance(entry, dict) and "label_id" in entry else entry
                for entry in entries] if isinstance(entries, list) else entries

    @staticmethod
    def _lines(entries: list[dict[str, Any]], lines: Iterable[Line], label_ids: set[str], place: str) -> dict[str, tuple[str, ...]]:
        line_ids = {line.line_id for line in lines}
        linked: dict[str, tuple[str, ...]] = {}
        for index, entry in enumerate(entries):
            here = f"{place}[{index}]"
            once(entry["line_id"], set(linked), f"{here}.line_id")
            if entry["line_id"] not in line_ids:
                raise InputRefused(f"{here}.line_id is no line of the quote")
            seen: set[str] = set()
            for number, label_id in enumerate(entry["label_id"]):
                once(label_id, seen, f"{here}.label_id[{number}]")
                if label_id not in label_ids:
                    raise InputRefused(f"{here}.label_id[{number}] is no label of the job")
            linked[entry["line_id"]] = tuple(entry["label_id"])
        if set(linked) != line_ids:
            raise InputRefused(f"{place} must link every line of the quote (a null label: not in the renders)")
        return linked


def joined(groups: Iterable[tuple[str, ...]]) -> Callable[[str], str]:
    """Which group an id ends up in, once ids named together count as one group."""
    parent: dict[str, str] = {}

    def group_of(key: str) -> str:
        while parent.setdefault(key, key) != key:
            key = parent[key]
        return key

    for group in groups:
        for key in group[1:]:
            parent[group_of(key)] = group_of(group[0])
    return group_of


# Quantities are typed or worked out, so a remainder this small is none.
NO_QUANTITY = 1e-9


class Scope:
    """The objects some lines stand for together, and those lines, each object with its share of them.

    Two like objects may be quoted as two rows or as one row of 2 (INT-SQAG-202612040008). So a line stands
    for as many of its objects as its quantity covers, rows split or not, and an object no quantity is left
    for is left out. `shares` holds, per label id, each line and how much of it that object got (None: the two
    sizes cannot be compared).
    """

    def __init__(self, labels: list[Label], lines: list[Line], *, linked: bool) -> None:
        # Scope staff left out is served last: what was quoted goes to the objects to be quoted first.
        self.labels, self.lines, self.linked = sorted(labels, key=lambda label: label.excluded), lines, linked
        units = {label.unit for label in labels if label.unit} or {line.unit for line in lines}
        self.unit = units.pop() if len(units) == 1 else None
        self.countable = [line for line in lines if self.unit is not None and line.unit == self.unit and (line.quantity or 0) > 0]
        self.shares: dict[str, list[tuple[Line, float | None]]] = {label.label_id: [] for label in labels}
        if len(labels) == 1:
            self.shares[labels[0].label_id] = [(line, line.quantity) for line in lines]
        else:
            self._share_out()
        self.spare, self.unsure = self._beyond_the_objects()

    def needs(self, label: Label) -> float | None:
        """The object's size; one that is counted in pieces is at least one piece."""
        return label.quantity if label.quantity is not None else 1.0 if self.unit == "nos" else None

    def _share_out(self) -> None:
        needs = {label.label_id: self.needs(label) for label in self.labels}
        countable = self.countable if None not in needs.values() else []
        left = {line.number: line.quantity for line in countable}
        held: dict[int, dict[str, float]] = {line.number: {} for line in countable}

        def draw(label: Label, wanted: float, tried: set[int]) -> float:
            """Give `label` up to `wanted` of the lines it can take; an object holding one moves to another it can take."""
            got = 0.0
            for line in countable:
                if got >= wanted or line.number in tried or not label.takes(line):
                    continue
                tried.add(line.number)
                holders = held[line.number]
                taken = min(wanted - got, left[line.number])
                left[line.number] -= taken
                for other in self.labels:
                    if taken + got < wanted and other is not label and holders.get(other.label_id):
                        moved = draw(other, min(wanted - got - taken, holders[other.label_id]), tried)
                        holders[other.label_id] -= moved
                        taken += moved
                holders[label.label_id] = holders.get(label.label_id, 0.0) + taken
                got += taken
            return got

        for label in self.labels:
            while needs[label.label_id] is not None and needs[label.label_id] > NO_QUANTITY:
                got = draw(label, needs[label.label_id], set())
                if got <= NO_QUANTITY:
                    break
                needs[label.label_id] -= got
        # What an object still lacks comes from the lines that are wrong for it or were left unpriced.
        for label in self.labels:
            for line in countable:
                taken = min(needs[label.label_id], left[line.number])
                if taken > NO_QUANTITY:
                    held[line.number][label.label_id] = held[line.number].get(label.label_id, 0.0) + taken
                    needs[label.label_id] -= taken
                    left[line.number] -= taken
        for line in countable:
            for label_id, quantity in held[line.number].items():
                if quantity > NO_QUANTITY:
                    self.shares[label_id].append((line, quantity))

        # A line whose size cannot be compared serves one object still without a line. When a person linked more
        # objects than there are lines, the last one stands for the rest, as they said.
        others = sorted((line for line in self.lines if line.number not in left),
                        key=lambda line: not any(label.takes(line) for label in self.labels))
        waiting = [label for label in self.labels if not self.shares[label.label_id]] if others else []
        for index, label in enumerate(waiting if self.linked else waiting[:len(others)]):
            self.shares[label.label_id].append((others[min(index, len(others) - 1)], None))
        # Quantity beyond every object still belongs to one of them, so it shows in that object's size.
        for line in self.lines:
            over = left.get(line.number)
            if (over or 0) > NO_QUANTITY or not self.labels_of(line):
                label = next(iter(self.labels_of(line)[::-1]), None) or next(
                    (label for label in self.labels if label.takes(line)), self.labels[0])
                self.shares[label.label_id].append((line, over))

    def labels_of(self, line: Line) -> list[Label]:
        return [label for label in self.labels if any(share is line for share, _quantity in self.shares[label.label_id])]

    def _beyond_the_objects(self) -> tuple[list[Line], list[Line]]:
        """(lines charged on top of everything the objects need, lines that may be: no size settles it)."""
        def kept_first(lines: Iterable[Line]) -> list[Line]:
            return sorted(lines, key=lambda line: (-(line.quantity or 0), not any(label.takes(line) for label in self.labels)))

        if len(self.lines) < 2:
            return [], []
        if self.unit is None or any(label.quantity is None for label in self.labels):
            return [], kept_first(self.lines)[len(self.labels):]
        needed = math.fsum(label.quantity for label in self.labels) * (1 - NO_QUANTITY)
        others = kept_first(line for line in self.lines if line not in self.countable)
        covered, spare = 0.0, []
        for line in kept_first(self.countable):
            if covered >= needed:
                spare.append(line)
            covered += line.quantity
        if covered >= needed:
            return [*spare, *others], []
        return [], others if self.countable else others[len(self.labels):]

    def size_agrees(self, label: Label) -> bool | None:
        """Whether the lines quote this object's size, all of them together; None when nobody can say."""
        shares = self._sized_shares(label)
        units = {line.unit for line, _quantity in shares}
        if not shares or len(units) > 1 or label.unit not in ("", *units) or any(line.quantity is None for line, _quantity in shares):
            return False  # The same number in another unit is another size.
        if any(quantity is None for _line, quantity in shares):
            return None
        return same_quantity(label.quantity, math.fsum(quantity for _line, quantity in shares))

    def unit_agrees(self, label: Label) -> bool:
        shares = self._sized_shares(label)
        return bool(shares) and all(line.unit == label.unit for line, _quantity in shares)

    def _sized_shares(self, label: Label) -> list[tuple[Line, float | None]]:
        """The lines that hold what the object should get, else every line it has."""
        shares = self.shares[label.label_id]
        return [share for share in shares if label.takes(share[0])] or shares


def scopes_of(labels: Iterable[Label], lines: Iterable[Line], links: Mapping[str, tuple[str, ...]], *, linked: bool) -> list[Scope]:
    """The job's labels in groups that share lines. `links` names the labels each line could stand for."""
    group_of = joined(links.values())
    members: dict[str, tuple[list[Label], list[Line]]] = {}
    for label in labels:
        members.setdefault(group_of(label.label_id), ([], []))[0].append(label)
    for line in lines:
        if links[line.line_id]:
            members[group_of(links[line.line_id][0])][1].append(line)
    return [Scope(*group, linked=linked) for group in members.values()]


@dataclass
class MatchScore:
    """One quote's figures against its labels."""

    alignment: str
    metrics: dict[str, Metric] = field(default_factory=lambda: {key: NOT_MEASURED for key in METRICS})
    to_check: list[dict[str, Any]] | None = None


class Scorer:
    """Scores one quote against one job's labels."""

    def __init__(self, job: Job, lines: tuple[Line, ...]) -> None:
        self.job, self.lines = job, lines
        self.matches = [line for line in lines if line.row_id is not None]
        self.covered = [label for label in job.labels if label.covered]
        self.quoted = [label for label in job.labels if not label.excluded]

    def by_links(self, links: Mapping[str, tuple[str, ...]], alignment: str = "links") -> MatchScore:
        scopes = scopes_of(self.job.labels, self.lines, links, linked=True)
        scope_of = {label.label_id: scope for scope in scopes for label in scope.labels}
        lines_of = {label_id: [line for line, _quantity in scope.shares[label_id]] for label_id, scope in scope_of.items()}
        labels_of = {line.number: scope.labels_of(line) for scope in scopes for line in scope.lines}
        verdicts = {line.number: self._verdict(line, labels_of.get(line.number, [])) for line in self.matches}

        def left_unpriced(label: Label) -> bool:
            return bool(lines_of[label.label_id]) and all(line.row_id is None for line in lines_of[label.label_id])

        matched = [label for label in self.covered if any(label.takes(line) for line in lines_of[label.label_id])]
        unpriced = [label for label in self.covered if left_unpriced(label)]
        left_out = [label for label in self.quoted if not lines_of[label.label_id]]
        tally = Counter(verdict for verdict, _label_id in verdicts.values())
        score = MatchScore(alignment)
        metrics = score.metrics
        # An undecided or unlisted object may have a row of its own, or none: the counts cover only the settled ones.
        unsettled = not self.job.all_scope or any(not label.judgeable for label in self.quoted)
        if self.covered:
            # An object with a row is missed whether the quote leaves it out, leaves it unpriced or prices it wrongly.
            for key, count in (("covered_matched", len(matched)), ("missed", len(self.covered) - len(matched)),
                               ("left_out_with_match", sum(label.covered for label in left_out)), ("unpriced_with_match", len(unpriced))):
                metrics[key] = Metric.measured(count, len(self.covered), partly=unsettled)
        for key, mapping in (("abstained", "no_row"), ("derivation_unpriced", "derivation_only")):
            wanted = [label for label in self.quoted if label.mapping == mapping]
            if wanted:
                metrics[key] = Metric.measured(sum(left_unpriced(label) for label in wanted), len(wanted), partly=unsettled)
        judged = len(self.matches) - tally["unjudged"]
        if judged or not self.matches:
            metrics["wrong_matches"] = Metric.measured(tally["wrong"], judged, partly=judged < len(self.matches))
        metrics["unjudged_matches"] = Metric.measured(tally["unjudged"], len(self.matches))
        if any(label.excluded for label in self.job.labels):
            metrics["excluded_scope_matches"] = Metric.measured(tally["excluded"], len(self.matches), partly=judged < len(self.matches))
        if self.quoted:
            metrics["left_out"] = Metric.measured(len(left_out), len(self.quoted), partly=not self.job.all_scope)
        spare, unsure = ([line for scope in scopes for line in getattr(scope, name)] for name in ("spare", "unsure"))
        # A line for an object nobody listed could be that object's second one.
        unlisted = not self.job.all_scope and len(labels_of) < len(self.lines)
        metrics["duplicated_lines"] = Metric.measured(len(spare), len(self.lines), partly=bool(unsure) or unlisted)
        self._uncertain(metrics)
        wrong_sizes = self._sizes(metrics, [(label, scope_of[label.label_id]) for label in self.quoted], partly=not self.job.all_scope)
        score.to_check = [
            *({"result": f"{verdict}_match", "label_id": verdicts[line.number][1], "line_number": line.number}
              for verdict in ("wrong", "unjudged") for line in self.matches if verdicts[line.number][0] == verdict),
            *({"result": "unpriced_with_match", "label_id": label.label_id, "line_number": lines_of[label.label_id][0].number}
              for label in unpriced),
            *({"result": "left_out", "label_id": label.label_id, "line_number": None} for label in left_out),
            *({"result": result, "label_id": labels_of[line.number][0].label_id, "line_number": line.number}
              for result, lines in (("duplicated_line", spare), ("possible_duplicate", unsure)) for line in lines),
            *({"result": "wrong_size", "label_id": label.label_id, "line_number": lines_of[label.label_id][0].number}
              for label in wrong_sizes if lines_of[label.label_id]),
        ]
        return score

    def _verdict(self, line: Line, labels: list[Label]) -> tuple[str, str | None]:
        """right, wrong, excluded (the right row for scope staff left out) or unjudged, and the label that says so."""
        if not labels:
            return "wrong" if self.job.all_scope else "unjudged", None
        for verdict, says_so in (("wrong", lambda label: label.judgeable and line.row_id not in (label.rows if label.has_row else ())),
                                 ("unjudged", lambda label: not label.judgeable), ("excluded", lambda label: label.excluded)):
            for label in labels:
                if says_so(label):
                    return verdict, label.label_id
        return "right", labels[0].label_id

    def by_row_ids(self) -> MatchScore:
        """Without links: the quote's rows against the labels' as sets with repeats, so every figure is partial."""
        score = MatchScore("row_ids")
        metrics = score.metrics
        with_row = [label for label in self.job.labels if label.has_row]
        links = {line.line_id: tuple(label.label_id for label in with_row if line.row_id in label.rows) for line in self.matches}
        scopes = scopes_of(with_row, self.matches, links, linked=False)
        matched = sum(bool(scope.shares[label.label_id]) for scope in scopes for label in scope.labels if label.covered)
        spare = sum(len(scope.spare) for scope in scopes)
        unsure = sum(len(scope.unsure) for scope in scopes)
        excluded = sum(any(label.excluded for label in scope.labels_of(line)) for scope in scopes for line in scope.lines
                       if line not in scope.spare and line not in scope.unsure)
        leftover = spare + sum(not label_ids for label_ids in links.values())
        if self.covered:
            metrics["covered_matched"] = Metric.measured(matched, len(self.covered), partly=True)
            metrics["missed"] = Metric.measured(len(self.covered) - matched, len(self.covered), partly=True)
        # A leftover row is wrong only when every object is listed and settled; else nobody knows.
        judged = self.job.all_scope and all(label.judgeable for label in self.job.labels)
        if judged:
            metrics["wrong_matches"] = Metric.measured(leftover, len(self.matches), partly=True)
        metrics["unjudged_matches"] = Metric.measured(unsure + (0 if judged else leftover), len(self.matches), partly=True)
        if any(label.excluded for label in with_row):
            metrics["excluded_scope_matches"] = Metric.measured(excluded, len(self.matches), partly=True)
        self._uncertain(metrics)
        # Sizes only where the rows leave no object and no line over: else nobody knows which belongs to which.
        self._sizes(metrics, [(label, scope) for scope in scopes if all(scope.shares.values()) and not (scope.spare or scope.unsure)
                              for label in scope.labels if label.covered], partly=True)
        return score

    def _uncertain(self, metrics: dict[str, Metric]) -> None:
        looked_up = [label for label in self.job.labels if label.mapping is not None]
        if looked_up:
            metrics["uncertain_labels"] = Metric.measured(sum(label.mapping == "uncertain" for label in looked_up), len(looked_up))

    @staticmethod
    def _sizes(metrics: dict[str, Metric], objects: list[tuple[Label, Scope]], *, partly: bool) -> list[Label]:
        """Counts the objects quoted at their size, one left out included, and returns those that are not."""
        judged = [(label, scope.size_agrees(label)) for label, scope in objects if label.quantity is not None]
        judged = [(label, agrees) for label, agrees in judged if agrees is not None]
        united = [(label, scope.unit_agrees(label)) for label, scope in objects if label.unit]
        for key, found in (("quantity_agrees", judged), ("unit_agrees", united)):
            if found:
                # An object nobody could size is not in the base, so the rest is only part of the answer.
                metrics[key] = Metric.measured(sum(agrees for _label, agrees in found), len(found),
                                               partly=partly or len(found) < len(objects))
        wrong = {label.label_id for label, agrees in (*judged, *united) if not agrees}
        return [label for label, _scope in objects if label.label_id in wrong]


class StaffComparison:
    """What staff changed between the engine's quote and their final one, and how far its value moved."""

    def __init__(self, quote: Quote, links: Links | None = None) -> None:
        self.quote, self.links = quote, links

    def corrections(self) -> dict[str, int] | None:
        """None unless staff's final quote was edited from this very draft, so line ids name the same lines."""
        if self.quote.lines is None or self.quote.staff_lines is None or not self.quote.staff_same_draft:
            return None
        counts = Counter()
        final = {line.line_id: line for line in self.quote.staff_lines}
        for line in self.quote.lines:
            kept = final.pop(line.line_id, None)
            if kept is None and self._only_a_note(line):
                counts["note_lines"] += 1
                continue
            changes = self._changes(line, kept)
            counts.update(changes)
            counts["quote_lines"] += 1
            counts["lines_corrected"] += bool(changes)
        counts["line_added"] = len(final)
        return {key: counts[key] for key in CORRECTION_COUNTS}

    @staticmethod
    def _only_a_note(line: Line) -> bool:
        """The app never sends a note to Output, and keeps it with no row, price or size until staff size it. An
        outcome does not mark notes, so a suggestion that names no size either reads as one."""
        return (not line.billable and line.row_id is None and line.price_status == "unresolved"
                and not (line.unit and (line.quantity or 0) > 0))

    @staticmethod
    def _changes(line: Line, final: Line | None) -> list[str]:
        if final is None:
            return ["line_removed"]
        changes = []
        if line.row_id != final.row_id:
            changes.append("row_added" if line.row_id is None else "row_removed" if final.row_id is None else "row_replaced")
        if final.row_id is None and final.price_status in STAFF_PRICES and (line.row_id, line.price_status) != (None, final.price_status):
            changes.append(STAFF_PRICES[final.price_status])
        if not same_quantity(line.quantity, final.quantity):
            changes.append("quantity_changed")
        if line.unit != final.unit:
            changes.append("unit_changed")
        return changes

    @staticmethod
    def _value(line: Line) -> float:
        return line.amount if line.price_status == "priced" and line.amount is not None else 0.0

    def _final_value(self) -> float | None:
        """Staff's final total, when both quotes hold a value that can be compared."""
        if (self.quote.lines is None or self.quote.staff_lines is None
                or not any(line.price_status == "priced" and line.amount is not None for line in self.quote.lines)
                or self.quote.staff_currency != self.quote.reference.currency
                or any(line.price_status == "unresolved" for line in self.quote.staff_lines)):
            return None
        return math.fsum(map(self._value, self.quote.staff_lines)) or None

    def value_difference_pct(self) -> float | None:
        """The engine's priced lines against staff's final total, signed. Errors in opposite directions cancel."""
        final = self._final_value()
        return None if final is None else round((math.fsum(map(self._value, self.quote.lines)) / final - 1) * 100, 1)

    def line_value_difference_pct(self) -> float | None:
        """Every line's absolute difference added up, against staff's final total, so nothing cancels.

        Lines pair by id when staff edited this draft, else by the labels both were linked to: objects that
        share a line on either side count together. A line with no partner counts in full.
        """
        final = self._final_value()
        same_draft = self.quote.staff_same_draft
        if final is None or not (same_draft or (self.links is not None and self.links.staff_lines is not None)):
            return None
        moved: dict[Any, list[float]] = {}
        group_of = joined(() if same_draft else [*self.links.lines.values(), *self.links.staff_lines.values()])
        for side, lines, sign in (("lines", self.quote.lines, 1), ("staff_lines", self.quote.staff_lines, -1)):
            for line in lines:
                label_ids = () if same_draft else getattr(self.links, side)[line.line_id]
                key = line.line_id if same_draft else group_of(label_ids[0]) if label_ids else (side, line.line_id)
                moved.setdefault(key, []).append(sign * self._value(line))
        return round(math.fsum(abs(math.fsum(values)) for values in moved.values()) / final * 100, 1)


@dataclass(frozen=True)
class QuoteScore:
    """Everything measured about one engine's quote for one job."""

    quote: Quote
    job: Job | None
    match: MatchScore
    corrections: dict[str, int] | None
    value_pct: float | None
    line_value_pct: float | None

    @classmethod
    def of(cls, quote: Quote, job: Job | None, links: Links | None) -> "QuoteScore":
        if job is None:
            match = MatchScore("no_labels")
        elif quote.lines is None:
            # A failed or missing draft holds nothing: every label is left out, with nothing to link.
            match = Scorer(job, ()).by_links({}, "no_quote")
        else:
            scorer = Scorer(job, quote.lines)
            match = scorer.by_row_ids() if links is None else scorer.by_links(links.lines)
        staff = StaffComparison(quote, links)
        return cls(quote, job, match, staff.corrections(), staff.value_difference_pct(), staff.line_value_difference_pct())

    def as_report(self, stage: str) -> dict[str, Any]:
        lines = self.quote.lines or ()

        def single(key: str, value: float | None) -> dict[str, Any]:
            return {"status": "not_measured" if value is None else "measured", key: value}

        return {
            "job_id": self.quote.job_id, "engine": self.quote.engine, "draft": self.quote.draft,
            "reference_digest": self.quote.reference.digest if self.quote.reference else None,
            "alignment": self.match.alignment, "label_stage": stage if self.job else None,
            "owner_confirmed": self.job is not None and self.job.owner_confirmed,
            "quote_lines": len(lines),
            "priced_from_reference": sum(line.row_id is not None and line.price_status == "priced" for line in lines),
            **{key: metric.as_report() for key, metric in self.match.metrics.items()},
            "to_check": self.match.to_check,
            "staff_corrections": corrections_report(self.corrections, "measured"),
            "value_difference": single("pct", self.value_pct), "line_value_difference": single("pct", self.line_value_pct),
            "ai_cost": single("usd", self.quote.cost_usd), "ai_time": single("seconds", self.quote.seconds),
        }


def corrections_report(counts: Mapping[str, int] | None, status: str) -> dict[str, Any]:
    return {"status": status if counts else "not_measured", **{key: counts[key] if counts else None for key in CORRECTION_COUNTS}}


class EngineTotals:
    """One engine's figures over every job, the ones it failed included."""

    def __init__(self, engine: str, scores: list[QuoteScore]) -> None:
        self.engine, self.scores = engine, scores

    def _numbers(self, values: Iterable[float | None]) -> tuple[str, list[float]]:
        known = [value for value in values if value is not None]
        return total_status(len(known), len(self.scores)), known

    def as_report(self) -> dict[str, Any]:
        drafts = Counter(score.quote.draft for score in self.scores)
        entry: dict[str, Any] = {"engine": self.engine, "no_results": drafts["missing"] == len(self.scores),
                                 "quotes": len(self.scores), **{draft: drafts[draft] for draft in DRAFTS}}
        for key in METRICS:
            metric, quotes = Metric.total(score.match.metrics[key] for score in self.scores)
            entry[key] = {**metric.as_report(), "quotes": quotes}
        corrections = [score.corrections for score in self.scores if score.corrections is not None]
        summed = {key: sum(part[key] for part in corrections) for key in corrections[0]} if corrections else None
        entry["staff_corrections"] = {**corrections_report(summed, total_status(len(corrections), len(self.scores))),
                                      "quotes": len(corrections)}
        status, values = self._numbers(score.value_pct for score in self.scores)
        entry["value_difference"] = {"status": status, "quotes": len(values), "mean_abs_pct": mean(map(abs, values), 1)}
        status, values = self._numbers(score.line_value_pct for score in self.scores)
        entry["line_value_difference"] = {"status": status, "quotes": len(values), "mean_pct": mean(values, 1)}
        # A draft that failed early is cheap and quick, so it has no place in a mean; its cost was still paid.
        drafted = [score.quote for score in self.scores if score.quote.draft == "drafted"]
        paid = [score.quote.cost_usd for score in self.scores if score.quote.cost_usd is not None]
        status, values = self._numbers(quote.cost_usd for quote in drafted)
        entry["ai_cost"] = {"status": status, "quotes": len(values),
                            "usd_total": round(math.fsum(paid), 6) if paid else None, "usd_mean": mean(values, 6)}
        status, values = self._numbers(quote.seconds for quote in drafted)
        entry["ai_time"] = {"status": status, "quotes": len(values), "seconds_mean": mean(values, 3), "seconds_p95": slowest(values)}
        return entry


def slowest(values: list[float]) -> float | None:
    """The nearest-rank p95: a time that was really measured."""
    return sorted(values)[math.ceil(0.95 * len(values)) - 1] if values else None


def paired(quotes: list[Quote], figure: str, figures: Mapping[str, Callable[[list[float]], float | None]]) -> dict[str, Any]:
    """`figures` of one measurement per engine, over only the jobs every engine drafted with it known, so a job one
    engine failed lifts nobody."""
    known = {(quote.job_id, quote.engine): getattr(quote, figure) for quote in quotes
             if quote.draft == "drafted" and getattr(quote, figure) is not None}
    job_ids = {quote.job_id for quote in quotes}
    both = sorted(job_id for job_id in job_ids if all((job_id, engine) in known for engine in ENGINES))
    return {"status": total_status(len(both), len(job_ids)), "jobs": len(both), "engines": [
        {"engine": engine, **{key: of([known[job_id, engine] for job_id in both]) for key, of in figures.items()}} for engine in ENGINES]}


def mean(values: Iterable[float], digits: int) -> float | None:
    values = list(values)
    return round(math.fsum(values) / len(values), digits) if values else None


@dataclass(frozen=True)
class Inputs:
    """Every file the command was given, read and checked against the others."""

    references: Mapping[str, Reference]
    labels: LabelSet
    quotes: list[Quote]
    links: Mapping[tuple[str, str], Links]
    results_digest: str | None = None
    links_digest: str | None = None

    @classmethod
    def read(cls, args: argparse.Namespace) -> "Inputs":
        references = {reference.digest: reference for reference in (
            Reference.read(path, f"--reference file {index}") for index, path in enumerate(args.reference, start=1))}
        label_files = [read_json(path, f"--labels file {index}") for index, path in enumerate(args.labels, start=1)]
        if not label_files and (args.results or args.links or args.posted_digest is not None):
            raise InputRefused("--labels is needed with --results, --links and --posted-digest")
        labels = LabelReader(references).read(label_files) if label_files else LabelSet("", (), {})
        if args.posted_digest is not None:
            if PATTERNS["digest"].fullmatch(args.posted_digest) is None:
                raise InputRefused("--posted-digest must be sha256: and 64 hex digits")
            if args.posted_digest != label_files[-1][0]:
                raise InputRefused("--posted-digest is not the digest of the last label file: the labels changed after it was "
                                   "posted, or this is another file")
        if args.results is None:
            if args.links is not None:
                raise InputRefused("--links needs --results")
            return cls(references, labels, [], {})
        results_digest, results = read_json(args.results, "results")
        quotes = ResultReader(references, labels.jobs).every_run(results)
        if args.links is None:
            return cls(references, labels, quotes, {}, results_digest)
        links_digest, value = read_json(args.links, "links")
        links = LinkReader(labels.jobs, quotes).read(value, labels_digest=label_files[-1][0], results_digest=results_digest)
        return cls(references, labels, quotes, links, results_digest, links_digest)

    def checked(self) -> str:
        """What a person needs from a check alone: the files fit together, and each one's digest."""
        lines = [f"pricing reference with {len(reference.row_ids)} rows: reference_digest {reference.digest}"
                 for reference in self.references.values()]
        lines += [f"{stage} labels: {digest}" for stage, digest in self.labels.files]
        if self.results_digest is not None:
            lines.append(f"results: {self.results_digest}")
        jobs = self.labels.jobs.values()
        if jobs:
            lines.append(f"{len(jobs)} jobs, {sum(len(job.labels) for job in jobs)} objects; the owner confirmed "
                         f"{sum(job.owner_confirmed for job in jobs)} of {len(jobs)} jobs")
        return "\n".join([*lines, "These files can be used. No score was made: --out makes one."])


def score_files(args: argparse.Namespace, inputs: Inputs, now: dt.datetime | None = None) -> dict[str, Any]:
    """Score what was read and return the checked report."""
    labels, quotes = inputs.labels, inputs.quotes
    scores = [QuoteScore.of(quote, labels.jobs.get(quote.job_id), inputs.links.get((quote.job_id, quote.engine))) for quote in quotes]
    by_engine = {engine: [score for score in scores if score.quote.engine == engine] for engine in ENGINES}
    report = {
        "schema": REPORT_SCHEMA, "generated_at": (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "label_files": [{"stage": stage, "digest": digest} for stage, digest in labels.files],
        "labels_frozen": "not_checked" if args.posted_digest is None else "matches_posted_digest",
        "results_digest": inputs.results_digest, "links_digest": inputs.links_digest, "how_to_read": dict(HOW_TO_READ),
        "references": [{"digest": reference.digest, "row_count": len(reference.row_ids)} for reference in inputs.references.values()],
        "labelled_jobs": len(labels.jobs), "owner_confirmed_jobs": sum(job.owner_confirmed for job in labels.jobs.values()),
        "reconciled": labels.reconciled,
        "paired_runs": [{"job_id": job_id, "runs": [
            {"engine": quote.engine, "draft": quote.draft, "usd": quote.cost_usd, "seconds": quote.seconds}
            for quote in quotes if quote.job_id == job_id]} for job_id in sorted({quote.job_id for quote in quotes})],
        "paired_cost": paired(quotes, "cost_usd", {"usd_mean": lambda values: mean(values, 6)}),
        "paired_time": paired(quotes, "seconds", {"seconds_mean": lambda values: mean(values, 3), "seconds_p95": slowest}),
        "engines": [EngineTotals(engine, entries).as_report() for engine, entries in by_engine.items() if entries],
        "quotes": [score.as_report(labels.stage) for score in scores],
    }
    REPORT.check(report)
    return report


def summary(report: dict[str, Any]) -> str:
    def said(metric: dict[str, Any]) -> str:
        if metric["status"] == "not_measured":
            return "not measured"
        return f"{metric['count']} of {metric['of']}" + (" (partly measured)" if metric["status"] == "partly_measured" else "")

    def run_said(run: dict[str, Any]) -> str:
        if run["draft"] != "drafted":
            return f"{run['engine']} {run['draft']}"
        return (f"{run['engine']} " + ("time not measured" if run["seconds"] is None else f"{run['seconds']:g} s") + ", "
                + ("cost not measured" if run["usd"] is None else f"{run['usd']:g} USD"))

    frozen = ("They match the digest posted before the run." if report["labels_frozen"] == "matches_posted_digest" else
              "They were not checked against a digest posted before the run, so nothing here shows they were final before it.")
    lines = [f"labels: {report['label_files'][-1]['stage']} {report['label_files'][-1]['digest']}. {frozen}",
             f"The owner confirmed {report['owner_confirmed_jobs']} of {report['labelled_jobs']} jobs."]
    figures = (("covered lines matched", "covered_matched"), ("left out though a row exists", "left_out_with_match"),
               ("unpriced though a row exists", "unpriced_with_match"), ("wrong matches", "wrong_matches"),
               ("quantities right", "quantity_agrees"), ("units right", "unit_agrees"), ("duplicated lines", "duplicated_lines"),
               ("labels not settled", "uncertain_labels"))
    for entry in report["engines"]:
        nothing = f"returned nothing, so all {entry['quotes']} jobs count as failed; " if entry["no_results"] else ""
        lines.append(f"{entry['engine']}: {nothing}{entry['quotes']} jobs, {entry['failed']} failed, {entry['missing']} missing; "
                     + "; ".join(f"{name} {said(entry[key])}" for name, key in figures))
    lines += [f"{job['job_id']}: " + "; ".join(map(run_said, job["runs"])) for job in report["paired_runs"]]
    for name, key, figure, unit in (("mean cost", "paired_cost", "usd_mean", "USD"), ("p95 time", "paired_time", "seconds_p95", "s")):
        lines.append(f"{name} on the {report[key]['jobs']} of {len(report['paired_runs'])} jobs both engines drafted: " + (
            "; ".join(f"{entry['engine']} {entry[figure]:g} {unit}" for entry in report[key]["engines"])
            if report[key]["jobs"] else "not measured"))
    return "\n".join([*lines, *report["how_to_read"].values()])


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Score AI quotes against labels a person made (offline).")
    parser.add_argument("--labels", type=Path, nargs="+", default=[],
                        help=f"label files in the order they were made: scope, mapped, confirmed ({LABELS_SCHEMA})")
    parser.add_argument("--posted-digest", help="the last label file's digest as it was posted before the run: other labels are refused")
    parser.add_argument("--results", type=Path, help=f"engine quotes ({RESULTS_SCHEMA})")
    parser.add_argument("--links", type=Path, help=f"which label each quote line stands for ({LINKS_SCHEMA})")
    parser.add_argument("--reference", type=Path, nargs="+", required=True, help="the captured pricing reference file of each job")
    parser.add_argument("--out", type=Path, help="report file to create (never overwritten); without it the files are only checked")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, now: dt.datetime | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.out is not None and args.out.exists():
            raise InputRefused("--out already exists: a report is never overwritten")
        if args.out is not None and args.results is None:
            raise InputRefused("--out needs --results")
        inputs = Inputs.read(args)
        if args.out is None:
            said = inputs.checked()
        else:
            report = score_files(args, inputs, now)
            said = summary(report)
            with args.out.open("x", encoding="utf-8") as handle:
                handle.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
    except InputRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # any other failure: type name only, never the message
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(said)
    return 0


if __name__ == "__main__":
    sys.exit(main())
