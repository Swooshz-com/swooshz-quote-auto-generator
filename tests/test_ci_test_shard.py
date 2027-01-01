"""The Python test leg runner and the gate that proves every test ran exactly once."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_ci_test_shards as gate  # noqa: E402
import ci_test_shard as shard  # noqa: E402

RUNNER = ROOT / "scripts" / "ci_test_shard.py"
GATE = ROOT / "scripts" / "check_ci_test_shards.py"
HEAD = "a" * 40
BUDGETS = {"schema": shard.TIMES_SCHEMA, "leg_budget_seconds": 100, "file_budget_seconds": 40,
           "file_budgets": {}, "seconds": {}}


def times(**changes):
    data = copy.deepcopy(BUDGETS)
    data.update(changes)
    return shard.TestTimes(data)


def reports(files, legs=2, seconds=None):
    """Leg reports as the runner writes them, for {path: [test ids]} dealt by plan_legs."""
    seconds = seconds or {}
    plan = shard.plan_legs(list(files), seconds, legs)
    ids = [test for tests in files.values() for test in tests]
    common = {"schema": shard.REPORT_SCHEMA, "head": HEAD, "python": "3.12.13", "of": legs,
              "discovered": {"count": len(ids), "sha256": shard.ids_digest(ids), "files": len(files)},
              "plan": plan, "plan_sha256": "p"}
    out = []
    for number, paths in enumerate(plan, start=1):
        records = [{"path": path, "seconds": seconds.get(path, 1.0), "tests": list(files[path]),
                    "fixture_skipped": [], "not_run": [], "discovered": len(files[path]),
                    "failures": 0, "errors": 0, "skipped": 0, "expectedFailures": 0,
                    "unexpectedSuccesses": 0} for path in paths]
        out.append((f"shard-{number}.json", dict(common, shard=number, files=records, skipped=[], slowest=[],
                    totals={"tests_run": sum(len(r["tests"]) for r in records), "failures": 0, "errors": 0,
                            "unexpected_successes": 0, "skipped": 0},
                    wall_seconds=1.0, ok=True, problems=[])))
    return out


FILES = {"tests/test_a.py": ["test_a.A.test_1", "test_a.A.test_2"], "tests/test_b.py": ["test_b.B.test_1"],
         "tests/test_c.py": ["test_c.C.test_1"], "tests/test_d.py": ["test_d.D.test_1", "test_d.D.test_2"]}


class PlanTest(unittest.TestCase):
    def test_every_tracked_file_lands_in_exactly_one_leg_for_1_to_8_legs(self):
        files = [f"tests/test_{index:02d}.py" for index in range(20)]
        measured = {path: float(index % 7 + 1) for index, path in enumerate(files[:15])}
        for legs in range(1, 9):
            with self.subTest(legs=legs):
                plan = shard.plan_legs(files, measured, legs)
                self.assertEqual(len(plan), legs)
                self.assertEqual(sorted(path for leg in plan for path in leg), files)
                self.assertEqual(plan, shard.plan_legs(list(reversed(files)), measured, legs))

    def test_longest_files_go_to_the_lightest_leg_and_unmeasured_files_still_run(self):
        plan = shard.plan_legs(["tests/test_big.py", "tests/test_mid.py", "tests/test_small.py", "tests/test_new.py"],
                               {"tests/test_big.py": 10, "tests/test_mid.py": 6, "tests/test_small.py": 5}, 2)
        # big (10) -> leg 1; mid (6) and small (5) -> leg 2 (11); new, at the median 6, -> the lighter leg 1.
        self.assertEqual(plan, [["tests/test_big.py", "tests/test_new.py"], ["tests/test_mid.py", "tests/test_small.py"]])

    def test_bad_leg_counts_are_refused(self):
        for legs in (0, -1, shard.MAX_LEGS + 1):
            with self.subTest(legs=legs), self.assertRaises(shard.ShardError):
                shard.plan_legs(["tests/test_a.py"], {}, legs)

    def test_times_file_needs_schema_budgets_and_reasons(self):
        self.assertEqual(times(file_budgets={"tests/test_a.py": {"seconds": 90, "reason": "x" * 20}})
                         .budget_for("tests/test_a.py"), 90)
        for change in ({"schema": "other"}, {"leg_budget_seconds": 0}, {"seconds": {"tests/test_a.py": -1}},
                       {"file_budgets": {"tests/test_a.py": {"seconds": 90, "reason": "too short"}}},
                       {"file_budgets": {"tests/test_a.py": {"seconds": 90}}}):
            with self.subTest(change=change), self.assertRaises(shard.ShardError):
                times(**change)

    def test_repository_times_file_is_valid_and_names_only_tracked_files(self):
        data = shard.TestTimes.load(ROOT / shard.DEFAULT_TIMES)
        tracked = set(shard.tracked_test_files(ROOT))
        self.assertLessEqual(set(data.seconds), tracked)
        self.assertLessEqual(set(data.file_budgets), tracked)

    def test_the_times_have_one_line_a_file_and_their_source_names_runs_only(self):
        """A note for each file clashed whenever two branches both recorded a time (#390 rows 67 and 55)."""
        text = (ROOT / shard.DEFAULT_TIMES).read_text(encoding="utf-8")
        data = json.loads(text)
        self.assertEqual(text, json.dumps(data, indent=1, ensure_ascii=False) + "\n", "not written with one entry a line")
        self.assertEqual(list(data["seconds"]), sorted(data["seconds"]))
        rule, *runs = data["source"]
        self.assertNotIn("test_", rule)
        self.assertEqual([entry for entry in runs if not re.fullmatch(r"run \d+ at [0-9a-f]{7,40}(, PR \d+)?", entry)], [],
                         "a branch that records a time adds the file's own line and nothing here")
        self.assertEqual(runs, sorted(set(runs)))

    def test_git_joins_branches_that_record_times_anywhere_in_the_list(self):
        """One branch adds a file at every other place in the list, the other at all the places between, so no two places clash.

        Only two files for the very same place do, which no list with one line a file can avoid.
        """
        repo = Path(tempfile.mkdtemp(prefix="sqag-times-"))
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        times_file = repo / "times.json"

        def git(*args, check=True):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", *args],
                                  cwd=repo, check=check, capture_output=True, text=True)

        def record(paths):
            data = json.loads(times_file.read_text(encoding="utf-8"))
            data["seconds"] = dict(sorted({**data["seconds"], **dict.fromkeys(paths, 1.0)}.items()))
            times_file.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
            git("commit", "-qam", "times")

        shutil.copyfile(ROOT / shard.DEFAULT_TIMES, times_file)
        recorded = json.loads(times_file.read_text(encoding="utf-8"))
        # A name that sorts straight after a recorded one; after the last, its line would get a comma too.
        added = [f"{path}-new" for path in list(recorded["seconds"])[:-1]]
        git("init", "-q", "-b", "main")
        git("add", "times.json")
        git("commit", "-q", "-m", "times")
        git("checkout", "-q", "-b", "other")
        record(added[::2])
        git("checkout", "-q", "main")
        record(added[1::2])
        merged = git("merge", "--no-edit", "other", check=False)
        self.assertEqual(merged.returncode, 0, merged.stdout[:300])
        joined = json.loads(times_file.read_text(encoding="utf-8"))
        self.assertEqual(joined, {**recorded, "seconds": {**recorded["seconds"], **dict.fromkeys(added, 1.0)}})

    def test_every_leg_is_planned_clear_of_its_limit(self):
        # A slow runner takes up to 1.3 x the usual time, so a leg planned near its limit fails with every test passing.
        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        legs = [int(number) for number in re.findall(r"ci_test_shard\.py --shard \S+ \S+ \S+ --of (\d+) ", workflow)]
        self.assertEqual(len(legs), 1, "ci.yml runs the Python test legs in one place")
        data = shard.TestTimes.load(ROOT / shard.DEFAULT_TIMES)
        usual = statistics.median(data.seconds.values())
        planned = [round(sum(data.seconds.get(path, usual) for path in leg))
                   for leg in shard.plan_legs(shard.tracked_test_files(ROOT), data.seconds, legs[0])]
        self.assertLessEqual(max(planned), 0.8 * data.leg_budget,
                             f"planned seconds per leg {planned}: add a leg in ci.yml, or make the slowest files shorter")


class GateTest(unittest.TestCase):
    def check(self, legs_reports, legs=2, budgets=None):
        return gate.check(legs_reports, legs, budgets or times(), HEAD)[0]

    def test_complete_legs_pass(self):
        self.assertEqual(self.check(reports(FILES)), [])

    def test_each_blocked_case_fails_with_a_plain_reason(self):
        def edited(change):
            legs = reports(FILES)
            change(legs)
            return legs

        def move_test(legs):
            legs[0][1]["files"][0]["tests"].pop()

        def duplicate_test(legs):
            legs[1][1]["files"][0]["tests"].append(legs[0][1]["files"][0]["tests"][0])

        def empty_file(legs):
            legs[0][1]["files"][0]["tests"] = []

        def other_files(legs):
            legs[0][1]["files"], legs[1][1]["files"] = legs[1][1]["files"], legs[0][1]["files"]

        def other_discovery(legs):
            legs[1][1]["discovered"] = dict(legs[1][1]["discovered"], sha256="0" * 64)

        def failed(legs):
            legs[0][1].update(ok=False, problems=["test failures or errors"])

        def errors(legs):
            legs[0][1]["totals"]["errors"] = 1

        def not_started(legs):
            legs[0][1]["files"][0]["not_run"] = ["test_x.X.test_1"]

        def other_head(legs):
            legs[1][1]["head"] = "b" * 40

        def plan_changed(legs):
            legs[1][1]["plan"] = list(reversed(legs[1][1]["plan"]))

        def class_from_another_module(legs):
            # One test file imports another file's TestCase class: unittest runs it again there,
            # under the name the import used, so the ids differ and only the module part shows it.
            legs[0][1]["files"][0]["tests"].append("tests.test_x.X.test_1")

        cases = {
            "missing leg reports: 2": reports(FILES)[:1],
            "leg 1: more than one report": reports(FILES) + reports(FILES)[:1],
            "not a readable leg report": reports(FILES) + [("junk.json", None)],
            "outside 1 to 2": reports(FILES) + [("x.json", dict(reports(FILES)[0][1], shard=3))],
            "the sets differ": edited(move_test),
            "ran more than once": edited(duplicate_test),
            "ran no tests": edited(empty_file),
            "ran other files than its plan": edited(other_files),
            "legs disagree on discovered": edited(other_discovery),
            "test failures or errors": edited(failed),
            "1 errors": edited(errors),
            "tests did not start": edited(not_started),
            "a different commit": edited(other_head),
            "legs disagree on plan": edited(plan_changed),
            "defined in another module": edited(class_from_another_module),
        }
        for reason, legs in cases.items():
            with self.subTest(reason=reason):
                problems = self.check(legs)
                self.assertTrue(any(reason in problem for problem in problems), problems)

    def test_time_budgets_fail_slow_files_and_legs(self):
        slow = reports(FILES, seconds={"tests/test_a.py": 50.0})
        measured = {"tests/test_a.py": 50.0}
        self.assertTrue(any("over its 40 s budget" in p for p in self.check(slow)))
        raised = times(file_budgets={"tests/test_a.py": {"seconds": 60, "reason": "measured on the slow runner"}},
                       seconds=measured)
        self.assertEqual(self.check(slow, budgets=raised), [])
        heavy = reports(FILES, seconds={path: 39.0 for path in FILES})
        self.assertTrue(any("leg budget" in p for p in self.check(heavy, budgets=times(leg_budget_seconds=70))))

    def test_a_file_far_over_its_recorded_time_fails(self):
        """The legs are dealt by the recorded times, so a stale one puts a leg near its limit unseen."""
        recorded = times(file_budget_seconds=90, leg_budget_seconds=200, seconds={"tests/test_a.py": 4.0})
        for path, seconds, limit in (("tests/test_a.py", 38.0, None), ("tests/test_a.py", 39.0, "4 s"),
                                     ("tests/test_b.py", 30.0, None), ("tests/test_b.py", 31.0, "no time")):
            with self.subTest(path=path, seconds=seconds):
                problems = self.check(reports(FILES, seconds={path: seconds}), budgets=recorded)
                if limit is None:
                    self.assertEqual(problems, [])
                    continue
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(f"{path} took {seconds:.0f} s, but tests/test-times.json records {limit}", problems[0])

    def test_wrong_leg_count_fails(self):
        problems = self.check(reports(FILES), legs=3)
        self.assertTrue(any("expected 3" in p for p in problems))
        self.assertTrue(any("missing leg reports: 3" in p for p in problems))

    def test_a_test_collected_outside_its_own_module_fails(self):
        for alias in ("tests.test_a.A.test_1", "test_b.B.test_1", "test_ab.A.test_1", "test_.A.test_1"):
            with self.subTest(alias=alias):
                legs = reports(FILES)
                record = next(record for _, report in legs for record in report["files"]
                              if record["path"] == "tests/test_a.py")
                record["tests"].append(alias)
                problems = self.check(legs)
                self.assertTrue(any(f"tests/test_a.py ran 1 test defined in another module, first: {alias}" in p
                                    for p in problems), problems)
        legs = reports(FILES)
        legs[0][1]["files"][0]["fixture_skipped"] = ["tests.test_x.X.test_1"]
        self.assertTrue(any("defined in another module" in p for p in self.check(legs)))

    def test_fixture_skipped_tests_count_once_as_covered(self):
        legs = reports(FILES)
        record = legs[0][1]["files"][0]
        record["fixture_skipped"], record["tests"] = record["tests"], []
        self.assertEqual(self.check(legs), [])


class EndToEndTest(unittest.TestCase):
    """The real scripts on a small git repository, against plain `python -m unittest discover`."""

    MODULES = {
        "test_alpha.py": """
            import unittest
            class Alpha(unittest.TestCase):
                def test_one(self): pass
                def test_two(self): pass
            """,
        "test_beta.py": """
            import unittest
            import helper_beta
            class Beta(unittest.TestCase):
                def test_one(self): self.assertEqual(helper_beta.VALUE, 3)
                @unittest.skip("reason kept in the report")
                def test_skipped(self): pass
            """,
        "test_gamma.py": """
            import unittest
            from scripts import tool
            class Gamma(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise unittest.SkipTest("service not configured")
                def test_one(self): pass
            class GammaRuns(unittest.TestCase):
                def test_tool(self): self.assertEqual(tool.NAME, "tool")
            """,
        "test_delta.py": """
            import unittest
            class Delta(unittest.TestCase):
                def test_one(self): pass
            """,
        "helper_beta.py": "VALUE = 3\n",
    }

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="sqag-shard-"))
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        (self.repo / "tests").mkdir()
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "tool.py").write_text('NAME = "tool"\n', encoding="utf-8")
        for name, text in self.MODULES.items():
            (self.repo / "tests" / name).write_text(textwrap.dedent(text), encoding="utf-8")
        (self.repo / "tests" / "test-times.json").write_text(json.dumps(dict(
            BUDGETS, seconds={"tests/test_alpha.py": 5, "tests/test_beta.py": 4})), encoding="utf-8")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "fixture")

    def git(self, *args):
        # A fixed identity: CI runners have no git user, and commits need one.
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       cwd=self.repo, check=True, capture_output=True)

    def run_script(self, *args):
        environment = {key: value for key, value in os.environ.items() if key != "GITHUB_STEP_SUMMARY"}
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run([sys.executable, *map(str, args)], cwd=self.repo, capture_output=True,
                              text=True, env=environment, timeout=120)

    def run_legs(self, legs):
        out = self.repo / "_logs" / f"legs-{legs}"
        results = [self.run_script(RUNNER, "--shard", number, "--of", legs, "--report", out / f"shard-{number}.json")
                   for number in range(1, legs + 1)]
        return results, out

    def test_legs_together_run_exactly_what_plain_discovery_runs(self):
        plain = self.run_script("-m", "unittest", "discover", "-s", "tests")
        self.assertEqual(plain.returncode, 0, plain.stderr)
        plain_count = int(plain.stderr.split("Ran ")[1].split(" test")[0])
        for legs in (1, 2, 3):
            with self.subTest(legs=legs):
                results, out = self.run_legs(legs)
                for result in results:
                    self.assertEqual(result.returncode, 0, result.stderr)
                checked = self.run_script(GATE, "--of", legs, "--reports", out, "--times", "tests/test-times.json")
                self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
                data = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(out.glob("*.json"))]
                started = sum(report["totals"]["tests_run"] for report in data)
                self.assertEqual(started, plain_count)
                fixture_skipped = [test for report in data for record in report["files"]
                                   for test in record["fixture_skipped"]]
                self.assertEqual(fixture_skipped, ["test_gamma.Gamma.test_one"])
                self.assertEqual(data[0]["discovered"]["count"], plain_count + 1)

    def test_a_class_imported_from_another_test_file_fails_the_gate(self):
        # The import names the class's file as tests.test_alpha, so discovery collects it again
        # in test_epsilon with new ids: tests.test_alpha.Alpha.test_one beside test_alpha.Alpha.test_one.
        (self.repo / "tests" / "test_epsilon.py").write_text(
            "import unittest\nfrom tests.test_alpha import Alpha\n"
            "class Epsilon(unittest.TestCase):\n    def test_one(self): pass\n", encoding="utf-8")
        self.git("add", "tests/test_epsilon.py")
        self.git("commit", "-q", "-m", "alias")
        plain = self.run_script("-m", "unittest", "discover", "-s", "tests", "-v")
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertIn("tests.test_alpha.Alpha.test_one", plain.stderr)
        results, out = self.run_legs(2)
        self.assertEqual([result.returncode for result in results], [0, 0])
        checked = self.run_script(GATE, "--of", 2, "--reports", out, "--times", "tests/test-times.json")
        self.assertEqual(checked.returncode, 1, checked.stdout)
        self.assertIn("tests/test_epsilon.py ran 2 tests defined in another module, first: "
                      "tests.test_alpha.Alpha.test_one", checked.stdout)

    def test_a_failing_test_fails_its_leg_and_the_gate(self):
        (self.repo / "tests" / "test_delta.py").write_text(
            "import unittest\nclass Delta(unittest.TestCase):\n    def test_one(self): self.fail('boom')\n",
            encoding="utf-8")
        self.git("commit", "-q", "-am", "fail")
        results, out = self.run_legs(2)
        self.assertEqual(sorted(result.returncode for result in results), [0, 1])
        checked = self.run_script(GATE, "--of", 2, "--reports", out, "--times", "tests/test-times.json")
        self.assertEqual(checked.returncode, 1)
        self.assertIn("test failures or errors", checked.stdout)

    def test_runner_refuses_bad_shards_untracked_and_unloadable_files(self):
        for args in (("--shard", 0, "--of", 4), ("--shard", 5, "--of", 4), ("--shard", 1, "--of", 5)):
            with self.subTest(args=args):
                result = self.run_script(RUNNER, *args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("Refused", result.stderr)
        (self.repo / "tests" / "test_untracked.py").write_text("import unittest\n", encoding="utf-8")
        result = self.run_script(RUNNER, "--shard", 1, "--of", 1)
        self.assertEqual(result.returncode, 2)
        self.assertIn("git does not track: tests/test_untracked.py", result.stderr)
        self.git("add", "tests/test_untracked.py")
        (self.repo / "tests" / "test_untracked.py").write_text("import missing_module_x\n", encoding="utf-8")
        result = self.run_script(RUNNER, "--shard", 1, "--of", 1)
        self.assertEqual(result.returncode, 2)
        self.assertIn("discovery failed to load", result.stderr)


if __name__ == "__main__":
    unittest.main()
