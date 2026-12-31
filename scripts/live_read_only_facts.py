#!/usr/bin/env python3
"""Two things a release must know about live, read inside live's own container and never changed.

    running    how many jobs run now, by kind, with their age: a deploy ends them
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
from datetime import datetime, timezone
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


def running(rows: list[tuple[str, str]], now: datetime) -> list[str]:
    lines = [f"{len(rows)} running now"]
    lines += [f"  {kind}, for {minutes_since(started, now)} minutes" for kind, started in rows]
    return lines


def designs(rows: list[tuple[str, str]], _now: datetime) -> list[str]:
    return [f"{len(rows)} quotes hold a 3D file"] + [f"  {quote}, added {added}" for quote, added in rows]


QUESTIONS: Mapping[str, tuple[str, tuple[str, ...], Callable[[list, datetime], list[str]]]] = {
    "running": (RUNNING_SQL, RUNNING_STATES, running), "3d-quotes": (DESIGNS_SQL, DESIGN_TYPES, designs)}


def main(argv: list[str], env: Mapping[str, str], connector: Callable[[str], Any] = connect, now: datetime | None = None) -> int:
    if len(argv) != 1 or argv[0] not in QUESTIONS:
        print(f"say one of: {', '.join(QUESTIONS)}", file=sys.stderr)
        return 2
    statement, values, words = QUESTIONS[argv[0]]
    try:
        with connector(env[DATABASE_SETTING].strip()) as connection:
            connection.read_only = True
            rows = connection.execute(statement, (list(values),)).fetchall()
        print("\n".join(words(rows, now or datetime.now(timezone.utc))))
        return 0
    except Exception as exc:  # the type only: a driver's message can hold the address
        print(f"not answered: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
