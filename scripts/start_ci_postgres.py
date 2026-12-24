"""Start CI's disposable PostgreSQL 17 from the first registry that serves its image.

    python scripts/start_ci_postgres.py

Every public registry refuses GitHub's shared runners now and then, and a job's `services:` block takes one
image and fails before any step runs. On 24 Dec 2026 Docker Hub stopped two jobs that way and Amazon's
registry one. So the jobs that need the database run this step: it asks each registry in SOURCES in turn for
the same official image, by the digest scripts/ci_postgres/Dockerfile pins, so a registry that holds any
other image cannot serve it. Then it starts the database and waits until it answers.

Reads SQAG_TEST_POSTGRES_USER, SQAG_TEST_POSTGRES_DB and SQAG_TEST_POSTGRES_PORT, as the tests do. The database
is for this runner only: it holds test data, takes any password and goes when the runner does.

Exit codes: 0 the database answers; 1 no registry served the image, or the database did not start.
Standard library only.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import sys
import time

PIN = Path(__file__).resolve().parent / "ci_postgres" / "Dockerfile"
# The official image, as each registry names it. Docker Hub is where the other two copy it from.
SOURCES = ("public.ecr.aws/docker/library/postgres", "mirror.gcr.io/library/postgres", "docker.io/library/postgres")
NAME = "sqag-ci-postgres"
SETTINGS = ("SQAG_TEST_POSTGRES_USER", "SQAG_TEST_POSTGRES_DB", "SQAG_TEST_POSTGRES_PORT")
# A download takes about 5 s on a runner.
PULL_SECONDS = 90.0
READY_SECONDS = 90.0
COMMAND_SECONDS = 30.0


class StartError(Exception):
    """The database cannot start; the message says why in plain words."""


class Docker:
    """The docker program, one command at a time, each with a time limit."""

    def __init__(self, program=("docker",)):
        self.program = tuple(program)

    def run(self, *args, seconds=COMMAND_SECONDS):
        """Return (whether it worked, what it printed)."""
        try:
            done = subprocess.run([*self.program, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=seconds)
        except subprocess.TimeoutExpired:
            return False, f"no answer in {seconds:.0f} s"
        except OSError as error:
            return False, f"docker did not run: {error.strerror}"
        return done.returncode == 0, done.stdout.strip()


def last_line(text):
    return (text.splitlines() or ["no reason given"])[-1]


def pinned_digest(text):
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    pin = re.fullmatch(r"FROM postgres:17@(sha256:[0-9a-f]{64})", lines[0]) if len(lines) == 1 else None
    if not pin:
        raise StartError(f"{PIN.name} in {PIN.parent.name} must hold one line: FROM postgres:17@sha256:<digest>")
    return pin.group(1)


def download(docker, digest, seconds):
    """Return the image, by digest, from the first registry that serves it."""
    refused = []
    for number, source in enumerate(SOURCES, start=1):
        started = time.monotonic()
        served, output = docker.run("pull", "--quiet", f"{source}@{digest}", seconds=seconds)
        if served:
            print(f"Try {number} of {len(SOURCES)}: {source} served {digest} in {time.monotonic() - started:.0f} s.", flush=True)
            return f"{source}@{digest}"
        reason = last_line(output)
        print(f"Try {number} of {len(SOURCES)}: {source} did not serve it: {reason}", flush=True)
        refused.append(f"{source} ({reason})")
    raise StartError(f"no registry served the test database's image {digest}: " + "; ".join(refused))


def start(docker, image, user, database, port):
    started, output = docker.run(
        "run", "--detach", "--name", NAME, "--env", f"POSTGRES_USER={user}", "--env", f"POSTGRES_DB={database}",
        "--env", "POSTGRES_HOST_AUTH_METHOD=trust", "--publish", f"{port}:5432", image)
    if not started:
        raise StartError(f"the test database did not start: {last_line(output)}")


def wait_until_it_answers(docker, user, database, seconds, pause):
    """Ask over the network: while the image sets itself up, it answers on its local socket only."""
    started = time.monotonic()
    while not docker.run("exec", NAME, "pg_isready", "-h", "127.0.0.1", "-U", user, "-d", database)[0]:
        if time.monotonic() - started > seconds:
            print(docker.run("logs", "--tail", "30", NAME)[1], flush=True)
            raise StartError(f"the test database did not answer in {seconds:.0f} s; its last log lines are above")
        time.sleep(pause)
    print(f"The test database answers after {time.monotonic() - started:.0f} s.", flush=True)


def main(docker=None, pull_seconds=PULL_SECONDS, ready_seconds=READY_SECONDS, pause=1.0):
    docker = docker or Docker()
    try:
        values = [os.environ.get(name, "").strip() for name in SETTINGS]
        missing = [name for name, value in zip(SETTINGS, values) if not value]
        if missing:
            raise StartError("not set: " + ", ".join(missing))
        user, database, port = values
        image = download(docker, pinned_digest(PIN.read_text(encoding="utf-8")), pull_seconds)
        start(docker, image, user, database, port)
        wait_until_it_answers(docker, user, database, ready_seconds, pause)
    except StartError as error:
        print(f"::error::{error}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
