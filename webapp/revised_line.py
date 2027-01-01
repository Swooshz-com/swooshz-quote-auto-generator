"""Which listed item a Quote Basis line is once staff have changed its words (#430).

The words decide, by general rules only: no list of things, words that mean the same, or customer cases. An item is the line's only
where the line says every word of the item's name: as often, codes, single letters and other scripts included, each size and word with
what it belongs to, and not denied. Anything less is asked. What rules an item out besides is read by `webapp/quote_engine.py`, as an
analysis and Confirm read it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
import re
from typing import Any
import unicodedata

from webapp.quote_engine import (
    CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS,
    CATALOG_INFERENCE_STOP_WORDS,
    DENIALS,
    NOT_SUPPLIED,
    PHRASE_MARK,
    PLAIN_MARKS,
    RELATIONS,
    CatalogEvidence,
    catalog_inference_token,
    catalog_item_identity_key,
    catalog_line_contradicts_item,
    clean_customer_quote_line_text,
    items_a_line_may_mean,
    with_chinese_denials_in_english,
)

SAME, TAKEN, ALIKE, NONE = "same", "taken", "alike", "none"
MOST_OFFERS = 5
ATTRIBUTES = frozenset().union(*CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS)
# One size in one form: "2.4 m" is "2.4m", 43" and "43 inch" are "43in", and "1mx2m" and "1m X 2m" are "1m \u00d7 2m".
ONE_FORM = (
    (re.compile(r"(?<=\d),(?=\d{3}(?!\d))"), ""),
    (re.compile(r"(?<=\d)\s*-?\s*(?:\"|\u201d|\u2033|''|inch(?:es)?\b)", re.IGNORECASE), "in "),
    (re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s+(mm|cm|m)\b", re.IGNORECASE), r"\1\2"),
    (re.compile(r"(?<=\d)(mm|cm|m|in)?\s*[x\u00d7*]\s*(?=\d)", re.IGNORECASE), "\\1 \u00d7 "),
    (re.compile(r"\bw/o\b", re.IGNORECASE), "without"),
    (re.compile(r"\b(?:c/w\b|w/)", re.IGNORECASE), "with "),
)
# What says that the words right in front of it are not there, at the end of a phrase.
TAKEN_OUT = "\u2205"
TAKEN_OUT_RE = re.compile(rf"(?:{NOT_SUPPLIED})|\b(?:removed|omitted|deleted|absent)\b(?=\s*(?:$|[/&+]|{PHRASE_MARK}))", re.IGNORECASE)
# What says so of the words behind it, or that they were there before.
DENIAL_RE = re.compile(rf"(?:{DENIALS}|minus|was|were|formerly|previously|[a-z]+n['\u2019]t)", re.IGNORECASE)
IN_PLACE_OF_RE = re.compile(r"\b(?:instead\s+of|rather\s+than|in\s+place\s+of)\b", re.IGNORECASE)
LETTER_MARKS = "".join(chr(code) for code in range(0x300, 0x10000) if unicodedata.category(chr(code)).startswith("M"))  # Thai vowels, accents
PIECE_RE = re.compile(
    rf"(?P<by>\u00d7)|(?P<out>{TAKEN_OUT})|(?P<word>\d+(?:\.\d+)?[^\W\d_]*|[a-z]+n['\u2019]t\b|(?:[^\W_]|[{LETTER_MARKS}])+)|(?P<mark>{PHRASE_MARK})", re.IGNORECASE)
JOINING = frozenset({"and", "or", "the", "an"})


@dataclass(frozen=True)
class Word:
    """One word as it is compared, with the phrase it stands in. A size that is measured "by" others has them all: "3m \u00d7 6m"."""

    text: str
    denied: bool
    phrase: int
    compound: int
    telling: bool

    @property
    def is_size(self) -> bool:
        return self.text[0].isdecimal()

    @property
    def kind(self) -> str:
        """What a size counts: a length in any unit, or what its letters say ("13a", "100w", "" for a number alone)."""
        unit = re.sub(r"[\d.]+", "", self.text.split("\u00d7")[0])
        return "length" if unit in {"mm", "cm", "m", "in"} else unit


def is_same_word(first: str, second: str) -> bool:
    """One word in two forms: "frame" and "framed". Two letters at the end, after four that agree, in English only: a size has one form,
    and in Chinese one more letter is another thing."""
    if first == second:
        return True
    short, long = (first, second) if len(first) <= len(second) else (second, first)
    return len(short) >= 4 and long.startswith(short) and len(long) - len(short) <= 2 and long.isascii() and not re.search(r"\d", long)


class Wording:
    """A name or a line as its words, in order."""

    def __init__(self, value: Any):
        text = with_chinese_denials_in_english(clean_customer_quote_line_text(value).translate(PLAIN_MARKS))
        for form, one in ONE_FORM:
            text = form.sub(one, text)
        text = IN_PLACE_OF_RE.sub("without", TAKEN_OUT_RE.sub(TAKEN_OUT, text))
        self.words: list[Word] = []
        phrase, compound, denied, end, by = 0, 0, False, -1, False
        for piece in PIECE_RE.finditer(text):
            hyphened = text[end:piece.start()] == "-" and bool(self.words)
            before, end = text[:piece.start()], piece.end()
            if piece["by"]:
                by = bool(self.words) and self.words[-1].is_size
                continue
            if piece["mark"]:
                phrase, denied = phrase + 1, False
                continue
            if piece["out"]:
                last = self.words[-1].phrase if self.words else -1
                self.words = [Word(word.text, True, word.phrase, word.compound, word.telling) if word.phrase == last else word for word in self.words]
                continue
            said = piece["word"]
            in_compound = hyphened or text[end:end + 1] == "-" and text[end + 1:end + 2].isalnum()
            if not in_compound:
                counts = said.casefold() == "no" and re.search(r"\d\s*$", before) or said.casefold() == "no" and re.match(r"\.\s*\d", text[end:])
                if counts or said.casefold() in JOINING:
                    continue
                if DENIAL_RE.fullmatch(said):
                    phrase, denied = phrase + 1, True
                    continue
                if RELATIONS.fullmatch(said):
                    # "not with storage" still denies what follows; "without storage in white" has said what is not there.
                    denied = denied and not (self.words and self.words[-1].phrase == phrase)
                    phrase += 1
                    continue
            if by and said[0].isdecimal():
                last = self.words[-1]
                self.words[-1], by = Word(f"{last.text}\u00d7{said.casefold()}", last.denied, last.phrase, last.compound, True), False
                continue
            by = False
            compound += not hyphened
            token = said.casefold() if said[0].isdecimal() else catalog_inference_token(said)
            self.words.append(Word(token, denied, phrase, compound, token not in CATALOG_INFERENCE_STOP_WORDS))

    @cached_property
    def telling(self) -> frozenset[tuple[str, bool, int]]:
        """Its telling words as a set that two wordings are compared by: each with whether it is denied and how often it came before."""
        found: set[tuple[str, bool, int]] = set()
        for word in [word for word in self.words if word.telling] or self.words:
            found.add((word.text, word.denied, sum(1 for text, denied, _ in found if (text, denied) == (word.text, word.denied))))
        return frozenset(found)

    @cached_property
    def subject(self) -> frozenset[str]:
        """What it is about: the words of its first phrase that say a thing. A colour or a material does where nothing else is said."""
        for number in dict.fromkeys(word.phrase for word in self.words):
            things = frozenset(word.text for word in self.words if word.phrase == number and word.telling and not word.is_size)
            if things:
                return things - ATTRIBUTES or things
        return frozenset()

    def says(self, name: Wording) -> bool:
        """Whether it says every word of a name, as the name does."""
        return bool(name.words) and self._as_often(name) and self._sizes_as(name) and self._letters_as(name) and self._together_as(name)

    @cached_property
    def _places(self) -> dict[str, list[int]]:
        found: dict[str, list[int]] = {}
        for place, word in enumerate(self.words):
            found.setdefault(word.text, []).append(place)
        return found

    @cached_property
    def _compounds(self) -> dict[int, list[str]]:
        found: dict[int, list[str]] = {}
        for word in self.words:
            found.setdefault(word.compound, []).append(word.text)
        return found

    def _all(self, text: str, denied: bool, name: Wording) -> list[int]:
        """Where it says this word of a name. A word of a compound counts only where the name has the whole compound: "off-white" is no white."""
        pieces = [word.text for word in name.words]
        places = sorted(place for said, at in self._places.items() if is_same_word(said, text) for place in at)
        return [place for place in places if self.words[place].denied == denied and all(
            any(is_same_word(other, piece) for piece in pieces) for other in self._compounds[self.words[place].compound])]

    def _as_often(self, name: Wording) -> bool:
        return all(sum(is_same_word(other.text, word.text) and other.denied == word.denied for other in name.words)
                   <= len(self._all(word.text, word.denied, name)) for word in name.words)

    def _beside(self, place: int, step: int) -> str:
        return self.words[place + step].text if 0 <= place + step < len(self.words) else ""

    def _stands_as(self, place: int, name: Wording, own: int, steps: tuple[int, ...]) -> bool:
        return any((beside := name._beside(own, step)) and is_same_word(beside, self._beside(place, step)) for step in steps)

    def _sizes_as(self, name: Wording) -> bool:
        """Sizes of one kind in the name's order. Where the line has another one of that kind, the name's stands beside the same word as
        in the name: "wall 3m high, 2.4m long" is not the wall "2.4m high"."""
        sizes = [(place, word) for place, word in enumerate(name.words) if word.is_size]
        for kind in {word.kind for _place, word in sizes}:
            own = [(place, word) for place, word in sizes if word.kind == kind]
            said = [(place, word) for place, word in enumerate(self.words) if word.is_size and word.kind == kind]
            rest = iter(said)
            if not all(any(word.text == other.text for _place, other in rest) for _own, word in own):
                return False
            if len(said) > len(own) and not all(
                    any(word.text == other.text and self._stands_as(place, name, at, (-1, 1)) for place, other in said) for at, word in own):
                return False
        return True

    def _letters_as(self, name: Wording) -> bool:
        """A single letter beside a word it stands beside in the name: "type B"."""
        return all(any(self._stands_as(place, name, at, (-1, 1)) for place in self._all(word.text, word.denied, name))
                   for at, word in enumerate(name.words) if len(word.text) == 1 and word.text.isascii() and word.text.isalpha() and len(name.words) > 1)

    def _phrase(self, place: int) -> list[str]:
        return [word.text for at, word in enumerate(self.words) if word.phrase == self.words[place].phrase and at != place and not word.is_size]

    def _belongs_to(self, place: int) -> list[str]:
        """The things a colour or material is said of: those of its own phrase, or, where it stands alone ("tile, red"), of the phrases before."""
        own = [text for text in self._phrase(place) if text not in ATTRIBUTES]
        return own or [word.text for word in self.words if word.phrase < self.words[place].phrase and not word.is_size and word.text not in ATTRIBUTES]

    def _together_as(self, name: Wording) -> bool:
        """Words that stand together in the name stand together here, or one of them stands alone ("top in glass"); colours and materials are
        said of the same thing and in the same order. So "glass counter with wooden top" is not the "wooden counter with glass top"."""
        for at, word in enumerate(name.words):
            if word.is_size:
                continue
            places = self._all(word.text, word.denied, name)
            after = name.words[at + 1] if at + 1 < len(name.words) else None
            if after and not after.is_size and after.phrase == word.phrase:
                others = self._all(after.text, after.denied, name)
                if not any(self.words[one].phrase == self.words[other].phrase for one in places for other in others) and all(
                        self._phrase(place) for place in (*places, *others)):
                    return False
            things = name._belongs_to(at) if word.text in ATTRIBUTES else []
            if things and not any(is_same_word(thing, other) for place in places for other in self._belongs_to(place) for thing in things):
                return False
        for group in CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS:
            rest = iter([word.text for word in self.words if word.text in group])
            if not all(any(text == other for other in rest) for text in [word.text for word in name.words if word.text in group]):
                return False
        return True


@dataclass(frozen=True)
class ItemOfRevisedLine:
    """`same`: the item stays. `taken`: the one other item that fits. `alike`: staff choose from `item_ids`. `none`: no item."""

    outcome: str
    item_ids: list[str] = field(default_factory=list)


def unsaid(words: frozenset[tuple[str, bool, int]], said: frozenset[tuple[str, bool, int]]) -> frozenset[tuple[str, bool, int]]:
    return frozenset(word for word in words if word not in said and not any(word[1:] == other[1:] and is_same_word(word[0], other[0]) for other in said))


def says_only(name: Any, words: Any) -> bool:
    """Whether words are a name and nothing more, in any script: no detail behind it is lost."""
    first, second = ([(word.text, word.denied) for word in Wording(value).words] for value in (name, words))
    return bool(first) and first == second


class RevisedLine:
    """One line's words before and after staff's change, against one price list."""

    def __init__(self, before: Any, after: Any, evidence: CatalogEvidence, counts_alike: Callable[[dict[str, Any]], bool],
                 names_of: Callable[[dict[str, Any]], list[str]]):
        """counts_alike: whether a listed item has a price and is counted as this line is. names_of: an item's names as its line prints them,
        without the unit its list writes in front."""
        self.after, self.evidence, self.counts_alike, self.names_of = after, evidence, counts_alike, names_of
        self.rows = {catalog_item_identity_key(item): item for item in evidence.items if catalog_item_identity_key(item)}
        self.line, self.was = Wording(after), Wording(before)
        self.new = unsaid(self.line.telling, self.was.telling)

    def names(self, item: dict[str, Any]) -> list[Wording]:
        return [name for value in dict.fromkeys(self.names_of(item)) if (name := self.evidence.read(Wording, value)).words]

    def said_names(self, item: dict[str, Any]) -> list[Wording]:
        return [name for name in self.names(item) if self.line.says(name)]

    def is_ruled_out(self, item: dict[str, Any]) -> bool:
        """As Confirm, a reopened quote and the Excel judge the line once it is tied to this item."""
        return catalog_line_contradicts_item(self.after, item, catalog_items=self.evidence)

    def shares_its_thing(self, name: Wording) -> bool:
        return any(is_same_word(word, other) for word in self.line.subject for other in name.subject)

    def is_about(self, name: Wording) -> bool:
        """Whether the line's own thing is this name's: "Cushion for bar stool" says a bar stool and is about a cushion, and "steel cover for
        steel frame" shares only its steel with the frame."""
        return all(any(is_same_word(word, other) for word in self.line.subject) for other in name.subject)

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
        said = self.said_names(item) if item else []
        kept = bool(said) and not self.is_ruled_out(item) and (self.line.subject <= self.was.subject or any(self.is_about(name) for name in said))
        own_words = said[0].telling if kept else frozenset()
        whole = {identity: max(names, key=lambda name: len(name.telling))
                 for identity, row in self.rows.items() if identity != own and (names := self.said_names(row))}
        # Where the line says a longer name too, its own rules the shorter one out.
        fits = [identity for identity, name in whole.items()
                if (not kept or own_words < name.telling) and self.is_about(name) and self.is_changed_to(self.rows[identity], name) and not self.is_ruled_out(self.rows[identity])]
        if fits:
            # Two items named in full, the line's own among them where it is no part of the other's name, are staff's choice.
            alone = len(fits) == 1 and all(name.telling <= whole[fits[0]].telling for name in said)
            return ItemOfRevisedLine(TAKEN if alone else ALIKE, fits[:MOST_OFFERS])
        if kept:
            # The line says another listed item in full as well, and staff's change brought it in: the new word stands beside the old.
            both = [identity for identity, name in whole.items() if not name.telling <= own_words and self.shares_its_thing(name) and self.is_changed_to(self.rows[identity], name)]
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
                missing = unsaid(name.telling, self.line.telling)
                if self.shares_its_thing(name) and 2 * len(missing) <= len(name.telling) and self.counts_alike(row) and not self.is_ruled_out(row):
                    found.append((len(missing) - len(name.telling), len(missing), identity))
        return [identity for _said, _missing, identity in sorted(found)]

    def is_changed_to(self, row: dict[str, Any], name: Wording) -> bool:
        """Whether a listed item whose whole name the line says is counted as the line is, and says some of what staff changed."""
        return self.counts_alike(row) and (not self.new or any(not unsaid(frozenset({word}), name.telling) for word in self.new))
