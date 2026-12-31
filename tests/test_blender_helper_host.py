"""scripts/blender_helper_host.sh and its two files without Docker: what it refuses before it changes anything, what it
finds wrong with a helper and its network, and that the files agree with each other. With real Docker it runs in
tests/test_blender_helper_container.py (CI: Blender helper).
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

# Docker FAKE_VERSION with what the folder FAKE_STATE holds: one folder for each container and the file "network", which is
# the answer to the script's question about its network. Every call is recorded.
FAKE_DOCKER = r"""#!/usr/bin/env bash
echo "$*" >> "$FAKE_STATE/calls"
cd "$FAKE_STATE/containers" || exit 9
add() { mkdir -p "$1"; echo "$2" > "$1/project"; echo blender-helper > "$1/service"; echo "$1" > "$1/name"; echo "$3" > "$1/status"
  echo "$SQAG_HELPER_NETWORK" > "$1/networks"; cp ../new "$1/described"; }
case "$1 $2" in
  "version --format") echo "$FAKE_VERSION" ;;
  "compose version"|"image inspect") ;;
  "ps -aq")
    for id in *; do
      [ -d "$id" ] || continue
      listed=1
      for word in "$@"; do
        case "$word" in
          label=com.docker.compose.project=*) grep -qx "${word##*=}" "$id/project" || listed=0 ;;
          label=com.docker.compose.service=*) grep -qx "${word##*=}" "$id/service" || listed=0 ;;
          network=*) grep -qx "${word##*=}" "$id/networks" || listed=0 ;;
        esac
      done
      if [ "$listed" = 1 ]; then echo "$id"; fi
    done ;;
  "network inspect") if [ -f ../network ]; then cat ../network; else echo; exit 1; fi ;;
  "network rm") rm ../network ;;
  "inspect --format")
    case "$3" in
      *HostConfig*) cat "$4/described" ;;
      *compose.service*) cat "$4/service" ;;
      *Networks*) cat "$4/networks" ;;
      *Status*) cat "$4/status" ;;
      *StartedAt*) echo 2026-12-31T00:00:00Z ;;
      *Name*) cat "$4/name" ;;
      *) exit 9 ;;
    esac ;;
  "compose -p")
    case " $* " in
      *" create "*) add only-compared "$3" created ;;
      *" up "*) rm -rf helper; add helper "$3" running ;;
      *) exit 9 ;;
    esac ;;
  "logs --since") echo "helper ready blender=5.2.6" ;;
  "rm -f") shift 2; rm -r "$@" ;;
  start\ *) echo running > "$2/status" ;;
  stop\ *) shift; for id in "$@"; do echo exited > "$id/status"; done ;;
  *) exit 9 ;;
esac
"""
CHANGES = re.compile(r"^(network (create|rm|connect)|compose .* (up|create)|start|stop|rm|run)\b", re.MULTILINE)
# The same without the container that is made for a comparison and taken away again.
TOUCHES_THE_HELPER = re.compile(r"^(network (create|rm|connect)|compose .* up|start|stop|rm -f helper|run)\b", re.MULTILINE)


def instances() -> list[list[str]]:
    lines = INSTANCES.read_text(encoding="utf-8").splitlines()
    return [line.split() for line in lines if line.strip() and not line.startswith("#")]


class HostScript(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name) / "state"
        (self.state / "containers").mkdir(parents=True)
        self.tools = Path(folder.name) / "bin"
        self.tools.mkdir()
        docker = self.tools / "docker"
        docker.write_text(FAKE_DOCKER, encoding="utf-8", newline="\n")
        docker.chmod(docker.stat().st_mode | stat.S_IEXEC)

    def run_script(self, *args: str, stdin: str = "", version: str = "29.1.0", **settings: str) -> tuple[int, str, str]:
        """Exit code, everything it said, and its calls of docker."""
        calls = self.state / "calls"
        calls.unlink(missing_ok=True)
        env = {**os.environ, "PATH": f"{self.tools}{os.pathsep}{os.environ.get('PATH', '')}", "FAKE_STATE": self.state.as_posix(),
               "FAKE_VERSION": version, **settings}
        done = subprocess.run([BASH, str(SCRIPT), *args], input=stdin, env=env, capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout + done.stderr, calls.read_text(encoding="utf-8") if calls.exists() else ""


@unittest.skipUnless(BASH, "bash is required")
class RefusalTests(HostScript):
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

    def test_no_variable_of_the_shell_stands_in_for_a_name(self) -> None:
        for name in ("", "made-up"):
            with self.subTest(name):
                self.assert_refused("--instance must be a name", "stop", "--remove", "--instance", name, NETWORK="another-network")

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


# What Docker 29.10.2 and 28.5.2 answered about a helper this script had started (the flags that matter here, of its 102 lines).
FLAGS = {
    "Binds": None, "NetworkMode": "sqag-blender-helper-live", "PortBindings": {}, "CapAdd": None, "CapDrop": ["ALL"],
    "Dns": None, "DnsOptions": None, "DnsSearch": None, "ExtraHosts": [], "Privileged": False, "ReadonlyRootfs": True,
    "SecurityOpt": ["no-new-privileges"], "Memory": 4294967296, "NanoCpus": 2000000000, "MemorySwap": 4294967296,
    "OomKillDisable": None, "PidsLimit": 256, "MaskedPaths": ["/proc/acpi", "/proc/asound", "/proc/kcore", "/sys/firmware"],
    "ReadonlyPaths": ["/proc/bus", "/proc/sys"]}
AFTER_A_RESTART = {"Dns": [], "DnsOptions": [], "DnsSearch": [], "OomKillDisable": False}
# The same helper once Docker was updated from 28 to 29: the paths stand in another order.
AFTER_AN_UPDATE = {**AFTER_A_RESTART, "MaskedPaths": ["/proc/asound", "/proc/acpi", "/proc/kcore", "/sys/firmware"]}
RIGHT_NETWORK = ('bridge true false "isolated" [{"Subnet":"10.213.47.16/29","IPRange":"10.213.47.17/32",'
                 '"AuxiliaryAddresses":{"closed":"10.213.47.17"}}]')


@unittest.skipUnless(BASH, "bash is required")
class StandingHelperTests(HostScript):
    """Live's helper as the script makes it, with its app; then one thing about them is another."""

    NETWORK = "sqag-blender-helper-live"
    ASKED = ("--instance", "live", "--image", IMAGE)

    def setUp(self) -> None:
        super().setUp()
        (self.state / "new").write_text(self.described(), encoding="utf-8", newline="\n")
        self.network(RIGHT_NETWORK)
        self.container("helper", service="blender-helper", project=self.NETWORK)
        self.container("app", service="quote-internal", project="an-app")

    @staticmethod
    def described(**flags: object) -> str:
        return json.dumps({**FLAGS, **flags}, separators=(",", ":")) + f"\nImage:{IMAGE}\nMounts:[]\nSetting HELPER_SIGNING_KEY={KEY}\n"

    def network(self, answer: str) -> None:
        (self.state / "network").write_text(answer + "\n", encoding="utf-8", newline="\n")

    def container(self, name: str, *, service: str = "", project: str = "", status: str = "running", networks: tuple[str, ...] = (NETWORK,),
                  **flags: object) -> None:
        folder = self.state / "containers" / name
        folder.mkdir(exist_ok=True)
        for file, text in {"name": name, "service": service, "project": project, "status": status, "networks": "\n".join(networks),
                           "described": self.described(**flags).rstrip("\n")}.items():
            (folder / file).write_text(text + "\n", encoding="utf-8", newline="\n")

    def helper(self, **other: object) -> None:
        self.container("helper", **{"service": "blender-helper", "project": self.NETWORK, **other})

    def faults(self, command: str = "check", *args: str, stdin: str = "") -> list[str]:
        """What the command finds wrong. It names no value and leaves nothing it made to compare with."""
        code, said, self.calls = self.run_script(command, *self.ASKED, *args, stdin=stdin)
        faults = [line.split("fault: ", 1)[1] for line in said.splitlines() if line.startswith("blender_helper_host: fault: ")]
        self.assertEqual(code, 1 if faults else 0, said)
        self.assertNotIn(KEY, said)
        self.assertFalse((self.state / "containers" / "only-compared").exists())
        return faults

    def test_a_right_helper_passes(self) -> None:
        self.assertEqual(self.faults(), [])

    def test_no_restart_or_update_of_docker_makes_a_right_helper_wrong(self) -> None:
        # Docker writes a DNS list nobody set as null in a new container and as [] once Docker itself was restarted.
        for label, flags in (("restart", AFTER_A_RESTART), ("update", AFTER_AN_UPDATE)):
            with self.subTest(label):
                self.helper(**flags)
                self.assertEqual(self.faults(), [])
                self.assertEqual(self.run_script("stop", "--instance", "live")[0], 0)
                self.assertEqual(self.faults("start", "--keep-key"), [])
                self.assertRegex(self.calls, r"(?m)^start helper$")

    def test_a_flag_that_is_another_one_is_found_also_after_a_restart(self) -> None:
        paths = FLAGS["MaskedPaths"]
        for flag, value in (("MaskedPaths", paths[1:]), ("MaskedPaths", []), ("MaskedPaths", None), ("ReadonlyPaths", ["/proc/bus"]),
                            ("Dns", ["192.0.2.53"]), ("DnsOptions", ["ndots:1"]), ("DnsSearch", ["example.com"]), ("CapDrop", []),
                            ("SecurityOpt", []), ("OomKillDisable", True), ("Memory", 0)):
            with self.subTest(flag, value=value):
                self.helper(**{**AFTER_A_RESTART, flag: value})
                self.assertEqual(self.faults(), [f"the helper differs from the compose file: {flag}"])

    def test_a_path_that_is_only_read_only_and_no_longer_hidden_is_found(self) -> None:
        self.helper(MaskedPaths=["/proc/acpi", "/proc/asound", "/sys/firmware"], ReadonlyPaths=["/proc/bus", "/proc/kcore", "/proc/sys"])
        self.assertEqual(self.faults(), [f"the helper differs from the compose file: {name}" for name in ("MaskedPaths", "ReadonlyPaths")])

    def test_a_network_that_is_not_closed_is_found(self) -> None:
        for fault, right, wrong in (
                ("the network is not internal", "bridge true", "bridge false"),
                ("the network is not internal", "bridge true", "macvlan true"),
                ("the network has IPv6", "true false", "true true"),
                ("the network is not isolated from this server", '"isolated"', '""'),
                ("the network has free addresses, so anything can join it", '"IPRange":"10.213.47.17/32",', ""),
                ("the network has free addresses, so anything can join it", ',"AuxiliaryAddresses":{"closed":"10.213.47.17"}', ""),
                ("the network's addresses are not those of live", "10.213.47.16/29", "10.213.47.0/27"),
                ("the network has a second address range", "}]", '},{"Subnet":"192.0.2.0/24"}]')):
            with self.subTest(fault, wrong=wrong):
                self.assertEqual(RIGHT_NETWORK.count(right), 1)
                self.network(RIGHT_NETWORK.replace(right, wrong))
                self.assertEqual(self.faults(), [fault])
                self.assertEqual(self.faults("start", stdin=KEY + "\n"), [fault])
                self.assertNotRegex(self.calls, TOUCHES_THE_HELPER)

    def test_a_helper_with_a_second_network_is_found(self) -> None:
        self.helper(networks=(self.NETWORK, "bridge"))
        self.assertEqual(self.faults(), ["the helper is not on its own network alone"])

    def test_a_stopped_helper_that_is_not_as_it_should_be_stays_stopped(self) -> None:
        for fault, other in (("the helper differs from the compose file: PidsLimit", {"PidsLimit": 0}),
                             ("the helper is not on its own network alone", {"networks": (self.NETWORK, "bridge")})):
            with self.subTest(fault):
                self.helper(status="exited", **other)
                self.assertEqual(self.faults("start", "--keep-key"), [fault])
                self.assertNotRegex(self.calls, TOUCHES_THE_HELPER)

    def test_a_guest_is_found_before_the_working_helper_is_touched(self) -> None:
        for label, service, fault in (("a stranger", "", "another container is on the network: guest"),
                                      ("a second app", "quote-internal", "more than one container is on the network as the app: app guest")):
            with self.subTest(label):
                self.container("guest", service=service)
                self.assertEqual(self.faults(), [fault])
                for args, stdin in ((("start",), KEY + "\n"), (("start", "--keep-key"), "")):
                    self.assertEqual(self.faults(*args, stdin=stdin), [fault])
                    self.assertNotRegex(self.calls, TOUCHES_THE_HELPER)

    def cut_off(self) -> None:
        """What a start leaves that ended while Docker Compose replaced the helper: the old container and the new one."""
        self.helper()
        self.container("new-helper", service="blender-helper", project=self.NETWORK, status="created")

    def left(self) -> list[str]:
        return sorted(path.name for path in (self.state / "containers").iterdir())

    def test_a_start_that_was_cut_off_can_be_run_again(self) -> None:
        self.cut_off()
        self.assertEqual(self.faults(), ["there is not exactly one helper for live"])
        self.assertEqual(self.faults("start", stdin=KEY + "\n"), [])
        self.assertEqual(self.left(), ["app", "helper"])

    def test_after_a_cut_off_start_a_guest_is_still_named_and_no_helper_touched(self) -> None:
        for service, fault in (("", "another container is on the network: guest"),
                               ("quote-internal", "more than one container is on the network as the app: app guest")):
            with self.subTest(fault):
                self.cut_off()
                self.container("guest", service=service)
                self.assertEqual(self.faults("start", stdin=KEY + "\n"), [fault])
                self.assertNotRegex(self.calls, CHANGES)
                self.assertEqual(self.left(), ["app", "guest", "helper", "new-helper"])

    def test_two_helpers_are_not_started_with_a_key_nobody_knows(self) -> None:
        self.cut_off()
        self.assertEqual(self.faults("start", "--keep-key"), ["there is not exactly one helper for live"])
        self.assertNotRegex(self.calls, CHANGES)

    def test_what_a_cut_off_start_left_can_be_stopped_and_removed(self) -> None:
        self.cut_off()
        code, said, calls = self.run_script("stop", "--instance", "live", "--remove")
        self.assertEqual((code, "still used by app: delete that first" in said), (1, True), said)
        self.assertNotRegex(calls, CHANGES)
        self.assertEqual(self.run_script("stop", "--instance", "live")[0], 0)
        self.assertEqual((self.state / "containers" / "helper" / "status").read_text(encoding="utf-8"), "exited\n")
        shutil.rmtree(self.state / "containers" / "app")
        code, said, _ = self.run_script("stop", "--instance", "live", "--remove")
        self.assertEqual((code, self.left(), (self.state / "network").exists()), (0, [], False), said)

    def test_the_container_of_a_cut_off_comparison_is_no_guest(self) -> None:
        # check makes it on the helper's network and takes it away again; a restart of the server in that moment leaves it.
        for command, stdin in (("check", ""), ("start", KEY + "\n")):
            with self.subTest(command):
                self.container("left-over", service="blender-helper", project=self.NETWORK + "-compare", status="created")
                self.assertEqual(self.faults(command, stdin=stdin), [])
                self.assertEqual(self.left(), ["app", "helper"])

    def test_a_removal_takes_the_container_of_a_cut_off_comparison_along(self) -> None:
        self.container("left-over", service="blender-helper", project=self.NETWORK + "-compare", status="created")
        shutil.rmtree(self.state / "containers" / "app")
        code, said, _ = self.run_script("stop", "--instance", "live", "--remove")
        self.assertEqual((code, self.left(), (self.state / "network").exists()), (0, [], False), said)

    def test_a_new_key_replaces_the_helper_beside_its_app(self) -> None:
        self.assertEqual(self.faults("start", stdin=KEY + "\n"), [])
        self.assertRegex(self.calls, r"(?m)^compose -p sqag-blender-helper-live .* up ")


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
