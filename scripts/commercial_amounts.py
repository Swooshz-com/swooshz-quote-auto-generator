"""How a quote's money is rounded: one rule for the server, the Excel writer and the Quotation API.

Two numbers are multiplied as on paper, then rounded to the cent, half a cent up. Multiplied as binary numbers, 40.5 x
2,946.45 falls a hair short of its half cent and loses it. The page has the same rule in `roundCommercialCents`
(`webapp/static/app.js`); `tests/test_commercial_amounts.py` holds the two, and the Excel formulas, to the same amounts.
A pricing reference's unit price, cost times markup, is worked out here too.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation
from typing import Any

CENT = Decimal("0.01")
_EXACT = Context(prec=100)


def half_up_cents(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def round_commercial_cents(value: Any, multiplier: Any = 1, saved: Any = None) -> float | None:
    """`value` times `multiplier`, to the cent; None when that is no amount.

    `saved` is the amount a quote already holds for the same two numbers. Quotes used to be multiplied as binary numbers,
    and one that lost its half cent so keeps that amount: its customer may have it. Any other `saved` is ignored. To remove
    once no quote saved before this rule can be opened.
    """
    if any(number in (None, "") or isinstance(number, bool) for number in (value, multiplier)):
        return None
    try:
        first, second = (Decimal(str(number).replace(",", "").strip()) for number in (value, multiplier))
        if not (first.is_finite() and second.is_finite()):
            return None
        rounded = half_up_cents(_EXACT.multiply(first, second))
    except (InvalidOperation, ValueError):
        return None
    amount = float(rounded) if rounded else 0.0
    if saved not in (None, "", amount) and saved == round_commercial_cents(float(first) * float(second)):
        return saved
    return amount


def tax_rate_text(rate: float) -> str:
    """The tax rate as the Excel file's own formula has it."""
    return f"{rate:.6f}"


def tax_cents(subtotal: float, rate: float) -> float:
    """The tax on a subtotal, as the Excel file's formula gives it."""
    return round_commercial_cents(subtotal, tax_rate_text(rate)) or 0.0
