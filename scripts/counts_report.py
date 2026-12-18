"""Default-deny shapes for reports that may hold ids, counts, digests and percentages only.

A shape maps each key to a leaf kind, a nested shape, a one-item list of one, ("const", text),
("enum", texts) or ("nullable", shape). A kind ending in "?" may be null or left out. Anything a shape
does not list is refused, so no customer, line, note or reference text reaches a report. Refusals name the
place, never the value.
"""

from __future__ import annotations

import math
import re
from typing import Any, Mapping


class ReportRefused(Exception):
    """The value holds something outside its shape."""


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


NUMBER_KINDS = {
    "count": lambda value: type(value) is int and value >= 0,
    "bool": lambda value: type(value) is bool,
    "pct": lambda value: _number(value) and 0 <= value <= 100,
    "amount": lambda value: _number(value) and value >= 0,
    "number": _number,
    "positive": lambda value: _number(value) and value > 0,
    # For inputs only: the caller checks the value itself. No report shape uses it.
    "any": lambda value: True,
}


# What a person reads when a value is not of its kind.
KIND_WORDS = {"count": "a whole number, 0 or more", "bool": "true or false", "pct": "a percentage from 0 to 100",
              "amount": "a number, 0 or more", "number": "a number", "positive": "a number above 0"}


class Shape:
    """One document's allowed keys and leaf kinds; `patterns` names the text kinds it may hold, and `words` says
    them to a person."""

    def __init__(self, shape: Mapping[str, Any], patterns: Mapping[str, re.Pattern[str]], name: str = "report",
                 words: Mapping[str, str] | None = None) -> None:
        self.shape, self.patterns, self.name, self.words = shape, patterns, name, {**KIND_WORDS, **(words or {})}

    def check(self, value: Any, place: str = "") -> None:
        self._check(value, self.shape, place or self.name)

    def _check(self, value: Any, shape: Any, path: str) -> None:
        if isinstance(shape, Mapping):
            if not isinstance(value, dict):
                raise ReportRefused(f"{path} must be a group of fields in {{ }}")
            missing = [key for key, kind in shape.items() if not (isinstance(kind, str) and kind.endswith("?")) and key not in value]
            if missing:
                raise ReportRefused(f"{path} lacks {', '.join(missing)}")
            unknown = [number for number, key in enumerate(value, start=1) if key not in shape]
            if unknown:
                # The field's own name could be anyone's text, so only its place is said.
                raise ReportRefused(f"{path} holds a field that does not belong there: field {unknown[0]} of {len(value)}")
            for key, item in value.items():
                self._check(item, shape[key], f"{path}.{key}")
        elif isinstance(shape, list):
            if not isinstance(value, list):
                raise ReportRefused(f"{path} must be a list in [ ]")
            for index, item in enumerate(value):
                self._check(item, shape[0], f"{path}[{index}]")
        elif isinstance(shape, tuple) and shape[0] == "nullable":
            if value is not None:
                self._check(value, shape[1], path)
        elif isinstance(shape, tuple):
            allowed = {shape[1]} if shape[0] == "const" else shape[1]
            if not isinstance(value, str) or value not in allowed:
                raise ReportRefused(f"{path} must be {' or '.join(sorted(allowed))}")
        else:
            self._check_leaf(value, shape, path)

    def _check_leaf(self, value: Any, shape: str, path: str) -> None:
        kind = shape.rstrip("?")
        if shape.endswith("?") and value is None:
            return
        if kind in NUMBER_KINDS:
            if not NUMBER_KINDS[kind](value):
                raise ReportRefused(f"{path} must be {self.words.get(kind, kind)}")
        elif not isinstance(value, str) or self.patterns[kind].fullmatch(value) is None:
            raise ReportRefused(f"{path} must be {self.words.get(kind, kind)}")
