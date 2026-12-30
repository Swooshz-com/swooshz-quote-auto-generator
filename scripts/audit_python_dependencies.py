"""Audit the pinned Python dependencies with pip-audit, as CI's "Audit Python dependencies" step.

One finding is skipped, up to and including 6 Jan 2027 (UTC): GHSA-rr9w-vmjp-9cg9
(CVE-2026-137940) in Pillow 13.0.0, which has no fixed version yet. It needs Pillow's
image maths module, which no Python file here uses;
`tests/test_audit_python_dependencies.py` fails if one starts to. From 7 Jan 2027 the
audit runs with no exception. The pull request that raises Pillow to a fixed version
removes the skip and that test file.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
SKIPPED_ADVISORY = "GHSA-rr9w-vmjp-9cg9"
LAST_SKIP_DAY = date(2027, 1, 6)


def audit_command(now: datetime) -> list[str]:
    command = [sys.executable, "-m", "pip_audit", "-r", "requirements.txt", "--strict"]
    if now.astimezone(timezone.utc).date() <= LAST_SKIP_DAY:
        command += ["--ignore-vuln", SKIPPED_ADVISORY]
    return command


def main(now: datetime | None = None) -> int:
    command = audit_command(now or datetime.now(timezone.utc))
    print("Running:", *command[1:], flush=True)
    return subprocess.run(command, cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
