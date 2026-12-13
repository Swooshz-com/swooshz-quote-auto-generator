#!/usr/bin/env python3
"""Check the staff release notes file (`webapp/whats_new.json`) with the same reader the app uses.

Prints one line: the file is fine (and how many entries it has), or the first rule it breaks, by
entry and point number, without quoting the entry. Exits 0 when fine, 1 when not.
`tests/test_whats_new.py` runs this on the repository's own file, so CI refuses a bad entry.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from webapp.whats_new import DEFAULT_PATH, WhatsNewError, WhatsNewSource  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, default=DEFAULT_PATH, help="release notes file to check")
    args = parser.parse_args(argv)
    try:
        entries = WhatsNewSource(args.file).entries()
    except WhatsNewError as exc:
        print(f"Release notes refused: {exc}")
        return 1
    print(f"Release notes OK: {len(entries)} entr{'y' if len(entries) == 1 else 'ies'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
