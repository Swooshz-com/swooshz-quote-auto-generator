"""Download the Blender helper's pinned outside files into a folder and check every one by SHA-256.

    python scripts/fetch_blender_helper_dist.py .tmp/blender-dist

Reads blender_helper/dist.lock (SHA-256, file name, https address per line). A file already in the folder with
the right hash is kept (CI restores the folder from its cache); anything else is downloaded again and checked.
When the pinned address turns this computer away or drops the download, the same file is fetched from a mirror
(MIRRORS) and checked against the same hash. Exits non-zero, naming the file, if every address fails, if the
pinned address no longer has the file, or if a hash does not match. The image build checks the same hashes again
(blender_helper/Dockerfile), so a stale or altered cache never reaches the image.
"""
from __future__ import annotations

import hashlib
import http.client
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "blender_helper" / "dist.lock"
# A plain client name: extensions.blender.org refuses Python's default one.
USER_AGENT = "sqag-blender-helper-fetch/1"
# Public mirrors of Blender's release folder, asked in this order. download.blender.org answers some of GitHub's
# runners with a browser check (HTTP 403 on every path, about 1 in 4 on 15 Dec 2026), so asking it again cannot help.
MIRRORS = {"https://download.blender.org/release/": (
    "https://mirrors.ocf.berkeley.edu/blender/release/",
    "https://ftp.nluug.nl/pub/graphics/blender/release/",
)}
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


def addresses(url):
    """The pinned address, then the same file on each mirror of its host."""
    return [url] + [mirror + url[len(home):] for home, mirrors in MIRRORS.items() if url.startswith(home)
                    for mirror in mirrors]


def turned_away(error):
    """Whether the host refused this computer or dropped the download, which says nothing about the file. Any
    other HTTP answer (404: the pinned file is gone) is about the file."""
    return not isinstance(error, urllib.error.HTTPError) or error.code in (403, 408, 429) or error.code >= 500


def save(url, path, opener):
    """Writes what the address sends to path; ConnectionError when it ends before its stated length."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with open(path, "wb") as out, opener(request, timeout=120) as response:
        shutil.copyfileobj(response, out, 1024 * 1024)
        length = response.headers.get("Content-Length")
        if length is not None and out.tell() < int(length):
            raise ConnectionError("the download was cut off")


def download(name, url, expected, path, opener):
    """Saves the pinned file to path from the first address that serves it and returns that address's host. Bytes
    that do not match the pin stop everything: they are never a reason to ask another address."""
    failures = []
    for address in addresses(url):
        host = urllib.parse.urlsplit(address).hostname
        try:
            save(address, path, opener)
        except (OSError, http.client.HTTPException) as error:
            failures.append(f"{host}: {error}")
            if address == url and not turned_away(error):
                break
            continue
        if sha256(path) != expected:
            raise SystemExit(f"{name}: the file from {host} does not match its pinned SHA-256")
        return host
    raise SystemExit(f"{name}: could not be downloaded ({'; '.join(failures)})")


def fetch(folder: Path, lock_text: str, opener=urllib.request.urlopen):
    folder.mkdir(parents=True, exist_ok=True)
    for expected, name, url in entries(lock_text):
        target = folder / name
        if target.is_file() and sha256(target) == expected:
            print(f"kept {name}")
            continue
        handle, partial = tempfile.mkstemp(dir=folder, prefix=".partial-")
        os.close(handle)
        try:
            host = download(name, url, expected, partial, opener)
            os.replace(partial, target)
            print(f"fetched {name} from {host}")
        finally:
            if os.path.exists(partial):
                os.remove(partial)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    fetch(Path(sys.argv[1]), LOCK.read_text(encoding="ascii"))
