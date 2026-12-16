#!/usr/bin/env python3
"""Score AI quotes against labels a person made (offline; no database, no AI call).

It reads, per job and per draft engine, the quote outcome the engine produced
(`webapp/quote_outcome.py`) and labels a person made in three frozen stages: the objects seen in the
renders, each object's row in the full pricing reference, and the list reconciled with staff's final
quote. It counts matches, misses, wrong matches, abstentions, scope left out, duplicated scope, sizes,
staff corrections, value difference, AI cost and time. File formats and the meaning of every figure:
docs/quote-engine-score.md.

A figure whose labels or inputs are missing is `not_measured` with null values, never zero. A failed or
missing draft is scored as a quote with nothing in it, never dropped. Matches are judged line by line
only when a person has linked the quote's lines to the labels (--links); without links the matched rows
are compared as a set, and those figures are `partly_measured`.

The report is ids, counts, digests, percentages, and AI cost and time only: its shape refuses
anything else, and refusals name the place in the file, never the value.

    python scripts/score_quote_engine.py --labels scope.json mapped.json confirmed.json \\
      --results results.json --reference pricing-reference.json [--links links.json] --out <evidence path>.json

Exit codes: 0 report written; 2 an input was refused (or --out exists); 1 any other error, printed
as its type name only.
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
TO_CHECK = ("wrong_match", "unjudged_match", "unpriced_with_match", "left_out")
CORRECTIONS = ("row_replaced", "row_added", "row_removed", "quantity_changed", "unit_changed", "line_removed", "line_added")
METRICS = ("covered_matched", "missed", "left_out_with_match", "unpriced_with_match", "wrong_matches", "unjudged_matches",
           "excluded_scope_matches", "abstained", "derivation_unpriced", "uncertain_labels", "left_out", "duplicated_lines",
           "quantity_agrees", "unit_agrees")
HOW_TO_READ = {
    "not_measured": "Not measured means unknown, never zero: a label kind, a link or an input is missing.",
    "partly_measured": "Partly measured counts cover only what was labelled, or come from comparing rows as a set "
                       "without links, where two swapped rows look right. They prove no target.",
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
LINE_LINKS = [{"line_id": "text", "label_id": "label?"}]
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
CORRECTIONS_SHAPE = {"status": ("enum", set(STATUSES)), **{key: "count?" for key in ("quote_lines", "lines_corrected", *CORRECTIONS)}}
REPORT = counts_report.Shape({
    "schema": ("const", REPORT_SCHEMA), "generated_at": "stamp",
    "label_files": [{"stage": ("enum", set(STAGES)), "digest": "digest"}], "results_digest": "digest", "links_digest": "digest?",
    "how_to_read": {key: ("const", text) for key, text in HOW_TO_READ.items()},
    "references": [{"digest": "digest", "row_count": "count"}],
    "labelled_jobs": "count", "owner_confirmed_jobs": "count",
    # What changed after the objects were listed and looked up; null without all three stages.
    "reconciled": ("nullable", {"labels_added": "count", "labels_changed": "count"}),
    # Every job beside every engine, failures included.
    "paired_runs": [{"job_id": "job", "runs": [{"engine": ("enum", set(ENGINES)), "draft": ("enum", set(DRAFTS)),
                                                "usd": "amount?", "seconds": "amount?"}]}],
    "engines": [{
        "engine": ("enum", set(ENGINES)), "quotes": "count", **{draft: "count" for draft in DRAFTS},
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
    return server.canonical_pricing_authority_unit(quote_engine.normalize_pricing_unit(unit))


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
        """Every job beside every engine that ran: a job an engine has no result for is shown as missing, not dropped."""
        quotes = {(quote.job_id, quote.engine): quote for quote in self.read(value)}
        engines = {engine for _job_id, engine in quotes}
        job_ids = sorted({*self.jobs, *(job_id for job_id, _engine in quotes)})
        return [quotes.get((job_id, engine)) or Quote(job_id, engine, "missing", None, None)
                for engine in ENGINES if engine in engines for job_id in job_ids]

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
    """The label each quote line stands for, and each staff-final line's when a person linked those too."""

    lines: Mapping[str, str | None]
    staff_lines: Mapping[str, str | None] | None


class LinkReader:
    """Reads who-is-who between quote lines and labels, made after both files were final."""

    def __init__(self, jobs: Mapping[str, Job], quotes: Iterable[Quote]) -> None:
        self.jobs = jobs
        self.quotes = {(quote.job_id, quote.engine): quote for quote in quotes}

    def read(self, value: dict[str, Any], *, labels_digest: str, results_digest: str) -> dict[tuple[str, str], Links]:
        if isinstance(value.get("quotes"), list):
            value = {**value, "quotes": [{"staff_lines": None, **entry} if isinstance(entry, dict) else entry
                                         for entry in value["quotes"]]}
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
            links[key] = Links(
                self._lines(entry["lines"], quote.lines, labels, f"{place}.lines"),
                None if entry["staff_lines"] is None
                else self._lines(entry["staff_lines"], quote.staff_lines, labels, f"{place}.staff_lines"))
        return links

    @staticmethod
    def _lines(entries: list[dict[str, Any]], lines: Iterable[Line], label_ids: set[str], place: str) -> dict[str, str | None]:
        line_ids = {line.line_id for line in lines}
        linked: dict[str, str | None] = {}
        for index, entry in enumerate(entries):
            here = f"{place}[{index}]"
            once(entry["line_id"], set(linked), f"{here}.line_id")
            if entry["line_id"] not in line_ids:
                raise InputRefused(f"{here}.line_id is no line of the quote")
            label_id = entry.get("label_id")
            if label_id is not None and label_id not in label_ids:
                raise InputRefused(f"{here}.label_id is no label of the job")
            linked[entry["line_id"]] = label_id
        if set(linked) != line_ids:
            raise InputRefused(f"{place} must link every line of the quote (a null label: not in the renders)")
        return linked


def most_pairs(labels: Iterable[Label], lines: list[Line]) -> dict[int, Label]:
    """The most labels that can each have a matched line of their own, by line number: a label takes any of its rows."""
    taken: dict[int, Label] = {}

    def give(label: Label, tried: set[int]) -> bool:
        for line in lines:
            if line.row_id in label.rows and line.number not in tried:
                tried.add(line.number)
                if line.number not in taken or give(taken[line.number], tried):
                    taken[line.number] = label
                    return True
        return False

    for label in labels:
        give(label, set())
    return taken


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

    def by_links(self, links: Mapping[str, str | None], alignment: str = "links") -> MatchScore:
        labels = {label.label_id: label for label in self.job.labels}
        lines_of: dict[str, list[Line]] = {label_id: [] for label_id in labels}
        verdicts: dict[int, str] = {}
        for line in self.lines:
            label = labels.get(links[line.line_id] or "")
            if label is not None:
                lines_of[label.label_id].append(line)
            if line.row_id is not None:
                verdicts[line.number] = self._verdict(line, label)

        def left_unpriced(label: Label) -> bool:
            return bool(lines_of[label.label_id]) and all(line.row_id is None for line in lines_of[label.label_id])

        matched = [label for label in self.covered if any(verdicts.get(line.number) == "right" for line in lines_of[label.label_id])]
        unpriced = [label for label in self.covered if left_unpriced(label)]
        left_out = [label for label in self.quoted if not lines_of[label.label_id]]
        tally = Counter(verdicts.values())
        score = MatchScore(alignment)
        metrics = score.metrics
        if self.covered:
            # An object with a row is missed whether the quote leaves it out, leaves it unpriced or prices it wrongly.
            metrics["covered_matched"] = Metric.measured(len(matched), len(self.covered))
            metrics["missed"] = Metric.measured(len(self.covered) - len(matched), len(self.covered))
            metrics["left_out_with_match"] = Metric.measured(sum(label.covered for label in left_out), len(self.covered))
            metrics["unpriced_with_match"] = Metric.measured(len(unpriced), len(self.covered))
        for key, mapping in (("abstained", "no_row"), ("derivation_unpriced", "derivation_only")):
            wanted = [label for label in self.quoted if label.mapping == mapping]
            if wanted:
                metrics[key] = Metric.measured(sum(left_unpriced(label) for label in wanted), len(wanted))
        judged = len(self.matches) - tally["unjudged"]
        if judged or not self.matches:
            metrics["wrong_matches"] = Metric.measured(tally["wrong"], judged, partly=judged < len(self.matches))
        metrics["unjudged_matches"] = Metric.measured(tally["unjudged"], len(self.matches))
        if any(label.excluded for label in self.job.labels):
            metrics["excluded_scope_matches"] = Metric.measured(tally["excluded"], len(self.matches))
        if self.quoted:
            metrics["left_out"] = Metric.measured(len(left_out), len(self.quoted), partly=not self.job.all_scope)
        metrics["duplicated_lines"] = Metric.measured(
            sum(max(0, len(lines) - 1) for lines in lines_of.values()), len(self.lines))
        self._uncertain(metrics)
        pairs = [(label, next((line for line in lines_of[label.label_id] if line.row_id in label.rows),
                              lines_of[label.label_id][0])) for label in self.quoted if lines_of[label.label_id]]
        self._sizes(metrics, pairs, partly=False)
        score.to_check = [
            *({"result": f"{verdict}_match", "label_id": links[line.line_id], "line_number": line.number}
              for verdict in ("wrong", "unjudged") for line in self.matches if verdicts[line.number] == verdict),
            *({"result": "unpriced_with_match", "label_id": label.label_id, "line_number": lines_of[label.label_id][0].number}
              for label in unpriced),
            *({"result": "left_out", "label_id": label.label_id, "line_number": None} for label in left_out),
        ]
        return score

    def _verdict(self, line: Line, label: Label | None) -> str:
        """right, wrong, excluded (the right row for scope staff left out) or unjudged."""
        if label is None:
            return "wrong" if self.job.all_scope else "unjudged"
        if not label.judgeable:
            return "unjudged"
        if not label.has_row or line.row_id not in label.rows:
            return "wrong"
        return "excluded" if label.excluded else "right"

    def by_row_ids(self) -> MatchScore:
        """Without links: the quote's rows against the labels' as sets with repeats, so every figure is partial."""
        score = MatchScore("row_ids")
        metrics = score.metrics
        matched = most_pairs(self.covered, self.matches)
        rest = [line for line in self.matches if line.number not in matched]
        outside = [label for label in self.job.labels if label.excluded and label.has_row]
        excluded = len(most_pairs(outside, rest))
        leftover = len(rest) - excluded
        if self.covered:
            metrics["covered_matched"] = Metric.measured(len(matched), len(self.covered), partly=True)
            metrics["missed"] = Metric.measured(len(self.covered) - len(matched), len(self.covered), partly=True)
        # A leftover row is wrong only when every object is listed and settled; else nobody knows.
        judged = self.job.all_scope and all(label.judgeable for label in self.job.labels)
        if judged:
            metrics["wrong_matches"] = Metric.measured(leftover, len(self.matches), partly=True)
        metrics["unjudged_matches"] = Metric.measured(0 if judged else leftover, len(self.matches), partly=True)
        if outside:
            metrics["excluded_scope_matches"] = Metric.measured(excluded, len(self.matches), partly=True)
        self._uncertain(metrics)
        # Sizes only where the label and the line can be nothing but each other.
        could_be = [(label, line) for label in self.covered for line in self.matches if line.row_id in label.rows]
        labels_seen = Counter(label.label_id for label, _line in could_be)
        lines_seen = Counter(line.number for _label, line in could_be)
        self._sizes(metrics, [(label, line) for label, line in could_be
                              if labels_seen[label.label_id] == lines_seen[line.number] == 1], partly=True)
        return score

    def _uncertain(self, metrics: dict[str, Metric]) -> None:
        looked_up = [label for label in self.job.labels if label.mapping is not None]
        if looked_up:
            metrics["uncertain_labels"] = Metric.measured(sum(label.mapping == "uncertain" for label in looked_up), len(looked_up))

    @staticmethod
    def _sizes(metrics: dict[str, Metric], pairs: list[tuple[Label, Line]], *, partly: bool) -> None:
        sized = [(label, line) for label, line in pairs if label.quantity is not None]
        united = [(label, line) for label, line in pairs if label.unit]
        if sized:
            # The same number in another unit is another size.
            metrics["quantity_agrees"] = Metric.measured(sum(
                same_quantity(label.quantity, line.quantity) and label.unit in ("", line.unit)
                for label, line in sized), len(sized), partly=partly)
        if united:
            metrics["unit_agrees"] = Metric.measured(
                sum(label.unit == line.unit for label, line in united), len(united), partly=partly)


class StaffComparison:
    """What staff changed between the engine's quote and their final one, and how far its value moved."""

    def __init__(self, quote: Quote, links: Links | None = None) -> None:
        self.quote, self.links = quote, links

    def corrections(self) -> dict[str, int] | None:
        """None unless staff's final quote was edited from this very draft, so line ids name the same lines."""
        if self.quote.lines is None or self.quote.staff_lines is None or not self.quote.staff_same_draft:
            return None
        counts = Counter({key: 0 for key in CORRECTIONS})
        final = {line.line_id: line for line in self.quote.staff_lines}
        corrected = 0
        for line in self.quote.lines:
            changes = self._changes(line, final.pop(line.line_id, None))
            counts.update(changes)
            corrected += bool(changes)
        counts["line_added"] = len(final)
        return {"quote_lines": len(self.quote.lines), "lines_corrected": corrected, **{key: counts[key] for key in CORRECTIONS}}

    @staticmethod
    def _changes(line: Line, final: Line | None) -> list[str]:
        if final is None:
            return ["line_removed"]
        changes = []
        if line.row_id != final.row_id:
            changes.append("row_added" if line.row_id is None else "row_removed" if final.row_id is None else "row_replaced")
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

        Lines pair by id when staff edited this draft, else by the label both were linked to. A line with
        no partner counts in full.
        """
        final = self._final_value()
        same_draft = self.quote.staff_same_draft
        if final is None or not (same_draft or (self.links is not None and self.links.staff_lines is not None)):
            return None
        moved: dict[Any, list[float]] = {}
        for side, lines, sign in (("lines", self.quote.lines, 1), ("staff_lines", self.quote.staff_lines, -1)):
            for line in lines:
                key = line.line_id if same_draft else getattr(self.links, side)[line.line_id] or (side, line.line_id)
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
            "quote_lines": len(lines), "priced_from_reference": sum(line.row_id is not None for line in lines),
            **{key: metric.as_report() for key, metric in self.match.metrics.items()},
            "to_check": self.match.to_check,
            "staff_corrections": corrections_report(self.corrections, "measured"),
            "value_difference": single("pct", self.value_pct), "line_value_difference": single("pct", self.line_value_pct),
            "ai_cost": single("usd", self.quote.cost_usd), "ai_time": single("seconds", self.quote.seconds),
        }


def corrections_report(counts: Mapping[str, int] | None, status: str) -> dict[str, Any]:
    keys = ("quote_lines", "lines_corrected", *CORRECTIONS)
    return {"status": status if counts else "not_measured", **{key: counts[key] if counts else None for key in keys}}


class EngineTotals:
    """One engine's figures over every job, the ones it failed included."""

    def __init__(self, engine: str, scores: list[QuoteScore]) -> None:
        self.engine, self.scores = engine, scores

    def _numbers(self, values: Iterable[float | None]) -> tuple[str, list[float]]:
        known = [value for value in values if value is not None]
        return total_status(len(known), len(self.scores)), known

    def as_report(self) -> dict[str, Any]:
        drafts = Counter(score.quote.draft for score in self.scores)
        entry: dict[str, Any] = {"engine": self.engine, "quotes": len(self.scores), **{draft: drafts[draft] for draft in DRAFTS}}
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
        status, values = self._numbers(score.quote.cost_usd for score in self.scores)
        entry["ai_cost"] = {"status": status, "quotes": len(values),
                            "usd_total": round(math.fsum(values), 6) if values else None, "usd_mean": mean(values, 6)}
        status, values = self._numbers(score.quote.seconds for score in self.scores)
        entry["ai_time"] = {"status": status, "quotes": len(values), "seconds_mean": mean(values, 3),
                            # Nearest rank: a time that was really measured.
                            "seconds_p95": sorted(values)[math.ceil(0.95 * len(values)) - 1] if values else None}
        return entry


def mean(values: Iterable[float], digits: int) -> float | None:
    values = list(values)
    return round(math.fsum(values) / len(values), digits) if values else None


def score_files(args: argparse.Namespace, now: dt.datetime | None = None) -> dict[str, Any]:
    """Read the inputs and return the checked report."""
    references = {reference.digest: reference for reference in (
        Reference.read(path, f"--reference file {index}") for index, path in enumerate(args.reference, start=1))}
    label_files = [read_json(path, f"--labels file {index}") for index, path in enumerate(args.labels, start=1)]
    results_digest, results = read_json(args.results, "results")
    labels = LabelReader(references).read(label_files)
    quotes = ResultReader(references, labels.jobs).every_run(results)
    links_digest, links = None, {}
    if args.links is not None:
        links_digest, value = read_json(args.links, "links")
        links = LinkReader(labels.jobs, quotes).read(value, labels_digest=label_files[-1][0], results_digest=results_digest)
    scores = [QuoteScore.of(quote, labels.jobs.get(quote.job_id), links.get((quote.job_id, quote.engine))) for quote in quotes]
    by_engine = {engine: [score for score in scores if score.quote.engine == engine] for engine in ENGINES}
    report = {
        "schema": REPORT_SCHEMA, "generated_at": (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "label_files": [{"stage": stage, "digest": digest} for stage, digest in labels.files],
        "results_digest": results_digest, "links_digest": links_digest, "how_to_read": dict(HOW_TO_READ),
        "references": [{"digest": reference.digest, "row_count": len(reference.row_ids)} for reference in references.values()],
        "labelled_jobs": len(labels.jobs), "owner_confirmed_jobs": sum(job.owner_confirmed for job in labels.jobs.values()),
        "reconciled": labels.reconciled,
        "paired_runs": [{"job_id": job_id, "runs": [
            {"engine": quote.engine, "draft": quote.draft, "usd": quote.cost_usd, "seconds": quote.seconds}
            for quote in quotes if quote.job_id == job_id]} for job_id in sorted({quote.job_id for quote in quotes})],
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

    lines = [f"{entry['engine']}: {entry['quotes']} jobs, {entry['failed']} failed, {entry['missing']} missing; "
             f"covered lines matched {said(entry['covered_matched'])}; left out though a row exists "
             f"{said(entry['left_out_with_match'])}; unpriced though a row exists {said(entry['unpriced_with_match'])}; "
             f"wrong matches {said(entry['wrong_matches'])}" for entry in report["engines"]]
    for job in report["paired_runs"]:
        lines.append(f"{job['job_id']}: " + "; ".join(
            f"{run['engine']} " + (run["draft"] if run["draft"] != "drafted" else "time not measured" if run["seconds"] is None
                                   else f"{run['seconds']:g} s") for run in job["runs"]))
    return "\n".join([*lines, *report["how_to_read"].values()])


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Score AI quotes against labels a person made (offline).")
    parser.add_argument("--labels", type=Path, nargs="+", required=True,
                        help=f"label files in the order they were made: scope, mapped, confirmed ({LABELS_SCHEMA})")
    parser.add_argument("--results", type=Path, required=True, help=f"engine quotes ({RESULTS_SCHEMA})")
    parser.add_argument("--links", type=Path, help=f"which label each quote line stands for ({LINKS_SCHEMA})")
    parser.add_argument("--reference", type=Path, nargs="+", required=True, help="the captured pricing reference file of each job")
    parser.add_argument("--out", type=Path, required=True, help="report file to create (never overwritten)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, now: dt.datetime | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.out.exists():
            raise InputRefused("--out already exists: a report is never overwritten")
        report = score_files(args, now)
        with args.out.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
    except InputRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # any other failure: type name only, never the message
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(summary(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
