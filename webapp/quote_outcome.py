"""The quote outcome: what a draft's lines are, priced against the selected pricing reference.

#334 rows 3 and 4. A draft (`quote_basis_sections` plus `line_items`) becomes Detected booth facts and
three buckets, Matched, Review and Unmatched, with each line's price-ref id, size, quantity rule,
evidence, confidence and price status, and totals over the priced lines only. It is built from the
draft on demand; only the quote service's price step keeps one, with the rows it priced.

The bucket rule is the Quote Basis's (`basisPricingGroup` in `webapp/static/app.js`), which keeps its
own copy because the browser regroups on every edit; `tests/test_quote_outcome.py` holds the two to
the same answers. The row rules both sides already share (which line is a booth fact, which line goes
to Output, canonical text and units, confidence) belong to the server and are passed in.

A price comes only from a grant: a catalogue row of the selected reference, a staff Manual price or
Included. Anything else, a price the AI stated or an old one included, is unresolved, never zero.
API callers see only a line's bucket and price status (owner answer, INT-SQAG-202612130012).

`lines_to_check` in the draft names lines someone should look at whatever their price: the quote service
passes the analysis's likely duplicates (`webapp/duplicate_rows.py`), whose note staff read on the page and
an API caller cannot. Those lines are in Review and keep their price status, price and place in the totals:
a duplicate is flagged, never merged or dropped (owner, INT-SQAG-202612130005 Q5). Staff drafts pass none.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Callable

from webapp.quote_engine import row_basis_amount

BUCKETS = ("matched", "review", "unmatched")
PRICE_STATUSES = ("priced", "included", "deferred", "unresolved")
# A size the server predicted keeps the Quote Basis's Est. mark while the line still holds it
# (`ai_estimate`); any other size is `stated`. Counted, measured and booth-area sizes come with the
# rule-based quantities of Phase 2.
QUANTITY_RULES = ("stated", "ai_estimate")
CALLER_LINE_FIELDS = ("bucket", "price_status")
COUNT_FIELDS = ("detected", *BUCKETS, "billable", *PRICE_STATUSES)

_RECEIPT_RE = re.compile(r"[0-9a-f]{64}")
_GRANT_VARIANTS = ("catalog", "manual")
_BOOTH_FACTS = ("booth_width", "booth_depth", "booth_area_sqm")


@dataclass(frozen=True)
class QuoteOutcomeRules:
    """The server's own row rules the outcome reads; the Quote Basis mirrors each of them."""

    is_booth_fact: Callable[[dict[str, Any]], bool]
    goes_to_output: Callable[[dict[str, Any]], bool]
    canonical_text: Callable[[Any], str]
    canonical_unit: Callable[[Any], str]
    same_words: Callable[[Any, Any, Any, Any], bool]
    confidence: Callable[[Any], int | None]
    authority_price: Callable[[Any], float | None]


def _js_truthy(value: Any) -> bool:
    """JavaScript truthiness, so `a || b` reads as it does in the Quote Basis."""
    if value is None or value is False:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value != 0 and not math.isnan(value)
    if isinstance(value, str):
        return value != ""
    return True


def _number_or_null(value: Any) -> float | None:
    """The Quote Basis's `numberOrNull`: blanks and "included" are no number."""
    if value is None or value == "" or isinstance(value, (bool, dict, list)):
        return None
    text = str(value).strip()
    # Python also reads "1_000"; JavaScript does not.
    if text.lower() == "included" or "_" in text:
        return None
    try:
        number = float(text.replace(",", "")) if text.replace(",", "") else 0.0
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _has_length(value: Any) -> bool:
    """`value?.length` is truthy: a non-empty list or text."""
    return isinstance(value, (list, str)) and len(value) > 0


class QuoteOutcomeBuilder:
    """Builds the outcome of one draft; holds nothing between drafts."""

    def __init__(self, rules: QuoteOutcomeRules) -> None:
        self.rules = rules

    def build(self, draft: dict[str, Any], canonical_ids: frozenset[str] | None = None) -> dict[str, Any]:
        """The outcome of `draft`. With `canonical_ids` (the selected reference's row ids), a
        catalogue grant must also name one of them to price a line."""
        draft = draft if isinstance(draft, dict) else {}
        sections = [section for section in _list(draft.get("quote_basis_sections")) if isinstance(section, dict)]
        rows = [row for row in _list(draft.get("line_items")) if isinstance(row, dict)]
        project = draft.get("project") if isinstance(draft.get("project"), dict) else {}
        outcome: dict[str, Any] = {
            "detected": {"line_ids": [], **{key: self._booth_fact(project.get(key)) for key in _BOOTH_FACTS}},
            **{bucket: [] for bucket in BUCKETS},
        }
        to_check = frozenset(_list(draft.get("lines_to_check")))
        for section in sections:
            for line in _list(section.get("lines")):
                if not isinstance(line, dict):
                    continue
                if self.rules.is_booth_fact(line):
                    outcome["detected"]["line_ids"].append(self._line_id(line))
                    continue
                entry = self._line(line, section, rows, canonical_ids)
                if entry["line_id"] in to_check:
                    entry["bucket"] = "review"
                outcome[entry["bucket"]].append(entry)
        outcome["totals"] = self._totals([entry for bucket in BUCKETS for entry in outcome[bucket]])
        return outcome

    @staticmethod
    def _booth_fact(value: Any) -> float | None:
        number = _number_or_null(value)
        return number if number is not None and number > 0 else None

    @staticmethod
    def _line_id(line: dict[str, Any]) -> str:
        for key in ("id", "source_line_item_id"):
            if _js_truthy(line.get(key)):
                return str(line[key])
        return ""

    @staticmethod
    def _row(line: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        """The one row priced for this line (`basisPricingRow`); none when no row or several."""
        ids = {line.get(key) for key in ("id", "source_line_item_id") if _js_truthy(line.get(key))}
        if not ids:
            return None
        linked = [row for row in rows if isinstance(row.get("source_basis_line_id"), str)
                  and row["source_basis_line_id"] in ids]
        return linked[0] if len(linked) == 1 else None

    def _size(self, line: dict[str, Any], row: dict[str, Any] | None) -> tuple[float | None, str]:
        """The line's own size, else its row's, read as `basisPricingGroup` reads it."""
        quantity_source = line.get("quantity") if line.get("quantity") is not None else (row or {}).get("quantity")
        unit_source = next((value for value in (line.get("unit"), (row or {}).get("unit")) if _js_truthy(value)), "")
        return _number_or_null(quantity_source), self.rules.canonical_unit(unit_source)

    def _unmatched_offer(self, line: dict[str, Any], row: dict[str, Any] | None, section: dict[str, Any]) -> bool:
        """`basisUnmatchedOffer`: an unpriced row the server offered to price later, or deferred."""
        if not row or self._variant(row) != "none" or _js_truthy(line.get("pricing_keyword")) \
                or _has_length(line.get("possible_pricing_matches")):
            return False
        quantity = _number_or_null(line.get("quantity"))
        unit = self.rules.canonical_unit(line.get("unit") or "")
        if quantity is None or quantity <= 0 or not unit:
            return False
        if (self.rules.canonical_text(row.get("section")) != self.rules.canonical_text(section.get("title"))
                or not self.rules.same_words(line.get("text"), row.get("description"), quantity, unit)
                or quantity != _number_or_null(row.get("quantity"))
                or unit != self.rules.canonical_unit(row.get("unit") or "")):
            return False
        receipt = row.get("unmatched_pricing_offer") if _js_truthy(row.get("unmatched_pricing_offer")) \
            else row.get("deferred_pricing")
        return isinstance(receipt, str) and bool(_RECEIPT_RE.fullmatch(receipt))

    @staticmethod
    def _variant(row: dict[str, Any] | None) -> Any:
        authority = (row or {}).get("pricing_authority")
        return authority.get("variant") if isinstance(authority, dict) else None

    def _bucket(self, line, row, section, quantity, unit) -> str:
        variant = self._variant(row)
        if variant == "included" or (quantity is not None and quantity > 0 and unit and variant in _GRANT_VARIANTS):
            return "matched"
        return "unmatched" if self._unmatched_offer(line, row, section) else "review"

    def _price(self, row, quantity, unit, canonical_ids) -> tuple[str, str | None, float | None, str | None]:
        """(price status, price-ref id, unit price, currency) from the row's grant only."""
        variant = self._variant(row)
        authority = (row or {}).get("pricing_authority") or {}
        item_id = authority.get("catalog_item_id") if variant == "catalog" else None
        # The id of a catalogue grant on a row of the selected reference, priced yet or not.
        price_ref_id = item_id if isinstance(item_id, str) and item_id and (
            canonical_ids is None or item_id in canonical_ids) else None
        sized = quantity is not None and quantity > 0 and bool(unit)
        if variant == "included":
            # #334 row 5: the workbook refuses a row with no size, so Included needs one too.
            return ("included", None, None, None) if sized else ("unresolved", None, None, None)
        if variant in _GRANT_VARIANTS and sized:
            price = self.rules.authority_price(authority.get("price"))
            if price is not None and (variant == "manual" or price_ref_id):
                currency = authority.get("currency") if isinstance(authority.get("currency"), str) else None
                return "priced", price_ref_id, price, currency
        deferred = (row or {}).get("deferred_pricing")
        if variant == "none" and isinstance(deferred, str) and _RECEIPT_RE.fullmatch(deferred):
            return "deferred", None, None, None
        return "unresolved", price_ref_id, None, None

    def _quantity_rule(self, line: dict[str, Any], quantity: float | None, unit: str) -> str | None:
        if quantity is None or quantity <= 0:
            return None
        estimate = line.get("quantity_estimate")
        if (isinstance(estimate, dict) and _number_or_null(estimate.get("quantity")) == quantity
                and self.rules.canonical_unit(estimate.get("unit") or "") == unit):
            return "ai_estimate"
        return "stated"

    def _line(self, line, section, rows, canonical_ids) -> dict[str, Any]:
        row = self._row(line, rows)
        quantity, unit = self._size(line, row)
        status, price_ref_id, unit_price, currency = self._price(row, quantity, unit, canonical_ids)
        return {
            "line_id": self._line_id(line),
            "section_id": section.get("id") if isinstance(section.get("id"), str) else "",
            "bucket": self._bucket(line, row, section, quantity, unit),
            "billable": bool(self.rules.goes_to_output(line)),
            "price_ref_id": price_ref_id,
            "quantity": quantity,
            "unit": unit,
            "quantity_rule": self._quantity_rule(line, quantity, unit),
            "evidence_refs": [],
            "confidence": self.rules.confidence(
                line.get("confidence") if line.get("confidence") is not None else line.get("confidence_pct")),
            "price_status": status,
            "unit_price": unit_price,
            "amount": row_basis_amount(quantity, unit_price) if status == "priced" else None,
            "_currency": currency,
        }

    @staticmethod
    def _totals(entries: list[dict[str, Any]]) -> dict[str, Any]:
        """Totals over the lines bound for Output; a line in a second currency is never summed."""
        billable = [entry for entry in entries if entry["billable"]]
        currency = next((entry["_currency"] for entry in billable if entry["price_status"] == "priced"), None)
        for entry in entries:
            if entry["price_status"] == "priced" and entry["_currency"] != currency and entry["billable"]:
                entry.update(price_status="unresolved", unit_price=None, amount=None)
        for entry in entries:
            entry.pop("_currency", None)
        statuses = [entry["price_status"] for entry in billable]
        priced = [entry["amount"] for entry in billable if entry["price_status"] == "priced"]
        known_subtotal = row_basis_amount(sum(priced), 1) if priced else None
        unresolved = statuses.count("unresolved")
        deferred = statuses.count("deferred")
        return {
            "currency": currency,
            "known_subtotal": known_subtotal,
            "priced_line_count": len(priced),
            "included_line_count": statuses.count("included"),
            "deferred_line_count": deferred,
            "unresolved_line_count": unresolved,
            "billable_line_count": len(billable),
            "complete": bool(billable) and not unresolved and not deferred,
        }


def caller_line_view(entry: dict[str, Any]) -> dict[str, Any]:
    """The only outcome fields an API caller may see for a line."""
    return {key: entry[key] for key in CALLER_LINE_FIELDS}


def outcome_counts(outcome: dict[str, Any]) -> dict[str, int]:
    """Numbers only, for forensic evidence: lines per bucket and per price status."""
    entries = [entry for bucket in BUCKETS for entry in outcome[bucket]]
    counts = {"detected": len(outcome["detected"]["line_ids"])}
    counts.update({bucket: len(outcome[bucket]) for bucket in BUCKETS})
    billable = [entry for entry in entries if entry["billable"]]
    counts["billable"] = len(billable)
    counts.update({status: sum(1 for entry in billable if entry["price_status"] == status) for status in PRICE_STATUSES})
    return {key: counts[key] for key in COUNT_FIELDS}
