#!/usr/bin/env python3
"""Check the staff release notes file (`webapp/whats_new.json`) with the same reader the app uses.

Prints one line: the file is fine (and how many entries it has), or the first rule it breaks, by
entry and point number, without quoting the entry. Exits 0 when fine, 1 when not.
`tests/test_whats_new.py` runs this on the repository's own file, so CI refuses a bad entry.

`--release <candidate commit>` is the release preflight (docs/internal-uat-coolify-deploy.md, step 1). It reads the
file as the candidate commit holds it, and also refuses it unless the newest entry is dated after the release live
runs. Live's release is the source commit named by the image pin on origin's `deployment/internal` branch; its date is
that commit's day in Singapore, where entries are dated. It reads local Git only, so fetch both branches first;
anything it cannot read is refused, never passed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.live_rollback import BRANCH, COMMIT_RE, COMPOSE, SOURCE_LINE  # noqa: E402
from webapp.whats_new import (  # noqa: E402
    DEFAULT_PATH, SINGAPORE, WhatsNewEntry, WhatsNewError, WhatsNewSource, parse_whats_new, singapore_today, within_size,
)

NOTES = DEFAULT_PATH.relative_to(ROOT).as_posix()
PIN_SOURCE = re.compile("^" + re.escape(SOURCE_LINE.strip()).replace(re.escape("{}"), "(.*)") + "$", re.MULTILINE)


class ReleaseNotes:
    """The notes a candidate commit carries and the day of the release live runs, both from one Git repository."""

    def __init__(self, repository: Path) -> None:
        self._repository = repository

    def candidate_entries(self, commit: str) -> tuple[WhatsNewEntry, ...]:
        if not COMMIT_RE.fullmatch(commit):
            raise WhatsNewError("--release needs the candidate's full 40-character commit.")
        raw = self._git("the candidate's release notes file", "show", f"{commit}:{NOTES}")
        return parse_whats_new(within_size(raw), singapore_today())

    def live_release_day(self) -> dt.date:
        pin = self._git("live's image pin", "show", f"refs/remotes/origin/{BRANCH}:{COMPOSE.as_posix()}")
        sources = PIN_SOURCE.findall(pin.decode("utf-8", "replace").replace("\r\n", "\n"))
        if len(sources) != 1 or not COMMIT_RE.fullmatch(sources[0]):
            raise WhatsNewError("live's image pin does not name exactly one full source commit.")
        seconds = self._git("the commit live runs", "show", "-s", "--format=%ct", f"{sources[0]}^{{commit}}")
        return dt.datetime.fromtimestamp(int(seconds), SINGAPORE).date()

    def _git(self, what: str, *args: str) -> bytes:
        try:
            result = subprocess.run(["git", "-C", str(self._repository), *args], capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            result = None
        if result is None or result.returncode:
            raise WhatsNewError(f"{what} could not be read. Run: git fetch origin main {BRANCH}")
        return result.stdout


def release_line(notes: ReleaseNotes, commit: str) -> str:
    entries = notes.candidate_entries(commit)
    live = notes.live_release_day()
    if not entries or dt.date.fromisoformat(entries[0].date) <= live:
        raise WhatsNewError(f"no entry is dated after the release live runs ({live}). Add one to {NOTES} before building.")
    return f"{counted(entries)}, the newest ({entries[0].date}) after the release live runs ({live})."


def counted(entries: tuple[WhatsNewEntry, ...]) -> str:
    return f"{len(entries)} entr{'y' if len(entries) == 1 else 'ies'}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--file", type=Path, default=DEFAULT_PATH, help="release notes file to check")
    source.add_argument("--release", metavar="COMMIT", help="check this candidate commit's notes for a release")
    parser.add_argument("--repository", type=Path, default=ROOT, help="repository --release reads (default: this one)")
    args = parser.parse_args(argv)
    try:
        if args.release is not None:
            line = release_line(ReleaseNotes(args.repository), args.release)
        else:
            line = f"{counted(WhatsNewSource(args.file).entries())}."
    except WhatsNewError as exc:
        print(f"Release notes refused: {exc}")
        return 1
    print(f"Release notes OK: {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
