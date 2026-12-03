"""Caller views built from the features' own field definitions, default-deny (#306).

A feature field reaches a caller view only when its definition is marked for that
audience (`Field.audiences`). An unmarked field stays staff only, so a new AI output or
generator field changes the staff view at once and a caller view only after someone marks
it. A marker on a name holding a listed internal word or name (cost, pricing keywords, AI
confidence, audit...) in any case, separator or plural form, or run together, is refused. Each view also
lists its API-owned fields (confirmation notes, the money object), fixed on purpose. The spec builder writes each view's schema, and `View.project`
builds a fresh caller object from a feature value, never a feature value with fields removed.
Standard library only.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, replace
from types import MappingProxyType

from webapp.ai_response_contracts import DRAFT_SYNTHESIS, Field, ResponseContract
from webapp.api_catalogue import AUDIENCES, FORBIDDEN_FIELDS

# Staff see the whole feature shape; markers name the other audiences.
CALLER_AUDIENCES = AUDIENCES - {"staff"}
# Never in a caller view, whatever a marker says: AI confidence and pricing keywords (G0 plan),
# the pricing reference's own matching data (AGENTS.md: match_terms, object_families) and every
# forbidden name, also inside a longer name (supplier_notes_v2, ai_confidence).
NEVER_CALLER = frozenset({"confidence_pct", "pricing_keyword", "match_terms", "object_families",
                          *FORBIDDEN_FIELDS})
# Single words that mark a name internal anywhere in it (unit_cost_internal, gst_amount, margin_pct).
_NEVER_WORDS = frozenset({"cost", "internal", "margin", *(name for name in FORBIDDEN_FIELDS if "_" not in name)})
_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_END = "$(?![\\s\\S])"
# Customer output says sqm, never m2 (AGENTS.md).
UNIT_HINTS = MappingProxyType({"maxLength": 32, "pattern": "^(?!m2$).+" + _END})
_TEXT_HINTS = MappingProxyType({"maxLength": 2048})
_NOTES = MappingProxyType({"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 256},
                           "maxItems": 32})


def _singular(word: str) -> str:
    """One plain English singular form, applied alike to names and to the never lists."""
    if word.endswith("ies") and len(word) > 3:
        return word[:-3] + "y"
    if word.endswith(("ses", "xes", "zes", "ches", "shes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 1:
        return word[:-1]
    return word


def _words(name: str) -> tuple[str, ...]:
    """The name's words: split on every separator and camelCase boundary, lower case, singular."""
    return tuple(_singular(word.lower()) for word in _WORD.findall(name))


_NEVER_WORD_FORMS = frozenset(_singular(word) for word in _NEVER_WORDS)
_NEVER_RUNS = tuple(_words(name) for name in NEVER_CALLER)
# Each internal word and name with its separators and case removed (markup, workspaceid, suppliernote),
# looked for anywhere in a name's own letters, so run-together and odd-capital forms are caught too.
_NEVER_LETTERS = frozenset({*_NEVER_WORD_FORMS, *("".join(run) for run in _NEVER_RUNS)})


def caller_safe(name) -> bool:
    """False for a name that must never reach a caller view: any name that is not a plain
    identifier, or holds an internal word or name in any case, separator or plural form,
    including run together or with a capital inside a word (unitCost, pricing_keywords,
    suppliers, markUp, workSpace_id, COSTs, unitcost). Matching is on the name's letters, so
    a safe word that happens to contain an internal one (preview holds view) is refused too:
    the guard errs towards staff only. Review of each marker stays the main control."""
    if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
        return False
    words = _words(name)
    if set(words) & _NEVER_WORD_FORMS:
        return False
    if any(words[start:start + len(run)] == run
           for run in _NEVER_RUNS for start in range(len(words) - len(run) + 1)):
        return False
    letters = re.sub(r"[^a-z]", "", name.lower())
    return not any(word in letters for word in _NEVER_LETTERS)


def _marked(field: Field, audience: str) -> Field:
    """The field with only the nested fields marked for the audience; markers on unsafe names refused."""
    if field.kind == "object":
        kept = []
        for key, child in field.fields:
            if not child.audiences <= CALLER_AUDIENCES:
                raise ValueError(f"Unknown audience on {key!r}")
            if child.audiences and not caller_safe(key):
                raise ValueError(f"{key!r} must stay internal and cannot be marked for a caller")
            if audience in child.audiences:
                kept.append((key, _marked(child, audience)))
            else:
                _marked(child, audience)  # Unmarked branches are still checked for unsafe markers.
        return replace(field, fields=tuple(kept))
    if field.kind == "array":
        return replace(field, item=_marked(field.item, audience))
    return field


def field_schema(field: Field, hints=(), *, nullable=False) -> dict:
    """The spec's JSON Schema for a field: null as its own branch, objects closed, hints added last."""
    node = {"type": field.kind}
    if field.kind == "string" and field.nonblank:
        node["minLength"] = 1
    if field.kind in ("integer", "number"):
        if field.positive:
            node["exclusiveMinimum"] = 0
        if field.minimum is not None:
            node["minimum"] = field.minimum
        if field.maximum is not None:
            node["maximum"] = field.maximum
    if field.enum:
        node["enum"] = list(field.enum)
    if field.kind == "array":
        node["items"] = field_schema(field.item)
    if field.kind == "object":
        if field.require_any:
            raise ValueError("A nested caller object cannot state require_any")
        node.update(additionalProperties=False,
                    properties={key: field_schema(child) for key, child in field.fields},
                    required=[key for key, child in field.fields if not child.optional])
    node.update(dict(hints))
    return {"anyOf": [node, {"type": "null"}]} if field.nullable or nullable else node


@dataclass(frozen=True)
class View:
    """One caller-facing object: a feature object's marked fields, then the API-owned fields."""

    name: str
    audience: str
    source: Field
    # (feature key, API key) where the API's published name differs.
    renames: tuple[tuple[str, str], ...] = ()
    # API keys this view keeps nullable although the feature never sends null (published v1 shape).
    nullable: frozenset[str] = frozenset()
    # (API key, extra schema keywords): API bounds and patterns the feature does not state.
    hints: tuple[tuple[str, MappingProxyType], ...] = ()
    # (API key, schema): fields the API composes itself, always present and required.
    owned: tuple[tuple[str, MappingProxyType], ...] = ()

    def __post_init__(self):
        if (self.audience not in CALLER_AUDIENCES or type(self.source) is not Field or self.source.kind != "object"
                or self.source.require_any):
            raise ValueError(f"Invalid view: {self.name!r}")
        marked = _marked(self.source, self.audience)
        renames = dict(self.renames)
        published = [renames.get(key, key) for key, _ in marked.fields] + [key for key, _ in self.owned]
        if (not set(renames) <= {key for key, _ in marked.fields} or len(set(published)) != len(published)
                or not all(map(caller_safe, published))
                or not (set(self.nullable) | {key for key, _ in self.hints}) <= set(published)):
            raise ValueError(f"Invalid view: {self.name!r}")
        object.__setattr__(self, "_fields", tuple((key, renames.get(key, key), child) for key, child in marked.fields))

    def keys(self) -> tuple[str, ...]:
        """Published keys in order."""
        return tuple(api for _, api, _ in self._fields) + tuple(key for key, _ in self.owned)

    def schema(self) -> dict:
        hints = dict(self.hints)
        properties, required = {}, []
        for _, key, child in self._fields:
            properties[key] = field_schema(child, hints.get(key, ()), nullable=key in self.nullable)
            if not child.optional:
                required.append(key)
        for key, schema in self.owned:
            properties[key] = copy.deepcopy(dict(schema))
            required.append(key)
        return {"type": "object", "additionalProperties": False, "properties": properties, "required": required}

    def project(self, value: dict, owned: dict) -> dict:
        """A fresh caller object: marked feature fields copied in, API-owned fields from the caller."""
        if type(value) is not dict or type(owned) is not dict or set(owned) != {key for key, _ in self.owned}:
            raise ValueError(f"Invalid projection input: {self.name!r}")
        result = {}
        for feature_key, key, child in self._fields:
            # Null is accepted exactly where the published schema allows it: the feature's own
            # nullable fields and the keys this view publishes as nullable (EstimateLine quantity, unit).
            nullable = child.nullable or key in self.nullable
            if feature_key in value:
                result[key] = None if value[feature_key] is None and nullable else _copy(child, value[feature_key])
            elif nullable and not child.optional:
                result[key] = None  # Contract admission drops a null value; the view publishes it as null.
            elif not child.optional:
                raise ValueError(f"Missing {feature_key!r} for {self.name!r}")
        for key, _ in self.owned:
            result[key] = copy.deepcopy(owned[key])
        return result


_SCALARS = {"string": (str,), "boolean": (bool,), "integer": (int,), "number": (int, float)}


def _copy(field: Field, value):
    """A fresh value holding only the marked nested fields; a value of the wrong kind is refused,
    so nothing unmarked can ride through inside it."""
    if value is None and field.nullable:
        return None
    if field.kind == "object" and type(value) is dict:
        return {key: _copy(child, value[key]) for key, child in field.fields if key in value}
    if field.kind == "array" and type(value) is list:
        return [_copy(field.item, entry) for entry in value]
    if type(value) in _SCALARS.get(field.kind, ()):
        return value
    raise ValueError("A feature value does not match its field")


def _entry(root: Field, *path: str) -> Field:
    """The object reached by following object keys, stepping into each array's item."""
    field = root
    for key in path:
        field = dict(field.fields)[key]
        if field.kind == "array":
            field = field.item
    return field


def _ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def views(contract: ResponseContract = DRAFT_SYNTHESIS) -> MappingProxyType:
    """The service views built from a draft contract, by spec component name."""
    for audience in CALLER_AUDIENCES:
        _marked(contract.root, audience)  # Refuse an unsafe marker anywhere in the contract, used or not.
    notes = MappingProxyType(dict(_NOTES))
    text = (("description", _TEXT_HINTS), ("unit", UNIT_HINTS))
    return MappingProxyType({
        # The safe basis: the AI's basis line marked fields; detail lists come from the API.
        "BasisLine": View(
            "BasisLine", "service", _entry(contract.root, "quote_basis_sections", "lines"),
            renames=(("text", "description"),), hints=text,
            owned=tuple((key, notes) for key in ("measurements", "materials", "inclusions", "needs_confirmation"))),
        # The estimate line: the generator's line item marked fields, priced by the API's money rules.
        # Quantity and unit stay nullable: an unknown scope is an unresolved line (money policy).
        "EstimateLine": View(
            "EstimateLine", "service", _entry(contract.root, "line_items"),
            nullable=frozenset({"quantity", "unit"}), hints=text,
            owned=(("needs_confirmation", notes),
                   ("price", MappingProxyType({"oneOf": [_ref("PricedPrice"), _ref("UnresolvedPrice")]})))),
    })


VIEWS = views()
