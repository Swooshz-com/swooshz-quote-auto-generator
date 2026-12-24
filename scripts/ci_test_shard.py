"""Run one leg of the Python test suite, split across CI jobs by measured file time.

Usage: python scripts/ci_test_shard.py --shard K --of N [--report PATH]

Discovery is exactly `python -m unittest discover -s tests` (same loader, start
folder, pattern and import path). Every leg discovers the whole suite, checks
that the discovered test files are exactly the tracked ones
(`git ls-files ':(glob)tests/test*.py'`), deals the files to N legs by the
measured times in `tests/test-times.json` (longest first into the lightest leg)
and runs only its own files, one after another in one process. The JSON report
lists every test id it started, so `scripts/check_ci_test_shards.py` can prove
that the legs together ran every discovered test exactly once.

Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
import unittest
from unittest import util as unittest_util


REPORT_SCHEMA = "sqag-test-shard-report/v1"
TIMES_SCHEMA = "sqag-test-times/v1"
START_DIR = "tests"
TRACKED_PATTERN = ":(glob)tests/test*.py"
DEFAULT_TIMES = "tests/test-times.json"
MAX_LEGS = 16
SLOWEST_LISTED = 30
SLOWEST_PRINTED = 20


class ShardError(Exception):
    """A refusal with a plain reason; the leg fails without running tests."""


def ids_digest(ids) -> str:
    """One hash of a set of test ids, the same whichever leg computes it."""
    return hashlib.sha256("\n".join(sorted(ids)).encode("utf-8")).hexdigest()


def iter_tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from iter_tests(item)
        else:
            yield item


class TestTimes:
    """Measured seconds per test file and the time budgets, read from one JSON file."""

    def __init__(self, data: dict):
        if not isinstance(data, dict) or data.get("schema") != TIMES_SCHEMA:
            raise ShardError(f"test times file must have schema {TIMES_SCHEMA}")
        seconds = data.get("seconds")
        if not isinstance(seconds, dict) or not all(
                isinstance(key, str) and isinstance(value, (int, float)) and value >= 0
                for key, value in seconds.items()):
            raise ShardError("test times file needs a 'seconds' map of file path to non-negative seconds")
        self.seconds = {key: float(value) for key, value in seconds.items()}
        self.leg_budget = self._positive(data, "leg_budget_seconds")
        self.file_budget = self._positive(data, "file_budget_seconds")
        budgets = data.get("file_budgets", {})
        if not isinstance(budgets, dict):
            raise ShardError("file_budgets must be a map")
        self.file_budgets = {}
        for path, entry in budgets.items():
            if (not isinstance(entry, dict) or set(entry) != {"seconds", "reason"} or
                    not isinstance(entry["seconds"], (int, float)) or entry["seconds"] <= 0 or
                    not isinstance(entry["reason"], str) or len(entry["reason"].strip()) < 20):
                raise ShardError(f"file budget for {path} needs seconds and a reason of at least 20 characters")
            self.file_budgets[path] = float(entry["seconds"])

    @staticmethod
    def _positive(data, key):
        value = data.get(key)
        if not isinstance(value, (int, float)) or value <= 0:
            raise ShardError(f"{key} must be a positive number")
        return float(value)

    @classmethod
    def load(cls, path) -> "TestTimes":
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError as error:
            raise ShardError(f"cannot read test times file {path}: {error.strerror}") from None
        try:
            return cls(json.loads(text))
        except json.JSONDecodeError:
            raise ShardError(f"test times file {path} is not valid JSON") from None

    def budget_for(self, path: str) -> float:
        return self.file_budgets.get(path, self.file_budget)

    def stale_above(self, path: str) -> float:
        """Seconds above which the recorded time no longer describes the file, even on a slow runner.

        A file with no recorded time counts as recorded at 0 s.
        """
        return 2 * self.seconds.get(path, 0.0) + 30


def plan_legs(files, times: dict, legs: int) -> list:
    """Deal files into legs: measured files longest first, each into the lightest leg.

    Unmeasured files follow in name order, weighted at the median measured time,
    so new files always run and spread out; the gate asks for the time of a slow one. Deterministic for the same input.
    """
    if not isinstance(legs, int) or legs < 1 or legs > MAX_LEGS:
        raise ShardError(f"number of legs must be 1 to {MAX_LEGS}")
    files = sorted(set(files))
    measured = sorted((path for path in files if path in times), key=lambda path: (-times[path], path))
    unmeasured = [path for path in files if path not in times]
    known = [times[path] for path in measured]
    nominal = statistics.median(known) if known else 1.0
    loads = [0.0] * legs
    plan = [[] for _ in range(legs)]
    for path in measured + unmeasured:
        lightest = min(range(legs), key=lambda index: (loads[index], index))
        plan[lightest].append(path)
        loads[lightest] += times.get(path, nominal)
    return [sorted(leg) for leg in plan]


def tracked_test_files(root) -> list:
    """Test files git tracks, never a folder walk, so untracked scraps cannot count."""
    result = subprocess.run(["git", "ls-files", "-z", "--", TRACKED_PATTERN], cwd=root,
                            capture_output=True, check=False)
    if result.returncode != 0:
        raise ShardError("git ls-files failed; run from a git checkout")
    return sorted(name for name in result.stdout.decode("utf-8").split("\0") if name)


class RecordingLoader(unittest.TestLoader):
    """The standard loader, noting each module discovery loads (empty ones too)."""

    def __init__(self):
        super().__init__()
        self.modules = []

    def loadTestsFromModule(self, module, *args, **kwargs):
        suite = super().loadTestsFromModule(module, *args, **kwargs)
        self.modules.append((module, suite))
        return suite


class Inventory:
    """Exactly what `python -m unittest discover -s tests` finds, keyed by tracked file path."""

    def __init__(self, root: Path, tracked: list):
        self.root = root
        loader = RecordingLoader()
        suite = loader.discover(str(root / START_DIR))
        if loader.errors:
            raise ShardError("test discovery failed to load:\n" + "\n".join(
                error.strip().splitlines()[-1] if error.strip() else "unknown error"
                for error in loader.errors))
        self.ids = [test.id() for test in iter_tests(suite)]
        if len(self.ids) != len(set(self.ids)):
            raise ShardError("discovery found the same test id twice")
        self.modules = {}
        for module, module_suite in loader.modules:
            path = Path(module.__file__).resolve().relative_to(root.resolve()).as_posix()
            if path in self.modules:
                raise ShardError(f"discovery loaded {path} twice")
            self.modules[path] = module_suite
        untracked = sorted(set(self.modules) - set(tracked))
        unloaded = sorted(set(tracked) - set(self.modules))
        if untracked:
            raise ShardError("discovered test files git does not track: " + ", ".join(untracked))
        if unloaded:
            raise ShardError("tracked test files discovery did not load: " + ", ".join(unloaded))
        counted = sum(len(list(iter_tests(s))) for s in self.modules.values())
        if counted != len(self.ids):
            raise ShardError("discovered tests sit outside the discovered test files")
        self.digest = ids_digest(self.ids)


class RecordingResult(unittest.TextTestResult):
    """The default text result, also noting which test ids started."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started = []

    def startTest(self, test):
        self.started.append(test.id())
        super().startTest(test)


class Leg:
    """Runs one leg's files in name order, each as its own top-level suite run."""

    def __init__(self, inventory: Inventory, files: list):
        self.inventory = inventory
        self.files = files
        self.records = []

    def __call__(self, result: RecordingResult):
        for path in self.files:
            suite = self.inventory.modules[path]
            tests = list(iter_tests(suite))
            before = {name: len(getattr(result, name)) for name in
                      ("failures", "errors", "skipped", "expectedFailures", "unexpectedSuccesses")}
            first = len(result.started)
            clock = time.perf_counter()
            suite(result)
            seconds = time.perf_counter() - clock
            # A finished top-level run has torn down this file's last class and module;
            # forget them so the next file does not tear them down a second time.
            result._previousTestClass = None
            started = result.started[first:]
            new_skips = result.skipped[before["skipped"]:]
            holders = {getattr(test, "description", "") for test, _ in new_skips
                       if not isinstance(test, unittest.TestCase)}
            fixture_skipped, not_run = [], []
            started_set = set(started)
            for test in tests:
                if test.id() in started_set:
                    continue
                cls = unittest_util.strclass(test.__class__)
                if (f"setUpClass ({cls})" in holders or
                        f"setUpModule ({test.__class__.__module__})" in holders):
                    fixture_skipped.append(test.id())
                else:
                    not_run.append(test.id())
            self.records.append({
                "path": path,
                "seconds": round(seconds, 3),
                "tests": started,
                "fixture_skipped": fixture_skipped,
                "not_run": not_run,
                "discovered": len(tests),
                **{name: len(getattr(result, name)) - count for name, count in before.items()},
            })


def run_leg(root: Path, shard: int, of: int, times_path, report_path, *, tracked=None, stream=None):
    """Plan, run and report one leg; returns the process exit code."""
    stream = stream or sys.stderr
    if of < 1 or of > MAX_LEGS or shard < 1 or shard > of:
        raise ShardError(f"shard must be 1 to {of} and legs 1 to {MAX_LEGS}; got shard {shard} of {of}")
    times = TestTimes.load(times_path)
    tracked = tracked_test_files(root) if tracked is None else sorted(tracked)
    if not tracked:
        raise ShardError("no tracked test files")
    plan = plan_legs(tracked, times.seconds, of)
    if any(not leg for leg in plan):
        raise ShardError(f"{of} legs leave a leg with no test files; use fewer legs")
    inventory = Inventory(root, tracked)
    files = plan[shard - 1]
    leg = Leg(inventory, files)
    # The same runner settings `python -m unittest` uses, plus the 20 slowest tests.
    runner = unittest.TextTestRunner(stream=stream, resultclass=RecordingResult,
                                     warnings=None if sys.warnoptions else "default",
                                     durations=SLOWEST_PRINTED)
    clock = time.perf_counter()
    result = runner.run(leg)
    wall = time.perf_counter() - clock
    problems = []
    for record in leg.records:
        if record["not_run"]:
            problems.append(f"{record['path']}: {len(record['not_run'])} tests did not start")
        if not record["tests"] and not record["fixture_skipped"]:
            problems.append(f"{record['path']}: no tests ran")
    if not result.wasSuccessful():
        problems.append("test failures or errors")
    durations = sorted(getattr(result, "collectedDurations", []), key=lambda item: -item[1])
    report = {
        "schema": REPORT_SCHEMA,
        "head": git_head(root),
        "python": platform.python_version(),
        "shard": shard,
        "of": of,
        "discovered": {"count": len(inventory.ids), "sha256": inventory.digest, "files": len(tracked)},
        "plan": plan,
        "plan_sha256": hashlib.sha256(json.dumps(plan).encode("utf-8")).hexdigest(),
        "files": leg.records,
        "skipped": sorted(({"id": test.id(), "reason": reason} for test, reason in result.skipped),
                          key=lambda item: item["id"]),
        "slowest": [{"id": name, "seconds": round(seconds, 3)} for name, seconds in durations[:SLOWEST_LISTED]],
        "totals": {
            "tests_run": result.testsRun,
            "test_seconds": round(sum(record["seconds"] for record in leg.records), 3),
            "failures": len(result.failures),
            "errors": len(result.errors),
            "unexpected_successes": len(result.unexpectedSuccesses),
            "skipped": len(result.skipped),
        },
        "wall_seconds": round(wall, 3),
        "ok": not problems,
        "problems": problems,
    }
    if report_path:
        report_file = Path(report_path)
        report_file.parent.mkdir(parents=True, exist_ok=True)
        report_file.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print_leg_summary(report, stream)
    return 0 if report["ok"] else 1


def git_head(root) -> str:
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def print_leg_summary(report, stream):
    stream.write(f"\nLeg {report['shard']} of {report['of']}: {len(report['files'])} files, "
                 f"{report['totals']['tests_run']} tests, {report['totals']['test_seconds']:.1f} s\n")
    for record in sorted(report["files"], key=lambda item: -item["seconds"]):
        stream.write(f"  {record['seconds']:9.1f} s  {len(record['tests']):5d} tests  {record['path']}\n")
    for problem in report["problems"]:
        stream.write(f"PROBLEM: {problem}\n")
    stream.flush()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--shard", type=int, required=True)
    parser.add_argument("--of", type=int, required=True)
    parser.add_argument("--times", default=DEFAULT_TIMES)
    parser.add_argument("--report")
    args = parser.parse_args(argv)
    root = Path.cwd()
    if not (root / START_DIR).is_dir() or not (root / ".git").exists():
        print("Run from the repository root.", file=sys.stderr)
        return 2
    # `python -m unittest` puts the working folder first on the import path; a script
    # run puts its own folder there. Match the module run so imports behave the same.
    sys.path[0] = str(root)
    try:
        return run_leg(root, args.shard, args.of, args.times, args.report)
    except ShardError as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
