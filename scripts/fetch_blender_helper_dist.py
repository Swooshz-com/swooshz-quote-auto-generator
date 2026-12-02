"""Download the Blender helper's pinned outside files into a folder and check every one by SHA-256.

    python scripts/fetch_blender_helper_dist.py .tmp/blender-dist

Reads blender_helper/dist.lock (SHA-256, file name, https address per line). A file already in the folder with
the right hash is kept (CI restores the folder from its cache); anything else is downloaded again and checked.
Exits non-zero, naming the file, if a download fails or a hash does not match. The image build checks the same
hashes again (blender_helper/Dockerfile), so a stale or altered cache never reaches the image.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "blender_helper" / "dist.lock"
# A plain client name: extensions.blender.org refuses Python's default one.
USER_AGENT = "sqag-blender-helper-fetch/1"
_LINE = re.compile(r"([0-9a-f]{64}) ([A-Za-z0-9._-]+) (https://\S+)", re.ASCII)


def entries(text):
    found = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        match = _LINE.fullmatch(line.strip())
        if not match:
            raise SystemExit(f"Unreadable line in {LOCK.name}: {line[:80]!r}")
        found.append(match.groups())
    return found


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(folder: Path, lock_text: str, opener=urllib.request.urlopen):
    folder.mkdir(parents=True, exist_ok=True)
    for expected, name, url in entries(lock_text):
        target = folder / name
        if target.is_file() and sha256(target) == expected:
            print(f"kept {name}")
            continue
        handle, partial = tempfile.mkstemp(dir=folder, prefix=".partial-")
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with os.fdopen(handle, "wb") as out, opener(request, timeout=120) as response:
                shutil.copyfileobj(response, out, 1024 * 1024)
            if sha256(partial) != expected:
                raise SystemExit(f"{name}: downloaded file does not match its pinned SHA-256")
            os.replace(partial, target)
            print(f"fetched {name}")
        finally:
            if os.path.exists(partial):
                os.remove(partial)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    fetch(Path(sys.argv[1]), LOCK.read_text(encoding="ascii"))
