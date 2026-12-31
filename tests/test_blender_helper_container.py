"""The Blender helper image end to end: real Blender, real container limits, synthetic files only.

Needs Docker and a built helper image named by SQAG_BLENDER_HELPER_IMAGE (CI job "Blender helper").
Without it every test here is skipped with that reason, unless SQAG_BLENDER_HELPER_REQUIRED=1, which makes a
missing image a failure (the CI job sets it). The CI job runs the file in two legs: SQAG_BLENDER_HELPER_LEG=1 runs
the tests in FIRST_LEG and 2 all others; without it every test runs. Test files are built by the image's own pinned Blender
(tests/blender_helper/make_fixtures.py). The helper container runs as it would in service: internal-only
network, read-only system disk, no capabilities, process, CPU and memory caps (HELPER_RUN_FLAGS). One test starts it
as a server does, with scripts/blender_helper_host.sh, and holds deploy/blender-helper/compose.yaml to those flags.
Render time and memory of FULL_SIZE go to _logs/blender-helper/measurements.json.
"""
from __future__ import annotations

import base64
from collections import Counter
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import struct
import subprocess
import tempfile
import time
import unittest

from webapp.design_converter import CONVERTED_KINDS, HelperConverter
from webapp.model_intake import IntakeRefused, read_design

ROOT = Path(__file__).resolve().parents[1]
IMAGE = os.environ.get("SQAG_BLENDER_HELPER_IMAGE", "")
REQUIRED = os.environ.get("SQAG_BLENDER_HELPER_REQUIRED") == "1"
LEG = "SQAG_BLENDER_HELPER_LEG"
# The tests of leg 1: the slowest three and one more, a little over half of the time. A new test lands in leg 2.
FIRST_LEG = frozenset((
    "test_shapes_that_cannot_be_exported_are_noted",
    "test_whatever_places_a_shape_the_glb_holds_it_once_where_it_is_drawn",
    "test_each_format_converts_to_views_and_a_glb_m1_reads",
    "test_what_the_files_own_render_shows_only_a_shadow_of_is_left_out",
))
FIXTURE_SCRIPTS = ROOT / "tests" / "blender_helper"
MEASUREMENTS = ROOT / "_logs" / "blender-helper" / "measurements.json"
BASH = shutil.which("bash")
HOST_SCRIPT = ROOT / "scripts" / "blender_helper_host.sh"
BUILD_SCRIPT = ROOT / "scripts" / "build_internal_image.sh"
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
# Converted with pictures as in service, for their size, time and memory: the same scene in every format, so one file
# tells it for all. The others get small ones, which are quicker.
FULL_SIZE = ("booth.blend",)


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


def description_size(data):
    """Bytes of a .glb's scene description, padding included."""
    return struct.unpack("<I", data[12:16])[0]


def glb_nodes(data):
    return json.loads(data[20:20 + description_size(data)])["nodes"]


def glb_names(data):
    """How often each node name appears in a .glb."""
    return Counter(node.get("name") for node in glb_nodes(data))


def shapes_in(data):
    """How many shapes a .glb places."""
    return sum("mesh" in node for node in glb_nodes(data))


def meshes_in(data):
    """How many different meshes those shapes are."""
    return len({node["mesh"] for node in glb_nodes(data) if "mesh" in node})


def app_reads(kind, data, answer):
    """The evidence the app makes of a file and the helper's real answer to it, its size check included."""
    made = HelperConverter("http://helper:8080", b"k" * 32, transport=lambda *args, **options: (200, answer))
    return read_design(data, name=f"design.{kind}", converter=made)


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

    def assert_app_notes_shapes(self, name, answer):
        """The app's words for parts_missing, whatever the file has it for."""
        notes = app_reads("blend", self.fixture(name), answer).notes
        self.assertTrue(any("may differ between its pictures, its measured parts and the design's own render" in note
                            for note in notes), notes)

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
                if fixture in FULL_SIZE:
                    status, answer = self.convert(self.helper, kind, self.fixture(fixture))
                    self.assertEqual(status, 200, brief(answer))
                    self.measurements[fixture] = answer["stats"]
                else:
                    answer = self.with_small_pictures(fixture, kind)
                self.assertEqual(answer["blender"], "5.2.6")
                self.assertEqual([view["name"] for view in answer["views"]], ["front", "left", "right", "top"])
                for view in answer["views"]:
                    picture = base64.b64decode(view["data"])
                    self.assertEqual(view["mime"], "image/jpeg")
                    self.assertLessEqual(len(picture), 1024 * 1024)
                    self.assertEqual(jpeg_size(picture), (1600, 1067) if fixture in FULL_SIZE else (480, 320))
                facts = answer["facts"]
                self.assertEqual(facts["units"], {"known": units_known, "scale_to_metres": scale})
                self.assertEqual("units_unknown" in facts["notes"], not units_known)
                self.assertNotIn("parts_missing", facts["notes"])  # every shape of a plain file reaches the .glb
                # The .3ds round trip of the test's own exporter moves parts by a few centimetres.
                tolerance = 0.06 if kind == "3ds" else 0.0
                self.assert_booth(facts["size"], tolerance=tolerance)
                evidence = read_design(base64.b64decode(answer["glb"]), name="model.glb")
                self.assert_booth((evidence.booth.width, evidence.booth.depth, evidence.booth.height), tolerance=tolerance)
                self.assertEqual({part.type for part in evidence.parts}, part_types)
                counter = next(part for part in evidence.parts if part.type == "counter")
                self.assertEqual((counter.width, counter.depth, counter.height), (1.2, 0.6, 1.0))
                if kind in CONVERTED_KINDS:
                    read = app_reads(kind, self.fixture(fixture), answer)
                    self.assertEqual((read.booth, read.sizes_trusted), (evidence.booth, units_known))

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
        facts = self.with_small_pictures("linked.blend")["facts"]
        self.assert_booth(facts["size"])
        self.assertNotIn("HostOnly", {item["name"] for item in facts["objects"]})
        self.assertTrue({"linked_file_missing", "image_file_missing", "text_file_missing"} <= set(facts["notes"]))
        self.assertNotIn("/hostdata", json.dumps(facts))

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

    def colours(self, answer, name):
        """Each picture's share of magenta, of green and of black (read_views.py)."""
        folder = writable_dir(self.work, name)
        for view in answer["views"]:
            (folder / f"{view['name']}.jpg").write_bytes(base64.b64decode(view["data"]))
        return self.colours_in(folder)

    def colours_in(self, folder):
        report = self.builder("--python-exit-code", "3", "--python", "/scripts/read_views.py", "--", "/views",
                              mounts=((folder, "/views", "ro"),))
        line = next(row for row in report.stdout.decode().splitlines() if row.startswith("SQAG_VIEWS "))
        shares = json.loads(line.split(" ", 1)[1])
        self.assertEqual(len(shares), 4)
        return shares

    def test_only_what_the_file_renders_is_measured_exported_and_pictured(self):
        # visibility.blend (make_fixtures.py): parts and collections excluded or switched off for rendering, in the
        # scene and inside placed copies, a copy of a switched-off collection, a switched-off copy, and edges and a
        # line no picture shows all stay out. Parts hidden only in the viewport or beside hidden ones, and the
        # copies that do render, stay in.
        data = self.fixture("visibility.blend")
        answer = self.with_small_pictures("visibility.blend")
        facts = answer["facts"]
        names = {item["name"] for item in facts["objects"]}
        shown = {"comp__22__lamp", "comp__23__stool", "comp__27__planter", "comp__28__planter", "comp__36__stand",
                 "comp__37__stand_top", "comp__39__stand_second", "comp__40__guide", "comp__42__sign",
                 "comp__44__stand_sign", "comp__45__stand_flag"}
        hidden = {"comp__20__alternate", "comp__21__reference", "comp__24__render_off", "comp__25__nested_excluded",
                  "comp__30__planter_spare", "comp__31__planter_option", "comp__32__planter_frame",
                  "comp__34__retired_part", "comp__35__retired_copy", "comp__38__stand_copy"}
        with self.subTest("facts"):
            self.assertEqual(shown - names, set())
            self.assertEqual((hidden | {"comp__26__planter_source", "comp__43__planter_tag", "path_guide"}) & names, set())
            self.assertNotIn("parts_missing", facts["notes"])
            self.assertEqual(facts["counts"]["objects"], 9 + len(shown))
            self.assert_booth(facts["size"])
        model = base64.b64decode(answer["glb"])
        evidence = read_design(model, name="model.glb")
        with self.subTest("glb"):
            exported = glb_names(model)
            self.assertEqual(hidden & set(exported), set())
            # Each copy holds its parts once: the leaf whose frame is switched off, and a child collection's part.
            self.assertEqual((exported["comp__33__planter_leaf"], exported["comp__26__planter_source"]), (2, 2))
            self.assertEqual((exported["comp__36__stand"], exported["comp__37__stand_top"]), (2, 2))
            # So do parts whose parent is outside the collection, directly in it and in a child collection.
            self.assertEqual([exported[name] for name in ("comp__43__planter_tag", "comp__44__stand_sign",
                                                          "comp__45__stand_flag")], [2, 2, 2])
            self.assert_booth((evidence.booth.width, evidence.booth.depth, evidence.booth.height))
            self.assertEqual({part.type for part in evidence.parts}, PART_TYPES | {
                "lamp", "stool", "planter", "stand", "stand_top", "stand_second", "guide", "sign", "stand_sign",
                "stand_flag"})
            # Both instances reach the .glb with their shape, not only as empty nodes.
            self.assertEqual(sorted((part.index, part.width, part.depth, part.height)
                                    for part in evidence.parts if part.type == "planter"),
                             [(27, 0.3, 0.2, 0.6), (28, 0.3, 0.2, 0.6)])
        with self.subTest("each part is measured as it is exported"):
            measured = {item["name"]: item["size"] for item in facts["objects"]}
            for part in evidence.parts:
                for got, want in zip((part.width, part.depth, part.height), measured[f"comp__{part.index}__{part.type}"]):
                    self.assertAlmostEqual(got, want, delta=0.002, msg=part.type)
        with self.subTest("the app takes it"):
            read = app_reads("blend", data, answer)
            self.assertEqual((read.booth, read.sizes_trusted), (evidence.booth, True))
        with self.subTest("pictures"):
            for name, share in self.colours(answer, "views").items():
                self.assertLess(share["magenta"], 0.0001, name)
                self.assertGreater(share["green"], 0.0005, name)  # control: the glowing lamp is seen

    def test_the_picture_check_sees_a_switched_off_part(self):
        # Positive control for the pictures above: a converter that shows switched-off parts in them alone.
        faulty = self.start_helper("pictures", env=("HELPER_CONVERT=/scripts/show_switched_off.py",),
                                   extra=("-v", f"{FIXTURE_SCRIPTS}:/scripts:ro"))
        status, answer = self.convert(faulty, "blend", self.fixture("visibility.blend"))
        self.assertEqual(status, 200, brief(answer))
        for name, share in self.colours(answer, "views-control").items():
            self.assertGreater(share["magenta"], 0.01, name)

    def with_small_pictures(self, name, kind="blend"):
        """A file's answer from a helper that makes small pictures and is else the same."""
        if not hasattr(type(self), "quick_helper"):
            type(self).quick_helper = self.start_helper("quick", env=("HELPER_CONVERT=/scripts/small_pictures.py",),
                                                        extra=("-v", f"{FIXTURE_SCRIPTS}:/scripts:ro"))
        status, answer = self.convert(self.quick_helper, kind, self.fixture(name))
        self.assertEqual(status, 200, brief(answer))
        return answer

    def quick(self, name):
        """That answer, and the app's reading of its .glb."""
        answer = self.with_small_pictures(name)
        return answer, read_design(base64.b64decode(answer["glb"]), name="model.glb")

    def assert_sizes(self, got, want, label=None):
        self.assertEqual(len(got), len(want), label)
        for side, other in zip(got, want):
            self.assertAlmostEqual(side, other, delta=0.002, msg=label)

    def test_placed_copies_are_the_same_size_whatever_unit_the_file_is_drawn_in(self):
        # One scene in metres and in centimetres: a turned copy with a child of its own, and a copy inside a placed
        # collection, of a collection that is shown too; both collections have an offset, and the copies and the
        # child reach past the floor.
        chair = (0.4, 0.6, 0.6)
        measured = {"comp__50__floor": (6.0, 3.0, 0.05), "comp__51__seat": (0.4, 0.6, 0.1),
                    "comp__52__back": (0.4, 0.1, 0.5), "comp__53__turned": (0.6, 0.4, 0.6), "comp__55__nested": chair,
                    "comp__56__tag": (0.2, 0.2, 0.2)}
        # The app reads the tag as part of the copy it hangs from, 2 m away: x 4.7 to 5.3, y -0.2 to 2.1, z 0 to 1.
        parts = {50: (6.0, 3.0, 0.05), 51: chair, 53: (0.6, 2.3, 1.0), 55: chair}
        green = {}
        for name, scale in (("copies.blend", 1.0), ("copies_cm.blend", 0.01)):
            with self.subTest(name):
                answer, evidence = self.quick(name)
                facts = answer["facts"]
                self.assertEqual((facts["units"]["scale_to_metres"], facts["notes"]), (scale, []))
                self.assertEqual({item["name"] for item in facts["objects"]}, set(measured))
                for item in facts["objects"]:
                    self.assert_sizes(item["size"], measured[item["name"]], item["name"])
                self.assert_sizes(facts["size"], (9.0, 3.6, 1.0))
                self.assert_sizes((evidence.booth.width, evidence.booth.depth, evidence.booth.height), (9.0, 3.6, 1.0))
                self.assertEqual(sorted(part.index for part in evidence.parts), sorted(parts))
                for part in evidence.parts:
                    self.assert_sizes((part.width, part.depth, part.height), parts[part.index], part.type)
                exported = glb_names(base64.b64decode(answer["glb"]))
                self.assertEqual((exported["comp__51__seat"], exported["comp__52__back"]), (3, 3))
                green[name] = {view: share["green"] for view, share in self.colours(answer, f"views-{name}").items()}
        for view, share in green["copies.blend"].items():  # the chairs' backs glow: the pictures agree too
            self.assertGreater(share, 0.0005, view)
            self.assertAlmostEqual(green["copies_cm.blend"][view], share, delta=0.1 * share, msg=view)

    def test_shapes_of_every_kind_are_in_the_glb_once(self):
        # Copies made by Geometry Nodes (beside the object's own shape, and on their own) and by particles, a metaball
        # and a text.
        answer, evidence = self.quick("kept.blend")
        facts = answer["facts"]
        self.assertEqual(facts["notes"], [])
        measured = {item["name"]: item["size"] for item in facts["objects"]}
        self.assertEqual(set(measured), {"comp__60__floor", "comp__61__rail", "comp__62__row", "comp__63__ball",
                                         "comp__66__wall", "comp__67__label", "comp__68__plant", "comp__69__leaf"})
        self.assertEqual({part.index for part in evidence.parts}, {60, 61, 62, 63, 66, 67, 68, 69})
        self.assert_sizes(measured["comp__61__rail"], (1.15, 0.2, 0.2))
        self.assert_sizes(measured["comp__62__row"], (1.2, 0.3, 0.8))
        for part in evidence.parts:
            self.assert_sizes((part.width, part.depth, part.height), measured[f"comp__{part.index}__{part.type}"], part.type)
        self.assertGreater(facts["size"][0], 7.0)  # the ball reaches past the 6 m floor
        self.assertEqual(shapes_in(base64.b64decode(answer["glb"])), 2 + 4 + 3 + 1 + 1 + 1 + 3 + 1)
        read = app_reads("blend", self.fixture("kept.blend"), answer)
        self.assertEqual((read.booth, read.sizes_trusted), (evidence.booth, True))

    def assert_measured_as_exported(self, name, shapes):
        """Converts the file with no note; every object's size is the one its part has in the .glb, which holds as
        many shapes as given. Returns the sizes."""
        return self.assert_exported(name, *self.quick(name), shapes)

    def assert_exported(self, name, answer, evidence, shapes):
        facts = answer["facts"]
        measured = {item["name"]: item["size"] for item in facts["objects"]}
        with self.subTest("no note", file=name):
            self.assertEqual(facts["notes"], [])
        with self.subTest("each part is measured as it is exported", file=name):
            self.assertEqual({f"comp__{part.index}__{part.type}" for part in evidence.parts}, set(measured))
            for part in evidence.parts:
                self.assert_sizes((part.width, part.depth, part.height), measured[f"comp__{part.index}__{part.type}"],
                                  part.type)
            self.assertEqual(shapes_in(base64.b64decode(answer["glb"])), shapes)
        with self.subTest("the app takes it", file=name):
            self.assertEqual(app_reads("blend", self.fixture(name), answer).booth, evidence.booth)
        return measured

    def test_what_a_file_keeps_twice_is_measured_exported_and_pictured_as_it_renders(self):
        # kept_twice.blend: modifiers, steps, nodes, copies, a curve, a surface and a ball that differ between working in the
        # file and rendering it. The pictures always show the second, so the sizes and the .glb must too.
        answer, evidence = self.quick("kept_twice.blend")
        measured = self.assert_exported("kept_twice.blend", answer, evidence, shapes=2 + 4 + 5 + (1 + 10) + 2 + 2)
        with self.subTest("what is there"):
            self.assertEqual(set(measured), {
                "comp__60__floor", "comp__66__wall", "comp__140__smooth_when_rendered", "comp__141__smooth_while_working",
                "comp__142__smoother_when_rendered", "comp__143__always_smooth", "comp__144__post", "comp__145__arch",
                "comp__146__plant", "comp__147__leaf", "comp__148__ball", "comp__149__lamp", "comp__151__block",
                "comp__152__shade", "comp__153__adaptive", "comp__154__crumb"})
        self.assertLess(measured["comp__143__always_smooth"][0], 0.9)  # control: smoothing makes the 1 m cube smaller
        for name, size in (("comp__140__smooth_when_rendered", measured["comp__143__always_smooth"]),
                           ("comp__141__smooth_while_working", (1.0, 1.0, 1.0)),
                           ("comp__142__smoother_when_rendered", measured["comp__143__always_smooth"]),
                           ("comp__144__post", (0.6, 0.6, 0.5)), ("comp__151__block", (0.4, 0.4, 0.4)),
                           ("comp__153__adaptive", (1.0, 1.0, 1.0))):
            with self.subTest(name):
                self.assert_sizes(measured[name], size, name)
        with self.subTest("arch"):
            self.assertGreater(measured["comp__145__arch"][2], 0.5)
        for view, share in self.colours(answer, "views-kept-twice").items():
            with self.subTest("pictures", view=view):
                self.assertLess(share["magenta"], 0.0001)  # neither the crate nor, in its square corner, the crumb
                self.assertGreater(share["green"], 0.0005)

    def test_parts_that_were_being_edited_when_the_file_was_saved_are_measured(self):
        # Until Blender leaves that mode, it lists such a part without a face, though a picture shows it.
        measured = self.assert_measured_as_exported("edited.blend", shapes=2 + 2)
        self.assertEqual(set(measured), {"comp__60__floor", "comp__66__wall", "comp__160__crate", "comp__161__stool"})
        for name in ("comp__160__crate", "comp__161__stool"):
            self.assert_sizes(measured[name], (0.5, 0.5, 0.5), name)

    def test_texts_and_curves_in_placed_copies_are_counted_once(self):
        # Blender lists such a copy twice, as the text or curve and as its mesh; the .glb holds it once. A line without
        # thickness is not drawn, so nothing is missing without it.
        measured = self.assert_measured_as_exported("outlined.blend", shapes=2 + 4 + 3 + 3)
        self.assertEqual(set(measured), {"comp__60__floor", "comp__66__wall", "comp__70__board", "comp__71__names",
                                         "comp__72__rope"})
        self.assert_sizes(measured["comp__72__rope"], (1.1, 0.1, 0.1))

    def test_things_that_draw_nothing_are_neither_measured_nor_noted(self):
        # Hair switched off for rendering, and a hair object and a point cloud with nothing in them.
        measured = self.assert_measured_as_exported("undrawn.blend", shapes=2 + 1)
        self.assertEqual(set(measured), {"comp__60__floor", "comp__66__wall", "comp__73__brush"})

    def test_objects_that_place_their_child_are_measured_as_they_render(self):
        # The child shows only as the copies, never as itself; the object's own shape shows only when it renders.
        measured = self.assert_measured_as_exported("instancers.blend", shapes=2 + (1 + 8) + 1 + (1 + 1))
        self.assertEqual(set(measured), {"comp__60__floor", "comp__66__wall", "comp__80__cube", "comp__82__lamps",
                                         "comp__84__tray"})
        self.assert_sizes(measured["comp__80__cube"], (1.1, 1.1, 1.1))
        self.assert_sizes(measured["comp__82__lamps"], (0.2, 0.2, 0.2))
        self.assert_sizes(measured["comp__84__tray"], (1.0, 0.8, 0.2))

    def test_a_placed_object_that_places_its_own_child_is_measured_as_it_renders(self):
        # 8 trays, a cup on each of their 4 corners, and a cup on each of the cube's own 8 corners, where Blender puts
        # a child's child too. The tray itself, and the cups it would place where it stands, never render.
        measured = self.assert_measured_as_exported("nested_instancers.blend", shapes=2 + 1 + 8 + 8 * 4 + 8)
        self.assertEqual(set(measured), {"comp__60__floor", "comp__66__wall", "comp__86__stand"})
        self.assert_sizes(measured["comp__86__stand"], (1.5, 1.5, 1.1))

    # placed_<what>.blend: how many shapes a render draws there, beside the floor and the wall.
    PLACED = {
        "nodes_in_a_copy": 1 + 3, "only_nodes_in_a_copy": 1, "line_nodes_in_a_copy": 1, "corners_in_a_copy": 2 * (1 + 8),
        "texts_on_corners": 1 + 8, "nodes_on_corners": 1 + 8 * (1 + 3), "copies_on_faces": (1 + 3) + 1 + 6 * (1 + 3),
        "leaves_on_a_hidden_pot": 3 + 1, "tags_on_copies_that_place_nothing": 1 + 1, "things_that_do_not_render": 1 + 1 + 3,
        "leaning_parts": 1 + 1, "many_chairs": 200 * 45,
    }
    # The same where a part hangs from another: the app counts it with that one, so their sizes are not compared.
    PLACED_BELOW_ANOTHER = {"ball_on_corners": 1 + 1, "grandchild_of_corners": 1 + 8 + 8 + 1, "copy_on_its_own_part": 1 + 1}

    def test_whatever_places_a_shape_the_glb_holds_it_once_where_it_is_drawn(self):
        for what, shapes in self.PLACED.items():
            with self.subTest(what):
                self.assert_measured_as_exported(f"placed_{what}.blend", 2 + shapes)
        for what, shapes in self.PLACED_BELOW_ANOTHER.items():
            with self.subTest(what):
                answer, evidence = self.quick(f"placed_{what}.blend")
                self.assertEqual(answer["facts"]["notes"], [])
                self.assertEqual(shapes_in(base64.b64decode(answer["glb"])), 2 + shapes)
                self.assert_sizes((evidence.booth.width, evidence.booth.depth, evidence.booth.height), answer["facts"]["size"])

    def test_a_part_is_exported_as_it_is_drawn_not_as_its_mesh_is_kept(self):
        # A shape key makes the sail 0.8 m wide, its mesh is 0.4 m; its colour is set on the object, and has Holdout nodes
        # that it does not use: no note and no hole.
        answer, evidence = self.quick("posed.blend")
        self.assertEqual(answer["facts"]["notes"], [])
        sail = next(part for part in evidence.parts if part.type == "sail")
        self.assert_sizes((sail.width, sail.depth, sail.height), (0.8, 0.4, 0.4))
        self.assert_sizes(next(item["size"] for item in answer["facts"]["objects"] if item["name"] == "comp__107__sail"),
                          (0.8, 0.4, 0.4))
        self.assertIn(b'"sail_colour"', base64.b64decode(answer["glb"]))
        for view, share in self.colours(answer, "views-posed").items():
            self.assertLess(share["black"], 0.0001, view)

    def test_objects_that_share_a_text_or_a_curve_share_its_mesh(self):
        # Blender works out a mesh for each object. Written once each, many linked logos would make the .glb too large.
        answer, evidence = self.quick("linked_shapes.blend")
        self.assertEqual(answer["facts"]["notes"], [])
        data = base64.b64decode(answer["glb"])
        self.assertEqual(shapes_in(data), 2 + 3 + 2)
        sizes = {part.index: (part.width, part.depth, part.height) for part in evidence.parts}
        self.assert_sizes(sizes[131], sizes[130])
        self.assert_sizes(sizes[134], sizes[133])
        self.assertAlmostEqual(sizes[130][2], 0.04, delta=0.002)
        self.assertGreater(sizes[132][2], 0.1)  # its own modifier makes it thicker: not the same shape
        self.assertEqual(meshes_in(data), 2 + 2 + 1)

    def test_a_shared_text_that_its_curve_or_parent_changes_keeps_a_mesh_of_its_own(self):
        # Two texts on one 4 m line, the first at half size; two on one lattice, of which it stretches only the second.
        answer, evidence = self.quick("bent_texts.blend")
        self.assertEqual(answer["facts"]["notes"], [])
        sizes = {part.index: (part.width, part.depth, part.height) for part in evidence.parts}
        for index in (155, 156):
            with self.subTest("on the line", part=index):
                self.assertTrue(2.5 < sizes[index][0] < 5.0, sizes[index])
        with self.subTest("on the lattice"):
            self.assertAlmostEqual(sizes[158][0], 2 * sizes[157][0], delta=0.01)
        with self.subTest("meshes"):
            self.assertEqual(meshes_in(base64.b64decode(answer["glb"])), 2 + 2 + 2)
        with self.subTest("overall"):
            self.assert_sizes((evidence.booth.width, evidence.booth.depth, evidence.booth.height), (6.0, 3.0, 2.55))

    def test_texts_in_a_collection_placed_whole_are_one_part_each(self):
        answer, evidence = self.quick("collection_placed_whole.blend")
        self.assertEqual(answer["facts"]["notes"], [])
        self.assertEqual(shapes_in(base64.b64decode(answer["glb"])), 2 + 3 * 3)
        for part in evidence.parts:
            self.assertIsNotNone(part.width, part.type)
        self.assertEqual(Counter(part.type for part in evidence.parts),
                         {"floor": 1, "wall": 1, "chair": 3, "sign": 3, "rail": 3})

    def test_two_things_placed_on_the_same_corners_keep_their_own_shape_and_name(self):
        # Blender gives the chair, the copy of nothing and the table on one corner the same number, and so the stool and
        # the lamp on one face.
        answer, evidence = self.quick("two_on_corners.blend")
        self.assertEqual(answer["facts"]["notes"], [])
        self.assertEqual(Counter(part.type for part in evidence.parts), {"floor": 1, "wall": 1, "chair": 8, "table": 8, "stool": 1, "lamp": 1})
        sizes = {"chair": (0.2, 0.2, 0.3), "table": (0.4, 0.3, 0.2), "stool": (0.3, 0.3, 0.4), "lamp": (0.1, 0.1, 0.6)}
        for part in evidence.parts:
            if part.type in sizes:
                self.assert_sizes((part.width, part.depth, part.height), sizes[part.type], part.type)
        self.assertEqual(shapes_in(base64.b64decode(answer["glb"])), 2 + (1 + 8 * 2) + (1 + 2))
        self.assert_sizes((evidence.booth.width, evidence.booth.depth, evidence.booth.height), answer["facts"]["size"])

    def test_parts_keep_their_order_and_lights_and_cameras_are_none(self):
        # Parts are numbered P1, P2, ... in the order of the .glb: by name, and a part whose parent is left out last.
        answer, evidence = self.quick("in_order.blend")
        self.assertEqual(answer["facts"]["notes"], [])
        self.assertEqual([part.index for part in evidence.parts], [1, 2, 3, 10, 11, 60, 66, 4])
        names = glb_names(base64.b64decode(answer["glb"]))
        self.assertEqual((names["comp__5__spotlight"], names["comp__6__camera"]), (0, 0))

    def test_shapes_that_cannot_be_exported_are_noted(self):
        for what in ("hair", "points", "smoke", "strands", "crowd", "crowd_on_hidden_copies", "turned_crowd", "knobs_beside_a_chair",
                     "corners_in_a_collection_placed_whole", "keyed_switch", "moved_surface_of_nodes"):
            with self.subTest(what):
                name = f"missing_{what}.blend"
                answer, evidence = self.quick(name)
                self.assertEqual(answer["facts"]["notes"], ["parts_missing"])
                if "crowd" in what:  # as many of the 25,000 as the app reads, and the counter listed after them is whole
                    data = base64.b64decode(answer["glb"])
                    counter = next(part for part in evidence.parts if part.type == "counter")
                    self.assert_sizes((counter.width, counter.depth, counter.height), (1.0, 0.5, 1.0))
                    if what != "turned_crowd":
                        self.assertEqual(len(glb_nodes(data)), 20_000)
                    else:  # the text of so many turned places is what fills up first
                        self.assertGreater(description_size(data), 0.85 * 4 * 1024 * 1024)
                if what == "corners_in_a_collection_placed_whole":  # each tray holds its own cup all the same
                    nodes = glb_nodes(base64.b64decode(answer["glb"]))
                    held = [[nodes[child]["name"] for child in node.get("children", ())] for node in nodes
                            if node["name"] == "comp__117__tray"]
                    self.assertEqual(held, 3 * 4 * [["comp__118__cup"]])
                if what == "points":  # it changes the overall size: staff are told what to send instead
                    with self.assertRaises(IntakeRefused) as caught:
                        app_reads("blend", self.fixture(name), answer)
                    self.assertEqual((caught.exception.code, caught.exception.cause), ("model_incomplete", "answer_size"))
                else:
                    self.assert_app_notes_shapes(name, answer)

    def test_what_is_another_size_in_the_pictures_is_noted(self):
        # First what makes the note right: measured is one thing, and the front picture shows another.
        def converted(what):
            answer = self.with_small_pictures(f"missing_{what}.blend")
            sizes = {item["name"]: item["size"] for item in answer["facts"]["objects"]}
            return answer["facts"]["notes"], sizes, self.colours(answer, f"views-{what}")["front.jpg"]
        for what in ("moved_surface", "moved_surface_grouped"):  # the second with the material's output in a node group
            notes, sizes, front = converted(what)
            with self.subTest("a material that moves the surface, in the picture", file=what):
                self.assert_sizes(sizes["comp__170__pillar"], sizes["comp__171__post"])
                self.assertGreater(front["green"], 2 * front["magenta"])
            with self.subTest("a material that moves the surface, noted", file=what):
                self.assertEqual(notes, ["parts_missing"])
        with self.subTest("an object on still particles of which some show while working"):
            notes, sizes, front = converted("some_particles")
            self.assertLess(sizes["comp__173__some"][0] + 0.02, sizes["comp__174__all"][0])
            self.assertAlmostEqual(front["green"], front["magenta"], delta=0.2 * front["magenta"])
            self.assertEqual(notes, ["parts_missing"])
        with self.subTest("nodes that ask for the camera"):
            notes, sizes, front = converted("nodes_ask_for_camera")
            self.assertEqual(set(sizes), {"comp__60__floor", "comp__66__wall"})
            self.assertGreater(front["green"], 0.0005)
            self.assertGreater(front["magenta"], 0.0005)
            self.assertEqual(notes, ["parts_missing"])

    def test_what_no_camera_sees_is_neither_measured_nor_exported(self):
        answer, evidence = self.quick("hidden_from_camera.blend")
        with self.subTest("pictures"):
            for view, share in self.colours(answer, "views-hidden").items():
                self.assertLess(share["magenta"], 0.0001, view)
                self.assertGreater(share["green"], 0.0005, view)
        measured = self.assert_exported("hidden_from_camera.blend", answer, evidence, shapes=2 + 1 + 1 + 1)
        self.assertEqual(set(measured), {"comp__60__floor", "comp__66__wall", "comp__178__tag", "comp__179__chair",
                                         "comp__182__flag"})
        self.assertEqual(set(glb_names(base64.b64decode(answer["glb"]))), set(measured) | {"seat"})
        self.assert_sizes(measured["comp__179__chair"], (0.4, 0.4, 0.5))
        self.assert_sizes(answer["facts"]["size"], (6.0, 3.0, 2.55))

    def test_what_the_files_own_render_shows_only_a_shadow_of_is_left_out(self):
        # Shadow Catcher and Indirect Only. First what the file's own scene renders, which everything else must follow.
        own = writable_dir(self.work, "own-render")
        self.builder("--python-exit-code", "3", "/fixtures/only_a_shadow.blend", "--python", "/scripts/own_render.py", "--", "/out",
                     mounts=((self.fixtures, "/fixtures", "ro"), (own, "/out", "rw")))
        shown, control = self.colours_in(own / "as_set"), self.colours_in(own / "not_set")
        for view in shown:
            with self.subTest("the file's own render", view=view):
                self.assertLess(shown[view]["magenta"], 0.0001)
                self.assertGreater(shown[view]["green"], 0.0005)  # a copy of what stands in such a collection does show
                self.assertGreater(control[view]["magenta"], 0.01)  # control: only the two settings keep it out
        answer, evidence = self.quick("only_a_shadow.blend")
        for view, share in self.colours(answer, "views-only-a-shadow").items():
            with self.subTest("pictures", view=view):
                self.assertLess(share["magenta"], 0.0001)
                self.assertGreater(share["green"], 0.0005)
        measured = self.assert_exported("only_a_shadow.blend", answer, evidence, shapes=2 + 1 + 1 + 1)
        left = {"comp__60__floor", "comp__66__wall", "comp__191__chair", "comp__194__tag", "comp__196__stool"}
        with self.subTest("names"):
            self.assertEqual(set(measured), left)
            self.assertEqual(set(glb_names(base64.b64decode(answer["glb"]))), left | {"seat", "comp__195__stool"})
        with self.subTest("sizes"):
            self.assert_sizes(measured["comp__191__chair"], (0.4, 0.4, 0.5))
            self.assert_sizes(answer["facts"]["size"], (6.0, 3.0, 2.55))
        with self.subTest("a file that renders with EEVEE, which knows neither setting, is noted"):
            facts = self.with_small_pictures("only_a_shadow_eevee.blend")["facts"]
            self.assertEqual(({item["name"] for item in facts["objects"]}, facts["notes"]), (left, ["parts_missing"]))

    def test_what_another_engine_shows_though_it_is_hidden_from_the_camera_is_noted(self):
        # The pictures here are made by Cycles, which hides both; the file's own render shows them.
        for engine in ("eevee", "workbench"):
            with self.subTest(engine):
                facts = self.with_small_pictures(f"only_{engine}_shows.blend")["facts"]
                self.assertEqual(({item["name"] for item in facts["objects"]}, facts["notes"]),
                                 ({"comp__60__floor", "comp__66__wall"}, ["parts_missing"]))
                self.assert_sizes(facts["size"], (6.0, 3.0, 2.55))

    def test_what_a_render_cuts_out_as_a_hole_is_measured_and_noted(self):
        answer, evidence = self.quick("holes.blend")
        sizes = {item["name"]: item["size"] for item in answer["facts"]["objects"]}
        with self.subTest("measured"):
            self.assertEqual(set(sizes), {"comp__60__floor", "comp__66__wall", "comp__202__panel", "comp__203__card", "comp__204__tag"})
            self.assert_sizes(sizes["comp__202__panel"], (1.0, 0.1, 1.0))
            self.assert_sizes(sizes["comp__203__card"], (0.8, 0.1, 0.6))
            self.assertEqual({f"comp__{part.index}__{part.type}" for part in evidence.parts}, set(sizes))
        with self.subTest("noted"):
            self.assertEqual(answer["facts"]["notes"], ["parts_missing"])
        for view, share in self.colours(answer, "views-holes").items():
            with self.subTest("pictures", view=view):
                self.assertLess(share["magenta"], 0.0001)
                self.assertGreater(share["green"], 0.0005)
                self.assertGreater(share["black"], 0.0005)

    def test_what_a_material_cuts_out_as_a_hole_is_measured_and_noted(self):
        # A Holdout in a material: on a panel of the scene's own, the same with all its nodes in one group, the material's
        # output too, and in a node group of a material that Geometry Nodes gives.
        for name, cut, size in (("hole_material", "comp__206__panel", (1.0, 0.1, 1.0)),
                                 ("hole_material_grouped", "comp__206__panel", (1.0, 0.1, 1.0)),
                                 ("hole_material_of_nodes", "comp__207__crate", (0.6, 0.6, 0.6))):
            answer, evidence = self.quick(f"{name}.blend")
            sizes = {item["name"]: item["size"] for item in answer["facts"]["objects"]}
            with self.subTest("measured", file=name):
                self.assertEqual(set(sizes), {"comp__60__floor", "comp__66__wall", "comp__204__tag", cut})
                self.assert_sizes(sizes[cut], size, cut)
                self.assertEqual({f"comp__{part.index}__{part.type}" for part in evidence.parts}, set(sizes))
            for view, share in self.colours(answer, f"views-{name}").items():
                with self.subTest("pictures", file=name, view=view):
                    self.assertGreater(share["black"], 0.0005)
                    self.assertGreater(share["green"], 0.0005)
            with self.subTest("noted", file=name):
                self.assertEqual(answer["facts"]["notes"], ["parts_missing"])
            with self.subTest("the app's words", file=name):
                self.assert_app_notes_shapes(f"{name}.blend", answer)

    def test_a_hole_that_only_the_pictures_show_is_measured_and_noted(self):
        # The pictures here are made by Cycles, which cuts these out; the file's own render shows them.
        left = {"comp__60__floor", "comp__66__wall", "comp__204__tag"}
        for name, cut_out in (("holes_workbench", {"comp__202__panel": (1.0, 0.1, 1.0), "comp__203__card": (0.8, 0.1, 0.6)}),
                              ("hole_eevee", {"comp__205__banner": (1.0, 0.1, 1.5)})):
            answer = self.with_small_pictures(f"{name}.blend")
            sizes = {item["name"]: item["size"] for item in answer["facts"]["objects"]}
            with self.subTest("measured", file=name):
                self.assertEqual(set(sizes), left | set(cut_out))
                for part, size in cut_out.items():
                    self.assert_sizes(sizes[part], size, part)
            with self.subTest("noted", file=name):
                self.assertEqual(answer["facts"]["notes"], ["parts_missing"])
            for view, share in self.colours(answer, f"views-{name}").items():
                with self.subTest("pictures", file=name, view=view):
                    self.assertLess(share["magenta"], 0.0001)
                    self.assertGreater(share["green"], 0.0005)

    def test_facts_over_the_cap_are_trimmed_not_refused(self):
        # big_facts.blend writes several MB of facts (non-ASCII text is escaped to 6 bytes a character).
        facts = self.with_small_pictures("big_facts.blend")["facts"]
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

    # ------------------------------------------------------------------ as a server runs it

    def host_script(self, *args, stdin=None):
        """scripts/blender_helper_host.sh for the instance "rehearsal": exit code, record (None without one), all output."""
        done = subprocess.run([BASH, str(HOST_SCRIPT), args[0], "--instance", "rehearsal", *args[1:]], input=stdin,
                              stdin=subprocess.DEVNULL if stdin is None else None, capture_output=True, timeout=300)
        text = (done.stdout + done.stderr).decode(errors="replace")
        lines = done.stdout.decode().strip().splitlines()
        return done.returncode, json.loads(lines[-1]) if lines else None, text

    def test_the_helper_as_a_server_runs_it_has_its_limits_and_nobody_but_its_app(self):
        network, own_address = "sqag-blender-helper-rehearsal", "10.213.47.3"
        image = docker("image", "inspect", "--format", "{{.Id}}", IMAGE).stdout.decode().strip()
        app, other = f"sqag-app-{self.suffix}", f"sqag-other-{self.suffix}"
        listener = f"sqag-listener-{self.suffix}"
        self.addCleanup(docker, "network", "rm", network, check=False)
        self.addCleanup(docker, "rm", "-f", app, other, listener, f"{network}-blender-helper-1", check=False)
        python = "/usr/local/bin/sqag-python"
        key = secrets.token_urlsafe(48)

        def faults(wanted_code=1):
            code, record, text = self.host_script("check", "--image", image)
            self.assertNotIn(key, text)
            self.assertEqual((code, record["result"]), (wanted_code, "pass" if wanted_code == 0 else "fail"), text)
            return record["faults"]

        # A network of that name which the script did not make is refused, and nothing starts on it.
        docker("network", "create", "--internal", network)
        code, _, text = self.host_script("start", "--image", image, stdin=key.encode() + b"\n")
        self.assertEqual(code, 1, text)
        self.assertIn("not isolated from this server", text)
        self.assertEqual(docker("ps", "-aq", "--filter", f"network={network}").stdout, b"")
        docker("network", "rm", network)

        code, record, text = self.host_script("start", "--image", image, stdin=key.encode() + b"\n")
        self.assertEqual((code, record and record["result"]), (0, "pass"), text)
        self.assertNotIn(key, text)
        served = record["container"]

        with self.subTest("the limits are those of HELPER_RUN_FLAGS"):
            def limits(name):
                flags = json.loads(docker("inspect", "--format", "{{json .HostConfig}}", name).stdout)
                named = ("ReadonlyRootfs", "Tmpfs", "CapAdd", "CapDrop", "SecurityOpt", "PidsLimit", "NanoCpus", "Memory",
                         "MemorySwap", "Privileged", "PidMode", "IpcMode", "Devices", "Init", "PortBindings", "Binds", "Mounts")
                return {flag: flags.get(flag) or None for flag in named}
            self.assertEqual(limits(served), limits(self.helper))
            restart = docker("inspect", "--format", "{{.HostConfig.RestartPolicy.Name}}", served).stdout.decode().strip()
            self.assertEqual(restart, "unless-stopped")

        docker("run", "-d", "--name", app, "--network", network, "--ip", own_address, "--label",
               "com.docker.compose.service=quote-rehearsal", "-e", "SQAG_BLENDER_HELPER_URL=http://blender-helper:8080",
               "-e", f"SQAG_BLENDER_HELPER_SIGNING_KEY={key}", "-v", f"{ROOT}:/app:ro", "--entrypoint", "/bin/sleep", IMAGE, "900")
        docker("run", "-d", "--name", other, "--entrypoint", "/bin/sleep", IMAGE, "900")

        with self.subTest("nobody else can join by itself, and check names whoever did with an address of its own"):
            refused = docker("network", "connect", network, other, check=False)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn(b"no available IPv4 addresses", refused.stderr)
            self.assertEqual(faults(0), [])
            docker("network", "connect", "--ip", "10.213.47.4", network, other)
            self.assertEqual(faults(), [f"another container is on the network: {other}"])
            docker("network", "disconnect", network, other)

        with self.subTest("the server's own services, the internet and names are out of reach"):
            # A program on the server itself, at every address of it. The default network's gateway is one of them.
            docker("run", "-d", "--name", listener, "--network", "host", "--entrypoint", python, IMAGE, "-I", "-m", "http.server", "18765")
            gateway = docker("network", "inspect", "--format", "{{(index .IPAM.Config 0).Gateway}}", "bridge").stdout.decode().strip()
            probe = ("import socket, sys\n"
                     "for host, port in (item.rsplit(':', 1) for item in sys.argv[1:]):\n"
                     "    try: socket.create_connection((host, int(port)), timeout=4).close(); print('REACHED')\n"
                     "    except OSError: print('BLOCKED')\n")
            asked = (f"{gateway}:18765", "1.1.1.1:443", "example.com:443")
            for _ in range(20):  # control: the default network reaches all three
                open_net = docker("exec", other, python, "-I", "-c", probe, *asked).stdout.decode().split()
                if open_net == ["REACHED"] * 3:
                    break
                time.sleep(0.5)
            self.assertEqual(open_net, ["REACHED"] * 3)
            # 10.213.47.1 is where the server would stand on this network if it were not isolated.
            closed = docker("exec", app, python, "-I", "-c", probe, *asked, "10.213.47.1:18765", "blender-helper:8080")
            self.assertEqual(closed.stdout.decode().split(), ["BLOCKED"] * 4 + ["REACHED"])

        with self.subTest("a booth converts for the app, through the script a release checks it with"):
            done = docker("exec", "-i", app, python, "-B", "/app/scripts/check_blender_helper.py", "booth.blend",
                          stdin=self.fixture("booth.blend"), check=False)
            said = json.loads(done.stdout)
            self.assertEqual((done.returncode, said["result"], said["kind"], said["pictures"]), (0, "read", "blend", 4), said)
            self.assert_booth(said["size_metres"])
            self.assertGreater(said["helper_blender_peak_bytes"], 2 ** 20)
            self.assertGreater(said["this_process_peak_bytes"], 2 ** 20)
            self.assertNotIn(key, (done.stdout + done.stderr).decode())

        with self.subTest("stopped it keeps its key and comes back; its network stays while the app has it"):
            code, _, text = self.host_script("stop", "--remove")
            self.assertEqual(code, 1, text)
            self.assertIn(f"still used by {app}", text)
            self.assertEqual(self.host_script("stop")[0], 0)
            self.assertEqual(faults(), ["the helper is not running"])
            code, record, text = self.host_script("start", "--keep-key", "--image", image)
            self.assertEqual((code, record and record["container"]), (0, served), text)
            # Only a request signed with the same key gets as far as the file.
            done = docker("exec", "-i", app, python, "-B", "/app/scripts/check_blender_helper.py", "broken.blend",
                          stdin=b"BLENDER-v405" + secrets.token_bytes(4096), check=False)
            self.assertEqual((done.returncode, json.loads(done.stdout).get("cause")), (1, "helper_unreadable"))

        with self.subTest("another flag is found"):
            docker("update", "--memory", "3g", "--memory-swap", "3g", served)
            self.assertEqual(faults(), ["the helper differs from the compose file: Memory",
                                        "the helper differs from the compose file: MemorySwap"])

        docker("rm", "-f", app)
        code, _, text = self.host_script("stop", "--remove")
        self.assertEqual(code, 0, text)
        self.assertNotEqual(docker("network", "inspect", network, check=False).returncode, 0)
        self.assertEqual(docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={network}").stdout, b"")

    def test_a_server_makes_the_models_it_asks_for_and_no_others(self):
        # The command of build-helper itself, from its plan, on this image under the tag it would have.
        commit, folder = secrets.token_hex(20), Path(self.work) / "server"
        shutil.copytree(FIXTURE_SCRIPTS, folder / "tests" / "blender_helper")
        plan = subprocess.run([BASH, str(BUILD_SCRIPT), "build-helper", "--dry-run", "--commit", commit, "--tar", "x.tar",
                               "--tar-sha256", "0" * 64, "--dist", "dist", "--workdir", folder.as_posix()],
                              capture_output=True, text=True, check=True).stdout.splitlines()
        command = shlex.split(plan[-1].removeprefix("PLAN "))
        self.assertEqual(command[:2], ["docker", "run"])
        models = writable_dir(folder, "models")
        docker("tag", IMAGE, f"sqag-blender-helper:{commit}")
        self.addCleanup(docker, "rmi", f"sqag-blender-helper:{commit}", check=False)
        docker(*command[1:])
        sizes = {path.name: path.stat().st_size for path in models.iterdir()}
        self.assertEqual(set(sizes), {"booth.blend", "booth.fbx", "booth.obj", "booth.3ds", "booth.glb", "booth_heavy.blend"})
        limit = 128 * 1024 * 1024
        self.assertTrue(limit - 2 ** 20 < sizes["booth_heavy.blend"] <= limit, sizes)
        self.assertLess(sizes["booth.blend"], 2 ** 24)
        self.with_small_pictures("booth.blend")  # starts that helper
        status, answer = self.convert(self.quick_helper, "blend", (models / "booth_heavy.blend").read_bytes())
        self.assertEqual(status, 200, brief(answer))
        self.assert_booth(answer["facts"]["size"])
        self.assertEqual(answer["facts"]["counts"]["objects"], 9)  # what makes it heavy is drawn nowhere
        unknown = docker(*command[1:-1], "hostile.blend", check=False)
        self.assertNotEqual(unknown.returncode, 0)
        self.assertFalse((models / "hostile.blend").exists())

    def test_image_runs_as_the_helper_user(self):
        config = json.loads(docker("image", "inspect", IMAGE, "--format", "{{json .Config}}").stdout)
        self.assertEqual(config["User"], f"{HELPER_UID}:{HELPER_UID}")


def tests_in(suite):
    """Every test of a suite, one by one."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from tests_in(item)
        else:
            yield item


def load_tests(loader, suite, pattern):
    """unittest asks this for the tests of this file: those of the leg in SQAG_BLENDER_HELPER_LEG, or all without it. An
    error here fails the run."""
    gone = sorted(name for name in FIRST_LEG if not hasattr(BlenderHelperContainerTests, name))
    if gone:
        raise ValueError(f"FIRST_LEG names tests that are not here: {gone}")
    leg = os.environ.get(LEG)
    if leg is None:
        return suite
    if leg not in ("1", "2"):
        raise ValueError(f"{LEG} must be 1 or 2, not {leg!r}")
    return unittest.TestSuite(test for test in tests_in(suite) if (test.id().rpartition(".")[2] in FIRST_LEG) == (leg == "1"))


if __name__ == "__main__":
    unittest.main()
