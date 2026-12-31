"""Build script tests: syntax, dry run, archive and a full build against a fake docker."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_blender_helper_container import HELPER_RUN_FLAGS

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_internal_image.sh"
BASH = shutil.which("bash")
GIT = shutil.which("git")

FAKE_DOCKER = r"""#!/usr/bin/env bash
# Fake docker for tests. Records calls and answers like the real image would.
echo "$*" >> "$FAKE_DOCKER_LOG"
if [ "$1" = "image" ] && [ "$2" = "inspect" ]; then
  case "$4" in
    *Config.User*) echo "${FAKE_USER:-10001:10001}" ;;
    *"json .Config"*) echo "{\"Env\":[\"${FAKE_HELPER_ENV:-BLENDER_VERSION=5.2.6}\"]}" ;;
    *Config.Env*) printf 'PATH=/root/.nix-profile/bin\nNIXPACKS_PATH=/app\n' ;;
    *) echo "sha256:$(printf 'a%.0s' $(seq 1 64)) 2026-11-18T02:45:52Z 7538179097" ;;
  esac
  exit 0
fi
if [ "$1 $2" = "buildx version" ]; then exit "${FAKE_BUILDX_EXIT:-0}"; fi
if [ "$1 $2" = "image history" ]; then echo "${FAKE_HISTORY:-RUN useradd helper}"; exit 0; fi
if [ "$1" = "build" ]; then exit "${FAKE_BUILD_EXIT:-0}"; fi
if [ "$1" = "run" ] && [[ "$*" == *make_fixtures.py* ]]; then
  # As make_fixtures.py: the files named after the three folders, in the folder mounted at /models.
  for arg in "$@"; do case "$arg" in *:/models:rw) models=${arg%:/models:rw} ;; esac; done
  seen=0
  for arg in "$@"; do
    if [ "$seen" -ge 4 ] && [ "$arg" != "${FAKE_MISSING_MODEL:-}" ]; then printf '%s' "$arg" > "$models/$arg"; fi
    if [ "$arg" = "--" ] || [ "$seen" -gt 0 ]; then seen=$((seen + 1)); fi
  done
  exit 0
fi
if [ "$1" = "run" ] && [ "${@: -1}" = "--version" ]; then echo "Blender ${FAKE_BLENDER:-$EXPECTED_BLENDER} LTS"; exit 0; fi
if [ "$1" = "run" ]; then
  for arg in "$@"; do
    if [ "$arg" = "nixpacks" ]; then echo "Successfully Built!"; exit 0; fi
  done
  cmd="${@: -1}"
  case "$cmd" in
    "python --version") echo "Python ${FAKE_PYTHON:-3.12.13}" ;;
    *"import server"*) echo "import-ok" ;;
    "command -v soffice") echo "/root/.nix-profile/bin/soffice" ;;
    "soffice --version"*) echo "LibreOffice 25.2.6.2" ;;
    "command -v fc-match") echo "/root/.nix-profile/bin/fc-match" ;;
    *"'Calibri:style=Bold'"*) echo "${FAKE_BOLD:-Carlito / Bold}" ;;
    *"'Calibri'"*) echo "Carlito / Regular" ;;
    *"'Arial:style=Bold'"*) echo "Liberation Sans / Bold" ;;
    *"'Arial'"*) echo "Liberation Sans / Regular" ;;
    *"tr -cd"*) echo "0" ;;
    *) echo "unexpected command" >&2; exit 9 ;;
  esac
  exit 0
fi
exit 9
"""


@unittest.skipUnless(BASH and GIT, "bash and git are required")
class BuildInternalImageTests(unittest.TestCase):
    def run_script(self, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [BASH, str(SCRIPT), *args], cwd=ROOT, env=env or os.environ.copy(), capture_output=True, text=True, timeout=120
        )

    def head(self) -> str:
        return subprocess.run([GIT, "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()

    def test_syntax(self) -> None:
        result = subprocess.run([BASH, "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_script_has_lf_line_endings(self) -> None:
        self.assertNotIn(b"\r", SCRIPT.read_bytes())

    def test_dry_run_prints_plan_without_docker(self) -> None:
        env = os.environ.copy()
        env["PATH"] = "/nonexistent-bin:" + env.get("PATH", "")
        result = self.run_script(
            "build", "--dry-run", "--commit", "a" * 40, "--tar", "/root/x.tar", "--tar-sha256", "b" * 64, env=env
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--entrypoint nixpacks docker.io/coollabsio/coolify-helper:1.0.19 build", result.stdout)
        self.assertIn("--name sqag-internal:" + "a" * 40, result.stdout)
        self.assertIn("--network none", result.stdout)

    def test_bad_arguments_are_refused(self) -> None:
        for args in (
            ("build", "--dry-run", "--commit", "abc1234", "--tar", "x", "--tar-sha256", "b" * 64),
            ("build", "--dry-run", "--commit", "a" * 40, "--tar", "x", "--tar-sha256", "nothex"),
            ("build", "--dry-run", "--commit", "a" * 40, "--tar", "x", "--tar-sha256", "b" * 64, "--workdir", "/root"),
            ("nonsense",),
        ):
            self.assertNotEqual(self.run_script(*args).returncode, 0, args)

    def make_archive(self, folder: Path) -> tuple[str, Path, str]:
        commit = self.head()
        result = self.run_script("archive", "--commit", commit, "--out", str(folder))
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(result.stdout.strip().splitlines()[-1])
        tar = Path(record["tar"])
        self.assertEqual(record["tar_sha256"], hashlib.sha256(tar.read_bytes()).hexdigest())
        self.assertEqual(record["source_commit"], commit)
        self.assertGreater(record["tar_file_count"], 50)
        return commit, tar, record["tar_sha256"]

    def fake_env(self, folder: Path, **extra: str) -> dict[str, str]:
        bin_dir = folder / "bin"
        bin_dir.mkdir(exist_ok=True)
        docker = bin_dir / "docker"
        docker.write_text(FAKE_DOCKER, encoding="utf-8")
        docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
        env["FAKE_DOCKER_LOG"] = str(folder / "docker.log")
        env.update(extra)
        return env

    def test_archive_then_build_with_fake_docker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            commit, tar, digest = self.make_archive(folder / "out")
            env = self.fake_env(folder)
            result = self.run_script(
                "build", "--commit", commit, "--tar", str(tar), "--tar-sha256", digest,
                "--workdir", str(folder / "work"), env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            record = json.loads(result.stdout.strip().splitlines()[-1])
            self.assertEqual(record["result"], "pass")
            self.assertEqual(record["failures"], [])
            self.assertEqual(record["image_tag"], f"sqag-internal:{commit}")
            self.assertTrue(record["image_id"].startswith("sha256:"))
            self.assertEqual(record["image_env_names"], ["PATH", "NIXPACKS_PATH"])
            self.assertEqual(len(record["fonts"]), 4)
            calls = (folder / "docker.log").read_text(encoding="utf-8")
            self.assertIn("--network none", calls)

    def test_font_or_python_mismatch_fails_the_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            commit, tar, digest = self.make_archive(folder / "out")
            env = self.fake_env(folder, FAKE_BOLD="DejaVu Sans / Book", FAKE_PYTHON="3.11.0")
            result = self.run_script(
                "build", "--commit", commit, "--tar", str(tar), "--tar-sha256", digest,
                "--workdir", str(folder / "work"), env=env,
            )
            self.assertNotEqual(result.returncode, 0)
            record = json.loads(result.stdout.strip().splitlines()[-1])
            self.assertEqual(record["result"], "fail")
            self.assertTrue(any("Calibri:style=Bold" in item for item in record["failures"]))
            self.assertTrue(any("python version" in item for item in record["failures"]))

    MODELS = ("booth.blend", "booth.fbx", "booth.obj", "booth.3ds", "booth.glb", "booth_heavy.blend")

    def helper_build(self, folder: Path, commit: str, tar: Path, digest: str, work: str, **fakes: str) -> tuple[int, dict | None, str]:
        """Exit code, record (None without one) and stderr of build-helper with a fake docker."""
        dist = folder / "dist"
        dist.mkdir(exist_ok=True)
        dockerfile = (ROOT / "blender_helper" / "Dockerfile").read_text(encoding="utf-8")
        expected = re.search(r"BLENDER_VERSION=([0-9.]+)", dockerfile).group(1)
        result = self.run_script(
            "build-helper", "--commit", commit, "--tar", str(tar), "--tar-sha256", digest, "--dist", str(dist),
            "--workdir", str(folder / work), env=self.fake_env(folder, EXPECTED_BLENDER=expected, **fakes),
        )
        lines = result.stdout.strip().splitlines()
        return result.returncode, json.loads(lines[-1]) if lines else None, result.stderr

    def test_build_helper_builds_checks_and_makes_the_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            commit, tar, digest = self.make_archive(folder / "out")
            code, record, err = self.helper_build(folder, commit, tar, digest, "work")
            self.assertEqual((code, record and record["failures"]), (0, []), err)
            self.assertEqual((record["result"], record["source_commit"], record["tar_sha256"]), ("pass", commit, digest))
            self.assertEqual(record["image_tag"], f"sqag-blender-helper:{commit}")
            self.assertTrue(record["image_id"].startswith("sha256:"))
            self.assertEqual(record["models"], {name: hashlib.sha256(name.encode()).hexdigest() for name in self.MODELS})
            calls = (folder / "docker.log").read_text(encoding="utf-8").splitlines()
            build = next(call for call in calls if call.startswith("build "))
            self.assertRegex(build, r"^build --build-context dist=\S+ -t sqag-blender-helper:" + commit + r" \S+/blender_helper$")
            # Blender runs on a server that serves others: the models are made within the helper's own limits.
            making = [call for call in calls if "make_fixtures.py" in call]
            self.assertEqual(len(making), 1)
            self.assertIn(f"run --rm --network none {' '.join(HELPER_RUN_FLAGS)} ", making[0])
            for call in calls:
                self.assertNotRegex(call, r"^(push|login)|hostile")
                if call.startswith("run "):
                    self.assertIn("--network none", call)

            for label, fakes, failure in (
                ("another Blender", {"FAKE_BLENDER": "5.2.5"}, "Blender's version"),
                ("another user", {"FAKE_USER": "root"}, "user 10001"),
                ("a key in the settings", {"FAKE_HELPER_ENV": "HELPER_SIGNING_KEY=planted-value"}, "name a key"),
                ("a key in the history", {"FAKE_HISTORY": "ENV HELPER_SIGNING_KEY=planted-value"}, "name a key"),
                ("a model missing", {"FAKE_MISSING_MODEL": "booth.3ds"}, "booth.3ds is missing"),
            ):
                with self.subTest(label):
                    code, record, err = self.helper_build(folder, commit, tar, digest, "work-" + label.replace(" ", "-"), **fakes)
                    self.assertEqual((code, record["result"], len(record["failures"])), (1, "fail", 1), record["failures"])
                    self.assertIn(failure, record["failures"][0])
                    self.assertNotIn("planted-value", json.dumps(record) + err)

            for label, fakes, reason in (
                ("no BuildKit", {"FAKE_BUILDX_EXIT": "1"}, "BuildKit"),
                ("a build that fails", {"FAKE_BUILD_EXIT": "1"}, "the image build failed"),
            ):
                with self.subTest(label):
                    code, record, err = self.helper_build(folder, commit, tar, digest, "work-" + label.replace(" ", "-"), **fakes)
                    self.assertEqual((code, record), (1, None))
                    self.assertIn(reason, err)

    def test_build_helper_checks_the_archive_as_build_does(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            commit, tar, digest = self.make_archive(folder / "out")
            for label, given, given_digest, reason in (("digest", commit, "0" * 64, "sha256"), ("commit", "f" * 40, digest, "header commit")):
                with self.subTest(label):
                    code, record, err = self.helper_build(folder, given, tar, given_digest, "w-" + label)
                    self.assertEqual((code, record), (1, None))
                    self.assertIn(reason, err)
                    self.assertFalse((folder / f"w-{label}").exists())
            self.assertNotIn("build ", (folder / "docker.log").read_text(encoding="utf-8").replace("buildx version", ""))

    def test_build_helper_dry_run_prints_the_plan(self) -> None:
        arguments = ("build-helper", "--dry-run", "--commit", "a" * 40, "--tar", "x.tar", "--tar-sha256", "b" * 64)
        result = self.run_script(*arguments, "--dist", "dist")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PLAN docker build --build-context dist=dist -t sqag-blender-helper:" + "a" * 40, result.stdout)
        self.assertIn("/root/sqag-helper-build-aaaaaaa", result.stdout)
        self.assertTrue(result.stdout.rstrip().endswith("-- /models /scratch /scratch " + " ".join(self.MODELS)))
        self.assertIn("--dist is required", self.run_script(*arguments).stderr)

    def test_wrong_tar_digest_or_commit_is_refused_before_docker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            commit, tar, digest = self.make_archive(folder / "out")
            env = self.fake_env(folder)
            wrong_digest = self.run_script(
                "build", "--commit", commit, "--tar", str(tar), "--tar-sha256", "0" * 64,
                "--workdir", str(folder / "w1"), env=env,
            )
            self.assertNotEqual(wrong_digest.returncode, 0)
            wrong_commit = self.run_script(
                "build", "--commit", "f" * 40, "--tar", str(tar), "--tar-sha256", digest,
                "--workdir", str(folder / "w2"), env=env,
            )
            self.assertNotEqual(wrong_commit.returncode, 0)
            self.assertIn("header commit", wrong_commit.stderr)
            self.assertFalse((folder / "docker.log").exists())
            self.assertFalse((folder / "w1").exists())


if __name__ == "__main__":
    unittest.main()
