"""Small results worked out from a stored text, kept between requests (#429).

The only thing about quotes that this process keeps after a request. A result is found again only with the
SHA-256 of the text it was made from, as the database reports it in the request that asks: one changed letter
is another fingerprint, so the result is worked out again. A caller may keep only what follows from that text,
its workspace and its record id alone. Never kept here: who may see or change anything, a file's bytes, that a
file was checked, or a result that read a clock, a setting or another row.
"""
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

MISSING = object()


class ContentFacts:
    """One result per kind, workspace and record: a newer text's result takes the older one's place.

    Bounded by size, least recently used out first. A result that can hold a customer's words is also dropped
    when it was not used for a while (the server's own loop calls `drop_unused`), and with the quote it names when
    this process deletes that. A `lasting` result holds none (a digest, the short names and digests of a profile)
    and stays until the size limit. Results are held as JSON text: every caller gets a copy of its own.
    """

    def __init__(self, *, max_bytes: int = 16 * 1024 * 1024, idle_seconds: float = 30 * 60,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._max_bytes = max_bytes
        self._idle_seconds = idle_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[str, str, str], tuple[str, str, int, str]] = OrderedDict()
        self._words_used: OrderedDict[tuple[str, str, str], float] = OrderedDict()  # the ones the time limit is for
        self._bytes = 0
        self._deletions = 0

    def get(self, kind: str, workspace_id: str, record_id: str, fingerprint: str) -> Any:
        """The result made from exactly this text, else MISSING."""
        key = (kind, workspace_id, record_id)
        with self._lock:
            now = self._clock()
            self._drop_unused(now)
            entry = self._entries.get(key)
            if entry is None or not fingerprint or entry[0] != fingerprint:
                return MISSING
            self._entries.move_to_end(key)
            if key in self._words_used:
                self._words_used[key] = now
                self._words_used.move_to_end(key)
            text = entry[1]
        return json.loads(text)

    def keep(self, kind: str, workspace_id: str, record_id: str, fingerprint: str, result: Any, *,
             quote_id: str = "", deletions_seen: int = 0, lasting: bool = False) -> None:
        """`deletions_seen` is `deletions` from before a quote's text was read. When a quote was deleted since, the
        text may be that quote's, so nothing about a quote is kept; the next answer reads it again."""
        if not fingerprint:
            return
        key = (kind, workspace_id, record_id)
        text = json.dumps(result, ensure_ascii=True, separators=(",", ":"))
        size = len(text) + sum(map(len, key)) + len(fingerprint) + len(quote_id)
        with self._lock:
            now = self._clock()
            self._drop_unused(now)
            if quote_id and deletions_seen != self._deletions:
                return
            self._drop(key)
            if size > self._max_bytes:
                return
            self._entries[key] = (fingerprint, text, size, quote_id)
            if not lasting:
                self._words_used[key] = now
            self._bytes += size
            while self._bytes > self._max_bytes:
                self._drop(next(iter(self._entries)))

    def forget_quote(self, workspace_id: str, quote_id: str) -> None:
        """Drop everything kept about a quote that was deleted, and what is still being worked out about it."""
        with self._lock:
            self._deletions += 1
            for key in [key for key, entry in self._entries.items() if key[1] == workspace_id and entry[3] == quote_id]:
                self._drop(key)

    @property
    def deletions(self) -> int:
        with self._lock:
            return self._deletions

    def drop_unused(self) -> None:
        """Drop what was not used for the time limit, also when nobody asks for anything."""
        with self._lock:
            self._drop_unused(self._clock())

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._words_used.clear()
            self._bytes = 0

    @property
    def size_bytes(self) -> int:
        with self._lock:
            return self._bytes

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def _drop_unused(self, now: float) -> None:
        while self._words_used:
            key, used = next(iter(self._words_used.items()))
            if now - used <= self._idle_seconds:
                return
            self._drop(key)

    def _drop(self, key: tuple[str, str, str]) -> None:
        self._words_used.pop(key, None)
        entry = self._entries.pop(key, None)
        if entry is not None:
            self._bytes -= entry[2]
