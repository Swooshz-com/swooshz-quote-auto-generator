#!/usr/bin/env python3
"""Guard against source-code pricing-reference semantic hardcoding."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from webapp import trade_know_how  # noqa: E402

PRODUCTION_GLOBS = (
    "scripts/*.py",
    "webapp/*.py",
    "webapp/static/*.js",
)

EXCLUDED_FILES = {
    Path("scripts/validate_dynamic_pricing_reference_rules.py"),
}

BANNED_LITERAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hardcoded Koncept default profile", re.compile(r"\bDEFAULT_PROFILE_ID\s*=\s*[\"']koncept[\"']")),
    ("hardcoded Koncept default pricing reference", re.compile(r"\bDEFAULT_PRICING_REFERENCE_ID\s*=\s*[\"']koncept-exhibition-quotation[\"']")),
    ("hardcoded Koncept profile path", re.compile(r"""profiles["']?\s*/\s*["']koncept["']""")),
    ("hardcoded Koncept pricing-reference path", re.compile(r"""pricing-references["']?\s*/\s*["']koncept-exhibition-quotation["']""")),
    ("hardcoded reference section alias map", re.compile(r"\bREFERENCE_SECTION_ALIASES\b")),
    ("legacy customer signature field", re.compile(r"\bkoncept(?:Signatory|Title|DateLabel|_signatory|_title|_date_label)\b")),
    ("hardcoded V1.1 parser naming", re.compile(r"\b(?:V11_|v11_|v1\.1-pricing-workbook)\b", re.IGNORECASE)),
    ("hardcoded catalog visual section rank", re.compile(r"\bcatalog_visual_section_rank\b")),
    ("hardcoded counter-specific quantity guard", re.compile(r"\b(?:COUNTER_PER_ITEM_TERMS|per_item_counter|is_per_item_counter|suspicious_per_item_counter)\b")),
    (
        "hardcoded pricing reference section title",
        re.compile(
            r"""["'](?:COUNTERS AND CABINETS|Floor Design|Booth Structure|AV Equipment Rental Items|Furniture Rental|Rental Items|Water Connection|Coffee / Tea \(Subject to approval by Venue owner and Organiser\)|Electrical Fittings \( Excluding connection fees by Organiser\))["']""",
            re.IGNORECASE,
        ),
    ),
    ("hardcoded semantic group constant", re.compile(r"\bSEMANTIC_GROUPS\b")),
    ("hardcoded family expansion constant", re.compile(r"\bEXPANDED_TERMS_BY_FAMILY\b")),
    ("hardcoded catalog object-family token map", re.compile(r"\bCATALOG_OBJECT_FAMILY_TOKENS\b")),
    ("hardcoded broad catalog-family set", re.compile(r"\bCATALOG_BROAD_MATCH_FAMILIES\b")),
    ("hardcoded structural quantity term set", re.compile(r"\bSUSPICIOUS_LINEAR_STRUCTURE_TERMS\b")),
    ("hardcoded object preference branch", re.compile(r"\bobject_preferences\b")),
    ("hardcoded attribute preference branch", re.compile(r"\battribute_preferences\b")),
    ("runtime family-overlap scoring", re.compile(r"\bfamily_overlap\b")),
    ("runtime family-context scoring", re.compile(r"\bfamily_context_match\b")),
    ("runtime text-to-family classifier", re.compile(r"\bcatalog_object_families\b")),
    ("family-specific tied catalog resolver", re.compile(r"\bresolve_tied_catalog_family_item\b")),
    (
        "hardcoded pricing synonym alias",
        re.compile(
            r"""["'](?:canop(?:y|ies)|plinths?|screens?|monitors?|displays?|tvs?|televisions?)["']\s*:\s*["'](?:fascia|counter|display)["']""",
            re.IGNORECASE,
        ),
    ),
)


# #446 S5: industry trade know-how packs are data the draft prompt reads, so they are scanned too.
TRADE_PACK_GLOB = "templates/trade-know-how/*.json"
# Where pricing references and profiles that tests or the product ship live: no pack may name them.
NAMED_SOURCE_GLOBS = (
    "templates/**/pricing-catalog.json",
    "tests/fixtures/**/pricing-catalog.json",
    "templates/profile/*/profile.json",
    "tests/fixtures/**/profiles/*/profile.json",
)
# A slug of three or more parts is the shape of a pricing reference id (section and description joined).
ID_SHAPED_TOKEN = re.compile(r"\b[a-z0-9]+(?:[-_][a-z0-9]+){2,}\b", re.IGNORECASE)
# Mapping notation inside a tip: a word-to-row or word-to-word table written as text.
MAPPING_NOTATION = re.compile(r"->|=>|<-|\bmaps? to\b|\balias(?:es)? (?:of|for)\b|[\"'][^\"']+[\"']\s*[:=]\s*[\"']", re.IGNORECASE)

JSON_KEY_PREFIX = re.compile(r'^\s*"[a-z_]+"\s*:')


def iter_production_files(root: Path = PROJECT_ROOT) -> list[Path]:
    files: set[Path] = set()
    for pattern in PRODUCTION_GLOBS:
        for path in root.glob(pattern):
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            if relative in EXCLUDED_FILES:
                continue
            if path.name.startswith("test_"):
                continue
            files.add(path)
    return sorted(files)


def _texts(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in _texts(item)]
    return []


def named_sources(root: Path) -> tuple[set[str], set[str]]:
    """Pricing reference ids, and multi-word row, section, profile and company names, from shipped and fixture data."""
    ids: set[str] = set()
    names: set[str] = set()
    for pattern in NAMED_SOURCE_GLOBS:
        for path in root.glob(pattern):
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(document, dict):
                continue
            values: list[str] = []
            if path.name == "pricing-catalog.json":
                for item in document.get("items") if isinstance(document.get("items"), list) else []:
                    if not isinstance(item, dict):
                        continue
                    ids.update(text.casefold() for text in _texts(item.get("id")))
                    for key in ("description", "section", "reference_section", "aliases"):
                        values.extend(_texts(item.get(key)))
            else:
                ids.update(text.casefold() for text in _texts(document.get("id")))
                values.extend(_texts(document.get("label")))
                for preset in document.get("quote_detail_presets") if isinstance(document.get("quote_detail_presets"), list) else []:
                    if isinstance(preset, dict):
                        values.extend(_texts(preset.get("name")))
                        details = preset.get("details") if isinstance(preset.get("details"), dict) else {}
                        company = details.get("company") if isinstance(details.get("company"), dict) else {}
                        values.extend(_texts(company.get("name")))
            # A one-word name such as "Default" is an ordinary word, not a name only that data uses.
            names.update(" ".join(text.casefold().split()) for text in values if len(text.split()) >= 2)
    return ids, names


def trade_pack_errors(root: Path = PROJECT_ROOT) -> list[str]:
    """Each pack file must keep the pack schema and name no pricing row, id, fixture, profile or company."""
    errors: list[str] = []
    ids, names = named_sources(root)
    for path in sorted(root.glob(TRADE_PACK_GLOB)):
        relative = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        try:
            trade_know_how.parse_pack(raw, expected_id=path.stem)
        except trade_know_how.TradeKnowHowError as exc:
            errors.append(f"{relative}:1: trade know-how pack schema: {exc}")
        text = raw.decode("utf-8", errors="replace")
        for line_number, line in enumerate(text.splitlines(), start=1):
            folded = " ".join(line.casefold().split())
            for label, pattern in BANNED_LITERAL_PATTERNS:
                if pattern.search(line):
                    errors.append(f"{relative}:{line_number}: {label}")
            tokens = {match.group(0).casefold() for match in re.finditer(r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*", line)}
            if tokens & ids:
                errors.append(f"{relative}:{line_number}: trade know-how pack names a pricing reference or profile id")
            elif ID_SHAPED_TOKEN.search(line):
                errors.append(f"{relative}:{line_number}: trade know-how pack holds an id-shaped token")
            # Only the text after a JSON key is pack content: `"id": "x"` is structure, not a mapping.
            if MAPPING_NOTATION.search(JSON_KEY_PREFIX.sub("", line, count=1)):
                errors.append(f"{relative}:{line_number}: trade know-how pack holds a word-to-row mapping")
            if any(name in folded for name in names):
                errors.append(f"{relative}:{line_number}: trade know-how pack names a pricing row, fixture, profile or company")
    return errors


def scan(root: Path = PROJECT_ROOT) -> list[str]:
    errors: list[str] = []
    for path in iter_production_files(root):
        relative = path.relative_to(root)
        text = path.read_text(encoding="utf-8", errors="replace")
        for line_number, line in enumerate(text.splitlines(), start=1):
            for label, pattern in BANNED_LITERAL_PATTERNS:
                if pattern.search(line):
                    errors.append(f"{relative}:{line_number}: {label}")
    errors.extend(trade_pack_errors(root))
    return errors


def main() -> int:
    errors = scan(PROJECT_ROOT)
    if errors:
        print("Pricing reference matching must stay data-driven; remove source-code semantic hardcoding:")
        for error in errors:
            print(f"- {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
