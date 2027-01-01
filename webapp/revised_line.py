"""Which listed item a Quote Basis line is once staff have changed its words (#430).

The words decide, by general rules only: no list of things, words that mean the same, or customer cases. What a name or a
line says, and what rules an item out, is read by `webapp/quote_engine.py` alone, as an analysis and Confirm read it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import re
from typing import Any

from webapp.quote_engine import (
    CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS,
    CatalogEvidence,
    catalog_item_identity_key,
    catalog_line_contradicts_item,
    catalog_reference_values,
    clean_customer_quote_line_text,
    is_about,
    items_a_line_may_mean,
    name_words,
)

SAME, TAKEN, ALIKE, NONE = "same", "taken", "alike", "none"
MOST_OFFERS = 5
ATTRIBUTES = frozenset().union(*CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS)
SIZE_AND_UNIT = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s+(mm|cm|m)\b", re.IGNORECASE)
FIRST_CLAUSE_END = re.compile(r"[,;:()\[\]/]|\s[-\u2013\u2014]\s")


@dataclass(frozen=True)
class ItemOfRevisedLine:
    """`same`: the item stays. `taken`: the one other item that fits. `alike`: staff choose from `item_ids`. `none`: no item."""

    outcome: str
    item_ids: list[str] = field(default_factory=list)


def words_of(value: Any) -> frozenset[str]:
    """A wording's telling words, with a size beside its unit read as one word ("100 mm" is "100mm")."""
    return name_words(SIZE_AND_UNIT.sub(r"\1\2", clean_customer_quote_line_text(value)))


def is_same_word(first: str, second: str) -> bool:
    """One word in two forms: "frame" and "framed". Two letters at the end, after four that agree; a size has one form."""
    if first == second:
        return True
    short, long = sorted((first, second), key=len)
    return len(short) >= 4 and long.startswith(short) and len(long) - len(short) <= 2 and not re.search(r"\d", long)


def unsaid(words: frozenset[str], said: frozenset[str]) -> frozenset[str]:
    return frozenset(word for word in words if word not in said and not any(is_same_word(word, other) for other in said))


class RevisedLine:
    """One line's words before and after staff's change, against one price list."""

    def __init__(self, before: Any, after: Any, evidence: CatalogEvidence, counts_alike: Callable[[dict[str, Any]], bool]):
        """counts_alike: whether a listed item has a price and is counted as this line is."""
        self.after, self.evidence, self.counts_alike = after, evidence, counts_alike
        self.rows = {catalog_item_identity_key(item): item for item in evidence.items if catalog_item_identity_key(item)}
        self.said = words_of(after)
        self.new = unsaid(self.said, words_of(before))
        about = is_about(FIRST_CLAUSE_END.split(clean_customer_quote_line_text(after))[0]) or [frozenset()]
        self.subject = about[0] - ATTRIBUTES or about[0]

    def names(self, item: dict[str, Any]) -> list[frozenset[str]]:
        return list(dict.fromkeys(self.evidence.read(words_of, value) for value in catalog_reference_values(item)))

    def says_all_of(self, item: dict[str, Any]) -> bool:
        return any(name and not unsaid(name, self.said) for name in self.names(item))

    def is_ruled_out(self, item: dict[str, Any]) -> bool:
        """As Confirm, a reopened quote and the Excel judge the line once it is tied to this item."""
        return catalog_line_contradicts_item(self.after, item, catalog_items=self.evidence)

    def is_about(self, name: frozenset[str]) -> bool:
        """Whether the line's own thing is this name's: "Cushion for bar stool" says a bar stool and is about a cushion."""
        return any(not unsaid(frozenset({word}), name) for word in self.subject)

    def item_after(self, item: dict[str, Any] | None) -> ItemOfRevisedLine:
        """The line's item now. Where an analysis of the same words leaves open which item they mean, staff choose here too."""
        found = self.item_by_its_words(item)
        if found.outcome not in (SAME, TAKEN):
            return found
        [chosen] = found.item_ids
        open_to = items_a_line_may_mean(self.after, self.rows[chosen], self.evidence)
        return ItemOfRevisedLine(ALIKE, self.offers(open_to)) if open_to else found

    def offers(self, ids: list[str]) -> list[str]:
        return [identity for identity in ids if not self.is_ruled_out(self.rows[identity])][:MOST_OFFERS]

    def item_by_its_words(self, item: dict[str, Any] | None) -> ItemOfRevisedLine:
        own = catalog_item_identity_key(item)
        kept = bool(item) and self.says_all_of(item) and not self.is_ruled_out(item) and (
            not self.subject & self.new or any(self.is_about(name) for name in self.names(item)))
        own_words = self.names(item)[0] if kept else frozenset()
        whole = {identity: max((name for name in self.names(row) if name and not unsaid(name, self.said)), key=len)
                 for identity, row in self.rows.items() if identity != own and self.says_all_of(row)}
        fits = {identity: name for identity, name in whole.items()
                if (not kept or own_words < name) and self.is_changed_to(self.rows[identity], name) and not self.is_ruled_out(self.rows[identity])}
        longest = [identity for identity, name in fits.items() if not any(name < other for other in fits.values())]
        if longest:
            return ItemOfRevisedLine(TAKEN if len(longest) == 1 else ALIKE, longest[:MOST_OFFERS])
        if kept:
            # The line says another listed item in full as well, and staff's change brought it in: the new word stands beside the old.
            both = [identity for identity, name in whole.items() if not name <= own_words and self.is_changed_to(self.rows[identity], name)]
            return ItemOfRevisedLine(ALIKE, self.offers([own, *both])) if both else ItemOfRevisedLine(SAME, [own])
        # The item's own words are not all there: it comes first only where nothing else was put in their place.
        first = [own] if item and not self.new and not self.is_ruled_out(item) else []
        alike = list(dict.fromkeys([*first, *self.items_alike()]))[:MOST_OFFERS]
        return ItemOfRevisedLine(ALIKE if alike else NONE, alike)

    def items_alike(self) -> list[str]:
        """The rows of the same thing in another size, material or colour, or said in other words: at least half of the name is said, and
        with it what the line is about. The names said most of come first."""
        found = []
        for identity, row in self.rows.items():
            for name in self.names(row):
                missing = unsaid(name, self.said)
                if name and self.is_about(name) and 2 * len(missing) <= len(name) and self.counts_alike(row) and not self.is_ruled_out(row):
                    found.append((len(missing) - len(name), len(missing), identity))
        return [identity for _said, _missing, identity in sorted(found)]

    def is_changed_to(self, row: dict[str, Any], name: frozenset[str]) -> bool:
        """Whether a listed item whose whole name the line says is the line's thing, and says some of what staff changed."""
        return self.counts_alike(row) and self.is_about(name) and (
            not self.new or any(not unsaid(frozenset({word}), name) for word in self.new))
