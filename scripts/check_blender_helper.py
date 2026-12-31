#!/usr/bin/env python3
"""Send one made-up 3D file through the app's own path to the Blender helper and print what came back.

Run it in the app's container, with the settings the app itself has. The file comes on stdin:

    docker exec -i <app container> bash -lc 'python /app/scripts/check_blender_helper.py booth.blend' < booth.blend

The settings are read by webapp/design_converter.py, the file by webapp/model_intake.py, as for a staff quote. A .glb
is read by the app itself; the helper only makes its pictures, as for a .glb that comes alone.

One JSON line on stdout. Two peaks of memory are in it, of two programs:
  helper_blender_peak_bytes  Blender, in the helper's container, for this file
  this_process_peak_bytes    this script, which holds and checks the file and the answer as the app would; the
                             running app's own memory is not in it (null where the system does not tell)

Exit codes: 0 the file was read; 1 it was refused or not sent, or no helper is set up. Nothing is stored, and neither the key nor
the helper's address is printed.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, BinaryIO, Callable, Mapping, TextIO

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from blender_helper import client as helper_client  # noqa: E402 (needs the path setup above)
from webapp import design_converter, model_intake  # noqa: E402

SCHEMA = "sqag-blender-helper-probe/v1"


class KeepsStats:
    """The app's transport, which also keeps the helper's own figures: the app throws them away."""

    def __init__(self, transport: Callable) -> None:
        self.transport = transport
        self.asked = False
        self.stats: dict[str, Any] = {}

    def __call__(self, *args: Any, **options: Any) -> Any:
        self.asked = True
        status, answer = self.transport(*args, **options)
        stats = answer.get("stats") if isinstance(answer, dict) else None
        if isinstance(stats, dict):  # numbers only: the answer is untrusted
            self.stats = {str(name): value for name, value in stats.items() if type(value) in (int, float)}
        return status, answer


def peak_memory() -> int | None:
    """The most memory this process has held, in bytes."""
    try:
        import resource
    except ImportError:  # Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def probe(name: str, data: bytes, environ: Mapping[str, str], transport: Callable = helper_client.convert) -> dict[str, Any]:
    """What the app makes of the file, or its refusal."""
    record: dict[str, Any] = {"schema": SCHEMA, "result": "refused", "file": name, "bytes": len(data)}
    try:
        made = design_converter.converter_from_environ(environ)
    except ValueError as error:  # its own words: which setting is wrong, never a value
        return {**record, "reason": str(error)}
    if isinstance(made, design_converter.NoConverter):
        return {**record, "reason": "no helper is set up for this app: both settings are empty"}
    keeps = KeepsStats(transport)
    made = design_converter.HelperConverter(environ[design_converter.URL_SETTING].strip(),
                                            environ[design_converter.KEY_SETTING].encode("utf-8"), transport=keeps)
    started = time.monotonic()
    try:
        evidence = model_intake.read_design(data, name=name, converter=made, draw_glb=True,
                                            max_bytes=model_intake.STAFF_DESIGN_FORMATS["glb"].max_bytes)
    except model_intake.IntakeRefused as refusal:
        record.update(reason=refusal.message, code=refusal.code, cause=refusal.cause)
    else:
        booth = evidence.booth
        record.update(result="read", kind=evidence.source.kind, parts=len(evidence.parts), pictures=len(evidence.views),
                      size_metres=[booth.width, booth.depth, booth.height] if booth else None,
                      sizes_trusted=evidence.sizes_trusted, notes=[str(note) for note in evidence.notes])
        if not keeps.asked:  # a design package: the app reads it alone, so it says nothing about the helper
            record.update(result="refused", reason="the app does not send this kind of file to the helper")
    record.update(seconds=round(time.monotonic() - started, 1), helper_seconds=keeps.stats.get("seconds"),
                  helper_blender_peak_bytes=keeps.stats.get("peak_memory_bytes"), this_process_peak_bytes=peak_memory())
    return record


def main(argv: list[str], environ: Mapping[str, str], stdin: BinaryIO, stdout: TextIO,
         transport: Callable = helper_client.convert) -> int:
    if len(argv) != 1 or "." not in argv[0] or "/" in argv[0]:
        print(__doc__, file=sys.stderr)
        return 2
    record = probe(argv[0], stdin.read(), environ, transport)
    print(json.dumps(record), file=stdout)
    return 0 if record["result"] == "read" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ, sys.stdin.buffer, sys.stdout))
