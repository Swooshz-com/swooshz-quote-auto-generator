"""Staff-facing release notes ("What's new"): one repository file, read by the app and checked in CI.

The source of truth is `webapp/whats_new.json`, newest entry first:

    {"schema": "sqag-whats-new/v2",
     "entries": [{"date": "YYYY-MM-DD",
                  "places": [{"place": "start",
                              "changes": [{"text": "...", "note": "...", "before": "..."}, ...]}, ...]}]}

An entry is one update of the app and holds every change staff can notice, grouped by the place in the
app where they meet it (`PLACES`, in that order). `text` is the short row; `note` (the full note) and
`before` (what it was before) are left out where there is nothing to say.

The reader is default-deny: anything it does not know is refused, never skipped. A refusal names the
spot (entry, place and change number) and the rule, never the text itself, so an error message or a
server log line cannot carry what the entry says. The app serves the entries only after the sign-in
guard (the file is never under `webapp/static/`), and `scripts/check_whats_new.py` runs the same reader.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

SCHEMA = "sqag-whats-new/v2"
DEFAULT_PATH = Path(__file__).resolve().parent / "whats_new.json"
# An update with 60 changes takes about 16 KB, so this holds more than 100 updates of that size.
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_ENTRIES = 500
MAX_TEXT_CHARS = 80
MAX_NOTE_CHARS = 240
# The places of the app, in the order the panel shows them: the id the file uses, and the name staff read.
PLACES = {
    "start": "Check these first",
    "everywhere": "Everywhere",
    "dashboard": "Dashboard",
    "upload": "Upload",
    "customer": "Customer",
    "company": "Quote Company",
    "basis": "Quote Basis",
    "output": "Output",
    "settings": "Settings",
}
# An entry carries its release day and is tested before it, so a date may lie ahead. Further than this is a slip in the
# month or year.
MAX_DAYS_AHEAD = 31
# Entries are written and read on Singapore dates, so a CI runner on UTC agrees with the release day.
SINGAPORE = dt.timezone(dt.timedelta(hours=8), "SGT")

# Plain text only: printable ASCII plus a few typographic marks staff may type. Everything else
# (line breaks, tabs, invisible or look-alike letters, other scripts) is refused, so the content
# rules below cannot be dodged with a character that looks the same.
_TYPOGRAPHIC = frozenset("‘’“”–—…×")
_DATE_SHAPE = re.compile(r"\d{4}-\d{2}-\d{2}")

# Words and shapes that belong to the team, not to the staff reading the panel. Each rule is
# (what the refusal calls it, pattern). The owner still reviews every entry's wording at UAT.
_INTERNAL_NAMES = (
    "openrouter", "openai", "anthropic", "claude", "chatgpt", "gpt", "gemini", "deepseek", "llm",
    "coolify", "hostinger", "nixpacks", "docker", "vps", "github", "toolkit", "sqag", "saqg",
    "postgres", "postgresql", "sqlite", "cloudflare", "r2", "playwright", "localhost",
)
# Checked in this order, so the most specific name is the one a refusal gives.
CONTENT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("a record, error or release code", re.compile(
        r"\b[A-Z]{2,}(?:-[A-Z0-9]+)*-\d{2,}\b|\bERR-[0-9A-F]{4,}\b|\bv?\d+\.\d+\.\d+\b|\bG[0-3]\b")),
    ("an email address or handle", re.compile(r"@")),
    ("a link", re.compile(r"[a-z][a-z0-9+.-]*://|\bwww\.|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\."
                          r"(?:com|net|org|io|dev|app|ai|co|sg|cloud|test|example|invalid|internal|local)\b",
                          re.IGNORECASE)),
    ("a commit hash", re.compile(r"(?<![0-9a-z])(?=[0-9a-f]*[0-9])(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}(?![0-9a-z])",
                                 re.IGNORECASE)),
    ("an issue or pull request number", re.compile(r"#\s*\d|\b(?:pr|pull request|issue)s?\s*#?\s*\d", re.IGNORECASE)),
    ("a setting or code name", re.compile(r"_")),
    ("an internal name", re.compile(
        r"\b(?:" + "|".join(_INTERNAL_NAMES) + r")\b|\bneon\s+(?:database|db|branch|branches|postgres|project)\b",
        re.IGNORECASE)),
)


class WhatsNewError(ValueError):
    """The file broke a rule. The message names the place and the rule, never the file's text."""


@dataclass(frozen=True)
class WhatsNewChange:
    text: str
    note: str
    before: str

    def public(self) -> dict[str, str]:
        return {"text": self.text, "note": self.note, "before": self.before}


@dataclass(frozen=True)
class WhatsNewPlace:
    id: str
    changes: tuple[WhatsNewChange, ...]

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "name": PLACES[self.id], "changes": [change.public() for change in self.changes]}


@dataclass(frozen=True)
class WhatsNewEntry:
    date: str
    places: tuple[WhatsNewPlace, ...]

    def public(self) -> dict[str, Any]:
        return {"date": self.date, "places": [place.public() for place in self.places]}

    def line(self) -> dict[str, Any]:
        return {"date": self.date, "changes": sum(len(place.changes) for place in self.places)}


def singapore_today() -> dt.date:
    return dt.datetime.now(SINGAPORE).date()


class WhatsNewSource:
    """Reads the release notes file each time it is asked, and checks it again only when its bytes changed.

    The check takes about 10 ms for each update of 60 changes, and every page that opens asks for the notes."""

    def __init__(self, path: Path = DEFAULT_PATH, today: Callable[[], dt.date] = singapore_today) -> None:
        self._path = Path(path)
        self._today = today
        self._checked: tuple[bytes, tuple[WhatsNewEntry, ...]] | None = None

    @property
    def path(self) -> Path:
        return self._path

    def entries(self) -> tuple[WhatsNewEntry, ...]:
        raw = self._read()
        checked = self._checked
        if checked is None or checked[0] != raw:
            # One assignment, so requests at the same time each see a whole pair. A refused file is never kept.
            checked = self._checked = (raw, parse_whats_new(raw, self._today()))
        return checked[1]

    def public_payload(self) -> dict[str, Any]:
        """What the page asks for first: the newest update in full, and one line for every update."""
        entries = self.entries()
        return {"latest": entries[0].public() if entries else None, "updates": [entry.line() for entry in entries]}

    def public_update(self, date: str) -> dict[str, Any] | None:
        """One update in full; None when no update has this date."""
        return next(({"update": entry.public()} for entry in self.entries() if entry.date == date), None)

    def _read(self) -> bytes:
        try:
            with self._path.open("rb") as handle:
                return within_size(handle.read(MAX_FILE_BYTES + 1))
        except FileNotFoundError:
            raise WhatsNewError("The release notes file is missing.") from None
        except OSError:
            raise WhatsNewError("The release notes file could not be read.") from None


def within_size(raw: bytes) -> bytes:
    if len(raw) > MAX_FILE_BYTES:
        raise WhatsNewError(f"The release notes file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    return raw


def parse_whats_new(raw: bytes, today: dt.date) -> tuple[WhatsNewEntry, ...]:
    document = _load_json(raw)
    if not isinstance(document, dict) or set(document) != {"schema", "entries"}:
        raise WhatsNewError('The file must be an object with exactly "schema" and "entries".')
    if document["schema"] != SCHEMA:
        raise WhatsNewError(f'The schema must be "{SCHEMA}".')
    raw_entries = document["entries"]
    if not isinstance(raw_entries, list):
        raise WhatsNewError('"entries" must be a list.')
    if len(raw_entries) > MAX_ENTRIES:
        raise WhatsNewError(f"The file has more than {MAX_ENTRIES} entries.")
    entries: list[WhatsNewEntry] = []
    previous: dt.date | None = None
    for number, raw_entry in enumerate(raw_entries, start=1):
        entry, day = _entry(number, raw_entry, today)
        if previous is not None and day >= previous:
            raise WhatsNewError(
                f"Entry {number}: its date must be older than entry {number - 1}'s "
                "(newest first, one entry per date).")
        previous = day
        entries.append(entry)
    return tuple(entries)


def newest_date(raw: bytes) -> str:
    """The newest date in notes of any format so far, or "" for none: every format holds dated `entries`. The notes of
    the release live runs may be in an older format than the one this reader takes."""
    document = _load_json(raw)
    entries = document.get("entries") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise WhatsNewError('"entries" must be a list.')
    dates = [entry.get("date") if isinstance(entry, dict) else None for entry in entries]
    for number, value in enumerate(dates, start=1):
        _real_date(f"Entry {number}", value)
    return max(dates, default="")


def _load_json(raw: bytes) -> Any:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise WhatsNewError("The file is not UTF-8 text.") from None
    try:
        return json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_no_constant)
    except WhatsNewError:
        raise  # The hooks' own refusals; WhatsNewError is a ValueError, so it must pass the catch below.
    except json.JSONDecodeError as exc:
        # Only the line number: the parser's own message can quote the input.
        raise WhatsNewError(f"The file is not valid JSON (line {exc.lineno}).") from None
    except ValueError:
        # Other parser refusals, such as an integer past Python's digit limit; no line number is given.
        raise WhatsNewError("The file is not valid JSON.") from None
    except RecursionError:
        raise WhatsNewError("The file nests lists or objects too deeply.") from None


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise WhatsNewError("The file repeats a field name inside one object.")
        result[key] = value
    return result


def _no_constant(_name: str) -> Any:
    raise WhatsNewError("The file holds a number JSON does not allow (NaN or Infinity).")


def _entry(number: int, raw_entry: Any, today: dt.date) -> tuple[WhatsNewEntry, dt.date]:
    spot = f"Entry {number}"
    if not isinstance(raw_entry, dict) or set(raw_entry) != {"date", "places"}:
        raise WhatsNewError(f'{spot}: it must have exactly "date" and "places".')
    day = _date(spot, raw_entry["date"], today)
    raw_places = raw_entry["places"]
    if not isinstance(raw_places, list) or not raw_places:
        raise WhatsNewError(f'{spot}: "places" must be a list of at least one place.')
    places: list[WhatsNewPlace] = []
    order = list(PLACES)
    for index, raw_place in enumerate(raw_places, start=1):
        place = _place(f"{spot}: place {index}", raw_place)
        if places and order.index(place.id) <= order.index(places[-1].id):
            raise WhatsNewError(f"{spot}: place {index} is out of order or repeated. The order is: {', '.join(order)}.")
        places.append(place)
    return WhatsNewEntry(date=raw_entry["date"], places=tuple(places)), day


def _place(spot: str, raw_place: Any) -> WhatsNewPlace:
    if not isinstance(raw_place, dict) or set(raw_place) != {"place", "changes"}:
        raise WhatsNewError(f'{spot}: it must have exactly "place" and "changes".')
    if not isinstance(raw_place["place"], str) or raw_place["place"] not in PLACES:
        raise WhatsNewError(f"{spot}: the place must be one of: {', '.join(PLACES)}.")
    raw_changes = raw_place["changes"]
    if not isinstance(raw_changes, list) or not raw_changes:
        raise WhatsNewError(f'{spot}: "changes" must be a list of at least one change.')
    return WhatsNewPlace(id=raw_place["place"], changes=tuple(
        _change(f"{spot}, change {index}", raw_change) for index, raw_change in enumerate(raw_changes, start=1)))


def _change(spot: str, raw_change: Any) -> WhatsNewChange:
    if not isinstance(raw_change, dict) or "text" not in raw_change or set(raw_change) - {"text", "note", "before"}:
        raise WhatsNewError(f'{spot}: it must have "text", and may have "note" and "before", nothing else.')
    return WhatsNewChange(
        text=_text(f"{spot}: the text", raw_change["text"], MAX_TEXT_CHARS),
        note=_text(f"{spot}: the note", raw_change["note"], MAX_NOTE_CHARS) if "note" in raw_change else "",
        before=_text(f'{spot}: "before"', raw_change["before"], MAX_NOTE_CHARS) if "before" in raw_change else "",
    )


def _date(place: str, value: Any, today: dt.date) -> dt.date:
    day = _real_date(place, value)
    if (day - today).days > MAX_DAYS_AHEAD:
        raise WhatsNewError(f"{place}: the date is more than {MAX_DAYS_AHEAD} days ahead. Check its month and year.")
    return day


def _real_date(place: str, value: Any) -> dt.date:
    if not isinstance(value, str) or not _DATE_SHAPE.fullmatch(value):
        raise WhatsNewError(f"{place}: the date must be a real date written YYYY-MM-DD.")
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise WhatsNewError(f"{place}: the date must be a real date written YYYY-MM-DD.") from None


def _text(place: str, value: Any, limit: int) -> str:
    if not isinstance(value, str):
        raise WhatsNewError(f"{place} must be text.")
    if not value.strip():
        raise WhatsNewError(f"{place} is blank.")
    if value != value.strip() or "  " in value:
        raise WhatsNewError(f"{place} has extra spaces.")
    if len(value) > limit:
        raise WhatsNewError(f"{place} is longer than {limit} characters.")
    if any(not (" " <= char <= "~") and char not in _TYPOGRAPHIC for char in value):
        raise WhatsNewError(f"{place} has a character outside plain text.")
    for label, pattern in CONTENT_RULES:
        if pattern.search(value):
            raise WhatsNewError(f"{place} contains {label}.")
    return value
