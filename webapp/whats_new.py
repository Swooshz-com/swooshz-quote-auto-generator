"""Staff-facing release notes ("What's new"): one repository file, read by the app and checked in CI.

The source of truth is `webapp/whats_new.json`, newest entry first:

    {"schema": "sqag-whats-new/v1",
     "entries": [{"date": "YYYY-MM-DD", "title": "...", "points": ["...", ...]}]}

The reader is default-deny: anything it does not know is refused, never skipped. A refusal names the
place (entry and point number) and the rule, never the text itself, so an error message or a server
log line cannot carry what the entry says. The app serves the entries only after the sign-in guard
(the file is never under `webapp/static/`), and `scripts/check_whats_new.py` runs the same reader.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

SCHEMA = "sqag-whats-new/v1"
DEFAULT_PATH = Path(__file__).resolve().parent / "whats_new.json"
MAX_FILE_BYTES = 64 * 1024
MAX_ENTRIES = 500
MAX_POINTS = 6
MAX_TITLE_CHARS = 80
MAX_POINT_CHARS = 240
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
class WhatsNewEntry:
    date: str
    title: str
    points: tuple[str, ...]

    def public(self) -> dict[str, Any]:
        return {"date": self.date, "title": self.title, "points": list(self.points)}


def singapore_today() -> dt.date:
    return dt.datetime.now(SINGAPORE).date()


class WhatsNewSource:
    """Reads and checks the release notes file each time it is asked; holds no cache."""

    def __init__(self, path: Path = DEFAULT_PATH, today: Callable[[], dt.date] = singapore_today) -> None:
        self._path = Path(path)
        self._today = today

    @property
    def path(self) -> Path:
        return self._path

    def entries(self) -> tuple[WhatsNewEntry, ...]:
        return parse_whats_new(self._read(), self._today())

    def public_payload(self) -> dict[str, Any]:
        return {"entries": [entry.public() for entry in self.entries()]}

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
        raise WhatsNewError(f"The release notes file is larger than {MAX_FILE_BYTES // 1024} KB.")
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
    place = f"Entry {number}"
    if not isinstance(raw_entry, dict) or set(raw_entry) != {"date", "title", "points"}:
        raise WhatsNewError(f'{place}: it must have exactly "date", "title" and "points".')
    day = _date(place, raw_entry["date"], today)
    title = _text(f"{place}: the title", raw_entry["title"], MAX_TITLE_CHARS)
    raw_points = raw_entry["points"]
    if not isinstance(raw_points, list) or not 1 <= len(raw_points) <= MAX_POINTS:
        raise WhatsNewError(f'{place}: "points" must be a list of 1 to {MAX_POINTS} items.')
    points = tuple(
        _text(f"{place}: point {index}", value, MAX_POINT_CHARS)
        for index, value in enumerate(raw_points, start=1)
    )
    return WhatsNewEntry(date=raw_entry["date"], title=title, points=points), day


def _date(place: str, value: Any, today: dt.date) -> dt.date:
    if not isinstance(value, str) or not _DATE_SHAPE.fullmatch(value):
        raise WhatsNewError(f"{place}: the date must be a real date written YYYY-MM-DD.")
    try:
        day = dt.date.fromisoformat(value)
    except ValueError:
        raise WhatsNewError(f"{place}: the date must be a real date written YYYY-MM-DD.") from None
    if (day - today).days > MAX_DAYS_AHEAD:
        raise WhatsNewError(f"{place}: the date is more than {MAX_DAYS_AHEAD} days ahead. Check its month and year.")
    return day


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
