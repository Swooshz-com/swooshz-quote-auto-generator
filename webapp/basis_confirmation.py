"""Whether a save may confirm its Quote Basis: no line is undecided, or the Confirm was accepted before.

Confirm builds Output without the lines staff have not decided, so a page that skips its own check would
drop them (#569). The server therefore reads the decisions a draft would save and refuses the Confirm
while one is undecided, whatever the page says about itself. It refuses the files of a quote that is not
confirmed for the same reason (#445).

A line is undecided when it is tagged Confirm, or when it is tagged Custom and its typed price was never
accepted. So is a line the AI gave two sizes, or a number without a unit, while it still has the size it
came in with: a tick does not say which size is right (#446). The booth facts are no quote line. The page keeps its own copy of this rule
(`unresolvedConfirmLines` and `basisQuantityIsAsked` in `webapp/static/app.js`), because it answers on every click;
`tests/test_basis_confirmation.py` runs the same quotes through both. How a saved line is read belongs to
the server and is passed in.

A draft stays confirmed through every later save of it, so a save is a new Confirm only when the saved
draft is not that same Confirm: the same lines with the same decisions, and first Output rows for the same
lines. An older quote confirmed with undecided lines can so be opened, edited and generated. A copy of one
is the source's Confirm, not a new one.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class BasisConfirmationRules:
    """The server's own reading of a saved Quote Basis."""

    # The lines one saved line holds: text such as "Include: door; Confirm: lamp" holds two.
    read_lines: Callable[[Any], list[dict[str, Any]]]
    split_text: Callable[[Any], list[str]]
    tag: Callable[[Any], str]
    is_booth_fact: Callable[[dict[str, Any]], bool]
    # Whether staff still have to type the size of a line the AI left open.
    size_is_asked: Callable[[dict[str, Any]], bool]
    # The text boxes a quote without sections keeps its basis in.
    text_keys: tuple[str, ...]


def _number(value: Any) -> str:
    """36, 36.0 and "36" are one quantity."""
    text = str(value if value is not None else "").strip()
    try:
        return repr(float(text))
    except ValueError:
        return text


class BasisConfirmation:
    def __init__(self, rules: BasisConfirmationRules) -> None:
        self._rules = rules

    def lines(self, draft: Any) -> list[dict[str, Any]]:
        """Every Quote Basis line of a draft, as the server reads it."""
        draft = draft if isinstance(draft, dict) else {}
        sections = draft.get("quoteBasisSections")
        if isinstance(sections, list) and sections:
            raw = [line for section in sections if isinstance(section, dict)
                   for line in (section.get("lines") if isinstance(section.get("lines"), list) else [])]
        else:
            basis = draft.get("quoteBasis") if isinstance(draft.get("quoteBasis"), dict) else {}
            raw = [line for key in self._rules.text_keys for line in self._rules.split_text(basis.get(key))]
        return [line for value in raw for line in self._rules.read_lines(value)]

    def line_is_undecided(self, line: dict[str, Any]) -> bool:
        if self._rules.is_booth_fact(line):
            return False
        tag = self._rules.tag(line.get("tag"))
        return (tag == "Confirm" or (tag == "Custom" and not line.get("custom_confirmed"))
                or (tag != "Exclude" and self._rules.size_is_asked(line)))

    def refuses_save(self, draft: Any, saved: Any, copy_source: Callable[[], Any]) -> bool:
        """True when saving `draft` over `saved` would accept a Confirm with an undecided line.

        `copy_source` reads the draft a new quote says it copies; it is asked only when that decides."""
        if not isinstance(draft, dict) or not draft.get("basisConfirmed"):
            return False
        # A Confirm that brings no Quote Basis is judged by the saved one.
        lines = self.lines(draft) or self.lines(saved)
        if not any(self.line_is_undecided(line) for line in lines):
            return False
        return not self._same_confirm(draft, lines, saved or copy_source())

    def refuses_files(self, draft: Any, saved: Any) -> bool:
        """True when files are asked for a quote that is not confirmed and has an undecided line.

        A request that brings no draft is judged by the saved one. A confirmed draft is judged when it is saved
        (`refuses_save`), so an older quote confirmed with undecided lines still gets its files."""
        judged = draft or saved
        if not isinstance(judged, dict) or judged.get("basisConfirmed"):
            return False
        return any(self.line_is_undecided(line) for line in self.lines(judged) or self.lines(saved))

    def refuses_pricing(self, draft: Any) -> bool:
        """True when a request for catalogue prices can only be Confirm's first step, with an undecided line.

        Output asks for one row's price the same way, so a draft that holds Output rows goes on: its Confirm
        is refused when it is saved."""
        if not isinstance(draft, dict) or draft.get("outputRows"):
            return False
        return any(self.line_is_undecided(line) for line in self.lines(draft))

    def _same_confirm(self, draft: dict[str, Any], lines: list[dict[str, Any]], accepted: Any) -> bool:
        if not isinstance(accepted, dict) or not accepted.get("basisConfirmed"):
            return False
        return (self._decisions(lines) == self._decisions(self.lines(accepted))
                and self._first_output_lines(draft) == self._first_output_lines(accepted))

    def _decisions(self, lines: list[dict[str, Any]]) -> Counter:
        return Counter((
            str(line.get("id") or ""), str(line.get("source_line_item_id") or ""), self._rules.tag(line.get("tag")),
            bool(line.get("custom_confirmed")), str(line.get("text") or ""), _number(line.get("quantity")),
            str(line.get("unit") or ""),
        ) for line in lines)

    @staticmethod
    def _first_output_lines(draft: dict[str, Any]) -> Counter:
        rows = draft.get("originalOutputRows")
        return Counter(str(row.get("source_basis_line_id") or "").strip() for row in (rows if isinstance(rows, list) else [])
                       if isinstance(row, dict))
