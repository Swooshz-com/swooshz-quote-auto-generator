"""Check the Python test legs together: every discovered test ran exactly once.

Usage: python scripts/check_ci_test_shards.py --of N --reports DIR [--head SHA]

The gate job checks out the same commit the legs ran, so by default every leg
must report this checkout's HEAD.

Reads the N leg reports `scripts/ci_test_shard.py` wrote and fails, with a plain
reason per problem, unless: there is exactly one report per leg 1..N; every leg
saw the same head, the same discovered tests and the same plan; each leg ran
exactly its planned files; the legs together started (or skipped in a class or
module fixture) every discovered test id exactly once; each file ran only tests
whose class it defines (a TestCase class one test file imports from another runs
again there under the import's module name, so its ids differ and only the
module part shows the repeat); no test failed, errored or passed unexpectedly;
every file ran at least one test; every leg and file stayed
within the time budgets in `tests/test-times.json` (`tests/test_ci_test_shard.py`
keeps every leg planned at 80% of its budget or less); and no file took more than
twice its recorded time there plus 30 s (a file with no recorded time: 30 s),
because the legs are dealt by those times. Writes a summary to
`$GITHUB_STEP_SUMMARY` when set.

Standard library only.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path, PurePosixPath
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ci_test_shard import (  # noqa: E402
    DEFAULT_TIMES, REPORT_SCHEMA, START_DIR, ShardError, TestTimes, git_head, ids_digest)


def module_prefix(path):
    """How discovery from tests/ names a test file's module, as a test id prefix, or None."""
    try:
        relative = PurePosixPath(str(path)).relative_to(START_DIR)
    except ValueError:
        return None
    return ".".join(relative.with_suffix("").parts) + "."


def load_reports(folder) -> list:
    """Every *.json file under the folder; an unreadable one is a problem, not a skip."""
    reports = []
    for path in sorted(Path(folder).rglob("*.json")):
        try:
            reports.append((path.name, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError):
            reports.append((path.name, None))
    return reports


def check(reports, of: int, times: TestTimes, head: str | None = None):
    """Return (problems, summary rows). No problems means the legs pass together."""
    problems = []
    if of < 1:
        return [f"number of legs must be at least 1, got {of}"], []
    by_shard = {}
    for name, report in reports:
        if not isinstance(report, dict) or report.get("schema") != REPORT_SCHEMA:
            problems.append(f"{name}: not a readable leg report")
            continue
        shard = report.get("shard")
        if report.get("of") != of:
            problems.append(f"{name}: written for {report.get('of')} legs, expected {of}")
        if not isinstance(shard, int) or not 1 <= shard <= of:
            problems.append(f"{name}: leg number {shard!r} is outside 1 to {of}")
            continue
        if shard in by_shard:
            problems.append(f"leg {shard}: more than one report")
            continue
        by_shard[shard] = report
    missing = [shard for shard in range(1, of + 1) if shard not in by_shard]
    if missing:
        problems.append("missing leg reports: " + ", ".join(map(str, missing)))
    if not by_shard:
        return problems, []

    first = by_shard[min(by_shard)]
    for key in ("head", "discovered", "plan", "plan_sha256"):
        values = {json.dumps(report.get(key), sort_keys=True) for report in by_shard.values()}
        if len(values) != 1:
            problems.append(f"legs disagree on {key}")
    if head is not None and any(report.get("head") != head for report in by_shard.values()):
        problems.append("a leg ran a different commit than the one checked")
    plan = first.get("plan")
    if not isinstance(plan, list) or len(plan) != of:
        problems.append("the plan does not have one file list per leg")
        plan = [[] for _ in range(of)]
    planned = [path for leg in plan for path in leg]
    if len(planned) != len(set(planned)):
        problems.append("the plan names a test file in more than one leg")
    discovered = first.get("discovered") or {}
    if discovered.get("files") != len(planned):
        problems.append("the plan does not cover every tracked test file")

    seen = Counter()
    rows = []
    for shard in sorted(by_shard):
        report = by_shard[shard]
        files = report.get("files") or []
        ran_paths = [record.get("path") for record in files]
        expected = plan[shard - 1] if shard - 1 < len(plan) else []
        if ran_paths != expected:
            problems.append(f"leg {shard}: ran other files than its plan")
        if not report.get("ok"):
            for problem in report.get("problems") or ["leg reported failure"]:
                problems.append(f"leg {shard}: {problem}")
        totals = report.get("totals") or {}
        for key in ("failures", "errors", "unexpected_successes"):
            if totals.get(key):
                problems.append(f"leg {shard}: {totals[key]} {key.replace('_', ' ')}")
        leg_seconds = 0.0
        leg_tests = 0
        for record in files:
            path = record.get("path")
            ids = list(record.get("tests") or []) + list(record.get("fixture_skipped") or [])
            seen.update(ids)
            leg_tests += len(ids)
            if not ids:
                problems.append(f"leg {shard}: {path} ran no tests")
            prefix = module_prefix(path)
            foreign = [test for test in ids if prefix is None or not test.startswith(prefix)]
            if foreign:
                count = f"{len(foreign)} test{'s' if len(foreign) > 1 else ''}"
                problems.append(f"leg {shard}: {path} ran {count} defined in another module, first: {foreign[0]}")
            if record.get("not_run"):
                problems.append(f"leg {shard}: {path}: {len(record['not_run'])} tests did not start")
            for key in ("failures", "errors", "unexpectedSuccesses"):
                if record.get(key):
                    problems.append(f"leg {shard}: {path}: {record[key]} {key}")
            seconds = float(record.get("seconds") or 0.0)
            leg_seconds += seconds
            budget = times.budget_for(path)
            if seconds > budget:
                problems.append(f"leg {shard}: {path} took {seconds:.0f} s, over its {budget:.0f} s budget")
            if seconds > times.stale_above(path):
                recorded = f"{times.seconds[path]:.0f} s" if path in times.seconds else "no time"
                problems.append(f"leg {shard}: {path} took {seconds:.0f} s, but {DEFAULT_TIMES} records {recorded}: "
                                "record its measured time there, so the legs are dealt evenly")
        if leg_seconds > times.leg_budget:
            problems.append(f"leg {shard}: took {leg_seconds:.0f} s of tests, over the {times.leg_budget:.0f} s leg budget")
        rows.append((shard, len(files), leg_tests, leg_seconds, report.get("wall_seconds")))

    duplicates = sorted(test for test, count in seen.items() if count > 1)
    if duplicates:
        problems.append(f"{len(duplicates)} tests ran more than once, first: {duplicates[0]}")
    if not missing:
        if len(seen) != discovered.get("count") or ids_digest(seen) != discovered.get("sha256"):
            problems.append(f"legs ran {len(seen)} distinct tests, discovery found {discovered.get('count')}: "
                            "the sets differ")
    return problems, rows


def summary_markdown(reports, rows, problems) -> str:
    lines = ["### Python test legs", "", "| Leg | Files | Tests | Test seconds | Wall seconds |", "| --- | --- | --- | --- | --- |"]
    for shard, files, tests, seconds, wall in rows:
        lines.append(f"| {shard} | {files} | {tests} | {seconds:.0f} | {wall} |")
    records = [record for _, report in reports if isinstance(report, dict) for record in report.get("files") or []]
    lines += ["", "Slowest files:", "", "| File | Seconds | Tests |", "| --- | --- | --- |"]
    for record in sorted(records, key=lambda item: -float(item.get("seconds") or 0))[:15]:
        lines.append(f"| `{record.get('path')}` | {float(record.get('seconds') or 0):.0f} | {len(record.get('tests') or [])} |")
    skipped = sorted({item["id"]: item["reason"] for _, report in reports if isinstance(report, dict)
                      for item in report.get("skipped") or []}.items())
    lines += ["", f"Skipped ({len(skipped)}):", ""]
    lines += [f"- `{test}`: {reason}" for test, reason in skipped]
    lines += ["", "Result: " + ("PASS, every discovered test ran exactly once." if not problems else "FAIL")]
    lines += [f"- {problem}" for problem in problems]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--of", type=int, required=True)
    parser.add_argument("--reports", required=True)
    parser.add_argument("--times", default=DEFAULT_TIMES)
    parser.add_argument("--head", help="commit every leg must have run; default: this checkout's HEAD")
    args = parser.parse_args(argv)
    head = args.head or git_head(Path.cwd())
    if not head:
        print("FAIL: no commit to check the legs against; run in the checkout or pass --head", file=sys.stderr)
        return 1
    try:
        times = TestTimes.load(args.times)
    except ShardError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    reports = load_reports(args.reports)
    problems, rows = check(reports, args.of, times, head)
    text = summary_markdown(reports, rows, problems)
    print(text)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(text)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
