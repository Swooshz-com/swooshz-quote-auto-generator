"""The Blender helper image end to end: real Blender, real container limits, synthetic files only.

Needs Docker and a built helper image named by SQAG_BLENDER_HELPER_IMAGE (CI job "Blender helper").
Without it every test here is skipped with that reason, unless SQAG_BLENDER_HELPER_REQUIRED=1, which makes a
missing image a failure (the CI job sets it). Test files are built by the image's own pinned Blender
(tests/blender_helper/make_fixtures.py). The helper container runs as it would in service: internal-only
network, read-only system disk, no capabilities, process, CPU and memory caps (HELPER_RUN_FLAGS, the reference
for docs/blender-helper.md). Render time and memory per format go to _logs/blender-helper/measurements.json.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import secrets
import shutil
import struct
import subprocess
import tempfile
import time
import unittest

from webapp.model_intake import read_design

ROOT = Path(__file__).resolve().parents[1]
IMAGE = os.environ.get("SQAG_BLENDER_HELPER_IMAGE", "")
REQUIRED = os.environ.get("SQAG_BLENDER_HELPER_REQUIRED") == "1"
FIXTURE_SCRIPTS = ROOT / "tests" / "blender_helper"
MEASUREMENTS = ROOT / "_logs" / "blender-helper" / "measurements.json"
HELPER_UID = "10001"
# How the helper runs in service (docs/blender-helper.md): internal network, read-only disk, no capabilities,
# scratch in memory owned by the helper user, process, CPU and memory caps.
HELPER_RUN_FLAGS = (
    "--read-only",
    "--tmpfs", f"/scratch:rw,size=1g,mode=0700,uid={HELPER_UID},gid={HELPER_UID}",
    "--cap-drop", "ALL",
    "--security-opt", "no-new-privileges",
    "--pids-limit", "256",
    "--cpus", "2",
    "--memory", "4g",
    "--memory-swap", "4g",
)
BOOTH = (6.0, 3.0, 2.55)
PART_TYPES = {"floor", "back_wall", "side_wall", "counter", "screen", "shelf", "plinth", "display"}
FORMATS = {
    # fixture: (kind, units known, scale to metres, part types expected)
    "booth.blend": ("blend", True, 1.0, PART_TYPES),
    "booth_cm.blend": ("blend", True, 0.01, PART_TYPES),
    "booth.fbx": ("fbx", True, 1.0, PART_TYPES),
    "booth.obj": ("obj", False, None, PART_TYPES),
    # The .3ds exporter skips objects over 65,535 array items, so the detailed display shape is not in the file.
    "booth.3ds": ("3ds", False, None, PART_TYPES - {"display"}),
    "booth.glb": ("glb", True, 1.0, PART_TYPES),
}


def docker(*args, timeout=900, stdin=None, check=True):
    result = subprocess.run(["docker", *args], input=stdin, capture_output=True, timeout=timeout)
    if check and result.returncode != 0:
        raise AssertionError(f"docker {args[0]} failed ({result.returncode}): {result.stderr.decode(errors='replace')[-2000:]}")
    return result


def jpeg_size(data):
    """Width and height from a JPEG's start-of-frame marker."""
    index = 2
    while index < len(data):
        marker, length = data[index + 1], struct.unpack(">H", data[index + 2:index + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack(">HH", data[index + 5:index + 9])
            return width, height
        index += 2 + length
    raise AssertionError("no JPEG frame header")


def brief(answer):
    """An answer without its pictures and model, for assertion messages."""
    return {key: value for key, value in answer.items() if key not in ("views", "glb")}


def writable_dir(parent, name):
    path = Path(parent) / name
    path.mkdir()
    path.chmod(0o777)  # the helper user in the container writes here
    return path


@unittest.skipUnless(IMAGE or REQUIRED, "Needs Docker and SQAG_BLENDER_HELPER_IMAGE (CI job: Blender helper)")
class BlenderHelperContainerTests(unittest.TestCase):
    measurements: dict = {}

    @classmethod
    def setUpClass(cls):
        if not IMAGE:
            raise AssertionError("SQAG_BLENDER_HELPER_REQUIRED=1 but SQAG_BLENDER_HELPER_IMAGE is not set")
        cls.suffix = secrets.token_hex(4)
        cls.key = secrets.token_hex(32)
        cls.work = Path(tempfile.mkdtemp(prefix="sqag-helper-"))
        cls.containers, cls.networks = [], []
        cls.fixtures = writable_dir(cls.work, "fixtures")
        cls.hostdata = writable_dir(cls.work, "hostdata")
        cls.canary = writable_dir(cls.work, "canary")
        try:
            cls.builder("--python-exit-code", "3", "--python", "/scripts/make_fixtures.py", "--",
                        "/fixtures", "/hostdata", "/canary",
                        mounts=((cls.fixtures, "/fixtures", "rw"), (cls.hostdata, "/hostdata", "rw")))
            cls.network = cls.make_network()
            cls.helper = cls.start_helper("main")
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        for name in getattr(cls, "containers", []):
            docker("rm", "-f", name, check=False)
        for name in getattr(cls, "networks", []):
            docker("network", "rm", name, check=False)
        if cls.measurements:
            MEASUREMENTS.parent.mkdir(parents=True, exist_ok=True)
            MEASUREMENTS.write_text(json.dumps(cls.measurements, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            print("\nBlender helper measurements (2 CPU, 4 GiB):")
            for fixture, stats in sorted(cls.measurements.items()):
                print(f"  {fixture}: {stats['seconds']} s, {stats['cpu_seconds']} CPU s, "
                      f"{stats['peak_memory_bytes'] / 2 ** 20:.0f} MiB peak")
        if getattr(cls, "work", None):
            shutil.rmtree(cls.work, ignore_errors=True)

    # ------------------------------------------------------------------ helpers

    @classmethod
    def builder(cls, *blender_args, mounts=(), autoexec_flag="-Y", timeout=600):
        """The image's pinned Blender in a throwaway container with no network (fixtures and controls only)."""
        args = ["run", "--rm", "--network", "none", "-e", "HOME=/tmp",
                "-v", f"{FIXTURE_SCRIPTS}:/scripts:ro"]
        for source, target, mode in mounts:
            args += ["-v", f"{source}:{target}:{mode}"]
        args += ["--entrypoint", "/opt/blender/blender", IMAGE, "-b", autoexec_flag, "--factory-startup",
                 "--offline-mode", *blender_args]
        return docker(*args, timeout=timeout)

    @classmethod
    def make_network(cls):
        name = f"sqag-helper-{cls.suffix}"
        docker("network", "create", "--internal", name)
        cls.networks.append(name)
        return name

    @classmethod
    def start_helper(cls, role, *, env=(), extra=()):
        name = f"sqag-helper-{role}-{cls.suffix}"
        args = ["run", "-d", "--name", name, "--network", cls.network, *HELPER_RUN_FLAGS, *extra,
                "-e", "HELPER_SIGNING_KEY"]
        for item in env:
            args += ["-e", item]
        cls.containers.append(name)
        cls._run_with_key(args + [IMAGE])
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if b"helper ready" in docker("logs", name, check=False).stderr:
                return name
            time.sleep(0.5)
        raise AssertionError(f"helper {role} did not start: {docker('logs', name, check=False).stderr[-2000:]!r}")

    @classmethod
    def _run_with_key(cls, args, stdin=None, timeout=120, check=True):
        """docker with HELPER_SIGNING_KEY passed by name, so the key never appears on a command line."""
        env = dict(os.environ, HELPER_SIGNING_KEY=cls.key)
        result = subprocess.run(["docker", *args], input=stdin, capture_output=True, timeout=timeout, env=env)
        if check and result.returncode != 0:
            raise AssertionError(f"docker {args[0]} failed: {result.stderr.decode(errors='replace')[-2000:]}")
        return result

    def convert(self, helper, kind, data, timeout=900):
        """Sends one file from a client container on the same internal network, as the app would."""
        result = self._run_with_key(
            ["run", "--rm", "-i", "--network", self.network, "--read-only", "--cap-drop", "ALL",
             "-e", "HELPER_SIGNING_KEY", "--entrypoint", "/usr/local/bin/sqag-python", IMAGE,
             "-I", "/opt/sqag-helper/client.py", f"http://{helper}:8080", kind, "-"],
            stdin=data, timeout=timeout, check=False)
        try:
            reply = json.loads(result.stdout)
        except ValueError:
            raise AssertionError(f"client gave no answer: {result.stderr.decode(errors='replace')[-2000:]}") from None
        return reply["status"], reply["answer"]

    def fixture(self, name):
        return (self.fixtures / name).read_bytes()

    def assert_booth(self, size, places=2, tolerance=0.0):
        for got, want in zip(size, BOOTH):
            self.assertAlmostEqual(got, want, delta=tolerance or 10 ** -places)

    def oom_kills(self, name):
        """Processes the kernel's out-of-memory killer has killed in this container (its cgroup's own count)."""
        events = docker("exec", name, "cat", "/sys/fs/cgroup/memory.events").stdout.decode().split()
        return int(events[events.index("oom_kill") + 1])

    def helper_processes(self, name):
        rows = docker("top", name, "-eo", "pid,comm").stdout.decode().splitlines()[1:]
        return [row.split(None, 1)[1].strip() for row in rows if row.strip()]

    # ------------------------------------------------------------------ tests

    def test_each_format_converts_to_views_and_a_glb_m1_reads(self):
        for fixture, (kind, units_known, scale, part_types) in FORMATS.items():
            with self.subTest(fixture=fixture):
                status, answer = self.convert(self.helper, kind, self.fixture(fixture))
                self.assertEqual(status, 200, answer)
                self.measurements[fixture] = answer["stats"]
                self.assertEqual(answer["blender"], "5.2.5")
                self.assertEqual([view["name"] for view in answer["views"]], ["front", "left", "right", "top"])
                for view in answer["views"]:
                    picture = base64.b64decode(view["data"])
                    self.assertEqual(view["mime"], "image/jpeg")
                    self.assertLessEqual(len(picture), 1024 * 1024)
                    self.assertEqual(jpeg_size(picture), (1600, 1067))
                facts = answer["facts"]
                self.assertEqual(facts["units"], {"known": units_known, "scale_to_metres": scale})
                self.assertEqual("units_unknown" in facts["notes"], not units_known)
                # The .3ds round trip of the test's own exporter moves parts by a few centimetres.
                tolerance = 0.06 if kind == "3ds" else 0.0
                self.assert_booth(facts["size"], tolerance=tolerance)
                evidence = read_design(base64.b64decode(answer["glb"]), name="model.glb")
                self.assert_booth((evidence.booth.width, evidence.booth.depth, evidence.booth.height), tolerance=tolerance)
                self.assertEqual({part.type for part in evidence.parts}, part_types)
                counter = next(part for part in evidence.parts if part.type == "counter")
                self.assertEqual((counter.width, counter.depth, counter.height), (1.2, 0.6, 1.0))

    def test_scripts_in_a_blend_never_run(self):
        # Positive control: with automatic scripts on and the file's own scene rendered, all four payloads run.
        control = writable_dir(self.work, "canary-control")
        self.builder("/fixtures/hostile.blend", "--python", "/scripts/unsafe_render.py",
                     mounts=((self.fixtures, "/fixtures", "ro"), (control, "/canary", "rw")), autoexec_flag="-y")
        self.assertEqual(sorted(path.name.split(".")[0] for path in control.iterdir()),
                         ["compositor", "driver", "freestyle", "text"])
        # The helper, with a writable /canary added only to catch a write: nothing appears.
        helper = self.start_helper("canary", extra=("-v", f"{self.canary}:/canary:rw"))
        status, answer = self.convert(helper, "blend", self.fixture("hostile.blend"))
        self.assertEqual(status, 200, answer)
        self.assertEqual(list(self.canary.iterdir()), [])
        self.assert_booth(answer["facts"]["size"])

    def test_links_to_host_paths_load_nothing(self):
        # Positive control: where the linked files exist, a plain Blender loads the 50 m object, picture and text.
        report = self.builder("/fixtures/linked.blend", "--python", "/scripts/report_scene.py",
                              mounts=((self.fixtures, "/fixtures", "ro"), (self.hostdata, "/hostdata", "ro")))
        line = next(row for row in report.stdout.decode().splitlines() if row.startswith("SQAG_REPORT "))
        loaded = json.loads(line.split(" ", 1)[1])
        self.assertEqual(loaded["objects"]["HostOnly"], {"largest": 50.0, "vertices": 8})
        self.assertTrue(loaded["images"]["picture.png"])
        self.assertGreater(loaded["texts"]["notes.txt"], 0)
        # The helper has no host folders: nothing linked loads, and it says so without naming the paths.
        status, answer = self.convert(self.helper, "blend", self.fixture("linked.blend"))
        self.assertEqual(status, 200, answer)
        facts = answer["facts"]
        self.assert_booth(facts["size"])
        self.assertNotIn("HostOnly", {item["name"] for item in facts["objects"]})
        self.assertTrue({"linked_file_missing", "image_file_missing", "text_file_missing"} <= set(facts["notes"]))
        self.assertNotIn("/hostdata", json.dumps(answer["facts"]))

    def test_no_network_from_the_helper(self):
        probe = ("import socket\n"
                 "try:\n    socket.create_connection(('1.1.1.1', 443), timeout=5); print('REACHED')\n"
                 "except OSError: print('BLOCKED')\n"
                 "try:\n    socket.getaddrinfo('example.com', 443); print('RESOLVED')\n"
                 "except OSError: print('NO_DNS')\n")
        # Positive control: the same probe on Docker's default network does reach out.
        open_net = docker("run", "--rm", "--entrypoint", "/usr/local/bin/sqag-python", IMAGE, "-I", "-c", probe)
        self.assertEqual(open_net.stdout.decode().split(), ["REACHED", "RESOLVED"])
        inside = docker("exec", self.helper, "/usr/local/bin/sqag-python", "-I", "-c", probe)
        self.assertEqual(inside.stdout.decode().split(), ["BLOCKED", "NO_DNS"])

    def test_signing_key_not_readable_by_other_helper_processes(self):
        own = docker("exec", "--user", HELPER_UID, self.helper, "cat", "/proc/self/environ", check=False)
        self.assertEqual(own.returncode, 0)  # control: the probe can read an environment it owns
        service = docker("exec", "--user", HELPER_UID, self.helper, "cat", "/proc/1/environ", check=False)
        self.assertNotEqual(service.returncode, 0)
        self.assertNotIn(self.key.encode(), service.stdout)
        memory = docker("exec", "--user", HELPER_UID, self.helper, "head", "-c", "1", "/proc/1/mem", check=False)
        self.assertNotEqual(memory.returncode, 0)

    def test_caps_stop_large_slow_and_memory_hungry_files(self):
        small = self.start_helper("caps", env=("HELPER_MAX_INPUT_BYTES=1048576", "HELPER_TIME_LIMIT=5"))
        status, answer = self.convert(small, "obj", self.fixture("booth.obj"))  # 2 MB against a 1 MiB cap
        self.assertEqual((status, answer.get("error")), (413, "too_large"), brief(answer))
        started = time.monotonic()
        status, answer = self.convert(small, "3ds", self.fixture("booth.3ds"))
        self.assertEqual((status, answer.get("error")), (422, "too_slow"), brief(answer))
        self.assertLess(time.monotonic() - started, 30)
        self.assertNotIn("blender", " ".join(self.helper_processes(small)))
        # The service's own 4 GiB cap against a file that needs about three times that once opened. The
        # container's own out-of-memory count proves the kernel's cap stopped Blender, not something else.
        hungry = self.start_helper("memory")
        kills = self.oom_kills(hungry)
        status, answer = self.convert(hungry, "blend", self.fixture("hungry.blend"))
        self.assertEqual((status, answer.get("error")), (422, "out_of_memory"), brief(answer))
        self.assertGreater(self.oom_kills(hungry), kills)
        self.assertNotIn("blender", " ".join(self.helper_processes(hungry)))
        status, answer = self.convert(hungry, "glb", b"not a model")
        self.assertEqual((status, answer.get("error")), (415, "wrong_kind"))  # the service itself survived

    def test_unreadable_empty_and_mislabelled_files_are_refused(self):
        status, answer = self.convert(self.helper, "blend", self.fixture("empty.blend"))
        self.assertEqual((status, answer["error"]), (422, "nothing_to_show"))
        status, answer = self.convert(self.helper, "blend", b"BLENDER-v405" + secrets.token_bytes(4096))
        self.assertEqual((status, answer["error"]), (422, "unreadable"))
        status, answer = self.convert(self.helper, "blend", self.fixture("booth.glb"))
        self.assertEqual((status, answer["error"]), (415, "wrong_kind"))

    def test_only_what_the_file_renders_is_measured_and_exported(self):
        # visibility.blend: excluded collections (40 m, and 25 m nested in a group), a collection (20 m) and an
        # object (30 m) switched off for rendering, and an excluded source collection stay out. A part switched
        # off only in the viewport, a part beside the nested ones and two instances of the excluded source all
        # render, so they are measured and exported.
        status, answer = self.convert(self.helper, "blend", self.fixture("visibility.blend"))
        self.assertEqual(status, 200, brief(answer))
        facts = answer["facts"]
        names = {item["name"] for item in facts["objects"]}
        shown = {"comp__22__lamp", "comp__23__stool", "comp__27__planter", "comp__28__planter"}
        self.assertEqual(shown - names, set())
        self.assertEqual({"comp__20__alternate", "comp__21__reference", "comp__24__render_off",
                          "comp__25__nested_excluded", "comp__26__planter_source"} & names, set())
        self.assertEqual(facts["counts"]["objects"], 9 + len(shown))
        self.assert_booth(facts["size"])
        evidence = read_design(base64.b64decode(answer["glb"]), name="model.glb")
        self.assert_booth((evidence.booth.width, evidence.booth.depth, evidence.booth.height))
        self.assertEqual({part.type for part in evidence.parts}, PART_TYPES | {"lamp", "stool", "planter"})
        # Both instances reach the .glb with their shape, not only as empty nodes.
        self.assertEqual(sorted((part.index, part.width, part.depth, part.height)
                                for part in evidence.parts if part.type == "planter"),
                         [(27, 0.3, 0.2, 0.6), (28, 0.3, 0.2, 0.6)])

    def test_facts_over_the_cap_are_trimmed_not_refused(self):
        # big_facts.blend writes several MB of facts (non-ASCII text is escaped to 6 bytes a character).
        status, answer = self.convert(self.helper, "blend", self.fixture("big_facts.blend"))
        self.assertEqual(status, 200, brief(answer))
        facts = answer["facts"]
        self.assertIn("objects_truncated", facts["notes"])
        self.assertLessEqual(len(json.dumps(facts).encode()), 1024 * 1024)
        self.assert_booth(facts["size"])
        # Custom properties go first, from the end of the list; the booth's own parts sort first and keep theirs.
        self.assertEqual(facts["counts"]["objects"], 9 + 400)
        counter = next(item for item in facts["objects"] if item["name"] == "comp__4__counter")
        self.assertEqual(counter["properties"], {"finish": "laminate", "sqag_part": 4})
        self.assertEqual(facts["objects"][-1]["properties"], {})

    def test_stray_processes_are_swept_after_each_conversion(self):
        sweep = self.start_helper("sweep")
        docker("exec", "-d", "--user", HELPER_UID, sweep, "sleep", "600")
        for _ in range(40):  # positive control: the stray is running before the conversion
            if "sleep" in self.helper_processes(sweep):
                break
            time.sleep(0.25)
        else:
            self.fail("the stray process did not start")
        status, answer = self.convert(sweep, "blend", b"BLENDER-v405" + secrets.token_bytes(4096))
        self.assertEqual((status, answer["error"]), (422, "unreadable"))
        self.assertNotIn("sleep", self.helper_processes(sweep))
        status, answer = self.convert(sweep, "glb", b"not a model")
        self.assertEqual((status, answer.get("error")), (415, "wrong_kind"))  # the service, PID 1, survived

    def test_image_runs_as_the_helper_user(self):
        config = json.loads(docker("image", "inspect", IMAGE, "--format", "{{json .Config}}").stdout)
        self.assertEqual(config["User"], f"{HELPER_UID}:{HELPER_UID}")


if __name__ == "__main__":
    unittest.main()
