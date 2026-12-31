"""The shared conversion step for 3D files the app cannot read itself (.blend, .fbx, .3ds, .obj), and for the
pictures of a .glb that comes alone.

model_intake.read_design(data, converter=...) sends such a file to a DesignConverter and reads the .glb it
gets back like any other, so staff Upload and the Quotation API end in the same DesignEvidence.

- HelperConverter: the adapter for the locked-down Blender helper (blender_helper/, docs/blender-helper.md),
  signing each request with the helper's own client (blender_helper/client.py, one implementation).
- NoConverter: the default when the app has no helper set up; it refuses plainly.
- converter_from_environ: picks one from SQAG_BLENDER_HELPER_URL and SQAG_BLENDER_HELPER_SIGNING_KEY,
  read once at start-up.

The helper's answer is untrusted input: every field is checked again here (sizes, base64, JPEG and glTF
signatures, view names, note codes); extra fields are ignored. Refusals are model_intake.IntakeRefused with
plain messages; their cause codes carry no file content, names or key. A conversion can take up to ten
minutes, and up to about half an hour behind two others, so call it only from a background job, never in a
request thread. Standard library only.
"""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import http.client
import re
from typing import Protocol
import urllib.parse

from blender_helper import client as helper_client
from webapp.model_intake import LIMITS, IntakeRefused, View

URL_SETTING = "SQAG_BLENDER_HELPER_URL"
KEY_SETTING = "SQAG_BLENDER_HELPER_SIGNING_KEY"
CONVERTED_KINDS = frozenset({"blend", "fbx", "3ds", "obj"})
SENT_KINDS = CONVERTED_KINDS | {"glb"}  # the app reads a .glb itself; the helper only makes its pictures
VIEW_NAMES = ("front", "left", "right", "top")
VIEW_BYTES = 1024 * 1024  # the helper's own cap per picture
# The helper runs one conversion at a time, stopped at 600 s, and lets two files wait (blender_helper/service.py,
# Settings.time_limit and max_waiting; a test keeps these in step). A file it has taken is waited for until its
# turn is over, never given up while the helper still converts it. The margin covers sending the file (at most
# the 120 s window of its signature) and reading the answer. A fourth file is refused at once as busy.
HELPER_SECONDS = 600.0
HELPER_PLACES = 3
DEADLINE_SECONDS = HELPER_PLACES * HELPER_SECONDS + 180.0
MIN_KEY_CHARS = 32
_NOTE_CODE = re.compile(r"[a-z_]{1,40}", re.ASCII)
_CAUSE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}", re.ASCII)
# The helper's refusal codes (docs/blender-helper.md) and what staff are told. Anything else, a refusal
# about the request itself (bad signature, bad request) included, is the app's or the helper's fault, not
# the file's: converter_failed.
_HELPER_REFUSALS = {
    "busy": "converter_busy",
    "too_large": "model_too_large",
    "too_slow": "model_too_complex",
    "out_of_memory": "model_too_complex",
    "output_too_large": "model_too_complex",
    "unreadable": "model_unreadable",
    "nothing_to_show": "model_unreadable",
    "wrong_kind": "model_unreadable",
}


@dataclass(frozen=True)
class ConvertedDesign:
    """A converter's checked answer: the .glb, its pictures, the overall size it measured (width, depth, height),
    whether the file stated its unit, note codes."""
    kind: str
    glb: bytes
    views: tuple[View, ...]
    size: tuple[float, float, float]
    units_known: bool
    notes: tuple[str, ...]


class DesignConverter(Protocol):
    def convert(self, kind: str, data: bytes) -> ConvertedDesign:
        """Converts one file of a kind in SENT_KINDS, or raises IntakeRefused."""


class NoConverter:
    """No helper set up: every converted kind is refused in plain words."""

    def convert(self, kind: str, data: bytes) -> ConvertedDesign:
        raise IntakeRefused("converter_missing")


class HelperConverter:
    """Converts through the Blender helper: one signed call, one overall deadline, the answer re-checked."""

    def __init__(self, url: str, key: bytes, *, deadline: float = DEADLINE_SECONDS, transport=helper_client.convert):
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:  # its words can hold the address
            parts = urllib.parse.urlsplit("")
        if parts.scheme != "http" or not parts.hostname or parts.query or parts.fragment:
            raise ValueError(f"{URL_SETTING} must be the helper's internal http:// address")
        if not isinstance(key, bytes) or len(key) < MIN_KEY_CHARS:
            raise ValueError(f"{KEY_SETTING} must be at least {MIN_KEY_CHARS} characters")
        self._url = url
        self._key = key
        self._deadline = deadline
        self._transport = transport

    def __repr__(self):
        return f"HelperConverter(url={self._url!r}, deadline={self._deadline!r})"  # never the key

    def convert(self, kind: str, data: bytes) -> ConvertedDesign:
        if kind not in SENT_KINDS:
            raise IntakeRefused("model_unsupported")
        try:
            status, answer = self._transport(self._url, self._key, kind, data, timeout=self._deadline)
        except (OSError, http.client.HTTPException, ValueError) as error:  # timeouts are OSError
            raise IntakeRefused("converter_failed", cause=_cause("transport", error)) from None
        if status != 200:
            code = answer.get("error") if isinstance(answer, dict) else None
            refusal = _HELPER_REFUSALS.get(code) if isinstance(code, str) else None
            raise IntakeRefused(refusal or "converter_failed",
                                cause=f"helper_{code}" if isinstance(code, str) and _NOTE_CODE.fullmatch(code)
                                else f"helper_status_{int(status)}")
        return _checked_answer(kind, answer)


def _cause(prefix, error):
    name = type(error).__name__
    return f"{prefix}_{name}" if _CAUSE.fullmatch(name) else prefix


def _bad(cause):
    return IntakeRefused("converter_failed", cause=f"answer_{cause}")


def _decoded(value, limit, cause):
    """Strict base64 within limit bytes once decoded; the text length is checked before decoding."""
    if not isinstance(value, str) or len(value) > 4 * ((limit + 2) // 3):
        raise _bad(cause)
    try:
        data = base64.b64decode(value.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error):
        raise _bad(cause) from None
    if len(data) > limit:
        raise _bad(cause)
    return data


def _is_size(value):
    """Three sides as the helper states them: numbers from 0 to its own bound (service.py, size_number)."""
    return isinstance(value, list) and len(value) == 3 and all(
        type(side) in (int, float) and 0 <= side <= 1e7 for side in value)


def _checked_answer(kind, answer) -> ConvertedDesign:
    if not isinstance(answer, dict) or answer.get("kind") != kind:
        raise _bad("shape")
    model = _decoded(answer.get("glb"), LIMITS["glb_bytes"], "glb")
    if not model.startswith(b"glTF"):
        raise _bad("glb")
    raw_views = answer.get("views")
    if not isinstance(raw_views, list) or len(raw_views) != len(VIEW_NAMES):
        raise _bad("views")
    views = []
    for item in raw_views:
        if not isinstance(item, dict) or item.get("mime") != "image/jpeg" or item.get("name") not in VIEW_NAMES:
            raise _bad("views")
        picture = _decoded(item.get("data"), VIEW_BYTES, "views")
        if not picture.startswith(b"\xff\xd8\xff"):
            raise _bad("views")
        views.append(View(item["name"], "image/jpeg", picture))
    if sorted(view.name for view in views) != sorted(VIEW_NAMES):
        raise _bad("views")
    facts = answer.get("facts")
    units = facts.get("units") if isinstance(facts, dict) else None
    notes = facts.get("notes") if isinstance(facts, dict) else None
    size = facts.get("size") if isinstance(facts, dict) else None
    if not isinstance(units, dict) or not isinstance(notes, list) or not _is_size(size):
        raise _bad("facts")
    codes = tuple(sorted({note for note in notes if isinstance(note, str) and _NOTE_CODE.fullmatch(note)}))
    return ConvertedDesign(kind, model, tuple(views), tuple(float(side) for side in size),
                           units.get("known") is True, codes)


def converter_from_environ(environ) -> DesignConverter:
    """HelperConverter when both settings are set, NoConverter when neither is; one without the other is a
    start-up error, so a half-set helper never looks like "not set up"."""
    url = (environ.get(URL_SETTING) or "").strip()
    key = environ.get(KEY_SETTING) or ""
    if not url and not key:
        return NoConverter()
    if not url or not key:
        raise ValueError(f"Set both {URL_SETTING} and {KEY_SETTING}, or neither.")
    return HelperConverter(url, key.encode("utf-8"))
