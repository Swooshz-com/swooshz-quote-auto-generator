"""Reads the 3D file of a staff quote for its analysis, in that analysis's own job (#447).

One owner for the whole app (`webapp/server.py` makes it at start). A .blend, .fbx, .3ds or .obj, and a .glb with no picture
or PDF beside it, go to the converter, which can take minutes; everything else is read here at once.

What the converter gave (the facts and four pictures, never the file) is kept in this process's memory by workspace,
checksum and kind, so a second analysis, or one of a copy, converts nothing. It ends with the process, when it was not used
for two hours, when the oldest must make room, and when a quote that used it is deleted or no longer holds the file. A
refusal is never kept. Nothing here names a file or opens a database connection of its own.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
import contextlib
from dataclasses import dataclass
import threading
import time

from webapp import model_intake
from webapp.design_converter import HELPER_PLACES, SENT_KINDS, ConvertedDesign, DesignConverter
from webapp.model_intake import DesignEvidence, IntakeRefused

MAX_KEPT_BYTES = 64 * 1024 * 1024
MAX_IDLE_SECONDS = 2 * 60 * 60
PART_BYTES = 1024  # about what one part takes in memory

Key = tuple[str, str, str]  # workspace, checksum, kind
Sign = Callable[[], contextlib.AbstractContextManager]


@dataclass(frozen=True)
class DesignFile:
    """The 3D file one analysis needs. `load` gives its bytes, checked against `sha256`, and is asked only when they are needed."""

    workspace_id: str
    quote_id: str
    kind: str
    sha256: str
    load: Callable[[], bytes]


@dataclass(frozen=True)
class Reading:
    evidence: DesignEvidence
    how: str  # "converted", "kept" or "read" (no converter needed)


class _Conversion:
    """One file at the converter now, and every quote whose analysis waits for it."""

    def __init__(self) -> None:
        self.quotes: set[str] = set()
        self.done = threading.Event()
        self.evidence: DesignEvidence | None = None
        self.refused: IntakeRefused | None = None
        self.forgotten = False


@dataclass
class _Kept:
    evidence: DesignEvidence
    size: int
    quotes: set[str]
    used: float


class _SignedConverter:
    """The converter, with the job's sign shown for exactly as long as it works or the file waits there."""

    def __init__(self, converter: DesignConverter, waiting: Sign) -> None:
        self._converter, self._waiting = converter, waiting

    def convert(self, kind: str, data: bytes) -> ConvertedDesign:
        with self._waiting():
            return self._converter.convert(kind, data)


class ModelReadings:
    def __init__(self, converter: DesignConverter, *, max_bytes: int = MAX_KEPT_BYTES, idle_seconds: float = MAX_IDLE_SECONDS,
                 places: int = HELPER_PLACES, clock: Callable[[], float] = time.monotonic) -> None:
        self._converter = converter
        self._max_bytes, self._idle_seconds, self._places, self._clock = max_bytes, idle_seconds, places, clock
        self._lock = threading.Lock()
        self._kept: OrderedDict[Key, _Kept] = OrderedDict()  # the longest unused first
        self._running: dict[Key, _Conversion] = {}
        self._reading_here = threading.Lock()  # a package can be 128 MiB and twice that unpacked: one at a time

    def read(self, file: DesignFile, *, draw_glb: bool, waiting: Sign) -> Reading:
        """The file's evidence, or IntakeRefused. `draw_glb`: nothing else shows the booth. `waiting` is entered while the
        converter has this file or this call waits for another's conversion of the same one. Only for a job's own thread."""
        if file.kind not in SENT_KINDS or (file.kind == "glb" and not draw_glb):
            with self._reading_here:
                return Reading(self._evidence(file, file.load(), None, draw_glb=False), "read")
        key = (file.workspace_id, file.sha256, file.kind)
        while True:
            with self._lock:
                kept = self._use(key, file.quote_id)
                if kept is not None:
                    return Reading(kept, "kept")
                running = self._running.get(key)
                first = running is None
                if first:
                    if len(self._running) >= self._places:  # before its bytes are read: the converter takes no more files
                        busy = IntakeRefused("converter_busy")
                        raise model_intake.glb_alone_refusal(busy) if file.kind == "glb" else busy
                    running = self._running[key] = _Conversion()
                running.quotes.add(file.quote_id)
            if first:
                return Reading(self._convert(key, running, file, waiting), "converted")
            with waiting():
                running.done.wait()
            if running.refused is not None:
                raise IntakeRefused(running.refused.code, running.refused.cause, running.refused.message)
            if running.evidence is not None:
                return Reading(running.evidence, "kept")
            # The first job could not get its own quote's file, so this one asks for its own.

    def _convert(self, key: Key, running: _Conversion, file: DesignFile, waiting: Sign) -> DesignEvidence:
        try:
            content = file.load()  # what this raises is of this quote: those who wait hold the file themselves
            try:
                running.evidence = self._evidence(file, content, _SignedConverter(self._converter, waiting), draw_glb=file.kind == "glb")
            except IntakeRefused as refused:
                running.refused = refused  # of the contents, so of everyone who waits for them
                raise
            return running.evidence
        finally:
            with self._lock:
                del self._running[key]
                if running.evidence is not None and not running.forgotten:
                    self._keep(key, running.evidence, running.quotes)
            running.done.set()

    @staticmethod
    def _evidence(file: DesignFile, content: bytes, converter: DesignConverter | None, *, draw_glb: bool) -> DesignEvidence:
        return model_intake.read_design(content, converter=converter, draw_glb=draw_glb,
                                        max_bytes=model_intake.STAFF_DESIGN_FORMATS[file.kind].max_bytes)

    # ----- what is kept

    def uses(self, workspace_id: str, quote_id: str) -> bool:
        """Whether something kept, or being converted now, is of this quote."""
        with self._lock:
            return any(key[0] == workspace_id and quote_id in entry.quotes
                       for entries in (self._kept, self._running) for key, entry in entries.items())

    def forget(self, workspace_id: str, quote_id: str, still_held: frozenset[str] = frozenset()) -> None:
        """Drop what is kept of the files this quote used and no longer holds, and do not keep what is being converted of them.
        `still_held`: the checksums of the files it holds; none for a deleted quote."""
        def gone(key: Key, quotes: set[str]) -> bool:
            return key[0] == workspace_id and quote_id in quotes and key[1] not in still_held

        with self._lock:
            for key in [key for key, entry in self._kept.items() if gone(key, entry.quotes)]:
                del self._kept[key]
            for key, running in self._running.items():
                running.forgotten = running.forgotten or gone(key, running.quotes)

    def drop_unused(self) -> None:
        """Drop what was not used for the time limit, also when nobody asks for anything."""
        with self._lock:
            self._drop_unused()

    @property
    def size_bytes(self) -> int:
        with self._lock:
            return sum(entry.size for entry in self._kept.values())

    def _drop_unused(self) -> None:
        now = self._clock()
        while self._kept and now - next(iter(self._kept.values())).used > self._idle_seconds:
            self._kept.popitem(last=False)

    def _use(self, key: Key, quote_id: str) -> DesignEvidence | None:
        self._drop_unused()
        entry = self._kept.get(key)
        if entry is None:
            return None
        entry.used = self._clock()
        entry.quotes.add(quote_id)
        self._kept.move_to_end(key)
        return entry.evidence

    def _keep(self, key: Key, evidence: DesignEvidence, quotes: set[str]) -> None:
        size = sum(len(view.data) for view in evidence.views) + PART_BYTES * (1 + len(evidence.parts))
        if size > self._max_bytes:
            return
        self._kept[key] = _Kept(evidence, size, set(quotes), self._clock())
        while sum(entry.size for entry in self._kept.values()) > self._max_bytes:
            self._kept.popitem(last=False)
