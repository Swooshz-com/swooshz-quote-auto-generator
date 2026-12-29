"""How a quote's money is rounded: one rule for the server, the Excel writer and the Quotation API.

Two numbers are multiplied as on paper, then rounded to the cent, half a cent up. Multiplied as binary numbers, 40.5 x
2,946.45 falls a hair short of its half cent and loses it. The page has the same rule in `roundCommercialCents`
(`webapp/static/app.js`), and `convertedLineAmount` for a line at an exchange rate; `tests/test_commercial_amounts.py`
holds them, and the Excel formulas, to the same amounts.
A pricing reference's unit price, cost times markup, is worked out here too.
"""
from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation
import math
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


def saved_line_amount(row: Mapping[str, Any], *, quantity: Any, unit_price: Any, basis_amount: Any) -> float | None:
    """The amount in the quote's currency that a row was saved with, or None once its quantity or its unit price is another.

    `row` is the row as it was saved, the other three are the line's as they are now. A row does not say its exchange rate: the
    page, the only place where a quote's rate changes, gives every line its new amount then (`SavedLineAmounts` there).
    """
    now = {"quantity": quantity, "effective_unit_price": unit_price, "unit_price_override": unit_price, "pricing_basis_amount": basis_amount}
    saved_for = {key: quote_amount_number(row.get(key)) for key in now}
    if any(number is not None and number != now[key] for key, number in saved_for.items()):
        return None
    return quote_amount_number(row.get("approved_quote_amount"))


def quote_amount_number(value: Any) -> float | None:
    try:
        number = float(str(value).replace(",", "").strip())
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def converted_line_amount(*, quantity: Any, unit_price: Any, rate: Any, basis_amount: Any, saved: Any = None) -> float | None:
    """A quote line in the quote's currency: its quantity times the unit price as the quote shows it.

    `basis_amount` is the line in its price list's currency. It is converted whole where the quote is in that currency too
    (rate 1), and where the line has no quantity or unit price to show. Earlier releases converted every line whole, so 5 at
    19.44 could read 97.19. `saved`, the amount a quote already holds for these same numbers (`saved_line_amount`), stays where
    they gave it: its customer may have it. To remove with `saved` above.
    """
    earlier = round_commercial_cents(basis_amount, rate, saved)
    if earlier is None or quantity is None or unit_price is None or rate == 1 or (saved not in (None, "") and saved == earlier):
        return earlier
    return round_commercial_cents(quantity, round_commercial_cents(unit_price, rate))


def tax_rate_text(rate: float) -> str:
    """The tax rate as the Excel file's own formula has it."""
    return f"{rate:.6f}"


def tax_cents(subtotal: float, rate: float) -> float:
    """The tax on a subtotal, as the Excel file's formula gives it."""
    return round_commercial_cents(subtotal, tax_rate_text(rate)) or 0.0
