"""Draft orchestration, catalogue matching and row pricing for quotes.

Callers admit inputs and supply the draft gateway adapter. They select the
catalogue and validate pricing authority before applying any calculated price.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
import copy
from dataclasses import dataclass
import functools
from functools import cached_property
import math
import re
from typing import Any
import unicodedata

from scripts import pricing_reference_cleanup, pricing_reference_enrichment
from scripts.commercial_amounts import round_commercial_cents


@dataclass(frozen=True)
class PreparedDraftMedia:
    single_send: list[dict[str, Any]]
    batches: list[list[tuple[str, dict[str, Any]]]]


class QuoteDraftRunner:
    """Sequence admitted media through the existing draft gateway adapter."""

    def __init__(self, gateway):
        self.gateway = gateway

    def run(self, prepared: PreparedDraftMedia) -> dict[str, Any]:
        if prepared.single_send:
            budget = self.gateway.new_budget(0)
            budget.next_stage(synthesis=True)
            try:
                data, fingerprint = self.gateway.send_single(prepared.single_send, budget)
                # Normalisation may re-ask once for missing sizes, so usage is recorded after it.
                return self.gateway.normalize_single(data, fingerprint, prepared.single_send, budget)
            finally:
                if budget.by_model:
                    self.gateway.record_usage(budget)

        budget = self.gateway.new_budget(len(prepared.batches))
        plan = self.gateway.prepare_batches(prepared.batches)
        try:
            observations = self.gateway.observe_batches(prepared, plan, budget)
            return self.gateway.synthesize(plan, observations, budget)
        finally:
            self.gateway.record_usage(budget)


def remembers_short_text(clean: Callable[..., str]) -> Callable[..., str]:
    """Remember a pure text function's last answers. The lines of a long quote are compared with one another, so the same
    few texts are asked for once a pair of lines (#445). Only short plain strings and None are kept: a number equals another
    type's, and long text would fill the memory."""
    remembered = functools.lru_cache(maxsize=16384)(clean)

    @functools.wraps(clean)
    def answer(value: Any = "", *args: Any) -> str:
        if value is None or type(value) is str and len(value) <= 512:
            return remembered(value, *args)
        return clean(value, *args)
    return answer


@remembers_short_text
def clean_text(value: Any) -> str:
    return unicodedata.normalize("NFC", re.sub(r"\s+", " ", str(value or "")).strip())


def parse_float_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        number = float(str(value).replace(",", "").replace("%", "").strip())
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def row_basis_amount(quantity: float, unit_price: float, saved: float | None = None) -> float | None:
    """Multiply the admitted quantity and unit price, then round the line; `saved` is the amount the quote holds for it."""
    return round_commercial_cents(quantity, unit_price, saved)


def quote_commercial_historical_effective_unit_price(
    row: dict[str, Any],
    *,
    quantity: float | None = None,
) -> float | None:
    override = parse_float_or_none(row.get("unit_price_override"))
    if override is not None:
        return override
    effective = parse_float_or_none(row.get("effective_unit_price"))
    if effective is not None:
        return effective
    basis_amount = parse_float_or_none(row.get("pricing_basis_amount"))
    resolved_quantity = quantity if quantity is not None else parse_float_or_none(row.get("quantity"))
    if basis_amount is not None and resolved_quantity is not None and resolved_quantity > 0:
        return round(basis_amount / resolved_quantity, 6)
    return None


CATALOG_TEXT_COMPARISON_TOKEN_ALIASES = pricing_reference_cleanup.import_word_replacements()


def comparable_catalog_description_key(value: Any) -> str:
    tokens = re.findall(r"[a-z0-9]+", clean_customer_quote_line_text(value).casefold())
    return " ".join(
        CATALOG_TEXT_COMPARISON_TOKEN_ALIASES.get(token, token)
        for token in tokens
        if token not in {"inch", "inches"}
    )


def without_leading_unit(name: str) -> str:
    """A name in small letters, without the unit it starts with."""
    return re.sub(r"^(?:m2|sqm|m length|m run|m|nos|no|lot|sets?)\s+", "", name).strip()


def comparable_catalog_description_key_without_leading_unit(value: Any) -> str:
    return without_leading_unit(comparable_catalog_description_key(value))


def other_script_words(value: Any) -> str:
    """The letters and digits of a text that comparable_catalog_description_key leaves out: those of any other script."""
    return "".join(char for char in str(value or "").casefold() if not char.isascii() and (char.isalpha() or char.isdecimal()))


def bracketed_catalog_reference_parts(value: Any) -> tuple[str, str] | None:
    text = clean_customer_quote_line_text(value)
    match = re.match(r"^\[\s*(?P<reference>.+?)\s*\](?:\s*-\s*(?P<detail>.*))?$", text)
    if not match:
        return None
    reference = clean_customer_quote_line_text(match.group("reference"))
    detail = clean_customer_quote_line_text(match.group("detail") or "")
    return (reference, detail) if reference else None


def catalog_reference_values(item: dict[str, Any]) -> list[str]:
    return [
        clean_text(value)
        for value in (
            item.get("pricing_reference_description"),
            item.get("catalog_description"),
            item.get("description"),
        )
        if clean_text(value)
    ]


def bracketed_reference_matches_catalog_item(value: Any, item: dict[str, Any]) -> bool:
    bracketed = bracketed_catalog_reference_parts(value)
    if not bracketed:
        return False
    reference, _detail = bracketed
    reference_key = comparable_catalog_description_key_without_leading_unit(reference)
    return bool(reference_key) and any(
        comparable_catalog_description_key_without_leading_unit(candidate) == reference_key
        for candidate in catalog_reference_values(item)
    )


# Words that say a thing is not there.
DENIALS = "no|not|never|nowhere|without|neither|nor|except|excluding|excluded|removed|omitted|deleted|absent"
SPATIAL_RELATIONS = r"in front of|next to|at|around|near|beside|behind"
# These can also join two parts of one thing ("print on board"), so they only ever keep an item, never refuse one.
PLACE_RELATIONS = rf"{SPATIAL_RELATIONS}|over|above|on"
# The common prepositions of English, which say how what follows stands to what comes before: words of the language, never of a trade
# or a thing. They tell no two names apart.
RELATIONS = re.compile(
    rf"\b(?:{PLACE_RELATIONS}|of|for|to|from|with|without|in|into|inside|onto|under|below|between|along|across|against|by|per|through)\b", re.IGNORECASE)
# These too, but a name may be told apart or described by one ("Labour after office hours", "LED outside wall light"). So a name keeps
# them, and they only ever make a line wait. Not here: "amid", "despite" and the like, which tie nothing, and "off", a part of what
# things are called ("one off").
RELATIONS_AND_RARER = re.compile(
    rf"{RELATIONS.pattern}|\b(?:towards?|within|outside|upon|atop|underneath|beneath|alongside|opposite|beyond|via|throughout|before|during|after)\b",
    re.IGNORECASE)
# What is never named as the word at fault in a line: besides these, a few more that join or compare.
ONLY_JOINS = re.compile(rf"{RELATIONS_AND_RARER.pattern}|\b(?:plus|like|than|as|off|out)\b", re.IGNORECASE)
# What a thing is where it is part of the quote, and what says that the thing named in front of it is not, or is somebody else's.
# What others do not provide ("not provided by hall"), or what comes without something ("not provided with sides"), is for the quote.
SUPPLIED = r"included|required|needed|(?:provided|supplied)(?!\s+(?:by|with)\b)"
# Behind a name, in front of what says so: "is", "to be", "will be".
BEING = r"(?:(?:is|are|(?:to|will|shall|must)\s+be)\s+)?"
PROVIDED = r"(?:(?:provided|supplied)\s+)?"
# What is left out of the quote: not there, no longer wanted, or not ours to supply.
LEFT_OUT = rf"(?:(?:will|shall)\s+)?(?:not(?:\s+(?:to\s+)?be)?|no\s+longer(?:\s+be)?)\s+(?:{SUPPLIED}|{PROVIDED}by\s+us\b)|excluded"
NOT_SUPPLIED = rf"{BEING}(?:(?P<left_out>{LEFT_OUT})|{PROVIDED}by\s+others)"
# The other sides of any quote: a thing they bring, or that is their own, is not ours to supply (#446 row 90). Apart from NOT_SUPPLIED, which
# Re reads wherever it stands in a line: "artwork by client" takes nothing away from a banner.
OTHER_SIDE = r"(?:client|customer|organi[sz]er|exhibitor|venue|hall)"
THEIR_OWN = rf"(?:{OTHER_SIDE}(?:['\u2019]s|s['\u2019])|their)\s+own"
FROM_ANOTHER_SIDE = rf"{BEING}(?:{PROVIDED}by\s+(?P<side>(?:the\s+)?{OTHER_SIDE}s?)|(?:the\s+)?{THEIR_OWN})"
# A mark between two phrases: a stop or a dash on its own.
PHRASE_MARK = r"[,;:!?()\[\]]|\.(?:\s|$)|\s[-\u2013\u2014]\s"
# Where a phrase ends: at such a mark, a long dash, a sign that joins two things, a relation word or the end of the wording.
PHRASE_END = rf"(?=\s*(?:$|[/&+\u2014\u2015]|{PHRASE_MARK})|\s+{RELATIONS.pattern})"
# Where a phrase turns to what is not there, or to what comes with the thing it names.
NOT_THERE_OR_WITH = re.compile(rf"\b(?:{DENIALS}|including|incl)\b|\b[a-z]+n['\u2019]t\b|\b(?:c/w\b|w/)", re.IGNORECASE)
# Right behind an item's name or what the item is like, what says that it has, includes or leaves out the thing named next.
HAS_OR_LACKS = re.compile(r"\b(?:has|have|inc|includes?|excl|excludes?)\b|\+", re.IGNORECASE)
# What says how large a thing is or how many there are, not what it is.
SIZE_COUNT_OR_ONLY = re.compile(r"(?<!\w)(?:x\s*)?\d|\bonly\b", re.IGNORECASE)
# A number with its unit and the side it measures ("3m", "40 cm", "1m wide", "55 inch", "6'"), or a code that holds one ("P2.5", "x2").
LENGTH_UNIT = r"(?:[mc]?m|(?:milli|centi)?met(?:re|er)s?|inch(?:es)?|in|ft|feet|foot)(?![a-z])"
OF_A_LENGTH = rf"(?:(?:\s*|-){LENGTH_UNIT}|\s*(?:''|[\"'\u2019\u2032\u201d\u2033]))"
NUMBER_UNIT_AND_SIDE = re.compile(
    rf"(?<!\w)(?:[a-z]+-?|\u00d7)?\d[\w.]*(?:(?:\s+|-){LENGTH_UNIT}|\s*(?:''|[\"'\u2019\u2032\u201d\u2033]))?"
    r"(?:\s+(?:wide|high|tall|deep|long|thick))?(?!\w)", re.IGNORECASE)
# A size that is never how many there are: the sides of a thing ("500 x 500", "3m x 1m"; "10x 600mm" is ten of them) or a length with its
# unit. "2 in white" is two of them.
SIDES_OR_LENGTH = re.compile(
    rf"(?<![\w.])(?!\d[\d.]*\s+in\s+(?!(?:wide|high|tall|deep|long|thick)\b)[a-z])\d[\d.]*(?:{OF_A_LENGTH}?(?:(?P<gap>\s*)[x\u00d7](?P=gap)\d[\d.]*{OF_A_LENGTH}?)+|{OF_A_LENGTH})(?!\w)", re.IGNORECASE)
# How many there are: a number with what it counts, or beside an "x".
HOW_MANY = re.compile(r"(?<![\w.])(?:[x\u00d7]\s*\d[\d.]*|\d[\d.,]*(?:\s*(?:nos?|pcs?|pieces?|units?|sets?|lots?|sqm)|\s*[x\u00d7]))(?!\w)", re.IGNORECASE)
# The common Chinese words for "no" and "not included", which stand in front of a thing or behind it.
CHINESE_DENIAL = "\u4e0d\u9700\u8981|\u4e0d\u8981|\u4e0d\u5305\u62ec|\u4e0d\u542b|\u6ca1\u6709|\u6c92\u6709|\u65e0|\u7121|\u4e0d\u518d\u9700\u8981|\u4e0d\u5305\u542b"
# The other sides and "others" in Chinese, not where the thing is for them, and that they bring or provide it, or that it is theirs.
CHINESE_FROM_ANOTHER_SIDE = (
    "(?<![\u4e3a\u70ba\u7ed9\u7d66\u5411\u66ff])\u7531?"
    "(?:\u5ba2\u6237|\u5ba2\u6236|\u5ba2\u4eba|\u7532\u65b9|\u4e3b\u529e\u65b9|\u4e3b\u8fa6\u65b9|\u4e3b\u529e\u5355\u4f4d|\u4e3b\u8fa6\u55ae\u4f4d|\u5c55\u9986|\u5c55\u9928"
    "|\u573a\u9986|\u5834\u9928|\u53c2\u5c55\u5546|\u53c3\u5c55\u5546|\u4ed6\u4eba|\u5176\u4ed6\u4eba|\u4ed6\u65b9|\u7b2c\u4e09\u65b9)\u65b9?(?:\u81ea\u884c)?"
    "(?:\u81ea\u5907|\u81ea\u5099|\u81ea\u5e26|\u81ea\u5e36|\u63d0\u4f9b|\u4f9b\u5e94|\u4f9b\u61c9|\u81ea\u6709|\u81ea\u5df1(?=\u7684))\u7684?")
ITS_NAME = "\ufffc"  # The sign that stands for an item's whole name while a line is read.
# The marks of a Chinese keyboard, each as the plain one that the rules about phrases read.
PLAIN_MARKS = str.maketrans({
    "\uff0c": ", ", "\u3001": ", ", "\uff1b": "; ", "\uff1a": ": ", "\u3002": ". ", "\uff01": "! ", "\uff1f": "? ", "\uff08": " (", "\uff09": ") ",
    "\u3010": " [", "\u3011": "] ", "\uff3b": " [", "\uff3d": "] ", "\ufe63": "-", "\uff0d": "-"})
# The brackets that only the question whether the item itself is there reads: in any other place they may part its name (#446 row 90).
OTHER_BRACKETS = str.maketrans({**dict.fromkeys("{\uff5b\u3014\u300c\u300e\u300a\u3008\u00ab", " ("), **dict.fromkeys("}\uff5d\u3015\u300d\u300f\u300b\u3009\u00bb", ") ")})
# What rules out or joins in a wording.
NEGATION_OR_COORDINATION = re.compile(
    rf"\b(?:{DENIALS}|and|or|only)\b|\b[a-z]+n['\u2019]t\b",
    re.IGNORECASE,
)


def catalog_spatial_context_parts(value: Any) -> tuple[str, str] | None:
    """Split only a single, unambiguous spatial relation in independent wording.

    This recognises grammar, not catalogue objects. Negation, coordination and
    punctuation leave the existing conservative family checks in charge.
    """
    return _parts_around_one_relation(value, SPATIAL_RELATIONS)


def catalog_place_parts(value: Any) -> tuple[str, str] | None:
    """As `catalog_spatial_context_parts`, with every word of `PLACE_RELATIONS`: what stands there, and where."""
    return _parts_around_one_relation(value, PLACE_RELATIONS)


def _parts_around_one_relation(value: Any, words: str) -> tuple[str, str] | None:
    text = clean_customer_quote_line_text(value)
    scope_text = re.sub(r"^(?:sqm|m|nos?|pcs?|lot|sets?)\.\s+", "", text, flags=re.IGNORECASE)
    # A single final full stop ends this phrase; ellipses and sentence breaks do not.
    scope_text = re.sub(r"(?<!\.)\.$", "", scope_text)
    if re.search(r"\.(?:\s|$)|\s[-\u2013\u2014]\s", scope_text):
        return None
    if NEGATION_OR_COORDINATION.search(text) or re.search(r"[,;:!?()\[\]/&+]", text):
        return None
    relations = list(re.finditer(rf"\b(?:{words})\b", text, re.IGNORECASE))
    if len(relations) != 1:
        return None
    relation = relations[0]
    primary, context = text[:relation.start()].strip(), text[relation.end():].strip()
    return (primary, context) if primary and context else None


def safe_section_id(value: Any, fallback: str = "section") -> str:
    text = clean_text(value).lower()
    if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", text):
        return text
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return slug or fallback


def safe_catalog_item_id(value: Any, fallback: str = "item") -> str:
    text = clean_text(value).lower()
    candidate = safe_section_id(text, "")
    return candidate or safe_section_id(fallback, "item")


def clean_basis_section_title(value: Any) -> str:
    text = clean_text(value).replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"\s*-\s*quote\s+basis\s+to\s+confirm\s*$", "", text, flags=re.IGNORECASE).strip()


def normalize_catalog_section(value: Any) -> str:
    text = clean_basis_section_title(value)
    return text or "General"


# Words that say where a line's text came from. A colon left over in front of a number goes with them ("visible in image: 3");
# any other colon is the line's own, as in a time or a scale (app.js `cleanCustomerQuoteLineText`, tests/fixtures/line-texts.json).
PROVENANCE_PHRASES: tuple[re.Pattern[str], ...] = tuple(re.compile(rf"{phrase}(?::\s*(?=[0-9]))?", re.IGNORECASE) for phrase in (
    r"\s+taken\s+from\s+quotation\s+title\s*:?\s*",
    r"\s+from\s+quotation\s+title\s*:?\s*",
    r"\s+visible\s+in\s+image(?:s)?\s*(?:at\s+)?",
    r"\s+as\s+seen\s+in\s+render\s*",
    r"\s+as\s+per\s+image\s*",
    r"\s+based\s+on\s+uploaded\s+reference\s*",
    r"\s+ai\s+detected\s*:?\s*",
    r"\s+assumed\s+from\s+image\s*",
    r"\s+suggested\s+by\s+image\s*",
    r"\s+from\s+reference\s+image\s*",
    r"\s+appears\s+to\s+be\s+",
    r"\s+likely\s+",
))


@remembers_short_text
def clean_customer_quote_line_text(value: Any) -> str:
    """The line as a customer reads it, tidied until it reads the same: what one pass leaves ("12 sqm .") may be for the next."""
    text = normalize_customer_unit_text(value)
    for phrase in PROVENANCE_PHRASES:
        text = phrase.sub(" ", text)
    text = re.sub(r"\s+(:|,|\.)", r"\1", text)
    text = clean_text(re.sub(r"\s{2,}", " ", text).strip(" ;"))
    return text if text == value else clean_customer_quote_line_text(text)


def normalize_pricing_unit(value: Any) -> str:
    unit = clean_text(value)
    normalized = re.sub(r"\s+", " ", unit.lower()).strip(". ")
    if normalized in {"m2", "m\u00b2", "m^2", "sq m", "sq.m", "sq.m.", "square metre", "square meter", "square metres", "square meters"}:
        return "sqm"
    if normalized in {"m run", "m. run"}:
        return "m run"
    if normalized in {"m length", "m. length"}:
        return "m length"
    if normalized in {"nos", "no", "pc", "pcs", "piece", "pieces", "unit", "units"}:
        return "nos"
    if normalized in {"lot", "lots"}:
        return "lot"
    if normalized in {"set", "sets"}:
        return "sets"
    return unit


def normalize_customer_unit_text(value: Any) -> str:
    text = clean_text(value)
    text = re.sub(r"(?i)(?<![A-Za-z0-9])m\s*(?:2|\^2)(?![A-Za-z0-9])", "sqm", text)
    text = re.sub(r"(?i)(?<![A-Za-z0-9])sq\.?\s*m\.?(?![A-Za-z0-9])", "sqm", text)
    return clean_text(text)


def parse_pricing_number(value: Any) -> float | None:
    try:
        number = float(str(value or "").replace(",", "").strip())
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def pricing_reference_order_number(value: Any) -> int | None:
    number = parse_pricing_number(value)
    if number is None or number <= 0:
        return None
    return int(number)


def catalogue_order_number(value: Any) -> int | None:
    """Preserve exact catalogue orders and the historical input coercions."""
    if type(value) is int:
        return value if value > 0 else None
    if isinstance(value, str):
        digits = value.replace(",", "").strip()
        if digits.isascii() and digits.isdigit():
            try:
                return int(digits) or None
            except ValueError:
                return None
    return pricing_reference_order_number(value)


def pricing_reference_sale_unit_price(item: dict[str, Any]) -> float | None:
    explicit = parse_pricing_number(item.get("sale_unit_price"))
    if explicit is not None and explicit >= 0:
        return round_commercial_cents(explicit)
    cost = parse_pricing_number(item.get("internal_cost") or item.get("cost"))
    markup = parse_pricing_number(item.get("markup_multiplier") or item.get("markup"))
    if cost is None or cost <= 0 or markup is None or markup <= 0:
        return None
    return round_commercial_cents(cost, markup)


def infer_unit_prefix(description: Any) -> str:
    text = clean_text(description)
    match = re.match(r"(?i)^(m\.?\s*run|m\.?\s*length|m2|sqm|nos?\.?|no\.?|lot\.?|sets?|m\.?)(?=\s|[.;:/,(]|$)", text)
    if not match:
        return ""
    unit = re.sub(r"\s+", " ", match.group(1).lower().replace(".", " ")).strip()
    if unit == "m2":
        return "sqm"
    if unit in {"no", "nos"}:
        return "nos"
    if unit in {"set", "sets"}:
        return "set"
    return unit


CATALOG_INFERENCE_STOP_WORDS = {
    "and",
    "area",
    "areas",
    "booth",
    "component",
    "components",
    "custom",
    "detail",
    "details",
    "finish",
    "finished",
    "for",
    "from",
    "full",
    "hd",
    "height",
    "integrated",
    "lot",
    "mounted",
    "on",
    "or",
    "nos",
    "per",
    "proposal",
    "speaker",
    "sqm",
    "the",
    "use",
    "with",
    "wooden",
}


CATALOG_INFERENCE_TOKEN_ALIASES = {
    "aluminium": "aluminum",
    "grey": "gray",
    "laminate": "laminated",
    "m2": "sqm",
    "printed": "print",
    "printing": "print",
    "prints": "print",
    "timber": "wood",
    "wooden": "wood",
    **pricing_reference_cleanup.import_word_replacements(),
}


MATERIALS = {"acrylic", "aluminum", "chrome", "fabric", "foam", "glass", "laminate", "laminated", "leather", "metal", "timber", "vinyl", "wood", "wooden"}
COLOURS = {"black", "blue", "brown", "cyan", "dark", "gray", "green", "grey", "navy", "orange", "pink", "purple", "red", "teal", "white", "yellow"}
SHAPES = {"circular", "curved", "rectangular", "round", "square"}
CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS = (MATERIALS, COLOURS, SHAPES)


def catalog_inference_token(value: str) -> str:
    token = CATALOG_INFERENCE_TOKEN_ALIASES.get(value.lower(), value.lower())
    if token.endswith("ies") and len(token) > 4:
        token = f"{token[:-3]}y"
    elif token.endswith("s") and len(token) > 3 and not token.endswith("ss"):
        token = token[:-1]
    return CATALOG_INFERENCE_TOKEN_ALIASES.get(token, token)


def catalog_inference_tokens(value: Any) -> set[str]:
    tokens: set[str] = set()
    for raw_token in re.findall(r"[a-z0-9]+", clean_text(value).lower()):
        token = catalog_inference_token(raw_token)
        if (len(token) <= 2 and not token.isdigit() and token != "tv") or token in CATALOG_INFERENCE_STOP_WORDS:
            continue
        tokens.add(token)
    return tokens


def catalog_item_object_families(item: dict[str, Any]) -> set[str]:
    return {
        clean_text(value).lower()
        for value in (item.get("object_families") if isinstance(item.get("object_families"), list) else [])
        if clean_text(value)
    }


def catalog_item_alias_values(item: dict[str, Any]) -> list[str]:
    aliases = item.get("aliases") if isinstance(item.get("aliases"), list) else []
    section_values = [
        clean_text(item.get("reference_section") or item.get("section")).lower(),
        clean_text(item.get("section")).lower(),
    ]
    values: list[str] = []
    for alias in aliases:
        text = clean_text(alias)
        lowered = text.lower()
        if not text:
            continue
        if any(section and lowered.startswith(section) for section in section_values):
            continue
        values.append(text)
    return values


def catalog_attribute_conflicts(line_tokens: set[str], item_tokens: set[str]) -> bool:
    for group in CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS:
        line_attributes = line_tokens & group
        item_attributes = item_tokens & group
        if line_attributes and item_attributes and not (line_attributes & item_attributes):
            return True
    return False


def catalog_item_identity_key(item: dict[str, Any] | None) -> str:
    return clean_text(item.get("id")) if isinstance(item, dict) else ""


def catalog_family_tokens(value: Any) -> set[str]:
    tokens = catalog_inference_tokens(value)
    normalized_unit = normalize_pricing_unit(infer_unit_prefix(value))
    if normalized_unit:
        tokens.difference_update(catalog_inference_tokens(normalized_unit))
    return tokens


def catalog_family_token_sequence(value: Any) -> tuple[str, ...]:
    normalized = comparable_catalog_description_key_without_leading_unit(value)
    sequence: list[str] = []
    for raw_token in normalized.split():
        token = catalog_inference_token(raw_token)
        if len(token) <= 2 and not token.isdigit() and token != "tv":
            continue
        sequence.append(token)
    while sequence and normalize_pricing_unit(sequence[-1]) in {"sqm", "nos", "lot", "sets"}:
        sequence.pop()
    return tuple(sequence)


class CatalogRowEvidence:
    """One catalogue row's own names, words and object families, each worked out once when first needed."""

    def __init__(self, item: dict[str, Any]):
        self.item = item

    @cached_property
    def identity(self) -> str:
        return catalog_item_identity_key(self.item)

    @cached_property
    def reference_keys(self) -> frozenset[str]:
        return frozenset(
            comparable_catalog_description_key_without_leading_unit(value)
            for value in catalog_reference_values(self.item)
        )

    @cached_property
    def reference_words(self) -> frozenset[tuple[str, ...]]:
        return frozenset(tuple(key.split()) for key in self.reference_keys) - {()}

    @cached_property
    def other_script(self) -> str:
        return other_script_words(next(iter(catalog_reference_values(self.item)), ""))

    @cached_property
    def inference_tokens(self) -> frozenset[str]:
        return frozenset(
            token
            for value in catalog_inference_values(self.item)
            for token in catalog_inference_tokens(value)
        )

    @cached_property
    def tokens_beside_its_unit(self) -> frozenset[str]:
        """Its words without the unit in front of a name in another script: "m run" and "set" say no more of such an item than "sqm" does."""
        return frozenset(
            token
            for value in catalog_inference_values(self.item)
            for token in catalog_inference_tokens(
                value if not other_script_words(value) else without_leading_unit(f"{comparable_catalog_description_key(value)} "))
        )

    @cached_property
    def families(self) -> frozenset[frozenset[str]]:
        sequences = map(catalog_family_token_sequence, catalog_item_object_families(self.item))
        return frozenset(frozenset(sequence) for sequence in sequences if sequence)


class DetailFamilyEvidence:
    """How one detail's words meet every object family of a catalogue, read once for all its rows."""

    def __init__(
        self,
        families: frozenset[frozenset[str]],
        detail_tokens: frozenset[str],
        full_detail_tokens: frozenset[str],
    ):
        self.detail_tokens = detail_tokens
        # Families the detail names in full, then the others by the words they share with it.
        self.named = {family for family in families if family <= full_detail_tokens}
        self.partly_named: dict[frozenset[str], set[frozenset[str]]] = {}
        self.partly_named_by_word: dict[tuple[frozenset[str], str], set[frozenset[str]]] = {}
        for family in families - self.named:
            shared = family & detail_tokens
            if not shared:
                continue
            self.partly_named.setdefault(shared, set()).add(family)
            for word in family:
                self.partly_named_by_word.setdefault((shared, word), set()).add(family)

    def names_other_family(self, own: frozenset[frozenset[str]], *, selected_reference_established: bool) -> bool:
        """Whether the detail points at a family that is not one of the selected row's own."""
        if not self.named <= own:
            return True
        for shared, families in self.partly_named.items():
            if any(family <= self.detail_tokens and shared <= family for family in own):
                continue
            for family in own:
                if shared <= family:
                    continue
                if shared & family:
                    related = not families <= own
                else:
                    # An established reference also relates families through words the detail left out.
                    related = selected_reference_established and any(
                        not self.partly_named_by_word.get((shared, word), set()) <= own
                        for word in family
                    )
                if related:
                    return True
        return False


class CatalogEvidence:
    """One catalogue's wording, so that judging a line against every row reads the catalogue once.

    A matching step builds it from the rows it was given and drops it when the step ends: nothing
    reaches another quote, workspace or version of a pricing reference. The rows must not change
    while it is in use.
    """

    def __init__(self, catalog_items: list[dict[str, Any]] | None = None):
        self.items = list(catalog_items or [])
        self._rows = {id(item): CatalogRowEvidence(item) for item in self.items if isinstance(item, dict)}
        self._wording: dict[tuple[Callable[[Any], Any], str], Any] = {}
        self._details: dict[tuple[frozenset[str], frozenset[str]], DetailFamilyEvidence] = {}
        self._scripts_meant: dict[tuple[str, str], str | None] = {}
        self._names_said: dict[str, dict[frozenset[str], set[str]]] = {}
        self.rows_were_named = True

    @cached_property
    def for_a_search_by_words(self) -> CatalogEvidence:
        """The same catalogue, for judging a row that only a search by a line's words brings up: neither the AI's reply nor staff
        named it. Such a row is judged without the two allowances of #446 rows 63 and 65, because one that can be picked takes
        a confirmed "Price to be discussed" off a saved quote (project_deferred_pricing)."""
        found = copy.copy(self)
        found.rows_were_named = False
        return found

    @classmethod
    def of(cls, catalog_items: list[dict[str, Any]] | CatalogEvidence | None) -> CatalogEvidence:
        return catalog_items if isinstance(catalog_items, cls) else cls(catalog_items)

    def __bool__(self) -> bool:
        return bool(self.items)

    def row(self, item: dict[str, Any]) -> CatalogRowEvidence:
        # A row from elsewhere, such as a quote line, can change between calls, so it is not kept.
        return self._rows.get(id(item)) or CatalogRowEvidence(item)

    def read(self, work: Callable[[Any], Any], value: Any) -> Any:
        """One of this module's wording functions applied to a text, once per text. Never change the answer."""
        text = str(value or "")
        key = (work, text)
        if key not in self._wording:
            self._wording[key] = work(text)
        return self._wording[key]

    @cached_property
    def _identified_rows(self) -> list[CatalogRowEvidence]:
        return [row for row in self._rows.values() if row.identity]

    @cached_property
    def _ids_by_key(self) -> dict[str, set[str]]:
        ids: dict[str, set[str]] = {}
        for row in self._identified_rows:
            for key in row.reference_keys:
                ids.setdefault(key, set()).add(row.identity)
        return ids

    @cached_property
    def _ids_by_words(self) -> dict[tuple[str, ...], set[str]]:
        ids: dict[tuple[str, ...], set[str]] = {}
        for row in self._identified_rows:
            for words in row.reference_words:
                ids.setdefault(words, set()).add(row.identity)
        return ids

    @cached_property
    def _name_lengths(self) -> set[int]:
        return {len(words) for words in self._ids_by_words}

    @cached_property
    def _families(self) -> frozenset[frozenset[str]]:
        return frozenset(family for row in self._identified_rows for family in row.families)

    @cached_property
    def _families_by_id(self) -> dict[str, set[frozenset[str]]]:
        families: dict[str, set[frozenset[str]]] = {}
        for row in self._identified_rows:
            families.setdefault(row.identity, set()).update(row.families)
        return families

    @cached_property
    def _places(self) -> dict[str, int]:
        """Where each row stands in the price list."""
        places: dict[str, int] = {}
        for place, row in enumerate(self._identified_rows):
            places.setdefault(row.identity, place)
        return places

    def in_list_order(self, ids: Iterable[str]) -> list[str]:
        return sorted(set(ids), key=lambda identity: (self._places.get(identity, len(self._places)), identity))

    @cached_property
    def _names_by_word(self) -> dict[str, set[tuple[str, str]]]:
        """Each row's names, as (id, name), by the words that tell two things apart (name_words)."""
        names: dict[str, set[tuple[str, str]]] = {}
        for row in self._identified_rows:
            for value in catalog_reference_values(row.item):
                for word in self.read(name_words, value):
                    names.setdefault(word, set()).add((row.identity, value))
        return names

    def names_with(self, every: frozenset[str], some: frozenset[str]) -> set[tuple[str, str]]:
        """The names, as (id, name), that hold every one of some words and at least one of others, found without reading each row."""
        if not every or not some:
            return set()
        found = set.intersection(*(self._names_by_word.get(word, set()) for word in every))
        return found & set().union(*(self._names_by_word.get(word, set()) for word in some)) if found else set()

    def names_said_in(self, text: str) -> dict[frozenset[str], set[str]]:
        """The words of each listed name that a text says every word of, with the ids of its rows. Looked up once per text."""
        if text not in self._names_said:
            said, names = self.read(name_words, text), {}
            for identity, value in set().union(*(self._names_by_word.get(word, set()) for word in said)):
                if (words := self.read(name_words, value)) <= said:
                    names.setdefault(words, set()).add(identity)
            self._names_said[text] = names
        return self._names_said[text]

    def ids_with_reference_key(self, key: str, selected: CatalogRowEvidence) -> set[str]:
        own = {selected.identity} if selected.identity and key in selected.reference_keys else set()
        return self._ids_by_key.get(key, set()) | own

    @cached_property
    def _ids_by_script(self) -> dict[str, dict[str, set[str]]]:
        """The rows of each key by the words of their names that no key holds: those in another script."""
        ids: dict[str, dict[str, set[str]]] = {}
        for row in self._identified_rows:
            for key in row.reference_keys:
                ids.setdefault(key, {}).setdefault(row.other_script, set()).add(row.identity)
        return ids

    def script_meant(self, key: str, text: Any) -> str | None:
        """Which rows with this key a text means, by their words in another script: those it says first, or else the rows without
        any. None where that does not tell its rows apart."""
        scripts = self._ids_by_script.get(key, {})
        if len(scripts) < 2:
            return None
        said = self.read(other_script_words, text)
        if (key, said) not in self._scripts_meant:
            named = [script for script in scripts if script and script in said]
            self._scripts_meant[key, said] = min(
                named, key=lambda script: (said.find(script), -len(script)), default="" if "" in scripts else None)
        return self._scripts_meant[key, said]

    def script_fits(self, selected: CatalogRowEvidence, text: Any) -> bool:
        """Whether a text's words in another script leave it this row."""
        return all(self.script_meant(key, text) in (None, selected.other_script) for key in selected.reference_keys)

    @cached_property
    def _ids_by_whole_script(self) -> dict[str, set[str]]:
        """The rows by all the words their names have in another script, whatever else the names hold."""
        ids: dict[str, set[str]] = {}
        for row in self._identified_rows:
            if row.other_script:
                ids.setdefault(row.other_script, set()).add(row.identity)
        return ids

    @cached_property
    def _script_lengths(self) -> set[int]:
        return {len(script) for script in self._ids_by_whole_script}

    def rows_named_in_another_script(self, item: dict[str, Any], text: Any) -> set[str]:
        """The rows whose name in another script a text says, where it does not say this row's own: "glass" in Chinese for a row
        that says "wood" in Chinese, whatever unit each name starts with (#446 row 66)."""
        own, said = self.row(item).other_script, self.read(other_script_words, text)
        if not own or not said or own in said:
            return set()
        parts = {said[start:start + length] for length in self._script_lengths for start in range(len(said) - length + 1)}
        return set().union(*(self._ids_by_whole_script.get(part, set()) for part in parts))

    def ids_of_the_same_name(self, item: dict[str, Any], text: Any = None) -> set[str]:
        """The other rows that have this one's name, whatever unit each starts with; or those that a text which names it cannot
        tell from it."""
        selected = self.row(item)
        ids: set[str] = set()
        for key in selected.reference_keys:
            if key or selected.other_script:
                rows = self._ids_by_script.get(key, {})
                meant = selected.other_script if text is None else self.script_meant(key, text)
                ids |= self._ids_by_key.get(key, set()) if meant is None else rows.get(meant, set())
        return ids - {selected.identity}

    def longest_names(
        self, words: list[str], selected: CatalogRowEvidence, *, at_start: bool,
    ) -> tuple[int, set[int], set[str]]:
        """The length, places and row IDs of the longest row names found in a wording (0 when none is)."""
        own_names = selected.reference_words if selected.identity else frozenset()
        lengths = self._name_lengths | {len(name) for name in own_names}
        for length in sorted((length for length in lengths if length <= len(words)), reverse=True):
            starts: set[int] = set()
            ids: set[str] = set()
            for start in range(1 if at_start else len(words) - length + 1):
                name = tuple(words[start:start + length])
                found = self._ids_by_words.get(name, set()) | ({selected.identity} if name in own_names else set())
                if found:
                    starts.add(start)
                    ids |= found
            if ids:
                return length, starts, ids
        return 0, set(), set()

    def own_families(self, selected: CatalogRowEvidence) -> frozenset[frozenset[str]]:
        """The object families of every row that shares the selected row's ID."""
        return selected.families | self._families_by_id.get(selected.identity, set())

    def detail_evidence(self, detail_tokens: set[str], full_detail_tokens: set[str]) -> DetailFamilyEvidence:
        key = (frozenset(detail_tokens), frozenset(full_detail_tokens))
        if key not in self._details:
            self._details[key] = DetailFamilyEvidence(self._families, *key)
        return self._details[key]


def catalog_family_evidence_tokens(
    line_text: Any,
    item: dict[str, Any],
    catalog_items: list[dict[str, Any]] | CatalogEvidence | None,
) -> tuple[set[str], bool, bool, str]:
    """Return independent row-detail tokens, selected-reference evidence, and mismatch state."""
    evidence = CatalogEvidence.of(catalog_items)
    selected = evidence.row(item)

    bracketed = evidence.read(bracketed_catalog_reference_parts, line_text)

    def named(ids: set[str]) -> bool:
        # A name that several rows have is this row's too: its id, and then the unit, tell them apart (#446).
        return bool(selected.identity) and selected.identity in ids and evidence.script_fits(selected, bracketed[0] if bracketed else line_text)

    if bracketed:
        reference, detail = bracketed
        reference_key = evidence.read(comparable_catalog_description_key_without_leading_unit, reference)
        # A name all in another script has no key: it is this row's when the script is.
        known = reference_key or selected.other_script and selected.other_script == evidence.read(other_script_words, reference)
        if known and named(evidence.ids_with_reference_key(reference_key, selected)):
            detail = without_the_name_behind_a_relation(line_text, detail, item, evidence)
            return evidence.read(catalog_family_tokens, detail), True, False, clean_text(detail)
        return set(), False, True, ""

    description_words = evidence.read(comparable_catalog_description_key_without_leading_unit, line_text).split()
    longest, _starts, matching_ids = evidence.longest_names(description_words, selected, at_start=True)
    if longest:
        if named(matching_ids):
            # A name in original unbracketed wording is independent evidence.
            # Do not erase it when it is the primary of a spatial description.
            spatial = evidence.read(catalog_spatial_context_parts, line_text)
            detail_text = clean_text(line_text) if spatial else " ".join(description_words[longest:])
            return evidence.read(catalog_family_tokens, detail_text), True, False, detail_text
        return set(), False, True, ""

    longest, matching_positions, matching_ids = evidence.longest_names(description_words, selected, at_start=False)
    if longest:
        if named(matching_ids) and len(matching_positions) == 1:
            start = next(iter(matching_positions))
            detail_words = description_words[:start] + description_words[start + longest:]
            detail_text = " ".join(detail_words)
            return evidence.read(catalog_family_tokens, detail_text), True, False, detail_text
        return set(), False, True, ""

    if "" in selected.reference_keys and not evidence.script_fits(selected, line_text):
        return set(), False, True, ""
    detail_text = evidence.read(comparable_catalog_description_key_without_leading_unit, line_text)
    return evidence.read(catalog_family_tokens, detail_text), False, False, detail_text


def catalog_detail_matches_other_catalog_object_family(
    detail_tokens: set[str],
    item: dict[str, Any],
    catalog_items: list[dict[str, Any]] | CatalogEvidence | None,
    *,
    selected_reference_established: bool = False,
    detail_text: Any = None,
) -> bool:
    evidence = CatalogEvidence.of(catalog_items)
    full_detail_tokens = (
        set(evidence.read(catalog_family_token_sequence, detail_text))
        if detail_text is not None
        else set(detail_tokens)
    )
    if not (detail_tokens or full_detail_tokens) or not evidence:
        return False

    own_families = evidence.own_families(evidence.row(item))

    spatial = evidence.read(catalog_spatial_context_parts, detail_text) if detail_text is not None else None
    if spatial:
        primary, _context = spatial
        primary_tokens = evidence.read(catalog_family_tokens, primary)
        primary_family_tokens = set(evidence.read(catalog_family_token_sequence, primary))
        if any(family <= primary_family_tokens for family in own_families):
            # A complete selected family must occur independently before the
            # relation. Apply every existing conflict rule to that primary;
            # only later contextual object evidence is then out of scope.
            return catalog_detail_matches_other_catalog_object_family(
                primary_tokens, item, evidence,
                selected_reference_established=selected_reference_established,
                detail_text=primary,
            )

    return evidence.detail_evidence(detail_tokens, full_detail_tokens).names_other_family(
        own_families, selected_reference_established=selected_reference_established,
    )


def other_object_is_only_the_place(line_text: Any, item: dict[str, Any], evidence: CatalogEvidence) -> bool:
    """Whether the other listed object in a line only says where this item stands, as in "arm light over the counter".

    The words in front of the place word have to name this item in full and, read as a line of their own, fit it. An object
    that takes words from both sides ("print on foam board") is no place: it is another item. So is one that the line names only
    in part but by this item's name and more, as "wall over 3m" does "wall over 3m high": the line means the longer item."""
    bracketed = evidence.read(bracketed_catalog_reference_parts, line_text)
    text = bracketed[1] if bracketed else line_text
    placed = evidence.read(catalog_place_parts, text)
    if not placed:
        return False
    whole, primary, place = (set(evidence.read(catalog_family_token_sequence, part)) for part in (text, *placed))
    own = evidence.own_families(evidence.row(item))
    if not any(family <= primary for family in own) or catalog_line_contradicts_item(placed[0], item, catalog_items=evidence):
        return False
    said = evidence.detail_evidence(whole, whole)
    if not all(family <= primary or family <= place for family in said.named - own):
        return False
    longer = (families - own for words, families in said.partly_named.items() if not words <= primary and any(family <= words for family in own))
    return not any(longer)


def name_words(value: Any) -> frozenset[str]:
    """The words of a wording that can tell two things apart: no unit, common relation word or filler. A size keeps its unit ("3m")."""
    text = RELATIONS.sub(" ", clean_customer_quote_line_text(value))
    return frozenset(catalog_inference_tokens(text) | set(re.findall(r"(?<![\w.])\d+(?:\.\d+)?[a-z]*", text.casefold())))


def without_sizes(words: Iterable[str]) -> frozenset[str]:
    return frozenset(word for word in words if not re.search(r"\d", word))


def without_a_quantity_in_front(value: Any) -> str:
    """A wording without the size it starts with, in a unit the app reads ("4 pcs of", "6 m run of"). Any other word there may be
    work or a part ("1 removal of", "4 legs of"), so it stays."""
    text = clean_customer_quote_line_text(value)
    size = re.match(r"\W*\d[\d.,]*\s*(\S.*?)\s+of\b", text, re.IGNORECASE)
    counted = size and without_leading_unit(f"{normalize_pricing_unit(size[1])} of".lower()) == "of"
    return text[size.end():] if counted else text


def is_about(value: Any, relations: re.Pattern[str] = RELATIONS) -> list[frozenset[str]]:
    """What a wording is about and, after it, each thing named behind a relation word, each as its words: "Skirting for carpet tile"
    is about skirting. A quantity or a relation word in front is about nothing. A hyphenated word ("clip-on") holds no relation."""
    text = re.sub(r"(?<=\w)-(?=\w)", "", without_a_quantity_in_front(value))
    parts = [without_sizes(name_words(part)) for part in relations.split(text)]
    while parts and not parts[0]:
        parts.pop(0)
    return parts


def is_about_by_rarer_words_too(value: Any) -> list[frozenset[str]]:
    return is_about(value, RELATIONS_AND_RARER)


def subject_of(value: Any, evidence: CatalogEvidence) -> frozenset[str]:
    return next(iter(evidence.read(is_about, value)), frozenset())


def item_words(item: dict[str, Any], evidence: CatalogEvidence) -> frozenset[str]:
    return frozenset().union(*(evidence.read(name_words, name) for name in catalog_reference_values(item)))


def line_is_about_something_else(line_text: Any, item: dict[str, Any], evidence: CatalogEvidence) -> bool:
    """Whether a line names this item only behind a relation word, for a thing whose words it does not share: "Labour for removal of
    carpet tile" for "Carpet tile" (#446 row 63). A colour, material or shape is no thing and makes no two things one, but it is
    what an item is that nothing else names, such as "Laminate finish". A rarer relation word may tie two things ("Cover beneath
    bar stool") or describe one ("White outside cover for bar stool"), so either reading is enough (#446 row 76). Where a line
    has two of them, it may first tie a colour to the thing: "White outside cover beneath bar stool" is about a cover (row 83)."""
    bracketed = evidence.read(bracketed_catalog_reference_parts, line_text)
    text = bracketed[1] if bracketed else line_text
    words, attributes = item_words(item, evidence), frozenset().union(*CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS)
    own = words - attributes or words
    by_rarer_words = evidence.read(is_about_by_rarer_words_too, text)
    while by_rarer_words and not by_rarer_words[0] - attributes:
        by_rarer_words = by_rarer_words[1:]
    return any(parts and parts[0] - attributes and not parts[0] & own and any(part & own for part in parts[1:])
               for parts in (evidence.read(is_about, text), by_rarer_words))


def says_some_of(more: frozenset[str], said: frozenset[str]) -> bool:
    """Whether a line says some of the words a name has more than another. A size counts only where all of those sizes are said:
    "8m x 9m" says nothing of "8m x 12m"."""
    words = without_sizes(more)
    return bool(words & said or more - words and more - words <= said)


def in_plain_marks(value: Any) -> str:
    return clean_customer_quote_line_text(str(value or "").translate(PLAIN_MARKS))


def with_its_name_as_one_sign(line_text: Any, item: dict[str, Any]) -> str:
    """A line with this item's whole name as one sign, so that a comma, a relation word or a "no" within the name says nothing."""
    names = [in_plain_marks(name).casefold() for name in catalog_reference_values(item)]
    whole = sorted({*names, *map(without_leading_unit, names)} - {""}, key=len, reverse=True)
    return re.sub(rf"(?<!\w)(?:{'|'.join(map(re.escape, whole))})(?:e?s)?(?!\w)", ITS_NAME, in_plain_marks(line_text), flags=re.IGNORECASE)


def phrases_of(value: Any) -> list[str]:
    """A wording's phrases, as its marks part them, each up to what it says is not there or comes with the thing."""
    return [NOT_THERE_OR_WITH.split(phrase)[0] for phrase in re.split(PHRASE_MARK, in_plain_marks(value)) if phrase.strip()]


def says_the_longer_name(line_text: Any, name: str, item: dict[str, Any], evidence: CatalogEvidence) -> bool:
    """Whether a line calls its item by a longer listed name in which a relation word stands in front of the item's own words
    (#446 row 81). Such a name either describes the item or is another thing's.

    "Made to measure curtain" describes it: more stands between the relation word and the item. The line has to say that as the
    name does, in one phrase and not denied: "Curtain in grey, made to measure", not "Curtain, not made to measure".
    "Cushion for bar stool" is a thing for the item. The line means it where the thing's words end what stands behind the item's
    name: "Bar stool cushion, grey". A word that says what the item has or lacks ends that name before the thing, but only right
    behind the item or what it is like: "Bar stool has cushion", not "Bar stool cover has cushion". A size, a count or "only" behind
    the whole thing only says how the thing is ("Bar stool cushion 5cm thick"). "Bar stool, no cushion", "Bar stool, cushion
    included" and "White laminate partition wall" are about the item (rows 87 and 88)."""
    own, written = item_words(item, evidence), RELATIONS.split(name)
    parts = [name_words(part) for part in written]
    subjects = {subject_of(value, evidence) for value in catalog_reference_values(item)} - {frozenset()}
    at = next((place for place, part in enumerate(parts) if any(subject <= part for subject in subjects)), 0)
    in_front, more = frozenset().union(*parts[:at]) - own, parts[at] - own
    if not in_front:
        return False
    first_behind = next(filter(None, map(name_words, written[at].split())), frozenset())
    if not first_behind <= own:
        for phrase in phrases_of(line_text):
            said = [name_words(part) for part in RELATIONS.split(phrase)]
            if any(in_front <= frozenset().union(*said[:place]) and more <= frozenset().union(*said[place:]) for place in range(1, len(said))):
                return True

    def words_of(text: str) -> list[str]:
        return [catalog_inference_token(word) for word in re.findall(rf"[a-z0-9{ITS_NAME}]+", text.lower())]

    # A line with its item in brackets may say the same again behind them, or only what the item is like.
    bracketed = evidence.read(bracketed_catalog_reference_parts, line_text)
    said_again = bracketed and own <= evidence.read(name_words, bracketed[1])
    phrases = phrases_of(with_its_name_as_one_sign(bracketed[1] if said_again else line_text, item))
    things = {word for part in written[:at] for word in words_of(part)} - own
    likes = frozenset().union(*CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS) - things
    if not phrases:
        return False
    before, its_name, behind = RELATIONS.split(phrases[0])[0].rpartition(ITS_NAME)
    joined = [mark.start() for mark in HAS_OR_LACKS.finditer(behind)]
    likeness = behind[:joined[0]] if its_name and joined else None
    if (likeness is not None and only_says_what_a_thing_is_like(likeness) and not things <= set(words_of(before))
            # "Counter USB3 + hub" may mean the "USB3 hub for counter", and "Truss F-34 + corner" the "F-34 corner for truss".
            and not any(things.issuperset(words_of(code)) for code in re.findall(r"[a-z]+-?\d\w*", likeness.lower()))):
        return False
    sized = [mark.start() for mark in SIZE_COUNT_OR_ONLY.finditer(behind) if things <= set(words_of(behind[:mark.start()]))]
    called = ([word for word in words_of(behind[:end]) if word not in likes and not word[0].isdigit()] for end in (*joined, *sized, len(behind)))
    return any(words and words[-1] in things for words in called)


def longer_items_named_in_part(
    line_text: Any, item: dict[str, Any], evidence: CatalogEvidence, *, behind_a_relation: bool = True,
) -> list[str]:
    """The ids of the other rows a line may mean, in the price list's order: their name is about the same thing as this one's, says
    all of it and more, and the line says some of that more: "LED TV on stand" beside "LED TV" and "LED TV on mobile floor stand"
    (#446 row 65). Of many longer names only those the line says most of: "white, with door" is no "blue, with door".

    A name with a relation word in front of the thing ("Made to measure curtain") seems to be about another. It counts where the line
    says all of it and calls its item that (`says_the_longer_name`). That only ever makes a line wait: the check that refuses lines
    leaves such names out (`behind_a_relation`)."""
    own, said = item_words(item, evidence), evidence.read(name_words, line_text)
    subjects = {subject_of(name, evidence) for name in catalog_reference_values(item)}

    def same_thing(name: str) -> bool:
        return any(subject <= subject_of(name, evidence) for subject in subjects) or (
            behind_a_relation and evidence.read(name_words, name) <= said and says_the_longer_name(line_text, name, item, evidence))

    said_of = {(identity, name): len(evidence.read(name_words, name) & said) for identity, name in evidence.names_with(own, said - own)
               if same_thing(name) and says_some_of(evidence.read(name_words, name) - own, said)}
    most = max(said_of.values(), default=0)
    return evidence.in_list_order(identity for (identity, _name), count in said_of.items() if count == most)


def without_the_name_behind_a_relation(line_text: Any, detail: str, item: dict[str, Any], evidence: CatalogEvidence) -> str:
    """A bracketed line's detail without this item's name, where the line is about something else that it names the item for
    ("Supply of <name>"): that is this row's name too, so staff can pick the row (#446 row 63)."""
    if not evidence.rows_were_named or not line_is_about_something_else(line_text, item, evidence):
        return detail
    words, selected = evidence.read(comparable_catalog_description_key_without_leading_unit, detail).split(), evidence.row(item)
    longest, places, ids = evidence.longest_names(words, selected, at_start=False)
    if ids != {selected.identity}:  # A name just as long may be the listed item that the line is about.
        return detail
    start = min(places)
    return " ".join(words[:start] + words[start + longest:])


def denies_something(detail: Any) -> bool:
    return bool(re.search(rf"\b(?:{DENIALS})\b|\b[a-z]+n['\u2019]t\b", clean_text(detail), re.IGNORECASE)) or line_has_exclusion_scope(detail)


def names_this_longer_item_in_part(detail: Any, item: dict[str, Any], evidence: CatalogEvidence) -> bool:
    """Whether a detail says part of this item's name, and more of it than the shorter listed names it says: "LED TV on stand" for
    "LED TV on mobile floor stand" beside "LED TV" (#446 row 65). A line that names any other listed item is not that ("Counter-height
    stool with Counter unit"), nor is a denial."""
    if denies_something(detail):
        return False
    said, listed = evidence.read(name_words, detail), evidence.names_said_in(clean_text(detail))

    def said_in_part(name: frozenset[str]) -> bool:
        shorter = [part for part in listed if part < name]
        return bool(shorter) and all(part <= name for part in listed) and all(says_some_of(name - part, said) for part in shorter)

    return any(said_in_part(evidence.read(name_words, value)) for value in catalog_reference_values(item))


def names_this_item_and_a_longer_one(line_text: Any, item: dict[str, Any], evidence: CatalogEvidence) -> bool:
    """The same line, once it has the shorter item's name in brackets: its detail says all of this item's name and some of a longer
    one's, is about this item and names no other listed one (#446 row 77)."""
    _reference, detail = evidence.read(bracketed_catalog_reference_parts, line_text) or ("", "")
    said, listed = evidence.read(name_words, detail), evidence.names_said_in(clean_text(detail))
    names = [evidence.read(name_words, value) for value in catalog_reference_values(item)]
    return (any(name <= said and all(other <= name or name <= other for other in listed) for name in names)
            and not denies_something(detail) and not line_is_about_something_else(detail, item, evidence)
            and bool(longer_items_named_in_part(detail, item, evidence, behind_a_relation=False)))


def shorter_items_named(detail: Any, item: dict[str, Any], evidence: CatalogEvidence) -> set[str]:
    """The ids of the rows whose name is part of this one's and said in full, of several such names the longest."""
    own = item_words(item, evidence)
    shorter = {words: ids for words, ids in evidence.names_said_in(clean_text(detail)).items() if words < own}
    return set().union(*(ids for words, ids in shorter.items() if not any(words < other for other in shorter)))


def with_chinese_denials_in_english(text: str) -> str:
    """A Chinese "no" in front of a thing as "no", and one that ends a phrase as "not included"."""
    return re.sub(CHINESE_DENIAL, " not included ", re.sub(rf"(?:{CHINESE_DENIAL})(?=\s*[\w{ITS_NAME}])", " no ", text))


def with_chinese_supply_in_english(text: str) -> str:
    """What another side provides in Chinese: in front of a thing as "their own", and behind it as "by others"."""
    in_front = rf"(?:{CHINESE_FROM_ANOTHER_SIDE})(?=\s*(?!\u7684)[\w{ITS_NAME}])"  # Not before the particle that ends such a phrase.
    return re.sub(CHINESE_FROM_ANOTHER_SIDE, " by others ", re.sub(in_front, " their own ", text))


def only_says_what_a_thing_is_like(value: str) -> bool:
    """Whether a wording holds only colours, shapes, sizes and counts. A material may be work of its own ("laminate by others")."""
    likes = {"x", "is", "are", *COLOURS, *SHAPES}
    return all(word in likes or without_leading_unit(f"{normalize_pricing_unit(word)} x".lower()) == "x"
               for word in NUMBER_UNIT_AND_SIDE.sub(" ", value).casefold().split())


def without_sizes_and_counts(value: str) -> str:
    return HOW_MANY.sub(" ", SIDES_OR_LENGTH.sub(" ", value))


def names_only_a_size_or_a_count(value: str) -> bool:
    """Whether a phrase names nothing: "3m x 3m", "3m wide", "2 nos", "x2" or "". A colour or a code ("USB3") may be that of a part."""
    sizes = HOW_MANY.sub(" ", value)
    return not (re.search(r"(?<!\w)[a-z]+-?\d", sizes, re.IGNORECASE) or set(NUMBER_UNIT_AND_SIDE.sub(" ", sizes).casefold().split()) - {"x", "\u00d7"})


def denies_its_own_item(line_text: Any, item: dict[str, Any], evidence: CatalogEvidence) -> bool:
    """Whether a line says that this item itself is not there: "Not a gazebo", "No gazebo" or "Gazebo not included" for "Gazebo"
    (#446 row 71). What is denied has to be the thing the item is, in no words but the item's own, so "no sides", "not white" and
    "no gazebo weights" deny nothing of it. In "2 no gazebo" the "no" counts.

    A denial behind the name is the item's where it stands in the name's phrase or in one of its own, with only what the item is
    like between them: "Gazebo, white, by others", not "Gazebo, sides by others" (row 85). A phrase of its own may also hold a size or a
    count: "Gazebo (3m x 3m by client)". It may not hold a colour, which can be that of a part: "Gazebo, white by client" (row 96).
    What the item is like may also stand behind it: "Gazebo by client 3m x 3m" (row 90). A colon behind it gives the reason
    ("Gazebo not included: client brings own"), but where a mark parts it from the name it opens a list of what else is left out
    ("Gazebo (not included: sides)", row 89)."""
    as_written = with_its_name_as_one_sign(line_text, item).translate(OTHER_BRACKETS)  # After the name, which may have such marks.
    in_english = with_its_name_as_one_sign(with_chinese_denials_in_english(with_chinese_supply_in_english(as_written)), item)
    # Each is read on its own: a line may say the same in both languages.
    return any(says_it_is_not_there(text, item, evidence) for text in dict.fromkeys((as_written, in_english)))


def says_it_is_not_there(text: str, item: dict[str, Any], evidence: CatalogEvidence) -> bool:
    """`denies_its_own_item` for a line that has the item's whole name as one sign."""
    names = [name.casefold() for name in catalog_reference_values(item)]

    def every_word(value: str) -> list[str]:
        return [catalog_inference_token(word) for word in re.findall(r"\w+", value.casefold())]

    own, subject = set(every_word(" ".join(names))), frozenset().union(*(subject_of(name, evidence) for name in names))
    for denied in re.finditer(
            rf"\b(?!(?<=\d )no\b)(?:{DENIALS}|[a-z]+n['\u2019]t)\s+(?:(?:an?|the|any)\s+)?(\S.*?)(?:\s+(?:{SUPPLIED}))?{PHRASE_END}", text, re.IGNORECASE):
        words, said_in_a_name = set(every_word(denied[1])), any(" ".join(every_word(denied[0])) in " ".join(every_word(name)) for name in names)
        if words <= own and (ITS_NAME in denied[1] or words & subject and not said_in_a_name):  # "No smoking" for "No smoking sign".
            return True
    for owned in re.finditer(rf"\b{THEIR_OWN}\b", text, re.IGNORECASE):  # In front: "Client's own <item>".
        between, its_name, _behind = text[owned.end():].partition(ITS_NAME)
        if its_name and only_says_what_a_thing_is_like(between):
            return True
    for denied in re.finditer(rf"\b(?:{NOT_SUPPLIED}|{FROM_ANOTHER_SIDE})(?:{PHRASE_END}|(?=(?P<like>\s+[^,;:!?()\[\]]+?){PHRASE_END}))", text, re.IGNORECASE):
        if denied["like"] and not (only_says_what_a_thing_is_like(denied["like"])
                                   # "By hall 5" is a place: a number that is no size or count is part of its name.
                                   and not (denied["side"] and re.search(r"\d", without_sizes_and_counts(denied["like"])))):
            continue
        before, its_name, between = text[:denied.start()].rpartition(ITS_NAME)
        *parted, last = re.split(r"[,:;()\[\]\-\u2013\u2014]", between)
        if (its_name and not RELATIONS.search(re.split(PHRASE_MARK, before)[-1])  # "Cover for gazebo not included".
                and only_says_what_a_thing_is_like(" ".join([*parted, last])) and not (
                    # The mark behind a name in brackets is the app's own, also once the brackets are gone: "[ <item> ] - white by others".
                    parted and not names_only_a_size_or_a_count(last) and not re.match(r"\s*(?:\]\s*|\s)-\s[^,:;()\[\]\-\u2013\u2014]*$", between))
                and not (parted and denied["left_out"] and re.match(r"\s*:\s*\S", text[max(denied.end(), denied.end("like")):]))
                # "No <item> provided by the hall": so it is for the quote.
                and not (denied["side"] and re.search(rf"\b(?:{DENIALS})\b", re.split(PHRASE_MARK, before)[-1], re.IGNORECASE))):
            return True
    return False


def only_an_allowance_keeps(line_text: Any, item: dict[str, Any], evidence: CatalogEvidence) -> bool:
    """Whether the words rule this row out but for an allowance (`rows_were_named`), which lets staff pick it and never decides."""
    return (catalog_line_contradicts_item(line_text, item, catalog_items=evidence.for_a_search_by_words)
            and not catalog_line_contradicts_item(line_text, item, catalog_items=evidence))


def items_a_line_may_mean(line_text: Any, item: dict[str, Any], catalog_items: list[dict[str, Any]] | CatalogEvidence) -> list[str]:
    """The ids of the rows staff choose from where a line's words leave open whether it is this row, this row first and the others in
    the price list's order; [] where they do not. It never rules a row out: catalog_line_contradicts_item does, and that also
    judges the lines of saved quotes, which keep their prices (#446 rows 63, 65 and 66)."""
    evidence = CatalogEvidence.of(catalog_items)
    others = set(longer_items_named_in_part(line_text, item, evidence))
    _tokens, says_its_name, _mismatch, detail = catalog_family_evidence_tokens(line_text, item, evidence)
    if not says_its_name:
        others |= evidence.rows_named_in_another_script(item, line_text)
    if not (others or line_is_about_something_else(line_text, item, evidence) or denies_its_own_item(line_text, item, evidence)
            or only_an_allowance_keeps(line_text, item, evidence)):
        return []
    return [evidence.row(item).identity, *evidence.in_list_order(others | shorter_items_named(detail, item, evidence))]


def names_several_catalog_items(line_text: Any, item: dict[str, Any], catalog_items: list[dict[str, Any]] | CatalogEvidence) -> bool:
    """Whether the words name this item and another alike, or leave open whether they mean it, so that they alone cannot choose it."""
    evidence = CatalogEvidence.of(catalog_items)
    return (bool(evidence.ids_of_the_same_name(item, line_text)) and catalog_family_evidence_tokens(line_text, item, evidence)[1]
            or bool(items_a_line_may_mean(line_text, item, evidence)))


def catalog_line_contradicts_item(
    line_text: Any,
    item: dict[str, Any],
    *,
    catalog_items: list[dict[str, Any]] | CatalogEvidence | None = None,
) -> bool:
    """Whether a line's wording rules this row out. Judge many rows with one CatalogEvidence, not a list each time."""
    evidence = CatalogEvidence.of(catalog_items)
    line_tokens, selected_reference, reference_mismatch, detail_text = catalog_family_evidence_tokens(
        line_text,
        item,
        evidence,
    )
    if reference_mismatch:
        return True
    item_tokens = evidence.row(item).inference_tokens
    spatial = evidence.read(catalog_spatial_context_parts, detail_text)
    if spatial and item_tokens and catalog_attribute_conflicts(evidence.read(catalog_family_tokens, spatial[0]), item_tokens):
        # Context attributes cannot cancel a conflicting primary-object attribute.
        return True
    if line_tokens and item_tokens and catalog_attribute_conflicts(line_tokens, item_tokens):
        return True
    if catalog_detail_matches_other_catalog_object_family(
        line_tokens,
        item,
        evidence,
        selected_reference_established=selected_reference,
        detail_text=detail_text,
    ) and not other_object_is_only_the_place(line_text, item, evidence) and not (evidence.rows_were_named and (
        names_this_longer_item_in_part(detail_text, item, evidence) or names_this_item_and_a_longer_one(line_text, item, evidence)
    )):
        return True
    item_tokens = evidence.row(item).tokens_beside_its_unit
    if selected_reference or not line_tokens or not item_tokens:
        return False
    overlap = line_tokens & item_tokens
    if len(overlap) >= 2:
        return False
    line_ratio = len(overlap) / max(len(line_tokens), 1)
    item_ratio = len(overlap) / max(min(len(item_tokens), 12), 1)
    return line_ratio < 0.2 and item_ratio < 0.2


def unresolved_detail_contradicts_selected_reference(
    detail: Any,
    line_text: Any,
    item: dict[str, Any],
    *,
    catalog_items: list[dict[str, Any]] | CatalogEvidence | None = None,
) -> bool:
    """Judge an unclaimed row's detail under the basis line's exact selected reference.

    An explicit selection is written as "[ reference ] - detail". The unclaimed source
    row's original wording is that same detail, so it keeps every family and attribute
    check but not the generic low-overlap rule an established reference already waives.
    """
    evidence = CatalogEvidence.of(catalog_items)
    bracketed = evidence.read(bracketed_catalog_reference_parts, line_text)
    if bracketed and not evidence.read(bracketed_catalog_reference_parts, detail):
        _tokens, established, mismatch, _detail = catalog_family_evidence_tokens(line_text, item, evidence)
        if established and not mismatch:
            detail_key = evidence.read(comparable_catalog_description_key_without_leading_unit, detail)
            # A reference-only label supplies identity, not a second independent
            # description whose words can contradict that same catalogue item.
            reference_only = bool(detail_key) and detail_key in evidence.row(item).reference_keys
            detail = f"[ {bracketed[0]} ]" if reference_only else f"[ {bracketed[0]} ] - {clean_text(detail)}"
    return catalog_line_contradicts_item(detail, item, catalog_items=evidence)


# A longer wording is refused without naming its words: each word asks the check again on the words around it.
CLASHING_WORDS_MAX_LINE_WORDS = 100


def wording_without_item_name(text: Any, names: list[str]) -> str:
    """A wording without brackets, less the item's whole name where it says it. As in the check, a name that is the main thing
    of a spatial description stays."""
    wording = clean_customer_quote_line_text(text)
    words = wording.split()
    said = [(key, position) for position, word in enumerate(words) for key in comparable_catalog_description_key(word).split()]
    for name in names:
        keys = comparable_catalog_description_key_without_leading_unit(name).split()
        for start in range(len(said) - len(keys) + 1 if keys else 0):
            found = said[start:start + len(keys)]
            if [key for key, _position in found] == keys:
                starts_with_it = comparable_catalog_description_key_without_leading_unit(wording).split()[:len(keys)] == keys
                if starts_with_it and catalog_spatial_context_parts(wording):
                    return wording
                of_name = {position for _key, position in found}
                return " ".join(word for position, word in enumerate(words) if position not in of_name)
    return wording


def words_that_contradict_item(
    text: Any, item: dict[str, Any], contradicts: Callable[[str], bool]
) -> list[str]:
    """The words of a refused wording that do not fit the item, in their order; [] when none can be named.

    `contradicts` is the check that refused the wording, and it alone decides. While it refuses what is left of the wording
    under the item's name, that is cut down to the fewest words it still refuses, and the last of those that can be at fault
    is named and taken out. A word of the item's own name in any form the check reads as the same cannot be, nor can one
    that only joins others: the check's own grammar, and the words of `ONLY_JOINS`, whatever the names listed hold.
    """
    names = catalog_reference_values(item)
    reference, detail = bracketed_catalog_reference_parts(text) or (names[0] if names else "", wording_without_item_name(text, names))
    words = detail.split()
    if not reference or len(words) > CLASHING_WORDS_MAX_LINE_WORDS:
        return []

    def refused(positions: set[int], *lead: str) -> bool:
        said = " ".join([*lead, *(words[position] for position in sorted(positions))])
        return contradicts(f"[ {reference} ] - {said}" if said else f"[ {reference} ]")

    if refused(set()):
        return []

    def read(wording: str) -> set[str]:
        return set(catalog_family_token_sequence(wording))

    own_words = CatalogRowEvidence(item).inference_tokens.union(*map(read, names))
    # "100 mm" is the "100mm" of a name.
    own = {position for position, word in enumerate(words) if read(word) <= own_words}
    for position in range(len(words) - 1):
        if (joined := read(words[position] + words[position + 1])) and joined <= own_words:
            own |= {position, position + 1}
    grammar = {position for pattern in (re.compile(rf"\b(?:{PLACE_RELATIONS})\b", re.IGNORECASE), NEGATION_OR_COORDINATION)
               for match in pattern.finditer(detail)
               for position in range(detail.count(" ", 0, match.start()), detail.count(" ", 0, match.end()) + 1)
               if set(re.findall(r"\w+", words[position])) <= set(re.findall(r"\w+", match.group()))}
    links = {position for position, word in enumerate(words) if ONLY_JOINS.fullmatch(word.strip(",.;:()\"'"))}
    can_be_named = {position for position, word in enumerate(words) if not read(word) <= own_words} - own - grammar - links
    # A word the check passes over unless it is a whole object by itself, as "with" or "speaker".
    passed_over = {position for position in can_be_named if catalog_inference_tokens(words[position]) <= own_words}

    def fewest_refused(positions: set[int]) -> set[int]:
        # The item's own words go last: one of them can make another word fit, as "white" does "black" in "black and white".
        fewest, before = set(positions), 0
        while len(fewest) != before:
            before = len(fewest)
            for group in (sorted(fewest - own, reverse=True), sorted(fewest & own, reverse=True)):
                # Half of them at a time, then half of that, down to one by one.
                size = len(group)
                while size:
                    for start in range(0, len(group), size):
                        part = fewest.intersection(group[start:start + size])
                        if part and refused(fewest - part):
                            fewest -= part
                    size //= 2
        return fewest

    # What the wording leaves out of the item's name, but for a colour, material or shape.
    said_words = set().union(*map(read, words), *CATALOG_DISTINGUISHING_ATTRIBUTE_GROUPS)
    rest_of_name = [word for name in names[:1] for word in comparable_catalog_description_key_without_leading_unit(name).split()
                    if not read(word) <= said_words]

    def clashes_beside(clash: set[int], own_word: int) -> bool:
        # An own word can clash too when the line says no more of the name, as "white" of "bar stool, white" does where a white
        # bar stool with backrest is listed: then the rest of the name goes before it.
        lead = rest_of_name if refused({own_word}) else []
        return refused(clash | {own_word} | grammar, *lead)

    left, named, unnamed = set(range(len(words))), set(), set()
    while refused(left):
        clash = fewest_refused(left)
        at_fault = (clash & can_be_named) - (passed_over if len(clash) > 1 else set())
        position = max(at_fault or clash)
        # It must clash beside each own word that was taken out too: that word may be what makes it fit.
        (named if at_fault and all(clashes_beside(clash, other) for other in unnamed & own) else unnamed).add(position)
        left.remove(position)
    for position in sorted(named):
        if not refused(left | {position}):
            left.add(position)
            named.remove(position)
    said: dict[str, str] = {}
    for position in sorted(named):
        word = re.sub(r"^[\s,.;:()\"']+|[\s,.;:()\"']+$", "", words[position])
        said.setdefault(word.casefold(), word)
    return list(said.values())


def explicit_catalog_keyword_has_usable_overlap(
    line_text: Any,
    item: dict[str, Any],
    *,
    catalog_items: list[dict[str, Any]] | CatalogEvidence | None = None,
) -> bool:
    evidence = CatalogEvidence.of(catalog_items)
    line_tokens, _selected_reference, reference_mismatch, _detail_text = catalog_family_evidence_tokens(
        line_text,
        item,
        evidence,
    )
    if reference_mismatch or catalog_line_contradicts_item(
        line_text,
        item,
        catalog_items=evidence,
    ):
        return False
    return bool(line_tokens & evidence.row(item).inference_tokens)


def catalog_inference_values(item: dict[str, Any]) -> list[str]:
    aliases = catalog_item_alias_values(item)
    match_terms = item.get("match_terms") if isinstance(item.get("match_terms"), list) else []
    object_families = item.get("object_families") if isinstance(item.get("object_families"), list) else []
    values = [
        item.get("description"),
        item.get("pricing_reference_description"),
        *aliases,
        *match_terms,
        *object_families,
    ]
    return [clean_text(value) for value in values if clean_text(value)]


def catalog_item_unit_hint(item: dict[str, Any] | None) -> str:
    if not isinstance(item, dict):
        return ""
    return normalize_pricing_unit(
        item.get("unit_hint")
        or infer_unit_prefix(item.get("pricing_reference_description"))
        or infer_unit_prefix(item.get("description"))
    )


def infer_catalog_item_for_line_item(raw: dict[str, Any], catalog_lookup: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    bracketed = bracketed_catalog_reference_parts(raw.get("description"))
    if bracketed:
        exact_matches = [
            item
            for item in catalog_lookup.values()
            if bracketed_reference_matches_catalog_item(raw.get("description"), item)
        ]
        if len(exact_matches) == 1:
            return exact_matches[0]

    query_text = " ".join(
        clean_text(value)
        for value in (raw.get("pricing_keyword"), raw.get("description"))
        if clean_text(value)
    )
    if re.search(r"\b(?:excluded?|excluding|not\s+included|not\s+provided|unless\s+requested|by\s+others|no\s+allowance)\b", query_text, flags=re.IGNORECASE):
        return None
    query_tokens = catalog_inference_tokens(query_text)
    if len(query_tokens) < 3:
        return None

    raw_section_key = safe_section_id(normalize_catalog_section(raw.get("section")) or raw.get("section"), "")
    raw_unit = normalize_pricing_unit(raw.get("unit"))
    unique_items: dict[str, dict[str, Any]] = {}
    for item in catalog_lookup.values():
        item_id = clean_text(item.get("id"))
        if item_id:
            unique_items[item_id] = item

    scored: list[tuple[float, str, dict[str, Any]]] = []
    for item_id, item in unique_items.items():
        item_section_key = safe_section_id(normalize_catalog_section(item.get("section")) or item.get("section"), "")
        item_unit = catalog_item_unit_hint(item)
        section_bonus = 1.5 if raw_section_key and item_section_key == raw_section_key else 0.0
        unit_bonus = 3.0 if raw_unit and item_unit == raw_unit else 0.0
        unit_penalty = -1.5 if raw_unit and item_unit and item_unit != raw_unit else 0.0
        best_score = 0.0
        for value in catalog_inference_values(item):
            value_tokens = catalog_inference_tokens(value)
            if len(value_tokens) < 2:
                continue
            overlap = query_tokens & value_tokens
            value_ratio = len(overlap) / max(len(value_tokens), 1)
            query_ratio = len(overlap) / max(min(len(query_tokens), 12), 1)
            short_context_match = bool(section_bonus and unit_bonus) and len(overlap) >= 2 and value_ratio >= 0.6
            if len(overlap) < 3 and not short_context_match:
                continue
            strong_context_match = bool(section_bonus or unit_bonus) and query_ratio >= 0.6
            if value_ratio < 0.55 and len(overlap) < 4 and not strong_context_match and not short_context_match:
                continue
            score = len(overlap) * 2.0 + value_ratio * 6.0 + query_ratio * 2.0 + section_bonus + unit_bonus + unit_penalty
            best_score = max(best_score, score)
        if best_score >= 9.0:
            scored.append((best_score, item_id, item))

    if not scored:
        return None
    scored.sort(key=lambda entry: (-entry[0], entry[1]))
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.5:
        tied_item = resolve_tied_catalog_attribute_item(query_text, [item for score, _item_id, item in scored if scored[0][0] - score < 0.5])
        if tied_item:
            return tied_item
        tied_item = resolve_tied_catalog_variant_item(query_text, [item for score, _item_id, item in scored if scored[0][0] - score < 0.5])
        if tied_item:
            return tied_item
        return None
    return scored[0][2]


def catalog_item_variant_value(item: dict[str, Any]) -> float | None:
    text = " ".join(clean_text(value) for value in (item.get("description"), item.get("pricing_reference_description")))
    match = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:\"|\u201d|inch(?:es)?\b|in\b|cm\b|mm\b|w\b|kw\b|l\b)", text, flags=re.IGNORECASE)
    if not match:
        return None
    value = parse_float_or_none(match.group(1))
    if value is None or value <= 0:
        return None
    return value


def catalog_item_variant_group_key(item: dict[str, Any]) -> tuple[str, str, tuple[str, ...]]:
    section_key = safe_section_id(normalize_catalog_section(item.get("section")) or item.get("section"), "")
    unit_key = normalize_pricing_unit(catalog_item_unit_hint(item)).lower()
    tokens = tuple(
        sorted(
            token
            for token in catalog_inference_tokens(item.get("description"))
            if not token.isdigit()
        )
    )
    return (section_key, unit_key, tokens)


def query_variant_preference(query_text: str, variant_values: list[float]) -> float | None:
    query = clean_text(query_text)
    explicit_matches = [
        parse_float_or_none(match)
        for match in re.findall(
            r"\b(\d+(?:\.\d+)?)\s*(?:\"|\u201d|inch(?:es)?\b|in\b|cm\b|mm\b|w\b|kw\b|l\b)",
            query,
            flags=re.IGNORECASE,
        )
    ]
    explicit_values = [value for value in explicit_matches if value is not None and value > 0]
    if explicit_values:
        return explicit_values[0]
    if re.search(r"\b(large|main|hero|feature|prominent|primary)\b", query, flags=re.IGNORECASE):
        return max(variant_values)
    if re.search(r"\b(small|compact|secondary|side|countertop|tabletop)\b", query, flags=re.IGNORECASE):
        return min(variant_values)
    return None


def resolve_tied_catalog_variant_item(query_text: str, items: list[dict[str, Any]]) -> dict[str, Any] | None:
    variant_groups_by_key: dict[tuple[str, str, tuple[str, ...]], list[tuple[float, dict[str, Any]]]] = {}
    for item in items:
        variant_value = catalog_item_variant_value(item)
        if variant_value is None:
            continue
        variant_groups_by_key.setdefault(catalog_item_variant_group_key(item), []).append((variant_value, item))
    variant_groups = [group for group in variant_groups_by_key.values() if len(group) >= 2]
    if len(variant_groups) != 1:
        return None
    _group_key, variants = next((key, group) for key, group in variant_groups_by_key.items() if len(group) >= 2)
    variant_values = [value for value, _item in variants]
    preferred_value = query_variant_preference(query_text, variant_values)
    if preferred_value is None:
        return None
    variants.sort(key=lambda entry: (abs(entry[0] - preferred_value), entry[0], clean_text(entry[1].get("id"))))
    return variants[0][1]


def resolve_tied_catalog_attribute_item(query_text: str, items: list[dict[str, Any]]) -> dict[str, Any] | None:
    unique_items = {clean_text(item.get("id")): item for item in items if clean_text(item.get("id"))}
    candidates = list(unique_items.values())
    if len(candidates) <= 1:
        return candidates[0] if candidates else None

    query = clean_text(query_text).lower()

    if len(candidates) <= 1:
        return candidates[0] if candidates else None

    def candidate_tokens(item: dict[str, Any]) -> set[str]:
        tokens: set[str] = set()
        for value in catalog_inference_values(item):
            tokens.update(catalog_inference_tokens(value))
        return tokens

    def candidate_specific_tokens(item: dict[str, Any]) -> set[str]:
        tokens: set[str] = set()
        aliases = catalog_item_alias_values(item)
        match_terms = item.get("match_terms") if isinstance(item.get("match_terms"), list) else []
        for value in (
            item.get("description"),
            item.get("pricing_reference_description"),
            *aliases,
            *match_terms,
        ):
            tokens.update(catalog_inference_tokens(value))
        return tokens

    def candidate_primary_tokens(item: dict[str, Any]) -> set[str]:
        tokens: set[str] = set()
        for value in (item.get("description"), item.get("pricing_reference_description")):
            tokens.update(catalog_inference_tokens(value))
        return tokens

    query_tokens = catalog_inference_tokens(query)
    literal_matches = [
        item
        for item in candidates
        if query_tokens & candidate_tokens(item)
    ]
    if len(literal_matches) == 1:
        return literal_matches[0]
    if literal_matches:
        candidates = literal_matches

    finish_preferences: list[str] = []
    if re.search(r"\blaminat(?:e|ed|ion)\b", query, flags=re.IGNORECASE):
        finish_preferences.append("laminated")
    if re.search(r"\bpaint(?:ed|ing)?\b", query, flags=re.IGNORECASE):
        finish_preferences.append("painted")
    if not finish_preferences and re.search(
        r"\b(?:black|blue|brown|cyan|dark|green|grey|gray|navy|orange|pink|purple|red|teal|white|yellow|colour|color|finish|finished)\b",
        query,
        flags=re.IGNORECASE,
    ):
        finish_preferences.append("painted")

    for finish in finish_preferences:
        finish_matches = [
            item
            for item in candidates
            if re.search(rf"\b{re.escape(finish)}\b", clean_text(item.get("description")), flags=re.IGNORECASE)
        ]
        if len(finish_matches) == 1:
            return finish_matches[0]
        if finish_matches:
            candidates = finish_matches

    if len(candidates) == 1:
        return candidates[0]

    scored_candidates: list[tuple[int, int, int, int, int, int, int, str, dict[str, Any]]] = []
    for item in candidates:
        tokens = candidate_tokens(item)
        primary_tokens = candidate_primary_tokens(item)
        specific_tokens = candidate_specific_tokens(item)
        primary_overlap_count = len(query_tokens & primary_tokens)
        primary_extra_item_token_count = len(primary_tokens - query_tokens)
        specific_overlap_count = len(query_tokens & specific_tokens)
        specific_extra_item_token_count = len(specific_tokens - query_tokens)
        overlap_count = len(query_tokens & tokens)
        extra_item_token_count = len(tokens - query_tokens)
        scored_candidates.append((
            primary_overlap_count,
            -primary_extra_item_token_count,
            specific_overlap_count,
            -specific_extra_item_token_count,
            overlap_count,
            -extra_item_token_count,
            -len(tokens),
            clean_text(item.get("id")),
            item,
        ))
    scored_candidates.sort(reverse=True)
    if scored_candidates and (len(scored_candidates) == 1 or scored_candidates[0][:7] > scored_candidates[1][:7]):
        return scored_candidates[0][8]
    return None


def legacy_pricing_catalog_id_aliases(item_id: str, item: dict[str, Any] | None = None) -> set[str]:
    canonical_id = clean_text(item_id).lower()
    aliases: set[str] = set()
    section_values: list[Any] = []
    if isinstance(item, dict):
        section_values.extend((item.get("reference_section"), item.get("section")))
    for section_value in section_values:
        section_slug = safe_section_id(normalize_catalog_section(section_value) or section_value, "")
        if section_slug and canonical_id.startswith(f"{section_slug}-"):
            suffix = canonical_id[len(section_slug) + 1 :]
            if suffix:
                aliases.add(f"{section_slug}.{suffix}")
    if "." in canonical_id:
        aliases.add(safe_catalog_item_id(canonical_id, ""))
    for alias in list(aliases | ({canonical_id} if canonical_id else set())):
        for typo, correct in pricing_reference_cleanup.import_word_replacements().items():
            if correct in alias:
                aliases.add(alias.replace(correct, typo))
            if typo in alias:
                aliases.add(alias.replace(typo, correct))
    aliases.discard(canonical_id)
    aliases.discard("")
    return aliases


def pricing_catalog_runtime_lookup(payload_json: dict[str, Any]) -> dict[str, dict[str, Any]]:
    lookup = {}
    for item in payload_json.get("items") or []:
        if not isinstance(item, dict):
            continue
        item = pricing_reference_enrichment.enrich_pricing_reference_item(dict(item))
        item_id = clean_text(item.get("id"))
        if not item_id:
            continue
        reference_section = clean_basis_section_title(item.get("reference_section") or item.get("section"))
        raw_description = clean_text(item.get("description"))
        lookup[item_id] = {
            "id": item_id,
            "section": normalize_catalog_section(item.get("section")),
            "reference_section": reference_section or normalize_catalog_section(item.get("section")),
            "category_order": catalogue_order_number(item.get("category_order")),
            "item_order": catalogue_order_number(item.get("item_order")),
            "unit_hint": clean_text(item.get("unit_hint")),
            "description": clean_customer_quote_line_text(raw_description),
            "pricing_reference_description": raw_description,
            "sale_unit_price": pricing_reference_sale_unit_price(item),
            "remarks": [
                clean_text(remark)
                for remark in (item.get("remarks") if isinstance(item.get("remarks"), list) else [])
                if clean_text(remark)
            ],
            "aliases": [
                clean_text(alias)
                for alias in (item.get("aliases") if isinstance(item.get("aliases"), list) else [])
                if clean_text(alias)
            ],
            "match_terms": [
                clean_text(term)
                for term in (item.get("match_terms") if isinstance(item.get("match_terms"), list) else [])
                if clean_text(term)
            ],
            "object_families": [
                clean_text(term)
                for term in (item.get("object_families") if isinstance(item.get("object_families"), list) else [])
                if clean_text(term)
            ],
        }
        for alias_id in legacy_pricing_catalog_id_aliases(item_id, lookup[item_id]):
            lookup.setdefault(alias_id, lookup[item_id])
    return lookup


def basis_match_words(value: Any) -> set[str]:
    words: set[str] = set()
    for word in re.findall(r"[a-z0-9]+", clean_text(value).lower()):
        if len(word) < 3:
            continue
        words.add(word)
        if word.endswith("ing") and len(word) > 5:
            words.add(word[:-3])
    return words


def basis_distinguishing_numbers(value: Any) -> set[str]:
    return set(re.findall(r"\b\d+(?:\.\d+)?\b", clean_text(value).lower()))


def item_section_values(item: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for value in (item.get("reference_section"), item.get("section"), normalize_catalog_section(item.get("section"))):
        title = clean_basis_section_title(value)
        if title and title not in values:
            values.append(title)
    return values


def section_matches_item(section: dict[str, Any], item: dict[str, Any]) -> bool:
    item_keys = set()
    for value in item_section_values(item):
        item_keys.add(safe_section_id(value, "section"))
        item_keys.add(value.lower())
    section_keys = {
        safe_section_id(section.get("id") or section.get("title"), "section"),
        clean_basis_section_title(section.get("title")).lower(),
    }
    if item_keys & section_keys:
        return True
    return False


def line_matches_catalog_description(line: dict[str, Any], description: str) -> bool:
    line_text = clean_customer_quote_line_text(line.get("text"))
    bracketed = bracketed_catalog_reference_parts(line_text)
    if bracketed:
        line_text = bracketed[0]
    description = clean_customer_quote_line_text(description)
    if not line_text or not description:
        return False
    if bracketed:
        return comparable_catalog_description_key(line_text) == comparable_catalog_description_key(description)
    if line_text.lower() == description.lower():
        return True
    line_numbers = basis_distinguishing_numbers(line_text)
    description_numbers = basis_distinguishing_numbers(description)
    if line_numbers and description_numbers and not (line_numbers & description_numbers):
        return False
    line_words = basis_match_words(line_text)
    description_words = basis_match_words(description)
    if not line_words or not description_words:
        return False
    overlap = line_words & description_words
    return len(overlap) / min(len(line_words), len(description_words), 10) >= 0.75


def catalog_match_tokens(value: Any) -> set[str]:
    stop_words = {
        "and",
        "area",
        "approval",
        "approvals",
        "custom",
        "for",
        "final",
        "from",
        "height",
        "lot",
        "meeting",
        "nos",
        "one",
        "organiser",
        "organisers",
        "organizer",
        "organizers",
        "owner",
        "owners",
        "per",
        "rental",
        "requirement",
        "requirements",
        "seat",
        "seating",
        "sqm",
        "subject",
        "the",
        "venue",
        "venues",
        "with",
    }
    tokens: set[str] = set()
    for raw_token in re.findall(r"[a-z0-9]+", clean_text(value).lower()):
        token = catalog_inference_token(raw_token)
        if len(token) <= 2 or token in stop_words:
            continue
        tokens.add(token)
        if token.endswith("s") and len(token) > 3:
            tokens.add(token[:-1])
    return tokens


def catalog_match_values(item: dict[str, Any]) -> list[str]:
    aliases = catalog_item_alias_values(item)
    match_terms = item.get("match_terms") if isinstance(item.get("match_terms"), list) else []
    object_families = item.get("object_families") if isinstance(item.get("object_families"), list) else []
    values = [
        item.get("description"),
        item.get("pricing_reference_description"),
        *aliases,
        *match_terms,
        *object_families,
    ]
    return [clean_text(value) for value in values if clean_text(value)]


def line_has_exclusion_scope(value: Any) -> bool:
    text = clean_text(value).lower()
    return bool(
        re.search(
            r"\b(?:excluded?|excluding|not\s+included|not\s+provided|unless\s+requested|by\s+others|no\s+allowance)\b",
            text,
        )
    )


def score_catalog_item_for_line(line: dict[str, Any], item: dict[str, Any], section: dict[str, Any] | None = None) -> int:
    line_text = clean_customer_quote_line_text(line.get("text"))
    if line_has_exclusion_scope(line_text):
        return 0
    line_tokens = catalog_match_tokens(line_text)
    if not line_tokens:
        return 0
    item_tokens: set[str] = set()
    phrase_bonus = 0
    best_value_ratio = 0.0
    normalized_line = clean_text(line_text).lower()
    for value in catalog_match_values(item):
        normalized_value = clean_text(value).lower()
        value_tokens = catalog_match_tokens(value)
        item_tokens.update(value_tokens)
        if value_tokens:
            value_overlap = line_tokens & value_tokens
            best_value_ratio = max(best_value_ratio, len(value_overlap) / max(len(value_tokens), 1))
        if normalized_line == normalized_value and value_tokens:
            phrase_bonus = max(phrase_bonus, 20)
        elif len(value_tokens) >= 2 and (normalized_value in normalized_line or normalized_line in normalized_value):
            phrase_bonus = max(phrase_bonus, 10)
    section_bonus = 2 if isinstance(section, dict) and section_matches_item(section, item) else 0
    overlap = line_tokens & item_tokens
    line_ratio = len(overlap) / max(len(line_tokens), 1)
    same_section_literal_match = bool(
        section_bonus
        and (len(overlap) >= 3 or (len(overlap) >= 2 and best_value_ratio >= 0.6))
    )
    if not phrase_bonus and not same_section_literal_match and line_ratio < 0.75:
        return 0
    if section_bonus and len(overlap) < 2 and not phrase_bonus:
        return 0
    return len(overlap) + phrase_bonus + section_bonus


def score_possible_catalog_item_for_line(line: dict[str, Any], item: dict[str, Any], section: dict[str, Any] | None = None) -> int:
    if not isinstance(section, dict) or not section_matches_item(section, item):
        return 0
    line_text = clean_customer_quote_line_text(line.get("text"))
    if line_has_exclusion_scope(line_text):
        return 0
    line_tokens = catalog_match_tokens(line_text)
    if not line_tokens:
        return 0
    item_tokens: set[str] = set()
    best_value_ratio = 0.0
    for value in catalog_match_values(item):
        value_tokens = catalog_match_tokens(value)
        item_tokens.update(value_tokens)
        if value_tokens:
            value_overlap = line_tokens & value_tokens
            best_value_ratio = max(best_value_ratio, len(value_overlap) / max(len(value_tokens), 1))
    overlap = line_tokens & item_tokens
    if not overlap:
        return 0
    raw_unit = normalize_pricing_unit(line.get("unit"))
    item_unit = catalog_item_unit_hint(item)
    unit_bonus = 4 if raw_unit and item_unit and raw_unit == item_unit else 0
    score = len(overlap) * 10 + round(best_value_ratio * 10) + 8 + unit_bonus
    return score if score >= 20 else 0


def best_catalog_item_for_basis_line(
    line: dict[str, Any],
    section: dict[str, Any] | None,
    catalog_items: list[dict[str, Any]],
) -> dict[str, Any] | None:
    scored = [
        (score_catalog_item_for_line(line, item, section), item)
        for item in catalog_items
    ]
    scored = [(score, item) for score, item in scored if score >= 3]
    if not scored:
        return None
    scored.sort(key=lambda entry: (-entry[0], clean_text(entry[1].get("id"))))
    top_score = scored[0][0]
    tied_items = [item for score, item in scored if score == top_score]
    if len(tied_items) > 1:
        tied_item = resolve_tied_catalog_attribute_item(clean_customer_quote_line_text(line.get("text")), tied_items)
        if tied_item:
            return tied_item
        tied_item = resolve_tied_catalog_variant_item(clean_customer_quote_line_text(line.get("text")), tied_items)
        if tied_item:
            return tied_item
        return None
    return scored[0][1]


def rank_possible_catalog_items_for_line(
    line: dict[str, Any],
    section: dict[str, Any],
    catalog_items: list[dict[str, Any]],
) -> list[tuple[int, dict[str, Any]]]:
    scored = [
        (score_possible_catalog_item_for_line(line, item, section), item)
        for item in catalog_items
    ]
    scored = [(score, item) for score, item in scored if score > 0]
    if not scored:
        return []
    scored.sort(key=lambda entry: (-entry[0], clean_text(entry[1].get("id"))))
    top_score = scored[0][0]
    tied_items = [item for score, item in scored if score == top_score]
    preferred = None
    if len(tied_items) > 1:
        preferred = resolve_tied_catalog_variant_item(clean_customer_quote_line_text(line.get("text")), tied_items)
    if preferred:
        scored.sort(key=lambda entry: (entry[1] is not preferred, -entry[0], clean_text(entry[1].get("id"))))
    return scored
