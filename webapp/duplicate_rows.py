"""Flag likely duplicate rows in an AI draft for staff (#446 S3).

Owner report (4 Dec 2026, INT-SQAG-202612040008): one module sometimes becomes two quote rows. Owner answer
(13 Dec 2026, INT-SQAG-202612130005 Q5): flag the pair for staff to remove one; never merge automatically.
Owner answer Q7: the flag shows as text in the existing findings, with no layout change.

A group is two or more physical lines that nothing tells apart: the same pricing reference row (or none),
the same words in their line text and the same quantity and unit. Every line keeps its row; each flagged
line's AI confidence is lowered and one finding names the lines. Genuine repeats stay unflagged when their
text says where each one stands, or when they are one line with a larger quantity.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Hashable, Iterable


# Below the AI's own predicted-size confidence (60), so a flagged line reads as one to check.
DUPLICATE_CONFIDENCE_CAP = 50
EXCLUDED_TAGS = frozenset({"exclude"})
MAX_FINDING_TEXT_CHARS = 120
WORD_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")


@dataclass(frozen=True)
class DraftLine:
    """One physical basis line with the quote row linked to it."""
    line_id: str
    text: str
    catalog_id: str
    measure: Hashable
    quantity: Any
    unit: str

    def identity(self) -> tuple[str, frozenset[str], Hashable]:
        # Plain words, with no stop list or synonyms: lines are alike only when their own words are.
        return self.catalog_id, frozenset(WORD_RE.findall(self.text.casefold())), self.measure


class DuplicateRowCheck:
    """Finds and flags groups of likely duplicate lines; `measure_key` is the caller's quantity-and-unit rule."""

    def __init__(self, measure_key: Callable[[Any, Any], Hashable]):
        self.measure_key = measure_key

    def lines(self, sections: Iterable[Any], line_items: Iterable[Any]) -> list[DraftLine]:
        rows: dict[str, dict[str, Any]] = {}
        for row in line_items:
            if isinstance(row, dict) and isinstance(row.get("source_basis_line_id"), str):
                rows.setdefault(row["source_basis_line_id"], row)
        lines = []
        for section in sections:
            for line in section.get("lines", []) if isinstance(section, dict) else []:
                if not isinstance(line, dict) or not isinstance(line.get("id"), str):
                    continue
                row = rows.get(line["id"])
                text = line.get("text") if isinstance(line.get("text"), str) else ""
                tag = line.get("tag") if isinstance(line.get("tag"), str) else ""
                # Informational lines have no row; excluded lines are already out of the quote.
                if row is None or not WORD_RE.search(text.casefold()) or tag.casefold() in EXCLUDED_TAGS:
                    continue
                keyword = row.get("pricing_keyword")
                unit = row.get("unit") if isinstance(row.get("unit"), str) else ""
                lines.append(DraftLine(
                    line["id"], text, keyword.strip() if isinstance(keyword, str) else "",
                    self.measure_key(row.get("quantity"), unit), row.get("quantity"), unit,
                ))
        return lines

    def groups(self, sections: Iterable[Any], line_items: Iterable[Any]) -> list[list[DraftLine]]:
        grouped: dict[tuple[str, frozenset[str], Hashable], list[DraftLine]] = {}
        for line in self.lines(sections, line_items):
            grouped.setdefault(line.identity(), []).append(line)
        return [group for group in grouped.values() if len(group) > 1]

    def flag(self, sections: list[dict[str, Any]],
             line_items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
        """Sections with flagged lines' confidence lowered, one finding per group, and the extra-row count."""
        groups = self.groups(sections, line_items)
        if not groups:
            return sections, [], 0
        flagged = {line.line_id for group in groups for line in group}
        flagged_sections = []
        for section in sections:
            lines = []
            for line in section.get("lines", []):
                if isinstance(line, dict) and line.get("id") in flagged:
                    line = dict(line)
                    for key in [key for key in ("confidence_pct", "confidence") if key in line] or ["confidence_pct"]:
                        current = line.get(key)
                        line[key] = (min(current, DUPLICATE_CONFIDENCE_CAP)
                                     if type(current) is int else DUPLICATE_CONFIDENCE_CAP)
                lines.append(line)
            flagged_sections.append({**section, "lines": lines})
        findings = [{"id": f"duplicate-rows-{number}", "text": finding_text(group),
                     "confidence_pct": DUPLICATE_CONFIDENCE_CAP} for number, group in enumerate(groups, start=1)]
        return flagged_sections, findings, sum(len(group) - 1 for group in groups)


def finding_text(group: list[DraftLine]) -> str:
    first = group[0]
    text = " ".join(first.text.split())
    if len(text) > MAX_FINDING_TEXT_CHARS:
        text = text[:MAX_FINDING_TEXT_CHARS - 3].rstrip() + "..."
    amount = " ".join(part for part in (quantity_text(first.quantity), first.unit.strip()) if part)
    measure = f" ({amount} each)" if quantity_text(first.quantity) else ""
    return (f'Possible duplicate: {len(group)} lines read "{text}" with the same quantity{measure}. '
            "If they are one item shown in more than one view, exclude all but one. "
            "If they are separate items, keep them and say where each one stands.")


def quantity_text(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return ""
    try:
        number = float(value)
    except ValueError:
        return ""
    if number != number or number in (float("inf"), float("-inf")):
        return ""
    return str(int(number)) if number.is_integer() else f"{number:g}"
