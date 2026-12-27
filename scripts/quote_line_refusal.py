"""A quote row the Excel cannot hold: how the generator tells the server which row and why. Standard library only.

The generator writes only a fixed cause, the row's id and how many decimals would fit; never the row's own words.
`webapp/server.py` (`refused_quote_line_message`) turns that into what staff correct.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

EXIT_CODE = 3
FILENAME = "line-refusal.json"
QUANTITY_TOO_LONG = "quantity_too_long"
LINE_TOO_TALL = "line_too_tall"
# The client's lines and the quotation title leave the first page no room for the item table. It names no row.
TOP_SECTION_TOO_TALL = "top_section_too_tall"


def number_text(value: float) -> str:
    """A quantity as the Excel prints it."""
    return str(int(value)) if float(value).is_integer() else str(value)


class QuoteLineRefusal(ValueError):
    """One row that cannot be laid out. `decimals` is how many the quantity can keep, when fewer make it fit."""

    def __init__(self, message: str, *, reason: str, row_id: str, decimals: int | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.row_id = row_id
        self.decimals = decimals

    @classmethod
    def behind(cls, error: BaseException) -> QuoteLineRefusal | None:
        """The row refusal an error is, or was raised from."""
        return next((found for found in (error, error.__cause__) if isinstance(found, cls)), None)

    def write(self, out_dir: Path) -> None:
        record = {"reason": self.reason, "row": self.row_id, "decimals": self.decimals}
        (out_dir / FILENAME).write_text(json.dumps(record), encoding="utf-8")


def read_refusal(out_dir: Path) -> dict[str, Any]:
    """The record the generator wrote, or nothing when there is none to read."""
    try:
        record = json.loads((out_dir / FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}
