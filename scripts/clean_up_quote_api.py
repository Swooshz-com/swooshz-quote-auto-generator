#!/usr/bin/env python3
"""List or delete what the Quotation API no longer needs: old records, expired files, left work folders."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from webapp import server  # noqa: E402
from webapp.quote_api_cleanup import PARTS, CleanupRefused, QuoteApiCleanup  # noqa: E402


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description="List what the Quotation API no longer needs. Nothing is deleted without --apply. Needs "
                    "SQAG_MAINTENANCE_DATABASE_URL, the app's object storage settings and migration 020.")
    result.add_argument("--only", choices=PARTS, action="append",
                        help="One part; repeat for more. Default: all. work-folders covers this computer only.")
    mode = result.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Delete what the list calls removable.")
    mode.add_argument("--hold", nargs=2, metavar=("WORKSPACE", "REQUEST"), help="Keep every file of this request.")
    mode.add_argument("--release", nargs=2, metavar=("WORKSPACE", "REQUEST"), help="End a hold.")
    result.add_argument("--retry-unconfirmed", action="store_true",
                        help="With --apply: send a file delete again when the storage never answered the first.")
    return result


def run(args: argparse.Namespace) -> tuple[int, dict]:
    cleanup = QuoteApiCleanup.from_server(server)
    if args.hold or args.release:
        files = cleanup.files.set_hold(*(args.hold or args.release), held=bool(args.hold))
        return 0, {"mode": "hold" if args.hold else "release", "files": files}
    report = cleanup.run(tuple(args.only or PARTS), apply=args.apply, retry_unconfirmed=args.retry_unconfirmed)
    code = 1 if args.apply and cleanup.incomplete(report) else 0
    return code, {"mode": "apply" if args.apply else "list", **report}


def main(argv: list[str] | None = None) -> int:
    command = parser()
    args = command.parse_args(argv)
    if args.retry_unconfirmed and not args.apply:
        command.error("--retry-unconfirmed needs --apply")
    if args.only and (args.hold or args.release):
        command.error("--only does not go with --hold or --release")
    try:
        code, report = run(args)
    except CleanupRefused as refused:
        code, report = 2, {"mode": "refused", "reason": refused.reason}
    except Exception as exc:
        # The text of a database or storage error can hold an address, so only its kind is shown.
        code, report = 2, {"mode": "refused", "reason": "database_or_storage_unavailable",
                           "error": type(exc).__name__}
    print(json.dumps(report, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
