#!/usr/bin/env python3
"""The app for tests/test_rehearsal_design_file.mjs: a real analysis of a 3D file with nothing outside this computer.

Usage: design_file_harness.py <control folder> <repo root> <data> <output> <tmp> <logs> <pricing>

It is tests/internal_password_browser_harness.py on SQLite with three stand-ins, all made up:
- the 3D helper, behind the app's own client code: it takes READING_SECONDS for a file, and does not answer while the control
  folder holds "helper-stopped", nor before the folder no longer holds "helper-busy";
- the AI provider, behind the app's own request code: it answers each call with one draft and its cost;
- a page that takes a .blend, until the app's own page does; not while the control folder holds "no-3d-upload".
What reached the helper and the AI is written, a word a line, to calls.txt in the control folder.
"""
from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import internal_password_browser_harness as harness
from tests.gateway_test_support import FixtureHttpResponse, responses_envelope
from tests.test_design_converter import answer, b64
from tests.test_model_intake import glb, plan_document
from webapp import design_converter
from webapp import server as webapp
from webapp.ai_gateway import BoundedHttpsTransport
from webapp.model_readings import ModelReadings

READING_SECONDS = 3
AI_COST = 0.06
# The booth that the release's own made-up .blend holds (tests/blender_helper/make_fixtures.py).
BOOTH = glb(plan_document("y", [("comp__1__floor", (0, 0, 0), (6, 3, 0.05)), ("comp__2__back_wall", (0, 2.9, 0.05), (6, 3, 2.55))]))
PICTURE = io.BytesIO()
Image.new("RGB", (64, 48), (90, 120, 150)).save(PICTURE, "JPEG")
VIEWS = [{"name": name, "mime": "image/jpeg", "data": b64(PICTURE.getvalue())} for name in design_converter.VIEW_NAMES]
DRAFT = {"quote_basis_sections": [{"title": "Structure", "lines": [
    {"tag": "Confirm", "text": "Synthetic fascia", "quantity": 1, "unit": "nos", "confidence_pct": 80}]}], "line_items": []}
# Remove once the app's own page takes a .blend.
PAGE_TAKES_BLEND = b"""
;(() => {
  const accepts = isAcceptedReferenceFile;
  isAcceptedReferenceFile = (file = {}) => /\\.blend$/i.test(file.name || "") || accepts(file);
  document.querySelector("#imageInput").accept += ",.blend";
})();
"""


class Control:
    def __init__(self, folder: Path):
        self.folder = folder

    def says(self, name: str) -> bool:
        return (self.folder / name).exists()

    def note(self, word: str) -> None:
        with (self.folder / "calls.txt").open("a", encoding="utf-8", newline="\n") as calls:
            calls.write(word + "\n")


def main() -> int:
    control = Control(Path(sys.argv.pop(1)))

    def helper(_url, _key, kind, _data, *, timeout):
        if control.says("helper-stopped"):
            raise ConnectionRefusedError("made up: the helper is stopped")
        control.note("helper")
        time.sleep(READING_SECONDS)
        while control.says("helper-busy"):
            time.sleep(0.1)
        return 200, answer(kind, glb=b64(BOOTH), views=VIEWS, facts={"units": {"known": True, "scale_to_metres": 1.0}, "size": [6.0, 3.0, 2.55], "notes": []})

    def provider(request, **_kwargs):
        control.note("ai")
        return FixtureHttpResponse(responses_envelope(json.loads(request.data)["model"], json.dumps(DRAFT),
                                                      usage={"input_tokens": 12, "output_tokens": 8, "total_tokens": 20, "cost": AI_COST}))

    class Handler(harness.HarnessHandler):
        def do_GET(self):
            if urlparse(self.path).path != "/static/app.js" or control.says("no-3d-upload"):
                super().do_GET()
                return
            body = (webapp.STATIC_DIR / "app.js").read_bytes() + PAGE_TAKES_BLEND
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    webapp.MODEL_READINGS = ModelReadings(design_converter.HelperConverter("http://helper.test:8080", b"k" * 32, transport=helper))
    BoundedHttpsTransport.__init__ = lambda self, **_given: setattr(self, "_opener", SimpleNamespace(open=provider))
    read = webapp.read_dotenv_value
    webapp.read_dotenv_value = lambda name: "synthetic-key-no-network" if name == webapp.OPENROUTER_API_KEY_ENV_NAME else read(name)
    # Saving the pricing reference would ask the AI for matching terms, which no test here is about.
    webapp.ai_pricing_reference_metadata_enrichment = lambda _filename, items, **_kwargs: (items, [])
    harness.HarnessHandler = Handler
    sys.argv += ["--storage", "sqlite"]
    return harness.main()


if __name__ == "__main__":
    raise SystemExit(main())
