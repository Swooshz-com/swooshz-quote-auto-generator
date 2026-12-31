"""scripts/blender_helper_host.sh and its two files without Docker: what it refuses before it changes anything, and that
the files agree with each other. With real Docker it runs in tests/test_blender_helper_container.py (CI: Blender helper).
"""

from __future__ import annotations

import ipaddress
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
SCRIPT = ROOT / "scripts" / "blender_helper_host.sh"
COMPOSE = ROOT / "deploy" / "blender-helper" / "compose.yaml"
INSTANCES = ROOT / "deploy" / "blender-helper" / "instances.txt"
BASH = shutil.which("bash")
IMAGE = "sha256:" + "a" * 64
KEY = "planted-key-" + "k" * 48

# Says it is Docker FAKE_VERSION and holds nothing else; every call is recorded.
FAKE_DOCKER = r"""#!/usr/bin/env bash
echo "$*" >> "$FAKE_DOCKER_LOG"
case "$1 $2" in
  "version --format") echo "$FAKE_VERSION" ;;
  "compose version"|"image inspect"|"ps -aq") ;;
  *) exit 9 ;;
esac
"""
CHANGES = re.compile(r"^(network (create|rm|connect)|compose .* (up|create)|start|stop|rm|run)\b", re.MULTILINE)


def instances() -> list[list[str]]:
    lines = INSTANCES.read_text(encoding="utf-8").splitlines()
    return [line.split() for line in lines if line.strip() and not line.startswith("#")]


@unittest.skipUnless(BASH, "bash is required")
class RefusalTests(unittest.TestCase):
    def run_script(self, *args: str, stdin: str = "", version: str = "29.1.0") -> tuple[int, str, str]:
        """Exit code, everything it said, and its calls of docker."""
        with tempfile.TemporaryDirectory() as tmp:
            docker, calls = Path(tmp) / "docker", Path(tmp) / "calls"
            docker.write_text(FAKE_DOCKER, encoding="utf-8", newline="\n")
            docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
            env = {**os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ.get('PATH', '')}", "FAKE_DOCKER_LOG": str(calls), "FAKE_VERSION": version}
            done = subprocess.run([BASH, str(SCRIPT), *args], input=stdin, env=env, capture_output=True, text=True, timeout=60)
            return done.returncode, done.stdout + done.stderr, calls.read_text(encoding="utf-8") if calls.exists() else ""

    def assert_refused(self, reason: str, *args: str, **options: str) -> None:
        code, said, calls = self.run_script(*args, **options)
        self.assertEqual(code, 1, said)
        self.assertIn(reason, said)
        self.assertNotIn(KEY, said)
        self.assertNotRegex(calls, CHANGES)

    def test_a_key_as_an_argument_is_refused_and_never_repeated(self) -> None:
        for args in ((f"--key={KEY}",), ("--key", KEY), (KEY,)):
            with self.subTest(args[0][:6]):
                self.assert_refused("on stdin only", "start", "--instance", "rehearsal", "--image", IMAGE, *args)

    def test_what_is_no_key_on_stdin_is_refused(self) -> None:
        for label, stdin in (("nothing", ""), ("short", "k" * 47 + "\n"), ("a dollar sign", KEY + "$HOME\n"), ("two lines", f"{KEY}\n{KEY}\n")):
            with self.subTest(label):
                self.assert_refused("one line of 48 to 128", "start", "--instance", "rehearsal", "--image", IMAGE, stdin=stdin)

    def test_a_docker_that_cannot_isolate_a_network_is_refused(self) -> None:
        for version in ("27.5.1", "20.10.24", "unknown"):
            for command, stdin in (("start", KEY + "\n"), ("check", "")):
                with self.subTest(version, command=command):
                    self.assert_refused("Docker 28 or newer", command, "--instance", "live", "--image", IMAGE, stdin=stdin, version=version)

    def test_names_and_images_it_does_not_know_are_refused(self) -> None:
        for name in ("", "quote-internal", "rehearsal-", "#"):
            with self.subTest(name):
                self.assert_refused("--instance must be a name", "check", "--instance", name, "--image", IMAGE)
        for image in ("", "sqag-blender-helper:latest", IMAGE[:-1]):
            with self.subTest(image):
                self.assert_refused("sha256:<64 hex>", "check", "--instance", "rehearsal", "--image", image)

    def test_a_check_without_network_and_helper_says_both(self) -> None:
        code, said, calls = self.run_script("check", "--instance", "live", "--image", IMAGE)
        record = json.loads(next(line for line in said.splitlines() if line.startswith("{")))
        self.assertEqual((code, record["result"], record["instance"]), (1, "fail", "live"))
        self.assertEqual(record["faults"], ["the network sqag-blender-helper-live is missing", "there is not exactly one helper for live"])
        self.assertNotRegex(calls, CHANGES)

    def test_a_stopped_helper_that_is_not_there_is_not_started_again(self) -> None:
        self.assert_refused("needs a key", "start", "--keep-key", "--instance", "rehearsal", "--image", IMAGE)

    def test_the_script_has_lf_line_endings(self) -> None:
        self.assertNotIn(b"\r", SCRIPT.read_bytes())


class FilesTests(unittest.TestCase):
    def test_each_app_has_a_network_of_its_own_with_one_address_docker_may_not_give(self) -> None:
        rows = instances()
        self.assertEqual([row[0] for row in rows], ["rehearsal", "rehearsal-copy", "live"])
        subnets = []
        for name, subnet, closed, helper, app, _ in rows:
            with self.subTest(name):
                network = ipaddress.ip_network(subnet)  # refuses a subnet with host bits
                self.assertTrue(network.is_private)
                self.assertEqual(len({closed, helper, app}), 3)
                self.assertTrue({ipaddress.ip_address(item) for item in (closed, helper, app)} <= set(network.hosts()))
                self.assertFalse(any(network.overlaps(other) for other in subnets))
                subnets.append(network)

    def test_each_app_is_known_by_its_service_name(self) -> None:
        services = {row[0]: row[-1] for row in instances()}
        self.assertEqual(services["live"], "quote-internal")
        for name, file in (("rehearsal", "compose.yaml"), ("rehearsal-copy", "compose-live-copy.yaml")):
            compose = (ROOT / "deploy" / "rehearsal" / file).read_text(encoding="utf-8")
            self.assertIn(f"\nservices:\n  {services[name]}:\n", compose)

    def test_the_compose_file_opens_nothing(self) -> None:
        # Its limits are compared with HELPER_RUN_FLAGS by real Docker; here, what must never be added.
        lines = [line.split("#")[0].rstrip() for line in COMPOSE.read_text(encoding="utf-8").splitlines()]
        keys = {match.group(1) for line in lines if (match := re.match(r"\s*([a-z_]+):", line))}
        self.assertEqual(keys & {"ports", "expose", "volumes", "build", "healthcheck", "init", "container_name", "privileged", "cap_add",
                                 "network_mode", "extra_hosts", "env_file", "pid", "ipc", "devices"}, set())
        self.assertIn("pull_policy: never", COMPOSE.read_text(encoding="utf-8"))

    def test_the_models_are_made_under_the_helpers_own_limits(self) -> None:
        script = (ROOT / "scripts" / "build_internal_image.sh").read_text(encoding="utf-8")
        limits = re.search(r"^HELPER_LIMITS=\((.*?)\)$", script, re.MULTILINE | re.DOTALL).group(1).split()
        self.assertEqual(tuple(limits), HELPER_RUN_FLAGS)


if __name__ == "__main__":
    unittest.main()
