"""CI's Python dependency audit skips one Pillow advisory, up to and including 6 Jan 2027 (UTC).

These tests run `scripts/audit_python_dependencies.py` against a stand-in
`pip_audit` that reads the same options as pip-audit 2.9.0, drops the findings
named by `--ignore-vuln` and fails on any that are left. CI runs the real
pip-audit in the `Audit Python dependencies` step.

The skip is safe only while no Python file here uses Pillow's image maths
module, so the last class fails when a tracked one names it. The scan reads
plain text, so this file and the script never write the module's name in full.
The pull request that raises Pillow to a fixed version removes the skip and
this file.
"""

from __future__ import annotations

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts import audit_python_dependencies as audit
from tests.test_ci_coverage_matrix import job_parts, split_workflow


ROOT = Path(__file__).resolve().parents[1]
PILLOW_ADVISORY = "GHSA-rr9w-vmjp-9cg9"
OTHER_ADVISORY = "GHSA-0000-0000-0000"
FIRST_SECOND_AFTER = datetime(2027, 1, 7, tzinfo=timezone.utc)
LAST_SECOND = FIRST_SECOND_AFTER - timedelta(seconds=1)
SINGAPORE = timezone(timedelta(hours=8))
UNSAFE_MODULE = "Image" + "Math"

STAND_IN = '''
import argparse, json, os, sys
parser = argparse.ArgumentParser(prog="pip-audit", allow_abbrev=False)
parser.add_argument("-r", "--requirement", action="append", required=True)
parser.add_argument("-S", "--strict", action="store_true")
parser.add_argument("--ignore-vuln", action="append", default=[])
args = parser.parse_args()
if args.requirement != ["requirements.txt"] or not os.path.isfile("requirements.txt") or not args.strict:
    sys.exit("not the full strict audit of requirements.txt")
left = [name for name in json.loads(os.environ["STAND_IN_FINDINGS"]) if name not in args.ignore_vuln]
sys.exit(1 if left else 0)
'''


class AuditSkipTests(unittest.TestCase):
    def audit(self, now, *findings):
        """The audit's exit code when pip-audit finds these advisories at this moment."""
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "pip_audit.py").write_text(STAND_IN, encoding="utf-8")
            settings = {"PYTHONPATH": folder, "STAND_IN_FINDINGS": json.dumps(findings)}
            with mock.patch.dict(os.environ, settings), redirect_stdout(io.StringIO()):
                return audit.main(now)

    def test_the_pillow_advisory_is_skipped_up_to_the_last_second_of_6_january(self):
        self.assertEqual(self.audit(LAST_SECOND, PILLOW_ADVISORY), 0)

    def test_the_pillow_advisory_fails_the_audit_from_7_january(self):
        self.assertEqual(self.audit(FIRST_SECOND_AFTER, PILLOW_ADVISORY), 1)

    def test_the_last_day_is_counted_in_utc_whatever_the_computer_uses(self):
        self.assertEqual(self.audit(LAST_SECOND.astimezone(SINGAPORE), PILLOW_ADVISORY), 0)
        self.assertEqual(self.audit(FIRST_SECOND_AFTER.astimezone(SINGAPORE), PILLOW_ADVISORY), 1)

    def test_any_other_finding_fails_the_audit_on_both_sides_of_the_end_date(self):
        for now in (LAST_SECOND, FIRST_SECOND_AFTER):
            for findings in ((OTHER_ADVISORY,), (PILLOW_ADVISORY, OTHER_ADVISORY)):
                with self.subTest(now=now, findings=findings):
                    self.assertEqual(self.audit(now, *findings), 1)

    def test_the_same_audit_runs_on_both_sides_and_passes_when_nothing_is_found(self):
        for now in (LAST_SECOND, FIRST_SECOND_AFTER):
            with self.subTest(now=now):
                self.assertEqual(self.audit(now), 0)

    def test_ci_runs_this_audit_and_nothing_can_hide_its_result(self):
        workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        _, steps = job_parts(split_workflow(workflow)[1]["validate-checks"])
        self.assertEqual(steps["Audit Python dependencies"],
                         "      - name: Audit Python dependencies\n"
                         "        run: python scripts/audit_python_dependencies.py\n")


def files_naming_unsafe_module(root):
    """Tracked Python files under root whose text names the module, in any letter case."""
    listed = subprocess.run(["git", "ls-files", "-z", "--", "*.py"], cwd=root, check=True, capture_output=True)
    paths = [os.fsdecode(name) for name in listed.stdout.split(b"\0") if name]
    if not paths:
        raise AssertionError("git lists no Python files, so nothing was checked")
    name = UNSAFE_MODULE.lower().encode("ascii")
    return [path for path in paths if name in Path(root, path).read_bytes().lower()]


class UnsafeModuleTests(unittest.TestCase):
    def test_no_tracked_python_file_uses_the_module_the_advisory_is_about(self):
        self.assertEqual(files_naming_unsafe_module(ROOT), [],
                         f"{PILLOW_ADVISORY} is skipped only because nothing here uses this module: "
                         "remove the use, or remove the skip in scripts/audit_python_dependencies.py")

    def test_each_way_to_start_using_the_module_is_found(self):
        uses = {
            "from_pillow.py": f"from PIL import Image, {UNSAFE_MODULE}\n",
            "nested/module_path.py": f"import PIL.{UNSAFE_MODULE} as maths\n",
            "by_text.py": f"importlib.import_module('PIL.{UNSAFE_MODULE}')\n",
        }
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(["git", "init", "-q", folder], check=True, capture_output=True)
            for path, text in {**uses, "clean.py": "from PIL import Image\n"}.items():
                Path(folder, path).parent.mkdir(exist_ok=True)
                Path(folder, path).write_text(text, encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=folder, check=True, capture_output=True)
            self.assertEqual(sorted(files_naming_unsafe_module(folder)), sorted(uses))


if __name__ == "__main__":
    unittest.main()
