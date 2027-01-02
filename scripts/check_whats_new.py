#!/usr/bin/env python3
"""Check the staff release notes file (`webapp/whats_new.json`) with the same reader the app uses.

Prints one line: the file is fine (and how many entries it has), or the first rule it breaks, by
entry, place and change number, without quoting the entry. Exits 0 when fine, 1 when not.
`tests/test_whats_new.py` runs this on the repository's own file, so CI refuses a bad entry.

`--release <candidate commit>` is the release preflight (docs/internal-uat-coolify-deploy.md, step 1). It reads the
file as the candidate commit holds it, and also refuses it unless the newest entry is dated after the release live
runs and is newer than the newest entry live already has: an entry may be dated ahead of its release, so the day alone
does not show that the candidate has one of its own. Of live's own notes only the dates are read, so they may be in the
format of an earlier release. Live's release is the source commit named by the image pin on
origin's `deployment/internal` branch; its date is that commit's day in Singapore, where entries are dated. It fetches
that branch itself, so an old copy of the pin is never trusted; everything else comes from local Git. Anything it cannot
fetch or read is refused, never passed.

A fix to a release from before What's New existed needs no entry, and says so. Git decides that, not an option: neither
the candidate nor the commit live runs has the notes file anywhere in its history. A file that was deleted or dropped
in a merge is still in the history, so that candidate is refused. So is every candidate while live is such a commit: what
staff already read is then not in live's file, and only a person can compare it.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import datetime as dt
import os
import re
import signal
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.live_rollback import BRANCH, COMMIT_RE, COMPOSE, SOURCE_LINE  # noqa: E402
from webapp.whats_new import (  # noqa: E402
    DEFAULT_PATH, SINGAPORE, WhatsNewEntry, WhatsNewError, WhatsNewSource, newest_date, parse_whats_new, singapore_today,
    within_size,
)

NOTES = DEFAULT_PATH.relative_to(ROOT).as_posix()
GIT_LIMIT_SECONDS = 30
PIN_SOURCE = re.compile("^" + re.escape(SOURCE_LINE.strip()).replace(re.escape("{}"), "(.*)") + "$", re.MULTILINE)


# Settings that point Git at another repository, hide part of its history or change how it reads a path. A Git hook or a
# shell may leave one set; each can change the answer, so Git never sees them.
GIT_PATH_SETTINGS = frozenset((
    "GIT_DIR", "GIT_COMMON_DIR", "GIT_CEILING_DIRECTORIES", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_SHALLOW_FILE",
    "GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS",
))


class ProcessGroup:
    """Linux and macOS: the command leads its own session, so its group holds every program it starts."""

    popen_options = {"start_new_session": True}

    def hold(self, process: subprocess.Popen) -> None:
        pass  # the session began with the process

    def stop(self, process: subprocess.Popen) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)

    def close(self) -> None:
        pass


class WindowsJob:
    """Windows: a job holds every program the command starts. Following parents instead misses one started through a
    shell, because the shell in between has already ended."""

    popen_options = {"creationflags": 0x4}  # CREATE_SUSPENDED: it starts nothing before the job holds it

    def __init__(self) -> None:
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        self._job = wintypes.HANDLE(self._kernel32.CreateJobObjectW(None, None))
        if not self._job:
            raise ctypes.WinError(ctypes.get_last_error())

    def hold(self, process: subprocess.Popen) -> None:
        handle = wintypes.HANDLE(int(process._handle))
        if not self._kernel32.AssignProcessToJobObject(self._job, handle):
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.WinDLL("ntdll").NtResumeProcess(handle):
            raise OSError("the suspended command could not be resumed")

    def stop(self, process: subprocess.Popen) -> None:
        self._kernel32.TerminateJobObject(self._job, 1)

    def close(self) -> None:
        self._kernel32.CloseHandle(self._job)


def run_within(command: list[str], seconds: float, environment: dict[str, str]) -> tuple[int, bytes]:
    """The command's exit code and output. Past the limit it is stopped with every program it started: git leaves the
    network to a helper that outlives it, and on Windows keeps anyone reading git's output waiting."""
    with contextlib.closing(WindowsJob() if os.name == "nt" else ProcessGroup()) as started:
        process = subprocess.Popen(command, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   **started.popen_options)
        try:
            started.hold(process)
            output, _ = process.communicate(timeout=seconds)
        except BaseException:  # the limit, or Ctrl+C
            started.stop(process)
            process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.communicate(timeout=10)
            raise
    return process.returncode, output


class ReleaseNotes:
    """The notes a candidate commit carries and the day of the release live runs, both from one Git repository."""

    def __init__(self, repository: Path) -> None:
        self._repository = repository

    def require_whole_history(self) -> None:
        if self._git("this repository", "Check --repository.", "rev-parse", "--is-shallow-repository").strip() != b"false":
            raise WhatsNewError("this clone holds only part of the history. Run: git fetch --unshallow origin")

    def require_commit(self, what: str, commit: str) -> None:
        # Git answers a tree's or a file's id with an empty history, which would read as "never had the notes file".
        if self._git(what, f"Run: git fetch origin {commit}", "cat-file", "-t", commit).strip() != b"commit":
            raise WhatsNewError(f"the id given as {what} is not a commit.")

    def ever_had_notes(self, what: str, commit: str) -> bool:
        # --full-history also follows the side of a merge whose notes file the merge dropped. ":/" reads the path from
        # the top of the repository, whichever of its folders --repository names. --no-show-signature, here and for the
        # release day: with log.showSignature in someone's Git settings, a signed commit prints its signature check first.
        return bool(self._git(what, f"Run: git fetch origin {commit}",
                              "log", "-1", "--no-show-signature", "--full-history", "--format=%H", commit, "--", f":/{NOTES}"))

    def entries(self, commit: str) -> tuple[WhatsNewEntry, ...]:
        raw = self._git(f"{NOTES} in the candidate", "Put the file back before building.", "show", f"{commit}:{NOTES}")
        return parse_whats_new(within_size(raw), singapore_today())

    def live_newest_date(self, commit: str) -> str:
        """The date of the newest note staff can already read. "" where there is none: live's history never held the
        file, or the file is there with an empty list."""
        what, advice = "the notes of the commit live runs", f"Run: git fetch origin {commit}"
        if not self._git(what, advice, "ls-tree", "--full-tree", "--name-only", commit, "--", NOTES):
            if self.ever_had_notes("the commit live runs", commit):
                raise WhatsNewError(f"the commit live runs no longer has {NOTES}, but its history does, so staff may already "
                                    "have read this candidate's newest entry. Compare it by hand with the last notes in "
                                    "that history, and ask the owner before building.")
            return ""
        raw = self._git(what, advice, "show", f"{commit}:{NOTES}")
        try:
            return newest_date(within_size(raw))
        except WhatsNewError as exc:
            raise WhatsNewError(f"in {what}: {exc}") from None

    def live_commit(self) -> str:
        advice = f"Run: git fetch origin {BRANCH}"
        tracking = f"refs/remotes/origin/{BRANCH}"
        self._git("live's image pin", advice, "fetch", "--quiet", "origin", f"+refs/heads/{BRANCH}:{tracking}")
        pin = self._git("live's image pin", advice, "show", f"{tracking}:{COMPOSE.as_posix()}")
        sources = PIN_SOURCE.findall(pin.decode("utf-8", "replace").replace("\r\n", "\n"))
        if len(sources) != 1 or not COMMIT_RE.fullmatch(sources[0]):
            raise WhatsNewError("live's image pin does not name exactly one full source commit.")
        return sources[0]

    def release_day(self, commit: str) -> dt.date:
        seconds = self._git("the commit live runs", f"Run: git fetch origin {commit}",
                            "show", "-s", "--no-show-signature", "--format=%ct", commit)
        return dt.datetime.fromtimestamp(int(seconds), SINGAPORE).date()

    def _git(self, what: str, advice: str, *args: str) -> bytes:
        environment = {name: value for name, value in os.environ.items() if name not in GIT_PATH_SETTINGS}
        # The history as it was committed: a graft file or a replace ref in the clone can show a commit without what came
        # before it. An empty graft file stands in for the clone's own, .git/info/grafts.
        environment["GIT_GRAFT_FILE"] = os.devnull
        try:
            code, output = run_within(["git", "--no-replace-objects", "-C", str(self._repository), *args], GIT_LIMIT_SECONDS,
                                      environment)
        except (OSError, subprocess.TimeoutExpired):
            code, output = 1, b""
        if code:
            raise WhatsNewError(f"{what} could not be {'fetched' if args[0] == 'fetch' else 'read'}. {advice}")
        return output


def release_line(notes: ReleaseNotes, commit: str) -> str:
    if not COMMIT_RE.fullmatch(commit):
        raise WhatsNewError("--release needs the candidate's full 40-character commit.")
    # First, so a wrong --repository is not taken for a commit that was never fetched.
    notes.require_whole_history()
    notes.require_commit("the candidate commit", commit)
    candidate_had_notes = notes.ever_had_notes("the candidate commit", commit)
    # A candidate with a broken file is told so before anything about live.
    entries = notes.entries(commit) if candidate_had_notes else ()
    live_commit = notes.live_commit()
    notes.require_commit("the commit live runs", live_commit)
    live = notes.release_day(live_commit)
    if not candidate_had_notes:
        if notes.ever_had_notes("the commit live runs", live_commit):
            raise WhatsNewError("the candidate was cut before What's New, but the release live runs has it. "
                                "Cut the candidate from that release or a later one.")
        return (f"none needed. Neither this commit nor the release live runs has ever had {NOTES}, "
                "so staff have no What's New panel.")
    if not entries or dt.date.fromisoformat(entries[0].date) <= live:
        raise WhatsNewError(f"no entry is dated after the release live runs ({live}). Add one to {NOTES} before building.")
    live_newest = notes.live_newest_date(live_commit)
    # Both dates are YYYY-MM-DD, checked by the reader, so text order is date order.
    if entries[0].date <= live_newest:
        raise WhatsNewError(f"the newest entry ({entries[0].date}) is not newer than the newest one live already has "
                            f"({live_newest}). Add one to {NOTES} before building.")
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
