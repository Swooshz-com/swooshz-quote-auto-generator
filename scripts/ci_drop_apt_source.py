"""Drop the apt source files of one host before a CI job runs apt-get.

Usage: sudo python scripts/ci_drop_apt_source.py --host HOST [--apt-dir DIR]

GitHub's Ubuntu runner image ships a packages.microsoft.com apt source the CI
jobs never install from. When that host answers 403, `apt-get update` exits
100 and the job fails before any test runs (seen on at least nine CI runs on 14 Dec 2026).
Every CI step that runs apt-get, or `playwright install --with-deps`, which
runs it, comes after this script, so apt never asks that host.

It reads `sources.list` and the `.list` (one-line) and `.sources` (deb822)
files in `sources.list.d`, the only files apt reads there, and deletes each file
whose every active entry fetches from HOST. It refuses, and deletes nothing,
when HOST is in `sources.list` itself or shares a file with another host, as
there is no whole file to drop. It then reads the sources again and fails if
any active entry still fetches from HOST. It never touches other hosts, so a
real install failure still fails the job.

Exit codes: 0 done (also when no source uses HOST), 1 a source still uses
HOST after the drop, 2 refused. Standard library only.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit


class AptSourceError(Exception):
    """A refusal with a plain reason; nothing has been deleted."""


class AptSources:
    """The apt source files under one apt directory and the hosts they fetch from."""

    def __init__(self, apt_dir: Path):
        self.apt_dir = Path(apt_dir)

    def main_list(self) -> Path:
        return self.apt_dir / "sources.list"

    def files(self):
        """Every file apt reads sources from, main list first."""
        found = [self.main_list()] if self.main_list().is_file() else []
        parts = self.apt_dir / "sources.list.d"
        if parts.is_dir():
            found += sorted(path for path in parts.iterdir()
                            if path.is_file() and path.suffix in (".list", ".sources"))
        return found

    @staticmethod
    def one_line_uris(text: str):
        """The URI of each active line of a one-line style file."""
        uris = []
        for line in text.splitlines():
            tokens = line.split("#", 1)[0].split()
            if len(tokens) < 2 or tokens[0] not in ("deb", "deb-src"):
                continue
            rest = tokens[1:]
            if rest[0].startswith("["):
                while rest and not rest[0].endswith("]"):
                    rest = rest[1:]
                rest = rest[1:]
            if rest:
                uris.append(rest[0])
        return uris

    @staticmethod
    def deb822_uris(text: str):
        """The URIs of each enabled stanza of a deb822 style file."""
        uris = []
        for stanza in re.split(r"\n[ \t]*\n", text):
            fields, key = {}, None
            for line in stanza.splitlines():
                if line.startswith("#") or not line.strip():
                    continue
                if line[0] in " \t" and key:
                    fields[key] += " " + line.strip()
                    continue
                key, _, value = line.partition(":")
                key = key.strip().lower()
                fields[key] = value.strip()
            if fields.get("enabled", "yes").lower() == "no":
                continue
            uris += fields.get("uris", "").split()
        return uris

    def uris(self, path: Path):
        text = path.read_text(encoding="utf-8", errors="replace")
        return self.deb822_uris(text) if path.suffix == ".sources" else self.one_line_uris(text)

    @staticmethod
    def host_of(uri: str) -> str:
        return (urlsplit(uri).hostname or "").lower()

    def using(self, host: str):
        """{file: (hosts of its active entries)} for each file with an entry fetching from host."""
        host = host.lower()
        result = {}
        for path in self.files():
            hosts = [self.host_of(uri) for uri in self.uris(path)]
            if host in hosts:
                result[path] = hosts
        return result

    def drop(self, host: str):
        """Delete each file that fetches only from host; refuse before deleting anything."""
        host = host.lower()
        using = self.using(host)
        for path, hosts in using.items():
            if path == self.main_list():
                raise AptSourceError(f"{path} uses {host}; this script drops only whole files in sources.list.d")
            if set(hosts) != {host}:
                raise AptSourceError(f"{path} mixes {host} with other hosts; there is no whole file to drop")
        for path in using:
            path.unlink()
        return sorted(using)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", required=True, help="the apt host to stop using, e.g. packages.microsoft.com")
    parser.add_argument("--apt-dir", default="/etc/apt", type=Path)
    args = parser.parse_args(argv)
    host = args.host.strip().lower()
    if not host or "/" in host or ":" in host:
        print(f"Refused: --host must be a bare host name, not {args.host!r}", file=sys.stderr)
        return 2
    sources = AptSources(args.apt_dir)
    try:
        dropped = sources.drop(host)
    except AptSourceError as error:
        print(f"Refused, nothing deleted: {error}", file=sys.stderr)
        return 2
    for path in dropped:
        print(f"Dropped apt source {path} ({host})")
    if not dropped:
        print(f"No apt source in {args.apt_dir} uses {host}")
    left = sources.using(host)
    if left:
        print(f"Still using {host} after the drop: {', '.join(map(str, left))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
