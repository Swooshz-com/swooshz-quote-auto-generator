#!/usr/bin/env python3
"""Score AI quotes against labels a person made (offline; no database, no AI call).

It reads, per job and per draft engine, the quote outcome the engine produced
(`webapp/quote_outcome.py`) and labels a person made in three frozen stages: the objects seen in the
renders, each object's row in the full pricing reference, and the list reconciled with staff's final
quote. It counts matches, misses, wrong matches, abstentions, scope left out, made up or duplicated, sizes,
staff corrections, value difference, AI cost and time. File formats and the meaning of every figure:
docs/quote-engine-score.md.

A figure whose labels or inputs are missing is `not_measured` with null values, never zero, and one that
rests on labels nobody settled is `partly_measured`; what nobody settled is named. An object nobody could
size is named too, and is in no quantity or unit figure, whatever an engine quotes for it. A failed or
missing draft is scored as a quote with nothing in it, never dropped, and an engine that returned nothing
is named. Matches are judged line by line only when a person has linked the quote's lines to the labels
(--links); without links the matched rows are compared as a set, and those figures are `partly_measured`.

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
from typing import Any, Callable, Collection, Iterable, Mapping, NamedTuple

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
TO_CHECK = ("wrong_match", "unjudged_match", "unpriced_with_match", "left_out", "duplicated_line", "possible_duplicate",
            "invented_line", "wrong_size")
# What staff put in place of a reference price, by the final line's price status.
STAFF_PRICES = {"priced": "priced_by_hand", "included": "marked_included", "deferred": "left_to_price_later"}
CORRECTIONS = ("row_replaced", "row_added", "row_removed", *STAFF_PRICES.values(), "quantity_changed", "unit_changed",
               "line_removed", "line_added")
CORRECTION_COUNTS = ("quote_lines", "note_lines", "lines_corrected", *CORRECTIONS)
FREEZE = ("matches_posted_digest", "not_checked")
# What keeps a figure partly measured, in the words the command prints.
OPEN_POINTS = {"undecided": "undecided (uncertain)", "scope_not_listed": "not every object listed"}
# What an object nobody could size lacks, and the figures it is therefore not in.
UNSIZED = {"quantity": "no quantity", "unit": "no unit", "quantity_and_unit": "no quantity and no unit"}
METRICS = ("covered_matched", "missed", "left_out_with_match", "unpriced_with_match", "wrong_matches", "unjudged_matches",
           "excluded_scope_matches", "abstained", "derivation_unpriced", "uncertain_labels", "left_out", "duplicated_lines",
           "invented_unpriced", "quantity_agrees", "unit_agrees")
# The figures that count only the objects of some mappings.
HAS_ROW = ("direct", "alternatives")
FIGURE_OF = {"covered_matched": HAS_ROW, "missed": HAS_ROW, "left_out_with_match": HAS_ROW, "unpriced_with_match": HAS_ROW,
             "abstained": ("no_row",), "derivation_unpriced": ("derivation_only",)}
HOW_TO_READ = {
    "not_measured": "Not measured means unknown, never zero: a label kind, a link or an input is missing.",
    "partly_measured": "Partly measured counts rest on labels that are not all settled or listed, cover only some "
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
PATTERN_WORDS = {
    "job": "job-<number>, or quote- and 24 characters of 0-9 and a-f", "label": "label-<number>",
    "digest": "sha256: and 64 characters of 0-9 and a-f", "text": "one line of text, 1 to 300 characters",
}
SIZE_SHAPE = {"label_id": "label", "seen_as": "text?", "quantity": "positive?", "unit": "text?"}
MAPPING_SHAPE = {"mapping": ("enum", set(MAPPINGS)), "rows": ["text"]}


def _stage_shape(stage: str, job: dict[str, Any], label: dict[str, Any]) -> counts_report.Shape:
    return counts_report.Shape({
        "schema": ("const", LABELS_SCHEMA), "stage": ("const", stage), "previous_digest": "digest?",
        "jobs": [{"job_id": "job", **job, "labels": [label]}]}, PATTERNS, f"{stage} labels", PATTERN_WORDS)


STAGE_SHAPES = {
    # Made before anyone opens the reference, so this file has no place for a row.
    "scope": _stage_shape("scope", {"all_scope_listed": "bool"}, SIZE_SHAPE),
    "mapped": _stage_shape("mapped", {"reference_digest": "digest"}, {"label_id": "label", **MAPPING_SHAPE}),
    "confirmed": _stage_shape("confirmed", {"reference_digest": "digest", "owner_confirmed": "bool"},
                              {**SIZE_SHAPE, **MAPPING_SHAPE, "excluded": "bool?"}),
}
# Read with every `label_id` as a list: none, one, or the like objects the line could stand for. `only_these`: a person
# says the line is for exactly the objects it names, all of them, however much it quotes.
LINE_LINK = {"line_id": "text", "label_id": ["label"]}
LINKS_SHAPE = counts_report.Shape({
    "schema": ("const", LINKS_SCHEMA), "labels_digest": "digest", "results_digest": "digest",
    "quotes": [{"job_id": "job", "engine": ("enum", set(ENGINES)), "lines": [{**LINE_LINK, "only_these": "bool?"}],
                # The staff-final quote's lines, when its value is to be compared line by line.
                "staff_lines": ("nullable", [LINE_LINK])}],
}, PATTERNS, "links", PATTERN_WORDS)
RESULT_SHAPE = counts_report.Shape({
    "job_id": "job", "engine": ("enum", set(ENGINES)), "reference_digest": "digest",
    # null: the draft failed. An outcome is read with LINE_SHAPE below.
    "outcome": "any",
    "ai": ("nullable", {"cost_usd": "amount?", "seconds": "amount?"}),
    "staff_final": ("nullable", {"same_draft": "bool", "outcome": "any"}),
}, PATTERNS, words=PATTERN_WORDS)
# The fields the scorer uses of one quote outcome line; the line may hold more.
LINE_SHAPE = counts_report.Shape({
    "line_id": "text", "price_ref_id": "text?", "quantity": "number?", "unit": "any", "amount": "number?",
    "price_status": ("enum", set(quote_outcome.PRICE_STATUSES)), "billable": "bool",
}, PATTERNS, words=PATTERN_WORDS)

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
    # Why figures stay partly measured whatever an engine quotes: the objects, or jobs, a person left open.
    "open_points": [{"job_id": "job", "label_id": "label?", "point": ("enum", set(OPEN_POINTS))}],
    # The objects nobody could size, by what they lack: in no engine's quantity_agrees, or unit_agrees, whatever it quotes.
    "unsized": [{"job_id": "job", "label_id": "label", "missing": ("enum", set(UNSIZED))}],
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


# Ways people write the units the app knows, beyond the ones it reads itself.
UNIT_SPELLINGS = (
    (re.compile(r"sq(uare)? ?m(et(er|re)s?|trs?)?"), "sqm"),
    (re.compile(r"((linear|running) )?m(et(er|re)s?|trs?)|lm"), "m"),
    (re.compile(r"each|ea"), "nos"),
)


def same_size_unit(unit: Any) -> str:
    """A typed unit as the app spells it, whatever its letter case, dots or spacing. `m`, `m run` and `m length` are one
    length, as the app prices them (`pricing_unit_quantity_basis`)."""
    text = " ".join(server.clean_text(unit).lower().replace(".", " ").split())
    text = next((spelling for pattern, spelling in UNIT_SPELLINGS if pattern.fullmatch(text)), text)
    known = server.canonical_pricing_authority_unit(quote_engine.normalize_pricing_unit(text)).lower()
    return "m run" if known in server.LINEAR_TAKEOFF_UNITS else known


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
        return self.mapping in HAS_ROW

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

    @property
    def settled(self) -> bool:
        """Every object was listed, and a person knows what the reference holds for each one to be quoted. An undecided or
        unlisted object may have a row of its own, or none."""
        return self.all_scope and all(label.judgeable for label in self.labels if not label.excluded)

    def holds_any(self, mappings: Collection[str]) -> bool:
        return any(label.mapping in mappings for label in self.labels if not label.excluded)


@dataclass(frozen=True)
class LabelSet:
    """The labels of the last stage given, with what reconciling changed."""

    stage: str
    files: tuple[tuple[str, str], ...]
    jobs: Mapping[str, Job]
    reconciled: Mapping[str, int] | None = None

    def open_points(self) -> list[dict[str, Any]]:
        """What the labels leave open. An object staff kept out is in no figure these points could spoil."""
        points = []
        for job in self.jobs.values():
            if not job.all_scope:
                points.append({"job_id": job.job_id, "label_id": None, "point": "scope_not_listed"})
            for label in job.labels:
                if not label.excluded and label.mapping == "uncertain":
                    points.append({"job_id": job.job_id, "label_id": label.label_id, "point": "undecided"})
        return points

    def unsized(self) -> list[dict[str, Any]]:
        """The objects to be quoted that nobody could size. They are as final as the labels: the digest covers them."""
        lacks = {(True, False): "quantity", (False, True): "unit", (True, True): "quantity_and_unit"}
        return [{"job_id": job.job_id, "label_id": label.label_id, "missing": lacks[label.quantity is None, not label.unit]}
                for job in self.jobs.values() for label in job.labels
                if not label.excluded and (label.quantity is None or not label.unit)]

    def said(self) -> list[str]:
        """What a person should know, or settle, before the digest is posted."""
        points, unsized, lines = self.open_points(), self.unsized(), []
        no_row = [job.job_id for job in self.jobs.values() if job.settled and not job.holds_any(HAS_ROW)]
        if points:
            lines.append(f"Still open, so some figures stay partly measured and cannot answer a gate: {self._places(points, 'point', OPEN_POINTS)}.")
        if unsized:
            lines.append("Nobody could size these, so the quantity or unit figures leave them out, for both engines alike: "
                         f"{self._places(unsized, 'missing', UNSIZED)}.")
        if no_row:
            lines.append("No object to be quoted has a row of its own in these jobs, so the covered figures leave them out, for both "
                         f"engines alike: {', '.join(no_row)}.")
        return [*lines, 'See "Objects nobody can size or settle" in docs/quote-engine-score.md.'] if lines else []

    @staticmethod
    def _places(entries: list[dict[str, Any]], key: str, words: Mapping[str, str]) -> str:
        return "; ".join(f"{said}: " + ", ".join(" ".join(filter(None, (entry["job_id"], entry["label_id"]))) for entry in entries if entry[key] == kind)
                         for kind, said in words.items() if any(entry[key] == kind for entry in entries))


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

    @property
    def only_a_note(self) -> bool:
        """The app never sends a note to Output, and keeps it with no row, price or size until staff size it. An
        outcome does not mark notes, so a suggestion that names no size either reads as one."""
        return (not self.billable and self.row_id is None and self.price_status == "unresolved"
                and not (self.unit and (self.quantity or 0) > 0))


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


def repeated_field(text: str) -> int | None:
    """Where valid JSON text holds a field a second time in one group of fields, which JSON reads as the last one only."""
    decoder, groups, at, mode = json.JSONDecoder(), [], 0, "value"

    def skip(at: int) -> int:
        while at < len(text) and text[at] in " \t\r\n":
            at += 1
        return at

    while True:
        at = skip(at)
        if mode == "key":
            key, end = json.decoder.scanstring(text, at + 1)
            if key in groups[-1]:
                return at
            groups[-1].add(key)
            at, mode = skip(end) + 1, "value"
        elif mode == "value" and text[at] in "{[":
            groups.append(set() if text[at] == "{" else None)
            at = skip(at + 1)
            mode = "end" if text[at] in "}]" else "key" if groups[-1] is not None else "value"
        elif mode == "value":
            at, mode = decoder.raw_decode(text, at)[1], "end"
        elif not groups:
            return None
        elif text[at] == ",":
            at, mode = at + 1, "key" if groups[-1] is not None else "value"
        else:
            groups.pop()
            at += 1


def read_json(path: Path, name: str) -> tuple[str, dict[str, Any]]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise InputRefused(f"{name} cannot be opened ({type(exc).__name__})") from None
    repeated = False

    def group(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal repeated
        value = dict(pairs)
        repeated |= len(value) < len(pairs)
        return value

    try:
        value = json.loads(raw, object_pairs_hook=group)
    except json.JSONDecodeError as exc:
        raise InputRefused(f"{name} stops making sense as JSON at line {exc.lineno}, column {exc.colno}: look there and just before "
                           "it for a comma, quote or bracket that is missing or one too many") from None
    except UnicodeDecodeError as exc:
        raise InputRefused(f"{name} holds a character it cannot read at line {raw[:exc.start].count(10) + 1}: save the file as "
                           "UTF-8") from None
    if repeated:
        # JSON would keep the last of the two silently: a second `labels` list would drop the first (PR 579 G2 L7).
        text = raw.decode(json.detect_encoding(raw), "surrogatepass")
        at = repeated_field(text)
        raise InputRefused(f"{name} holds one field twice in the same {{ }} group, the second time at line {text.count(chr(10), 0, at) + 1}, "
                           f"column {at - text.rfind(chr(10), 0, at)}: keep one of them")
    if not isinstance(value, dict):
        raise InputRefused(f"{name} must be one group of fields in {{ }}")
    return "sha256:" + hashlib.sha256(raw).hexdigest(), value


def shaped(shape: counts_report.Shape, value: Any, place: str = "") -> None:
    try:
        shape.check(value, place)
    except counts_report.ReportRefused as exc:
        raise InputRefused(str(exc)) from None


def sized(quantity: float | None, place: str) -> float | None:
    """A size, refused when it is too small to compare: sizes are compared as whole millionths."""
    if quantity is not None and 0 < quantity < 1 / PARTS:
        raise InputRefused(f"{place}.quantity is too small to be a size: it must be at least 0.000001")
    return quantity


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
        return self._jobs("scope", entries, lambda entry, place: Job(
            entry["job_id"], None, entry["all_scope_listed"], tuple(
                Label(label["label_id"], sized(label.get("quantity"), f"{place}.labels[{index}]"), same_size_unit(label.get("unit")))
                for index, label in enumerate(entry["labels"]))))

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
                Label(label["label_id"], sized(label.get("quantity"), f"{place}.labels[{index}]"), same_size_unit(label.get("unit")),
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
            shaped(RESULT_SHAPE, {**entry, **{key: None for key in ("ai", "staff_final") if key not in entry}}
                   if isinstance(entry, dict) else entry, place)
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
                lines.append(Line(len(lines) + 1, used["line_id"], row_id, sized(used.get("quantity"), here), same_size_unit(used["unit"]),
                                  used.get("amount"), used["price_status"], used["billable"]))
        return tuple(lines)


@dataclass(frozen=True)
class Links:
    """The labels each quote line stands for (none: nothing in the renders), and each staff-final line's when a
    person linked those too. `only_these`: the quote lines a person says are for exactly the objects they name, all of them."""

    lines: Mapping[str, tuple[str, ...]]
    staff_lines: Mapping[str, tuple[str, ...]] | None
    only_these: frozenset[str] = frozenset()


class LinkReader:
    """Reads who-is-who between quote lines and labels, made after both files were final."""

    def __init__(self, jobs: Mapping[str, Job], quotes: Iterable[Quote]) -> None:
        self.jobs = jobs
        self.quotes = {(quote.job_id, quote.engine): quote for quote in quotes}

    def read(self, value: dict[str, Any], *, labels_digest: str, results_digest: str) -> dict[tuple[str, str], Links]:
        if isinstance(value.get("quotes"), list):
            value = {**value, "quotes": [
                {**entry, "staff_lines": None, **{key: self._listed(entry[key]) for key in ("lines", "staff_lines") if key in entry}}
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
                else self._lines(entry["staff_lines"], quote.staff_lines, labels, f"{place}.staff_lines"),
                frozenset(line["line_id"] for line in entry["lines"] if line.get("only_these")))
            places = {line["line_id"]: f"{place}.lines[{number}].label_id" for number, line in enumerate(entry["lines"])}
            try:
                line_id = self._missing_like_objects(job, quote.lines, linked)
            except TooManyWays:
                raise InputRefused(f"{place}.lines: one list joins too many different lines and objects to tell which is which: "
                                   'link each line to its own object, and add "only_these": true where a line is for several together') from None
            except Unclear as exc:
                raise InputRefused(f"{next(there for line_id, there in places.items() if line_id in exc.line_ids)} names several objects, and "
                                   "the sizes do not settle which of them the line is for: name the one it is for, or add "
                                   '"only_these": true beside label_id when it is for all of them together') from None
            if line_id is not None:
                raise InputRefused(f"{places[line_id]} must list every like object the line stands for: it quotes "
                                   "more than its own object needs, just enough for a like one no line is linked to. If the line "
                                   'really is for its own object alone, quoted too large, add "only_these": true beside label_id')
        return links

    @staticmethod
    def _missing_like_objects(job: Job, lines: tuple[Line, ...], links: Links) -> str | None:
        """The id of a line that quotes exactly what its own objects and some like ones (same rows) need together,
        while nobody linked those. Scored like that, one row of 2 would read worse than two rows."""
        scopes = scopes_of(job.labels, lines, links.lines, links.only_these, certain=True)
        unlinked = [label for scope in scopes if not scope.lines for label in scope.labels if label.covered]
        for scope in scopes:
            def needs(label: Label) -> float | None:
                # What is counted in pieces is at least one piece.
                return label.quantity if label.quantity is not None else 1.0 if scope.unit == "nos" else None

            rows = {label.rows for label in scope.labels if label.has_row}
            own = [needs(label) for label in scope.labels]
            like = [needs(label) for label in unlinked if label.rows in rows and label.unit in ("", scope.unit)]
            if not scope.countable or None in own or None in like or any(line.line_id in links.only_these for line in scope.lines):
                continue
            spare = round((math.fsum(line.quantity for line in scope.countable) - math.fsum(own)) * PARTS)
            sums = {0}
            for need in like:
                sums |= {total for total in (already + round(need * PARTS) for already in sums) if total <= spare + 1}
            if any(total and abs(total - spare) <= 1 for total in sums):
                return scope.countable[0].line_id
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


# Sizes are typed or worked out, so they are compared as whole millionths: 0.1 + 0.2 is 0.3.
PARTS = 1_000_000
# How much the matcher looks through, a few seconds at most: the sums that the lines, or the objects, of one list can make
# (twelve that all differ), and the ways to have used up some of the lines and some of the objects.
MOST_SUMS = 2 ** 12
MOST_WAYS = 2 ** 17


class TooManyWays(Exception):
    """One list joins too many different lines and objects to find which is which."""


class Unclear(Exception):
    """The sizes do not say which objects these lines are for, so a person has to."""

    def __init__(self, line_ids: set[str]) -> None:
        super().__init__()
        self.line_ids = line_ids


# Lines for objects, as (kind, how many) of each.
Group = tuple[tuple[tuple[int, int], ...], tuple[tuple[int, int], ...]]


@dataclass(frozen=True)
class Piece:
    """A line or an object as the matcher sees it: its size in millionths (None: no size to go by) and its unit."""

    size: int | None
    unit: str
    wanted: bool = True


class Stand(NamedTuple):
    """Which lines are for which objects together, by their places."""

    lines: tuple[int, ...]
    objects: tuple[int, ...]


class Figures(NamedTuple):
    """What a reading gives the objects staff want: how many get a right row, a line, their size and their unit. And the lines
    on a wrong row, whether nobody can judge the row of some line, and the lines left over."""

    right: int = 0
    held: int = 0
    sized: int = 0
    united: int = 0
    wrong: int = 0
    unjudged: bool = False
    left_over: int = 0

    def plus(self, other: "Figures") -> "Figures":
        return Figures(*map(sum, zip(self, other)))._replace(unjudged=self.unjudged or other.unjudged)


NO_FIGURES = Figures()


class Matcher:
    """Finds which of some lines are for which of some objects, whatever order they come in.

    A line is for one object. Only sizes that fit exactly say otherwise: one line whose size is that of several objects
    together (and of no single one) is for them all, and several lines that are all right are for the objects whose sizes
    they make up together. Of all the ways to place the lines, this takes the one with, in turn: the most objects that
    get a line right for them, the most objects that get any line, the fewest lines of a wrong size, the fewest lines left
    over. No step rewards a change for the worse: taking away a price, a size that fits or a
    line only takes ways away. Whether that is the only way to read them is for `scores_otherwise` to say.

    `linked`, `right`, `counts`, `wrong` and `unjudged` hold per line the objects it may be for, those it is right for, those it
    is right for as far as anyone can judge, those it is a wrong match for, and those nobody can judge its row for. The caller
    sorts lines and objects by what they hold, so ties always end the same way.
    """

    # One number per way: each field outweighs every later one, and the fields add up.
    WEIGHT = 2 ** 20

    def __init__(self, lines: list[Piece], objects: list[Piece], linked: list[set[int]], right: list[set[int]],
                 counts: list[set[int]], wrong: list[set[int]], unjudged: list[set[int]]) -> None:
        self.lines, self.objects = lines, objects
        self.linked, self.right, self.counts, self.wrong, self.unjudged = linked, right, counts, wrong, unjudged
        self.holds = (linked, right, counts, wrong, unjudged)
        # Lines and objects that nothing tells apart are counted, not tried one by one.
        self.object_kinds = self._kinds(range(len(objects)), lambda place: (objects[place], self._links_of(place)))
        self.line_kinds = self._kinds(range(len(lines)), lambda place: (lines[place], self._linked_kinds(place)))
        # `others` are no way to place a line, only another way to read it.
        self.groups, self.others = self._exact_groups()

    @staticmethod
    def _kinds(places: Iterable[int], key: Callable[[int], Any]) -> list[list[int]]:
        kinds: dict[Any, list[int]] = {}
        for place in places:
            kinds.setdefault(key(place), []).append(place)
        return list(kinds.values())

    def _links_of(self, place: int) -> tuple[tuple[bool, ...], ...]:
        return tuple(tuple(place in holds[line] for holds in self.holds) for line in range(len(self.lines)))

    def _linked_kinds(self, line: int) -> tuple[tuple[bool, ...], ...]:
        return tuple(tuple(kind[0] in holds[line] for holds in self.holds) for kind in self.object_kinds)

    def fits(self, line: int, place: int) -> bool:
        """The line has exactly this object's size."""
        size, wanted = self.lines[line], self.objects[place]
        return place in self.linked[line] and size.size is not None and size.size == wanted.size and wanted.unit in ("", size.unit)

    def _exact_groups(self) -> tuple[list[Group], list[Group]]:
        """Every line that has the size of several objects together, and every choice of several lines, all right, that make up one
        object: (kind, how many) of the lines and of the objects. Apart from those: a line that has the size of one object too,
        lines that are not all right, and lines that make up all the objects together, or all that staff want, each right for those
        it names."""
        groups, others = [], []
        for unit in sorted({line.unit for line in self.lines if line.size is not None}):
            lines = {index: self.lines[kind[0]].size for index, kind in enumerate(self.line_kinds)
                     if self.lines[kind[0]].unit == unit and self.lines[kind[0]].size is not None}
            objects = {index: self.objects[kind[0]].size for index, kind in enumerate(self.object_kinds)
                       if self.objects[kind[0]].unit in ("", unit) and self.objects[kind[0]].size is not None}
            single = {index for index in lines if any(self.fits(self.line_kinds[index][0], kind[0]) for kind in self.object_kinds)}
            for held, total in self._sums(objects, self.object_kinds, max(lines.values(), default=0)):
                for line, size in lines.items():
                    if size == total and self._hold_all(((line, 1),), held, self.linked):
                        (others if line in single else groups).append((((line, 1),), held))
            for used, total in self._sums(lines, self.line_kinds, max(objects.values(), default=0)):
                for place, size in objects.items():
                    if size == total and self._hold_all(used, ((place, 1),), self.linked):
                        (groups if self._hold_all(used, ((place, 1),), self.counts) else others).append((used, ((place, 1),)))
            wanted = tuple(index for index, kind in enumerate(self.object_kinds) if self.objects[kind[0]].wanted)
            for kinds in {wanted, tuple(range(len(self.object_kinds)))}:
                every = tuple((index, len(self.object_kinds[index])) for index in kinds)
                if sum(count for _kind, count in every) > 1 and set(kinds) <= set(objects):
                    places = {self.object_kinds[index][0] for index in kinds}
                    able = {index: size for index, size in lines.items() if (named := places & self.linked[self.line_kinds[index][0]])
                            and named <= self.counts[self.line_kinds[index][0]]}
                    others += [(used, every) for used in self._that_make(sum(objects[index] * count for index, count in every), able)]
        return groups, others

    def _that_make(self, total: int, sizes: Mapping[int, int]) -> list[tuple[tuple[int, int], ...]]:
        """Every choice of two or more lines of exactly this size together, found from what each half of the lines can make."""
        halves: list[dict[int, list[tuple[tuple[int, int], ...]]]] = []
        for half in (list(sizes)[::2], list(sizes)[1::2]):
            made: dict[int, list[tuple[tuple[int, int], ...]]] = {0: [()]}
            for index in half:
                more = dict(made)
                for count in range(1, len(self.line_kinds[index]) + 1):
                    for already, chosen in made.items():
                        if already + count * sizes[index] <= total:
                            size = already + count * sizes[index]
                            more[size] = [*more.get(size, []), *((*one, (index, count)) for one in chosen)]
                made = more
                if sum(map(len, made.values())) > MOST_WAYS:
                    raise TooManyWays
            halves.append(made)
        both = [tuple(sorted((*one, *other))) for already, chosen in halves[0].items() for one in chosen
                for other in halves[1].get(total - already, ())]
        return [used for used in both if sum(count for _kind, count in used) > 1]

    @staticmethod
    def _sums(sizes: Mapping[int, int], kinds: list[list[int]], most: int) -> list[tuple[tuple[tuple[int, int], ...], int]]:
        """Every choice of two or more that is no larger than `most`, as (kind, how many), and its size."""
        choices: list[tuple[tuple[tuple[int, int], ...], int]] = [((), 0)]
        for index, size in sizes.items():
            choices += [((*chosen, (index, count)), total + count * size) for chosen, total in choices
                        for count in range(1, min(len(kinds[index]), (most - total) // size) + 1)]
            if len(choices) > MOST_SUMS:
                raise TooManyWays
        return [(chosen, total) for chosen, total in choices if sum(count for _kind, count in chosen) > 1]

    def _hold_all(self, lines: tuple[tuple[int, int], ...], objects: tuple[tuple[int, int], ...], holds: list[set[int]]) -> bool:
        return all(self.object_kinds[place][0] in holds[self.line_kinds[line][0]] for line, _count in lines for place, _many in objects)

    def best(self) -> tuple[list[Stand], list[int]]:
        """What each line is for, and the lines left over: every object they could be for has its own."""
        self._forget_sizes_that_fit_nothing()
        several = {kind for uses, _objects in self.groups if sum(count for _kind, count in uses) > 1 for kind, _count in uses}
        if (len(self.lines) + 1) * math.prod(len(self.line_kinds[kind]) + 1 for kind in several) * math.prod(
                len(kind) + 1 for kind in self.object_kinds) > MOST_WAYS:
            raise TooManyWays
        self._known: dict[Any, tuple[int, Any]] = {}
        chosen = self._best(tuple(map(len, self.line_kinds)), tuple(map(len, self.object_kinds)))[1]
        stands, left_over = [], []
        lines, objects = ([list(kind) for kind in kinds] for kinds in (self.line_kinds, self.object_kinds))
        while chosen:
            (uses, held), chosen = chosen
            stand = Stand(*(tuple(members[kind].pop(0) for kind, count in side for _ in range(count))
                            for members, side in ((lines, uses), (objects, held))))
            if stand.objects:
                stands.append(stand)
            else:
                left_over += stand.lines
        return stands, left_over

    def scores_otherwise(self, stands: list[Stand], left_over: list[int]) -> bool:
        """Whether these lines can be read another way that explains them as well and scores differently.

        A reading gives every line a place. A line is out of place when its size is not its object's though it could fit
        somewhere, or when it is left over; a line whose size fits nowhere is as good on one object as on another. The fewer
        lines out of place, the better a reading explains the quote. A line on an object staff kept out, whose row says it is for
        one they want, is never settled: the size says one thing and the row another."""
        if any(len(stand.lines) == len(stand.objects) == 1 and self._row_says_wanted(stand.lines[0], stand.objects[0]) for stand in stands):
            return True
        self.kind_of = {line: index for index, kind in enumerate(self.line_kinds) for line in kind}
        self.ways = [[group for group in (*self.groups, *self.others) if any(kind == index for kind, _count in group[0])]
                     for index in range(len(self.line_kinds))]
        self.fitting = [[index for index, kind in enumerate(self.object_kinds) if self.fits(lines[0], kind[0])] for lines in self.line_kinds]
        chosen, out_of_place = NO_FIGURES, 0
        for stand in stands:
            kind = self.kind_of[stand.lines[0]]
            exact = len(stand.lines) > 1 or len(stand.objects) > 1 or self.fits(stand.lines[0], stand.objects[0])
            chosen = chosen.plus(min(self._figures([self.kind_of[line] for line in stand.lines], stand.objects, exact)))
            out_of_place += not exact and self._could_fit(kind)
        for line in left_over:
            chosen, out_of_place = chosen.plus(min(self._left_over(self.kind_of[line]))), out_of_place + 1
        self._known_readings: dict[Any, set[Figures]] = {}
        self._known_places: dict[int, list[Any]] = {}
        return self._readings(tuple(map(len, self.line_kinds)), tuple(map(len, self.object_kinds)), frozenset(), out_of_place) != {chosen} or self._fewer_in_total(stands, left_over)

    def _fewer_in_total(self, stands: list[Stand], left_over: list[int]) -> bool:
        """Whether some lines that have no object's size are together exactly that of fewer objects, each right for those it names: 8,
        20 and 8 for walls of 24, 12 and 30 are as well the first two, with the 30 left out (PR 579 G2 L14)."""
        loose = [stand for stand in stands if len(stand.lines) == len(stand.objects) == 1 and not self.fits(stand.lines[0], stand.objects[0])]
        held = {place for stand in stands if stand not in loose for place in stand.objects}
        free = [place for place, wanted in enumerate(self.objects) if place not in held and wanted.size is not None]
        lines = [line for line in (*(stand.lines[0] for stand in loose), *left_over)
                 if self.lines[line].size is not None and not any(self.fits(line, place) for place in range(len(self.objects)))]
        # Lines that name the same objects and are right for the same ones count as one, and so do objects that those treat alike.
        names = [(self.linked[line].intersection(free), self.counts[line].intersection(free)) for line in lines]
        for unit in {self.lines[line].unit for line in lines}:
            says = {place: (self.objects[place].wanted, tuple((place in linked, place in counts) for linked, counts in names))
                    for place in free if self.objects[place].unit in ("", unit)}
            totals = self._totals((self.lines[line].size, names.index(said)) for line, said in zip(lines, names) if self.lines[line].unit == unit)
            for total, sets in self._totals((self.objects[place].size, said) for place, said in says.items()).items():
                for count, together in sets:
                    if any(wanted for wanted, _by_line in together) and any(
                            several > count and all((True, True) in of_line and (True, False) not in of_line
                                                    for of_line in ({by_line[name] for _wanted, by_line in together} for name in some))
                            for several, some in totals.get(total, ())):
                        return True
        return False

    @staticmethod
    def _totals(pieces: Iterable[tuple[int, Any]]) -> dict[int, set[tuple[int, frozenset[Any]]]]:
        """What two or more of these (size, what it says) are together: per total, how many they are and what they say."""
        found: set[tuple[int, int, frozenset[Any]]] = {(0, 0, frozenset())}
        for size, says in pieces:
            found |= {(total + size, count + 1, said | {says}) for total, count, said in found}
            if len(found) > MOST_WAYS:
                raise TooManyWays
        totals: dict[int, set[tuple[int, frozenset[Any]]]] = {}
        for total, count, said in found:
            if count > 1:
                totals.setdefault(total, set()).add((count, said))
        return totals

    def _row_says_wanted(self, line: int, place: int) -> bool:
        """The line has not the size of this object, which staff kept out, and its row is right for one they want, or may be, but
        not for this one."""
        def right(objects: Iterable[int]) -> int:
            return max((2 if one in self.right[line] else one in self.counts[line] for one in objects), default=0)

        return (not self.objects[place].wanted and not self.fits(line, place)
                and right(one for one in self.linked[line] if self.objects[one].wanted) > right([place]))

    def _like_wanted(self, kept_out: int, lines: list[int]) -> list[int]:
        """The objects staff want that are like this one they kept out, and that all these lines name too: those go first."""
        kept = self.objects[self.object_kinds[kept_out][0]]
        return [index for index, (place, *_others) in enumerate(self.object_kinds)
                if not kept.wanted and self.objects[place] == replace(kept, wanted=True) and all(place in self.linked[self.line_kinds[line][0]] for line in lines)]

    def _could_fit(self, kind: int) -> bool:
        return bool(self.fitting[kind] or self.ways[kind])

    def _figures(self, kinds: list[int], objects: Iterable[int], exact: bool) -> set[Figures]:
        """What these lines give these objects: more than one answer where their row is right for one of them and wrong for another."""
        lines, objects = [self.line_kinds[kind][0] for kind in kinds], list(objects)
        wanted = [place for place in objects if self.objects[place].wanted]
        sized = exact and (len(lines) == 1 or all(self.linked[line] & set(objects) <= self.counts[line] for line in lines))
        found = {Figures(sum(any(place in self.right[line] for line in lines) for place in wanted), len(wanted), sized * len(wanted),
                         sum(all(self.lines[line].unit == self.objects[place].unit for line in lines) for place in wanted if self.objects[place].unit),
                         unjudged=any(place in self.unjudged[line] for line in lines for place in objects))}
        for line in lines:
            found = {one._replace(wrong=one.wrong + verdict) for one in found for verdict in {place in self.wrong[line] for place in objects}}
        return found

    def _left_over(self, kind: int) -> set[Figures]:
        line = self.line_kinds[kind][0]
        # What a line of a size of its own makes wrong depends on what it names.
        names = 0 if self._could_fit(kind) else 1 + next(index for index, (other, *_others) in enumerate(self.line_kinds)
                                                         if (self.linked[other], self.right[other]) == (self.linked[line], self.right[line]))
        # A line of an object's size is on top of that object, so only those say whether anyone can judge its row.
        shows_in = {self.object_kinds[index][0] for index in self.fitting[kind]} or self.linked[line]
        return {Figures(wrong=verdict, unjudged=unknown, left_over=(len(self.lines) + 1) ** names)
                for verdict in {place in self.wrong[line] for place in self.linked[line]} or {False}
                for unknown in {place in self.unjudged[line] for place in shows_in} or {False}}

    def _readings(self, lines: tuple[int, ...], free: tuple[int, ...], seen: frozenset[tuple[str, int]], out_of_place: int) -> set[Figures]:
        """The figures of every way to read this many lines of each kind with no more than so many of them out of place. `seen`
        notes what the others were read as, where `_last_figures` needs it."""
        first = next((kind for kind, count in enumerate(lines) if count), None)
        if first is None:
            return self._last_figures(free, seen)
        state = lines, free, seen, out_of_place
        if state not in self._known_readings:
            found: set[Figures] = set()
            for uses, objects, figures, now, out in self._places_for(first):
                if out <= out_of_place and all(lines[kind] >= count for kind, count in uses) and all(free[kind] >= count for kind, count in objects):
                    for rest in self._readings(self._without(lines, uses), self._without(free, objects), seen | now, out_of_place - out):
                        found |= {rest.plus(one) for one in figures}
            self._known_readings[state] = found
            if len(self._known_readings) > MOST_WAYS:
                raise TooManyWays
        return self._known_readings[state]

    def _places_for(self, kind: int) -> list[tuple[tuple, tuple, set[Figures], set[tuple[str, int]], int]]:
        """Everything a line of this kind can be read as: (lines, objects, what that gives, what to note, how many out of place)."""
        if kind not in self._known_places:
            line, one = self.line_kinds[kind][0], ((kind, 1),)
            places: list[Any] = []
            fits = [(one, ((index, 1),)) for index in self.fitting[kind]]
            for uses, objects in (*fits, *self.ways[kind]):
                held = [self.object_kinds[index][0] for index, count in objects for _ in range(count)]
                notes = {("goes before", like) for index, _count in objects for like in self._like_wanted(index, [used for used, _count in uses])}
                if (uses, objects) in fits and held[0] not in self.right[line]:
                    notes.add(("not right", objects[0][0]))
                places.append((uses, objects, self._figures([used for used, _count in uses], held, True), notes, 0))
            for index, objects in enumerate(self.object_kinds):
                if objects[0] in self.linked[line] and index not in self.fitting[kind]:
                    places.append((one, ((index, 1),), self._figures([kind], [objects[0]], False), {("other size", index), ("wrong size", kind)},
                                   int(self._could_fit(kind))))
            notes = {("again", index) for index in self.fitting[kind]}
            notes |= {("again, right", index) for index in self.fitting[kind] if self.object_kinds[index][0] in self.right[line]}
            places.append((one, (), self._left_over(kind), notes, 1))
            self._known_places[kind] = places
        return self._known_places[kind]

    def _last_figures(self, free: tuple[int, ...], seen: frozenset[tuple[str, int]]) -> set[Figures]:
        """What the objects without a line add, once every line has its place. Nothing at all where changing two lines round gives a
        reading with fewer out of place, or the one the rules take first: a line left over goes to an object of its size that
        holds a wrong size; a right one before one that is not; and a like object staff want before one they kept out."""
        noted: dict[str, set[int]] = {}
        for note, kind in seen:
            noted.setdefault(note, set()).add(kind)
        other_size, like = noted.get("other size", set()), noted.get("goes before", set())
        if (any(free[kind] for kind in like) or noted.get("again", set()) & other_size
                or noted.get("again, right", set()) & noted.get("not right", set())):
            return set()
        # A line of a wrong size could be for an object without a line as well, or for either of two like ones.
        unsure = like & other_size or any(free[index] and self.objects[objects[0]].wanted and objects[0] in self.linked[self.line_kinds[kind][0]]
                                          for kind in noted.get("wrong size", ()) for index, objects in enumerate(self.object_kinds))
        return {NO_FIGURES, Figures(held=1)} if unsure else {NO_FIGURES}

    def _forget_sizes_that_fit_nothing(self) -> None:
        """Wrong sizes are all alike: how far off one is never changes a figure, and far fewer ways are left to try."""
        def key(side: int, kinds: list[list[int]], index: int, fits: bool) -> Any:
            piece = (self.lines, self.objects)[side][kinds[index][0]]
            plain = not fits and not any(index == used for group in (*self.groups, *self.others) for used, _count in group[side])
            return replace(piece, size=piece.size and 0) if plain else (piece, index)

        fitting = [(line, kind) for line, lines in enumerate(self.line_kinds) for kind, objects in enumerate(self.object_kinds)
                   if self.fits(lines[0], objects[0])]
        old_lines, old_objects = self.line_kinds, self.object_kinds
        merged = [self._kinds(range(len(old_objects)), lambda index: (key(1, old_objects, index, any(index == kind for _line, kind in fitting)),
                                                                     self._links_of(old_objects[index][0])))]
        self.object_kinds = [sorted(place for index in kind for place in old_objects[index]) for kind in merged[0]]
        merged.insert(0, self._kinds(range(len(old_lines)), lambda index: (key(0, old_lines, index, any(index == line for line, _kind in fitting)),
                                                                          self._linked_kinds(old_lines[index][0]))))
        self.line_kinds = [sorted(place for index in kind for place in old_lines[index]) for kind in merged[0]]
        now = [{index: new for new, kind in enumerate(side) for index in kind} for side in merged]
        self.groups, self.others = ([tuple(tuple((now[side][kind], count) for kind, count in group[side]) for side in (0, 1)) for group in groups]
                                    for groups in (self.groups, self.others))
        self.starting = [[group for group in self.groups if any(kind == index for kind, _count in group[0])] for index in range(len(self.line_kinds))]

    def _best(self, lines: tuple[int, ...], free: tuple[int, ...]) -> tuple[int, Any]:
        """(score, what stands for what) for this many lines and free objects of each kind, lowest score first."""
        first = next((kind for kind, count in enumerate(lines) if count), None)
        if first is None:
            return 0, None
        if (lines, free) not in self._known:
            best = None
            for uses, objects, score in self._choices(first, lines, free):
                after = self._best(self._without(lines, uses), self._without(free, objects))
                if best is None or score + after[0] < best[0]:
                    best = score + after[0], ((uses, objects), after[1])
            self._known[lines, free] = best
        return self._known[lines, free]

    @staticmethod
    def _without(counts: tuple[int, ...], used: tuple[tuple[int, int], ...]) -> tuple[int, ...]:
        left = list(counts)
        for kind, count in used:
            left[kind] -= count
        return tuple(left)

    def _choices(self, kind: int, lines: tuple[int, ...], free: tuple[int, ...]) -> Iterable[tuple[tuple, tuple, int]]:
        """Everything the next line of this kind can be, with or without some of the others."""
        one, line = ((kind, 1),), self.line_kinds[kind][0]
        for index, objects in enumerate(self.object_kinds):
            if free[index] and objects[0] in self.linked[line]:
                yield one, ((index, 1),), self._score(line, ((index, 1),), self.fits(line, objects[0]), alone=True)
        for uses, objects in self.starting[kind]:
            if all(lines[used] >= count for used, count in uses) and all(free[used] >= count for used, count in objects):
                yield uses, objects, self._score(line, objects, True)
        yield one, (), self._score(line, (), True)

    def _score(self, line: int, objects: tuple[tuple[int, int], ...], exact: bool, *, alone: bool = False) -> int:
        held = [(self.object_kinds[kind][0], count) for kind, count in objects]
        wanted = [(place, count) for place, count in held if self.objects[place].wanted]
        # One line of exactly the size of one object staff kept out, and of no wanted one, is for that object.
        kept_out = exact and alone and not wanted and not any(
            self.fits(line, kind[0]) and self.objects[kind[0]].wanted for kind in self.object_kinds)
        score = 0
        for field_ in (-kept_out, -sum(count for place, count in wanted if place in self.right[line]), -sum(count for _place, count in wanted),
                       -sum(count for _place, count in held), not exact and self.objects[held[0][0]].size is not None, not held):
            score = score * self.WEIGHT + field_
        return score


class Scope:
    """The objects some lines are linked to, and those lines, each object with its share of them.

    Two like objects may be quoted as two lines or as one line of 2 (INT-SQAG-202612040008), so lines linked to a list of
    objects are placed by their sizes (Matcher). `lines_of` holds the lines for each label id, and an object no line is for is
    left out. `only_these` names the lines a person says are for
    exactly the objects they name, all of them.

    `certain`: refuse (Unclear) what the sizes do not settle: the lines can be read another way that explains them as well
    and scores differently (Matcher.scores_otherwise).
    """

    def __init__(self, labels: list[Label], lines: list[Line], links: Mapping[str, tuple[str, ...]],
                 only_these: Collection[str] = (), *, certain: bool) -> None:
        units = {label.unit for label in labels if label.unit} or {line.unit for line in lines}
        self.unit = units.pop() if len(units) == 1 else None
        self.links = links
        self.labels, self.lines = self._in_order(labels, lines)
        self.countable = [line for line in self.lines if self.unit is not None and line.unit == self.unit and (line.quantity or 0) > 0]
        self.lines_of: dict[str, list[Line]] = {label.label_id: [] for label in self.labels}
        # Per label id, whether its lines quote the object's size, and its unit: not when no line is for it.
        self.size_agrees, self.unit_agrees = ({label.label_id: False for label in self.labels} for _ in range(2))
        # Lines charged on top of everything their objects need, and lines that may be: no size settles it.
        self.spare: list[Line] = []
        self.unsure: list[Line] = []
        # Whether one of the latter is for an object that does have a size.
        self.sized_unsure = False
        if len(labels) == 1:
            own = sorted(self.lines, key=lambda line: (not same_quantity(line.quantity, self.labels[0].quantity), -(line.quantity or 0), not self.labels[0].takes(line)))
            self._hold(Stand(tuple(map(self.lines.index, own)), (0,)), [])
        else:
            self._place({line.line_id for line in self.lines if line.line_id in only_these and len(links[line.line_id]) > 1}, certain)

    @staticmethod
    def _holds(label: Label) -> tuple[Any, ...]:
        return label.excluded, label.quantity is None, -(label.quantity or 0), label.mapping or "", tuple(sorted(label.rows)), label.unit

    def _in_order(self, labels: list[Label], lines: list[Line]) -> tuple[list[Label], list[Line]]:
        """Sorted by what they hold, then by what they are linked to, their ids last: the order they were listed in and
        the numbers they got never count."""
        def ranked(keys: dict[str, Any]) -> dict[str, int]:
            places = {key: place for place, key in enumerate(sorted(set(keys.values())))}
            return {name: places[key] for name, key in keys.items()}

        label_rank = ranked({label.label_id: self._holds(label) for label in labels})
        line_rank = ranked({line.line_id: (line.quantity is None, -(line.quantity or 0), line.unit, line.row_id is None, line.row_id or "")
                            for line in lines})
        # Two that hold the same are told apart by their links, those by the links of what they lead to, and so on.
        while True:
            told_apart = len(set(label_rank.values())) + len(set(line_rank.values()))
            label_rank = ranked({label.label_id: (label_rank[label.label_id], *sorted(
                line_rank[line.line_id] for line in lines if self._linked(line, label))) for label in labels})
            line_rank = ranked({line.line_id: (line_rank[line.line_id], *sorted(
                label_rank[label.label_id] for label in labels if self._linked(line, label))) for line in lines})
            if len(set(label_rank.values())) + len(set(line_rank.values())) == told_apart:
                break
        return (sorted(labels, key=lambda label: (label_rank[label.label_id], label.label_id)),
                sorted(lines, key=lambda line: (line_rank[line.line_id], line.line_id)))

    def _linked(self, line: Line, label: Label) -> bool:
        return label.label_id in self.links[line.line_id]

    def _place(self, together: set[str], certain: bool) -> None:
        stands = self._said_by_the_person(together)
        taken = {place for stand in stands for place in stand.objects}
        beside = {line.line_id for line in self.lines if line.line_id not in together and len(self.links[line.line_id]) > 1
                  and any(self._linked(line, self.labels[place]) for place in taken)}
        if beside and certain:
            # Where the person settled which line is for some objects, they settle it for every line that names those.
            raise Unclear(beside)
        rows = [place for place, line in enumerate(self.lines) if line.line_id not in together]
        objects = [place for place in range(len(self.labels)) if place not in taken]

        def holds(says: Callable[[Line, Label], bool]) -> list[set[int]]:
            return [{index for index, place in enumerate(objects) if self._linked(self.lines[row], self.labels[place])
                     and says(self.lines[row], self.labels[place])} for row in rows]

        def size(quantity: float | None) -> int | None:
            return round(quantity * PARTS) if quantity is not None and quantity > 0 else None

        matcher = Matcher([Piece(size(self.lines[row].quantity), self.lines[row].unit) for row in rows],
                          [Piece(size(self.labels[place].quantity), self.labels[place].unit, not self.labels[place].excluded) for place in objects],
                          holds(lambda _line, _label: True), holds(lambda line, label: label.takes(line)),
                          holds(lambda line, label: label.takes(line) or not label.judgeable),
                          holds(lambda line, label: label.judgeable and line.row_id is not None and not label.takes(line)),
                          holds(lambda line, label: not label.judgeable and line.row_id is not None))
        found, left_over = matcher.best()
        on_top = [rows[row] for row in left_over]
        loose = [stand for stand in found if len(stand.lines) == len(stand.objects) == 1 and not matcher.fits(stand.lines[0], stand.objects[0])]
        total = self._right_in_total(loose, rows, objects, on_top)
        if total:
            found = [*(stand for stand in found if stand not in loose), total]
        if certain and matcher.scores_otherwise(found, left_over):
            self._ask(rows)
        stands += [Stand(tuple(rows[row] for row in stand.lines), tuple(objects[place] for place in stand.objects)) for stand in found]
        shows_in = self._shown(on_top, stands, set(rows) if certain else set())
        for stand in stands:
            self._hold(stand, [(row, place) for place in stand.objects for row in on_top if shows_in[row] == place])

    def _ask(self, rows: Iterable[int]) -> None:
        """Refuses the lines among these that name several objects. Where none does, the person has said it all."""
        several = {self.lines[row].line_id for row in rows if len(self.links[self.lines[row].line_id]) > 1}
        if several:
            raise Unclear(several)

    def _shown(self, on_top: list[int], stands: list[Stand], unsaid: set[int]) -> dict[int, int]:
        """The object that each line left over shows in. One that has the size of an object it names, in its unit, is on top of that
        object. Any other could be on top of every object it names, so unless the same number of sizes and of units is right
        whichever it is, only a person knows. Those of an object's size go first: until then nobody can tell which sizes the
        others could make wrong."""
        stand_of = {place: stand for stand in stands for place in stand.objects}
        lines_of = {place: [row for row in stand.lines if self._linked(self.lines[row], self.labels[place])] for place, stand in stand_of.items()}

        def same_size(row: int, place: int) -> bool:
            # As Matcher.fits: a size in another unit is not the object's size (PR 579 G2 round 5 H5).
            line, stand, label = self.lines[row], stand_of[place], self.labels[place]
            shared = [self.lines[stand.lines[0]]] if len(stand.lines) < len(stand.objects) else []
            return line.quantity is not None and (
                (label.unit in ("", line.unit) and same_quantity(label.quantity, line.quantity))
                or any(other.unit == line.unit and same_quantity(other.quantity, line.quantity) for other in shared))

        def agrees(place: int, rows: list[int]) -> bool:
            return not self.labels[place].excluded and self._sized_right(stand_of[place], place, rows)

        def united(place: int, rows: list[int]) -> bool:
            label = self.labels[place]
            return not label.excluded and bool(label.unit) and all(
                line.unit == label.unit for line in self._sizing(stand_of[place], place, [self.lines[one] for one in rows]))

        shows_in = {}
        names = [set(self.links[line.line_id]) for line in self.lines]
        named = {row: [place for place in sorted(lines_of) if self._linked(self.lines[row], self.labels[place])] for row in on_top}
        own = {row: [place for place in named[row] if same_size(row, place)] for row in on_top}
        for row in sorted(on_top, key=lambda row: not own[row]):
            # Which object it is on top of depends on where a line beside it goes that names others too.
            beside = [other for other in unsaid if len(names[other]) > 1 and names[other] & names[row] and names[other] != names[row]]
            if beside:
                self._ask([row, *beside])
            could = own[row] or named[row]
            spoils, unit_spoils = ([place for place in could if right(place, lines_of[place]) and not right(place, [*lines_of[place], row])]
                                   for right in (agrees, united))
            if unsaid and not own[row] and any(0 < len(spoilt) < len(could) for spoilt in (spoils, unit_spoils)):
                self._ask([row])
            shows_in[row] = (spoils or unit_spoils or could)[0]
            lines_of[shows_in[row]].append(row)
        return shows_in

    def _right_in_total(self, stands: list[Stand], rows: list[int], objects: list[int], on_top: list[int]) -> Stand | None:
        """Lines that split like objects elsewhere, such as 20 and 16 for walls of 24 and 12, are right in total: all the lines of a
        wrong size against all the objects they are for, when every one is right for every one. Not beside a line left over: that one
        could be part of the total."""
        total = Stand(*(sum((getattr(stand, side) for stand in stands), ()) for side in ("lines", "objects")))
        lines, labels = [self.lines[rows[row]] for row in total.lines], [self.labels[objects[place]] for place in total.objects]
        if (all(self._linked(line, label) and (line.quantity or 0) > 0 and (label.takes(line) or not label.judgeable)
                and label.quantity is not None and label.unit in ("", line.unit) for line in lines for label in labels)
                and len({line.unit for line in lines}) == 1 and len({label.excluded for label in labels}) == 1
                and same_quantity(math.fsum(line.quantity for line in lines), math.fsum(label.quantity for label in labels))
                and not any(self._linked(self.lines[row], label) for row in on_top for label in labels)):
            return total
        return None

    def _said_by_the_person(self, together: set[str]) -> list[Stand]:
        """The lines a person says are for all the objects they name; those that share an object count as one."""
        group_of = joined(self.links[line_id] for line_id in together)
        groups: dict[str, tuple[list[int], list[int]]] = {}
        for place, line in enumerate(self.lines):
            if line.line_id in together:
                groups.setdefault(group_of(self.links[line.line_id][0]), ([], []))[0].append(place)
        for place, label in enumerate(self.labels):
            if group_of(label.label_id) in groups:
                groups[group_of(label.label_id)][1].append(place)
        return [Stand(*map(tuple, group)) for group in groups.values()]

    def _hold(self, stand: Stand, tops: list[tuple[int, int]]) -> None:
        """Gives the objects of one stand their lines, and what is on top of those to the object it shows in."""
        labels, lines = ([pieces[place] for place in places] for pieces, places in ((self.labels, stand.objects), (self.lines, stand.lines)))
        for place, label in zip(stand.objects, labels):
            extra = [self.lines[row] for row, shown in tops if shown == place]
            self.lines_of[label.label_id] = own = [*(line for line in lines if self._linked(line, label)), *extra]
            sizing = self._sizing(stand, place, own)
            self.size_agrees[label.label_id] = self._same_size(sizing, labels)
            self.unit_agrees[label.label_id] = bool(sizing) and all(line.unit == label.unit for line in sizing)
        self._find_spare(labels, [*lines, *(self.lines[row] for row, _place in tops)])

    def _sizing(self, stand: Stand, place: int, own: list[Line]) -> list[Line]:
        """Which of an object's lines say its size. Beside a line that is right for it, the others charge it nothing, or are
        wrong matches already. A line for several objects counts whatever its row."""
        together = [self.lines[row] for row in stand.lines] if len(stand.objects) > 1 else []
        sizing = [line for line in own if self.labels[place].takes(line)] or own
        return [*together, *(line for line in sizing if line not in together)]

    def _sized_right(self, stand: Stand, place: int, rows: list[int]) -> bool:
        return self._same_size(self._sizing(stand, place, [self.lines[row] for row in rows]), [self.labels[one] for one in stand.objects])

    def _same_size(self, lines: list[Line], labels: list[Label]) -> bool:
        """Whether the lines hold exactly what the objects need. Several add up only when every one is right: lines with no
        price or a wrong row are no parts of an object."""
        return (all((line.quantity or 0) > 0 for line in lines) and len({line.unit for line in lines}) == 1
                and all(label.quantity is not None and label.unit in ("", lines[0].unit) for label in labels)
                and (len(lines) == 1 or all(label.takes(line) or not label.judgeable for line in lines for label in labels if self._linked(line, label)))
                and same_quantity(math.fsum(line.quantity for line in lines), math.fsum(label.quantity for label in labels)))

    def _find_spare(self, labels: list[Label], lines: list[Line]) -> None:
        """Which of these lines are charged on top of everything these objects need, their own lines first."""
        if len(lines) < 2:
            return
        if self.unit is None or any(label.quantity is None for label in labels):
            self.unsure += lines[len(labels):]
            return
        needed = round(math.fsum(label.quantity for label in labels) * PARTS)
        others = [line for line in lines if line not in self.countable]
        covered, spare = 0.0, []
        for line in lines:
            if line in self.countable:
                if round(covered * PARTS) >= needed:
                    spare.append(line)
                covered += line.quantity
        if round(covered * PARTS) >= needed:
            self.spare += [*spare, *others]
        else:
            unsure = others if len(others) < len(lines) else others[len(labels):]
            self.unsure += unsure
            self.sized_unsure |= bool(unsure)

    def labels_of(self, line: Line) -> list[Label]:
        return [label for label in self.labels if line in self.lines_of[label.label_id]]


def scopes_of(labels: Iterable[Label], lines: Iterable[Line], links: Mapping[str, tuple[str, ...]],
              only_these: Collection[str] = (), *, certain: bool) -> list[Scope]:
    """The job's labels in groups that share lines. `links` names the labels each line could be for."""
    group_of = joined(links.values())
    members: dict[str, tuple[list[Label], list[Line]]] = {}
    for label in labels:
        members.setdefault(group_of(label.label_id), ([], []))[0].append(label)
    for line in lines:
        if links[line.line_id]:
            members[group_of(links[line.line_id][0])][1].append(line)
    return [Scope(*group, links, only_these, certain=certain) for group in members.values()]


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

    def by_links(self, links: Mapping[str, tuple[str, ...]], alignment: str = "links", only_these: Collection[str] = ()) -> MatchScore:
        scopes = scopes_of(self.job.labels, self.lines, links, only_these, certain=True)
        scope_of = {label.label_id: scope for scope in scopes for label in scope.labels}
        lines_of = {label_id: scope.lines_of[label_id] for label_id, scope in scope_of.items()}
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
        # The counts cover only the settled objects.
        unsettled = not self.job.settled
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
        metrics["duplicated_lines"] = Metric.measured(len(spare), len(self.lines), partly=any(scope.sized_unsure for scope in scopes) or unlisted)
        # A note is no line of the quote, and a line with a row that is for nothing in the renders is a wrong match already.
        quoted = [line for line in self.lines if not line.only_a_note]
        invented = [line for line in quoted if line.row_id is None and line.number not in labels_of]
        metrics["invented_unpriced"] = Metric.measured(len(invented), len(quoted), partly=not self.job.all_scope)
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
            *({"result": "invented_line", "label_id": None, "line_number": line.number} for line in invented),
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
        scopes = scopes_of(with_row, self.matches, links, certain=False)
        matched = sum(bool(scope.lines_of[label.label_id]) for scope in scopes for label in scope.labels if label.covered)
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
        self._sizes(metrics, [(label, scope) for scope in scopes if all(scope.lines_of.values()) and not (scope.spare or scope.unsure)
                              for label in scope.labels if label.covered], partly=True)
        return score

    def _uncertain(self, metrics: dict[str, Metric]) -> None:
        looked_up = [label for label in self.job.labels if label.mapping is not None]
        if looked_up:
            metrics["uncertain_labels"] = Metric.measured(sum(label.mapping == "uncertain" for label in looked_up), len(looked_up))

    @staticmethod
    def _sizes(metrics: dict[str, Metric], objects: list[tuple[Label, Scope]], *, partly: bool) -> list[Label]:
        """Counts the objects quoted at their size, one left out included, and returns those that are not."""
        judged = [(label, scope.size_agrees[label.label_id]) for label, scope in objects if label.quantity is not None]
        united = [(label, scope.unit_agrees[label.label_id]) for label, scope in objects if label.unit]
        for key, found in (("quantity_agrees", judged), ("unit_agrees", united)):
            if found:
                # An object nobody could size is not in the base, whatever an engine quotes (INT-SQAG-202612170001).
                metrics[key] = Metric.measured(sum(agrees for _label, agrees in found), len(found), partly=partly)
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
            if kept is None and line.only_a_note:
                counts["note_lines"] += 1
                continue
            changes = self._changes(line, kept)
            counts.update(changes)
            counts["quote_lines"] += 1
            counts["lines_corrected"] += bool(changes)
        counts["line_added"] = len(final)
        return {key: counts[key] for key in CORRECTION_COUNTS}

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
            try:
                match = scorer.by_row_ids() if links is None else scorer.by_links(links.lines, only_these=links.only_these)
            except TooManyWays:
                raise InputRefused(f"{quote.job_id} {quote.engine}: too many different lines and objects share a row to compare "
                                   "them without --links") from None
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

    @staticmethod
    def _adds_nothing(job: Job | None, key: str) -> bool:
        """No object to be quoted in this job has what the figure is about, so the job adds nothing to it, for any engine: no
        size to compare, or, once its labels are settled, no object of the figure's mapping."""
        if job is None:
            return False
        if key in FIGURE_OF:
            return job.settled and not job.holds_any(FIGURE_OF[key])
        has = {"quantity_agrees": lambda label: label.quantity is not None, "unit_agrees": lambda label: bool(label.unit)}.get(key)
        return has is not None and not any(has(label) for label in job.labels if not label.excluded)

    def as_report(self) -> dict[str, Any]:
        drafts = Counter(score.quote.draft for score in self.scores)
        entry: dict[str, Any] = {"engine": self.engine, "no_results": drafts["missing"] == len(self.scores),
                                 "quotes": len(self.scores), **{draft: drafts[draft] for draft in DRAFTS}}
        for key in METRICS:
            metric, quotes = Metric.total(score.match.metrics[key] for score in self.scores if not self._adds_nothing(score.job, key))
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
            lines += self.labels.said()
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
        "reconciled": labels.reconciled, "open_points": labels.open_points(), "unsized": labels.unsized(),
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


def summary(report: dict[str, Any], labels: LabelSet) -> str:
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
               ("invented lines left unpriced", "invented_unpriced"),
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
    return "\n".join([*lines, *labels.said(), *report["how_to_read"].values()])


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
            said = summary(report, inputs.labels)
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
