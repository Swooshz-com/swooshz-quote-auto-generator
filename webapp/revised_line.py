"""Which listed item a Quote Basis line is once staff have changed its words (#430).

A line keeps an item, or takes another one, only where the item's name stands in it whole, in order and unbroken, and the rest of the
line neither takes it away nor carries it on. Everything else is asked. The words decide: no list of things, words that mean the same,
or customer cases. What rules an item out besides is read by `webapp/quote_engine.py`, as an analysis and Confirm read it.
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
    RELATIONS_AND_RARER,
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
# One size in one form: "2.4 m" is "2.4m", 43" and "43 inch" are "43in", and "1mx2m", "1m X 2m" and "1m by 2m" are "1m\u00d72m".
ONE_FORM = (
    (re.compile(r"(?<=\d),(?=\d{3}(?!\d))"), ""),
    (re.compile(r"(?<=\d)\s*-?\s*(?:\"|\u201d|\u2033|''|inch(?:es)?\b)", re.IGNORECASE), "in "),
    (re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s+(mm|cm|m)\b", re.IGNORECASE), r"\1\2"),
    (re.compile(r"(?<=\d)(mm|cm|m|in)?(?:\s*[x\u00d7*]\s*|\s+by\s+)(?=\d)", re.IGNORECASE), "\\1\u00d7"),
    (re.compile(r"\bw/o\b", re.IGNORECASE), "without"),
    (re.compile(r"\b(?:c/w\b|w/|incl(?:uding\b|\b\.?))", re.IGNORECASE), "with "),
    (re.compile(r"(?<=\w)\+(?!\s*\w)"), "-above"),  # "Grade A+" is another grade.
    (re.compile(r"[&+]|\bplus\b", re.IGNORECASE), " and "),
    (re.compile(r"\bn/a\b", re.IGNORECASE), "none"),
    (re.compile(NOT_SUPPLIED, re.IGNORECASE), "none"),
)
# What denies, removes or replaces a thing where staff ask for a change, or leaves it open, whatever it belongs to. A part of a word with a hyphen is
# none of these: "off-white", "pull-out", "free-standing".
TAKES_AWAY = re.compile(
    rf"(?:{DENIALS}|[a-z]+n['\u2019]t|non|none|nil|zero|less|minus|free|out|off|away|was|were|formerly|previously|now|instead|rather|or"
    r"|(?:remov|omit|delet|cancel|drop|skip|scrap|discard|ditch|strik|eliminat|unwanted|unneeded|unnecessar|chang|replac|swap|switch(?=ed|ing)|becom)[a-z]*)", re.IGNORECASE)
NEVER_A_PART = re.compile(r"non|less|free", re.IGNORECASE)  # "non-lockable", "handle-less" and "storage-free" deny all the same.
TAKES_AWAY_IN_CHINESE = re.compile("[\u6216\u975e\u514d\u6539\u6362\u63db]|\u4e0d[\u5e26\u5e36\u7528\u53ef]|\u53d6\u6d88|\u53bb\u6389|\u79fb\u9664|\u62c6\u9664|\u5220\u9664|\u522a\u9664")
LETTER_MARKS = "".join(chr(code) for code in range(0x300, 0x10000) if unicodedata.category(chr(code)).startswith("M"))  # Thai vowels, accents
# A code or a size with its decimals is one word: "P3.9", "1/2in", "3m\u00d76m".
PIECE_RE = re.compile(rf"(?P<word>[a-z]+n['\u2019]t\b|(?:[^\W_]|(?<=\d)[./](?=\d)|(?<=\w)\u00d7(?=\d)|[{LETTER_MARKS}])+)|(?P<mark>{PHRASE_MARK})", re.IGNORECASE)
ARTICLES = frozenset({"the", "an"})
JOINING = frozenset({"and", "to"})


@dataclass(frozen=True)
class Word:
    """One word as it is compared. after_mark: a comma or the like stands in front of it. glued: a hyphen or a slash does ("off-white")."""

    text: str
    after_mark: bool
    glued: bool
    takes_away: bool

    @property
    def relates(self) -> bool:
        return not self.glued and bool(RELATIONS_AND_RARER.fullmatch(self.text))

    @property
    def is_code(self) -> bool:
        """A size, a number, a code or a single letter: "3m", "2", "P3", "B"."""
        return bool(re.search(r"\d", self.text)) or len(self.text) == 1 and self.text.isascii()

    @property
    def kind(self) -> str:
        """What it is a value of, "" for a word that is none: a colour, a material or a shape, a single letter, a length, or a number
        or code by its letters, so "A1" and "A2" are of one kind, and so are "3m" and "3000mm"."""
        if self.is_code:
            return "letter" if self.text.isalpha() else re.sub(r"[\d./]+", "9", re.sub(r"(?<=\d)(?:mm|cm|in)$", "m", self.text))
        return next((f"attribute {number}" for number, group in enumerate(CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS) if self.text in group), "")


class Wording:
    """A name or a line as its words, in order."""

    def __init__(self, value: Any):
        text = with_chinese_denials_in_english(clean_customer_quote_line_text(value).translate(PLAIN_MARKS))
        for form, one in ONE_FORM:
            text = form.sub(one, text)
        self.words: list[Word] = []
        end, after_mark = 0, False
        for piece in PIECE_RE.finditer(text):
            between, end = text[end:piece.start()], piece.end()
            if piece["mark"]:
                after_mark = True
                continue
            said, glued, holds_on = piece["word"], between in {"-", "/"}, bool(re.match(r"[-/]\w", text[end:]))
            if said.casefold() in ARTICLES or said == "a" and re.match(r"\s+[^\W\d]{2}", text[end:]):
                continue
            # "2 no." and "No.3" count.
            counts = said.casefold() == "no" and (re.match(r"\.\s*\d", text[end:]) or text[end:end + 1] == "." and re.search(r"\d\s*$", text[:piece.start()]))
            takes_away = not counts and bool(TAKES_AWAY.fullmatch(said)) and (not (glued or holds_on) or bool(NEVER_A_PART.fullmatch(said)) and not (
                holds_on and said.casefold() == "free"))
            self.words.append(Word(said.casefold() if re.search(r"\d", said) else catalog_inference_token(said), after_mark, glued,
                                   takes_away or bool(TAKES_AWAY_IN_CHINESE.search(said))))
            after_mark = False

    @cached_property
    def telling(self) -> frozenset[str]:
        words = frozenset(word.text for word in self.words if not word.relates)
        return words - CATALOG_INFERENCE_STOP_WORDS or words

    @cached_property
    def subject(self) -> frozenset[str]:
        """What it is about: the words of its first phrase that say a thing. A colour or a material does where nothing else is said."""
        things: set[str] = set()
        for word in self.words:
            if things and (word.after_mark or word.relates):
                break
            if word.text in self.telling and not word.text[0].isdecimal():
                things.add(word.text)
        return frozenset(things - ATTRIBUTES or things)

    def places_of(self, name: Wording) -> list[range]:
        """Where the name stands whole, in order and unbroken. Behind a hyphen or a slash its first word is a part of another one."""
        own, size = [word.text for word in name.words], len(name.words)
        return [range(at, at + size) for at in range(len(self.words) - size + 1)
                if own and [word.text for word in self.words[at:at + size]] == own
                and not self.words[at].glued]

    def says_apart(self, place: range) -> bool:
        """Whether the thing named there is one of its own, not what another is for, under or with: "over carpet", "for bar stool"."""
        for at in range(place.start, 0, -1):
            if self.words[at].after_mark:
                return True
            if self.words[at - 1].relates:
                return False
        return True

    def is_about(self, place: range) -> bool:
        """Whether the line is the thing named there: in front of it stand only words that say how it is, "curved bar stool"."""
        return self.says_apart(place) and not any(word.after_mark for word in self.words[1:place.start + 1]) and not any(
            word.text in JOINING for word in self.words[:place.start])

    def is_led_by_another_word(self, place: range) -> bool:
        """Whether a word that is no number, size, code or colour stands in front of it: what is done to it, or another thing beside it
        ("dismantle reception counter", "fabric matching reception counter")."""
        return any(word.text in self.telling and not word.kind for word in self.words[:place.start])

    def leaves_open(self, place: range) -> bool:
        """Whether the rest of the line takes away what is named there, names a part of it again ("counter with storage, storage void"),
        gives another size, code or colour where the name has one ("poster A1, size A0"), or carries it on."""
        rest = [*self.words[:place.start], *self.words[place.stop:]]
        name = [self.words[at] for at in place]
        values = {word.text: word.kind for word in name if word.kind}
        again = {word.text for word in name if not word.kind} & self.telling & {word.text for word in rest}
        first_phrase = next((at for at, word in enumerate(name) if at and (word.after_mark or word.relates)), len(name))
        return (
            not again.isdisjoint(word.text for word in name[first_phrase:])
            or any(word.takes_away or word.kind in values.values() and word.text not in values for word in rest)
            or self._is_another_thing(place) or self._goes_on(place, -1) or self._goes_on(place, 1))

    def _is_another_thing(self, place: range) -> bool:
        """The word right behind a name carries it on, unless it says how it is: "bar stool cushion", not "bar stool white"."""
        if place.stop == len(self.words):
            return False
        word = self.words[place.stop]
        return not (word.after_mark or word.relates or word.kind or word.text in JOINING)

    def _goes_on(self, place: range, step: int) -> bool:
        """Another size, number, code or colour right beside the name's own: "3m + 6m", "1 1/2 inch", "zone 1 and 2", "A1, A2"."""
        edge, at = (place.stop - 1, place.stop) if step > 0 else (place.start, place.start - 1)
        marked = joined = False
        while 0 <= at < len(self.words):
            word = self.words[at]
            marked = marked or self.words[max(at, at - step)].after_mark
            if word.text not in JOINING:
                break
            joined, at = True, at + step
        else:
            return False
        own = self.words[edge]
        if not own.kind:  # "1 day and 2 nights"
            return joined and word.is_code and edge - 1 in place and self.words[edge - 1].is_code
        return own.kind == word.kind or own.is_code and word.is_code and not marked


@dataclass(frozen=True)
class ItemOfRevisedLine:
    """`same`: the item stays. `taken`: the one other item that fits. `alike`: staff choose from `item_ids`. `none`: no item."""

    outcome: str
    item_ids: list[str] = field(default_factory=list)


class RevisedLine:
    """One line's words before and after staff's change, against one price list."""

    def __init__(self, before: Any, after: Any, evidence: CatalogEvidence, counts_alike: Callable[[dict[str, Any]], bool],
                 names_of: Callable[[dict[str, Any]], list[str]]):
        """counts_alike: whether a listed item has a price and is counted as this line is. names_of: an item's names as its line prints them,
        without the unit its list writes in front."""
        self.after, self.evidence, self.counts_alike, self.names_of = after, evidence, counts_alike, names_of
        self.rows = {catalog_item_identity_key(item): item for item in evidence.items if catalog_item_identity_key(item)}
        self.line, self.was = Wording(after), Wording(before)
        self.new = self.line.telling - self.was.telling

    def names(self, item: dict[str, Any]) -> list[Wording]:
        return [name for value in dict.fromkeys(self.names_of(item)) if (name := self.evidence.read(Wording, value)).words]

    def is_ruled_out(self, item: dict[str, Any]) -> bool:
        """As Confirm, a reopened quote and the Excel judge the line once it is tied to this item."""
        return catalog_line_contradicts_item(self.after, item, catalog_items=self.evidence)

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
        said = [(place, identity) for identity, row in self.rows.items() for name in self.names(row) for place in self.line.places_of(name)
                if self.line.says_apart(place)]
        # A longer name holds the shorter ones inside it.
        said = [(place, identity) for place, identity in said
                if not any(other != place and other.start <= place.start and place.stop <= other.stop for other, _identity in said)]
        # The line is the first thing it names, and names no other.
        place = min((place for place, _identity in said), key=lambda place: place.start, default=None)
        named = list(dict.fromkeys(identity for at, identity in said if at == place))
        if place and all(identity in named for _place, identity in said) and self.line.is_about(place) and not self.line.leaves_open(place) and (
                not self.says_another(place, named)):
            if own in named:
                fits = [own]
            else:
                fits = [identity for identity in named if self.counts_alike(self.rows[identity]) and self.brings_in(place)
                        and not self.line.is_led_by_another_word(place)]
            fits = self.offers(fits)
            if fits:
                return ItemOfRevisedLine((SAME if fits == [own] else TAKEN) if len(fits) == 1 else ALIKE, fits)
        # The item's own words are not all there: it comes first only where nothing else was put in their place.
        first = self.offers([own]) if item and not self.new else []
        alike = list(dict.fromkeys([*first, *self.items_alike()]))[:MOST_OFFERS]
        return ItemOfRevisedLine(ALIKE if alike else NONE, alike)

    def says_another(self, place: range, named: list[str]) -> bool:
        """Whether the line says every word of another item of this thing too, if not together: "bar stool, tall, white" where a white bar
        stool is listed."""
        here = frozenset(self.line.words[at].text for at in place)
        return any(name.telling <= self.line.telling and name.telling - here and name.subject & self.line.subject
                   for identity, row in self.rows.items() if identity not in named for name in self.names(row))

    def brings_in(self, place: range) -> bool:
        """Whether staff's change brought in some of the words there, or only took words away."""
        return not self.new or any(self.line.words[at].text in self.new for at in place)

    def items_alike(self) -> list[str]:
        """The rows of the same thing in another size, material or colour, or said in other words: at least half of the name is said, and
        with it what the line is about. The names said most of come first."""
        found = []
        for identity, row in self.rows.items():
            for name in self.names(row):
                missing = name.telling - self.line.telling
                if 2 * len(missing) <= len(name.telling) and name.subject & self.line.subject and (
                        self.counts_alike(row) and not self.is_ruled_out(row)):
                    found.append((len(missing) - len(name.telling), len(missing), identity))
        return [identity for _said, _missing, identity in sorted(found)]
