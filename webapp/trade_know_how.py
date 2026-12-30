"""Industry trade know-how packs for the AI draft prompt (#446 S5).

Owner (27 Nov 2026, INT-SQAG-202611270004): the know-how that helps the AI read a booth and match it to the
pricing reference comes with the product as a swappable pack per industry (exhibition now, interior design
later), not as formulas in each price list.

A pack is data under `templates/trade-know-how/<id>.json` (schema: `docs/trade-know-how-pack.md`): general
trade tips and tips for not listing one object twice. It never names pricing rows, ids, customers or samples;
`scripts/validate_dynamic_pricing_reference_rules.py` scans every pack file for them. The active pricing
reference stays the only price authority: a pack never sets, changes or grants a price.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path


PACKS_ROOT = Path(__file__).resolve().parents[1] / "templates" / "trade-know-how"
# Owner (27 Nov 2026): exhibition booths first. Another industry is a new pack file and this id.
ACTIVE_PACK_ID = "exhibition"
SCHEMA_VERSION = 1
PACK_KEYS = ("schema_version", "id", "label", "general_tips", "duplicate_tips")
TIP_LIST_KEYS = ("general_tips", "duplicate_tips")
PACK_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_TIPS_PER_LIST = 30
MAX_TIP_CHARS = 300
MAX_LABEL_CHARS = 80
# The draft request's text reserve (draft_input_budget.DRAFT_PROMPT_TEXT_RESERVE_CHARS) counts the pack inside the
# instructions, so a pack's prompt text stays well under it.
MAX_PACK_PROMPT_CHARS = 8_000


class TradeKnowHowError(ValueError):
    """A pack file that is missing or breaks the pack schema; the message names the rule, never pack text."""


@dataclass(frozen=True)
class TradeKnowHowPack:
    id: str
    label: str
    general_tips: tuple[str, ...]
    duplicate_tips: tuple[str, ...]
    sha256: str

    def prompt_text(self) -> str:
        """The pack as draft prompt instructions; also read by the batched synthesis, which starts from the draft prompt."""
        text = (
            f"Trade know-how for {self.label} (general tips only: the pricing_catalog, staff_confirmed_facts and "
            "the rules above always come first, and these tips never set, change or grant a price): "
            + " ".join(f"- {tip}" for tip in self.general_tips)
            + " Count each physical object once: "
            + " ".join(f"- {tip}" for tip in self.duplicate_tips)
            + " "
        )
        return text

    def evidence(self) -> dict[str, str]:
        """What forensic evidence keeps of the pack: its id and digest, never its text."""
        return {"trade_know_how_pack": self.id, "trade_know_how_sha256": self.sha256}


def parse_pack(raw: bytes, *, expected_id: str) -> TradeKnowHowPack:
    """Read one pack file's bytes; default-deny: any key, type or size outside the schema is refused."""
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise TradeKnowHowError("pack is not UTF-8 JSON") from None
    pack = pack_from_document(document)
    if pack.id != expected_id:
        raise TradeKnowHowError("pack id does not match its file name")
    return TradeKnowHowPack(pack.id, pack.label, pack.general_tips, pack.duplicate_tips,
                            "sha256:" + hashlib.sha256(raw).hexdigest())


def pack_from_document(document: object) -> TradeKnowHowPack:
    """Check a decoded pack against the schema. Tips are plain strings: no maps, lists or ids inside them."""
    if not isinstance(document, dict):
        raise TradeKnowHowError("pack must be a JSON object")
    unknown = sorted(set(document) - set(PACK_KEYS))
    if unknown:
        raise TradeKnowHowError("pack has a key outside the schema")
    missing = [key for key in PACK_KEYS if key not in document]
    if missing:
        raise TradeKnowHowError("pack is missing a required key")
    if document["schema_version"] != SCHEMA_VERSION or type(document["schema_version"]) is not int:
        raise TradeKnowHowError("pack schema_version is not supported")
    pack_id, label = document["id"], document["label"]
    if not isinstance(pack_id, str) or not PACK_ID_RE.fullmatch(pack_id):
        raise TradeKnowHowError("pack id must be a lowercase slug")
    if not isinstance(label, str) or not label.strip() or len(label) > MAX_LABEL_CHARS or "\n" in label:
        raise TradeKnowHowError("pack label must be one line of text")
    lists = {}
    for key in TIP_LIST_KEYS:
        tips = document[key]
        if not isinstance(tips, list) or not tips or len(tips) > MAX_TIPS_PER_LIST:
            raise TradeKnowHowError(f"{key} must be a list of 1 to {MAX_TIPS_PER_LIST} tips")
        for tip in tips:
            if not isinstance(tip, str):
                raise TradeKnowHowError(f"{key} holds a value that is not plain text")
            if not tip.strip() or len(tip) > MAX_TIP_CHARS or tip != " ".join(tip.split()):
                raise TradeKnowHowError(f"{key} holds a tip that is blank, too long or not one line")
        lists[key] = tuple(tips)
    pack = TradeKnowHowPack(pack_id, label, lists["general_tips"], lists["duplicate_tips"], "")
    if len(pack.prompt_text()) > MAX_PACK_PROMPT_CHARS:
        raise TradeKnowHowError("pack text is longer than the draft prompt allows")
    return pack


def pack_path(pack_id: str, root: Path = PACKS_ROOT) -> Path:
    if not PACK_ID_RE.fullmatch(pack_id):
        raise TradeKnowHowError("pack id must be a lowercase slug")
    return root / f"{pack_id}.json"


def load_pack(pack_id: str, root: Path = PACKS_ROOT) -> TradeKnowHowPack:
    """Load and check one pack. A missing or broken pack raises: drafts never run without their know-how silently."""
    try:
        raw = pack_path(pack_id, root).read_bytes()
    except OSError:
        raise TradeKnowHowError("pack file cannot be read") from None
    return parse_pack(raw, expected_id=pack_id)


def active_pack() -> TradeKnowHowPack:
    """The pack every draft uses (read on each draft, so an edited pack file applies without a restart)."""
    return load_pack(ACTIVE_PACK_ID, PACKS_ROOT)
