#!/usr/bin/env python3
"""Two things a release must know about live, read inside live's own container and never changed.

    running    how many jobs run now, by kind, with their age: a deploy ends them. A Re message is not among them: the app
               writes none down. A job from before the app's start was cut off, and is named apart
    3d-quotes  the ids of the quotes that hold a 3D file: an earlier version drops that file

The laptop sends this file into the container, which needs no copy of it, so an older version of the app will do
(docs/internal-uat-coolify-deploy.md, steps 8.3 and 8.5):

    Get-Content -Raw scripts\\live_read_only_facts.py | ssh.exe swooshz-vps "docker exec -i <live container> bash -lc 'python - running'"

It uses the app's own database address in one read-only transaction and prints ids, counts and times only. Exit codes:
0 answered; 1 not answered, which says nothing about live; 2 wrong word.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

DATABASE_SETTING = "SQAG_DATABASE_URL"
# webapp/forensics.py NON_TERMINAL_RUN_STATES and webapp/model_intake.py STAFF_DESIGN_FORMATS. Written here because the
# version in the container may not have them; a test keeps both equal.
RUNNING_STATES = ("received", "queued", "running")
DESIGN_TYPES = ("application/x-blender", "application/vnd.autodesk.fbx", "application/x-3ds", "model/obj", "model/gltf-binary",
                "application/zip")
RUNNING_SQL = "select job_type, started_at from public.sqag_generation_runs where status = any(%s) order by started_at"
DESIGNS_SQL = ("select owner_id, max(created_at) from public.sqag_object_artifacts where owner_type = 'uploaded_reference' "
               "and status = 'active' and retention_status = 'active' and deleted_at is null and content_type = any(%s) "
               "group by owner_id order by max(created_at) desc, owner_id")


def connect(address: str) -> Any:
    import psycopg  # the app's own driver, in its image

    return psycopg.connect(address, connect_timeout=15)


def minutes_since(started: str, now: datetime) -> int:
    return int((now - datetime.fromisoformat(started.replace("Z", "+00:00"))).total_seconds() // 60)


def app_start(now: datetime) -> datetime | None:
    """When the first program of this container, the app, began; None where that cannot be read."""
    try:
        ticks = int(Path("/proc/1/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()[19])
        up = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
        return now - timedelta(seconds=up - ticks / os.sysconf("SC_CLK_TCK"))
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def running(rows: list[tuple[str, str]], now: datetime, began: datetime | None) -> list[str]:
    """Jobs live in the app's own process, so one from before its start ended with the process before it. The app closes
    such a row only at a later start and only when it is 15 minutes old, so it can stand here for weeks."""
    old = [row for row in rows if began and datetime.fromisoformat(row[1].replace("Z", "+00:00")) < began]
    now_running = [row for row in rows if row not in old]
    lines = [f"{len(now_running)} running now"]
    lines += [f"  {kind}, for {minutes_since(started, now)} minutes" for kind, started in now_running]
    if old:
        lines.append(f"{len(old)} cut off by a deploy or restart: not running, do not wait for it")
        lines += [f"  {kind}, begun {minutes_since(started, now)} minutes ago" for kind, started in old]
    if began is None:
        lines.append("The app's start is not known: a line older than live's container is not running.")
    return [*lines, "A Re message is not counted, and a deploy ends one too."]


def designs(rows: list[tuple[str, str]], _now: datetime, _began: datetime | None) -> list[str]:
    return [f"{len(rows)} quotes hold a 3D file"] + [f"  {quote}, added {added}" for quote, added in rows]


QUESTIONS: Mapping[str, tuple[str, tuple[str, ...], Callable[[list, datetime, datetime | None], list[str]]]] = {
    "running": (RUNNING_SQL, RUNNING_STATES, running), "3d-quotes": (DESIGNS_SQL, DESIGN_TYPES, designs)}


def main(argv: list[str], env: Mapping[str, str], connector: Callable[[str], Any] = connect, now: datetime | None = None,
         app_start: Callable[[datetime], datetime | None] = app_start) -> int:
    if len(argv) != 1 or argv[0] not in QUESTIONS:
        print(f"say one of: {', '.join(QUESTIONS)}", file=sys.stderr)
        return 2
    statement, values, words = QUESTIONS[argv[0]]
    try:
        with connector(env[DATABASE_SETTING].strip()) as connection:
            connection.read_only = True
            rows = connection.execute(statement, (list(values),)).fetchall()
        now = now or datetime.now(timezone.utc)
        print("\n".join(words(rows, now, app_start(now))))
        return 0
    except Exception as exc:  # the type only: a driver's message can hold the address
        print(f"not answered: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
