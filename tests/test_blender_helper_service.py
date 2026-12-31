"""The Blender helper's service (blender_helper/service.py) and signing client, without Blender.

A fake Blender (a small Python script) stands in for the real one, so admission, signatures, caps, the
process-group kill, the minimal environment, output checks and the HTTP replies are tested in the normal test
run. The real Blender and container limits are tested in tests/test_blender_helper_container.py.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock

from webapp import model_intake

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(f"sqag_helper_{name}", ROOT / "blender_helper" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up while the class is built
    spec.loader.exec_module(module)
    return module


if os.name == "posix":
    service = load("service")
    client = load("client")

KEY = b"k" * 32
NONCE = "0123456789abcdef" * 2
GOOD_FACTS = {
    "schema": "sqag.helper-facts/1", "blender": "5.2.6 LTS", "kind": "blend",
    "units": {"known": True, "scale_to_metres": 1.0}, "size": [6.0, 3.0, 2.55],
    "counts": {"objects": 1, "triangles": 12},
    "objects": [{"name": "comp__1__floor", "type": "MESH", "size": [6.0, 3.0, 0.05], "properties": {"finish": "laminate"}}],
    "views": ["front", "left", "right", "top"], "notes": ["units_unknown"],
}
FAKE_BLENDER = r'''
import json, os, resource, signal, subprocess, sys, time
kind, source, out, threads, facts_limit = sys.argv[sys.argv.index("--") + 1:]
job = os.path.dirname(out)
mode = open(source, "rb").read().decode("ascii", "replace").strip().split()[-1]
facts = FACTS
facts["kind"] = kind
def outputs(view=b"\xff\xd8\xff" + b"0" * 64, glb=b"glTF" + b"0" * 64):
    for name in ("front", "left", "right", "top"):
        with open(os.path.join(out, "view-%s.jpg" % name), "wb") as handle:
            handle.write(view)
    with open(os.path.join(out, "model.glb"), "wb") as handle:
        handle.write(glb)
    with open(os.path.join(out, "facts.json"), "w") as handle:
        json.dump(facts, handle)
if mode == "ok":
    outputs()
elif mode == "exit4":
    sys.exit(4)
elif mode == "missing":
    pass
elif mode == "bigview":
    outputs(view=b"\xff\xd8\xff" + b"0" * (2 * 1024 * 1024))
elif mode == "notjpeg":
    outputs(view=b"GIF89a")
elif mode == "notglb":
    outputs(glb=b"PK\x03\x04")
elif mode == "symlink":
    outputs()
    os.remove(os.path.join(out, "view-top.jpg"))
    os.symlink(os.path.join(out, "view-front.jpg"), os.path.join(out, "view-top.jpg"))
elif mode == "sleep":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    open(os.path.join(job, "grandchild.pid"), "w").write(str(child.pid))
    time.sleep(60)
elif mode == "selfkill":
    os.kill(os.getpid(), signal.SIGKILL)
elif mode == "fsize":
    signal.signal(signal.SIGXFSZ, signal.SIG_DFL)  # Python ignores it; a C program such as Blender does not
    with open(os.path.join(out, "model.glb"), "wb") as handle:
        handle.write(b"0" * (5 * 1024 * 1024))
elif mode == "env":
    json.dump(dict(os.environ), open(os.path.join(job, "env.json"), "w"))
    sys.exit(3)
elif mode == "limits":
    json.dump({name: resource.getrlimit(getattr(resource, "RLIMIT_" + name)) for name in ("CORE", "FSIZE", "NOFILE")},
              open(os.path.join(job, "limits.json"), "w"))
    sys.exit(3)
else:
    sys.exit(3)
'''


def settings(scratch, **overrides):
    values = dict(key=KEY, blender=sys.executable, blender_version="5.2.6", convert_script="/dev/null",
                  addons="/addons", scratch=scratch, sweep_strays=False)
    values.update(overrides)
    return service.Settings(**values)


def alive(pid):
    """Running, not merely a zombie waiting for its new parent to collect it."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):
        return False


class Clock:
    def __init__(self, now=1_800_000_000):
        self.now = now

    def __call__(self):
        return self.now


@unittest.skipUnless(os.name == "posix", "The helper service runs only in its Linux container")
class SignatureAndAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.mkdtemp()
        self.clock = Clock()
        self.service = service.HelperService(settings(self.scratch), clock=self.clock)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.scratch, ignore_errors=True))

    def assertRefused(self, code, call, *args):
        with self.assertRaises(service.Refused) as caught:
            call(*args)
        self.assertEqual(caught.exception.code, code)

    def test_client_and_service_sign_alike_and_every_field_counts(self):
        digest = hashlib.sha256(b"model").hexdigest()
        base = client.sign(KEY, "1800000000", NONCE, "blend", digest)
        self.assertEqual(base, service.signature(KEY, "1800000000", NONCE, "blend", digest))
        for changed in (client.sign(b"x" * 32, "1800000000", NONCE, "blend", digest),
                        client.sign(KEY, "1800000001", NONCE, "blend", digest),
                        client.sign(KEY, "1800000000", "1" * 32, "blend", digest),
                        client.sign(KEY, "1800000000", NONCE, "fbx", digest),
                        client.sign(KEY, "1800000000", NONCE, "blend", hashlib.sha256(b"other").hexdigest())):
            self.assertNotEqual(changed, base)

    def test_headers_are_checked_before_the_body_is_read(self):
        good = ("blend", str(self.clock.now), NONCE, "a" * 64, "10")
        for kind in service.KINDS:
            self.assertEqual(self.service.check_headers(kind, *good[1:]), 10)
        cases = [
            ("bad_request", ("dae",) + good[1:]), ("bad_request", (None,) + good[1:]),
        ]
        for stamp in ("", "abc", "1" * 13, "-5"):
            cases.append(("bad_request", ("blend", stamp) + good[2:]))
        for nonce in (None, "", "0" * 31, "0" * 33, "A" * 32, "g" * 32, "0" * 31 + "\n", "\u0660" * 32):
            cases.append(("bad_request", good[:2] + (nonce,) + good[3:]))
        for signed in ("A" * 64, "a" * 63, None):
            cases.append(("unauthorised", good[:3] + (signed, "10")))
        for stamp in (str(self.clock.now - 121), str(self.clock.now + 121)):
            cases.append(("unauthorised", ("blend", stamp) + good[2:]))
        for length in (None, "0", "-1", "1e3", " 5"):
            cases.append(("bad_request", good[:4] + (length,)))
        for code, args in cases:
            with self.subTest(args=args):
                self.assertRefused(code, self.service.check_headers, *args)

    def test_input_cap_is_128_mib_by_default(self):
        cap = service.Settings.max_input_bytes
        self.assertEqual(cap, 128 * 1024 * 1024)
        head = ("blend", str(self.clock.now), NONCE, "a" * 64)
        self.assertEqual(self.service.check_headers(*head, str(cap)), cap)
        self.assertRefused("too_large", self.service.check_headers, *head, str(cap + 1))

    def test_signature_must_match_and_cannot_be_replayed(self):
        stamp, digest = str(self.clock.now), "b" * 64
        good = service.signature(KEY, stamp, NONCE, "obj", digest)
        self.assertRefused("unauthorised", self.service.verify, "obj", stamp, NONCE,
                           service.signature(b"z" * 32, stamp, NONCE, "obj", digest), digest)
        self.service.verify("obj", stamp, NONCE, good, digest)
        self.assertRefused("unauthorised", self.service.verify, "obj", stamp, NONCE, good, digest)
        # A copy under another nonce is not signed for it; a new request with its own nonce and signature is fine.
        other = "1" * 32
        self.assertRefused("unauthorised", self.service.verify, "obj", stamp, other, good, digest)
        self.service.verify("obj", stamp, other, service.signature(KEY, stamp, other, "obj", digest), digest)
        self.clock.now += 200  # past its window the signature is refused after the body too
        self.assertRefused("unauthorised", self.service.verify, "obj", stamp, NONCE, good, digest)

    def test_a_body_that_ends_after_the_window_is_refused(self):
        # Headers arrive 0.5 s before the window closes, so they pass; the body ends 0.5 s after it.
        stamp, digest = str(self.clock.now), "c" * 64
        signed = service.signature(KEY, stamp, NONCE, "obj", digest)
        self.clock.now += 119.5
        self.service.check_headers("obj", stamp, NONCE, signed, "10")
        self.clock.now += 1.0
        self.assertRefused("unauthorised", self.service.verify, "obj", stamp, NONCE, signed, digest)

    def test_a_replay_at_the_window_edge_is_refused(self):
        stamp, digest = str(self.clock.now), "d" * 64
        signed = service.signature(KEY, stamp, NONCE, "obj", digest)
        self.service.verify("obj", stamp, NONCE, signed, digest)
        self.clock.now += 120  # the last moment the time check still passes
        self.service.check_headers("obj", stamp, NONCE, signed, "10")
        self.assertRefused("unauthorised", self.service.verify, "obj", stamp, NONCE, signed, digest)

    def test_a_request_stamped_ahead_is_remembered_for_its_whole_window(self):
        # A caller whose clock is 118 s ahead: its signature stays valid until 238 s from now, and so does its record.
        stamp, digest = str(self.clock.now + 118), "e" * 64
        signed = service.signature(KEY, stamp, NONCE, "obj", digest)
        self.service.verify("obj", stamp, NONCE, signed, digest)
        for later in (121, 117):  # 121 s on, past an ordinary window; then 238 s on, the last valid moment
            self.clock.now += later
            self.service.check_headers("obj", stamp, NONCE, signed, "10")  # control: the time still passes
            with self.assertRaises(service.Refused) as caught:
                self.service.verify("obj", stamp, NONCE, signed, digest)
            self.assertEqual(caught.exception.cause, "replay")

    def test_used_signatures_are_dropped_after_their_window(self):
        digest = "f" * 64

        def use(number):
            stamp, nonce = str(self.clock.now), f"{number:032x}"
            self.service.verify("obj", stamp, nonce, service.signature(KEY, stamp, nonce, "obj", digest), digest)

        for number in range(50):
            use(number)
        self.assertEqual(len(self.service._seen), 50)  # control: all kept while their window is open
        self.clock.now += 121
        use(50)
        self.assertEqual(len(self.service._seen), 1)

    def test_the_body_may_take_only_what_is_left_of_the_window(self):
        stamp = str(self.clock.now)
        self.assertEqual(self.service.receive_seconds(stamp), 120)
        self.clock.now += 100.5
        self.assertEqual(self.service.receive_seconds(stamp), 19.5)
        self.clock.now += 100
        self.assertEqual(self.service.receive_seconds(stamp), 0)

    def test_settings_never_show_the_key(self):
        shown = repr(settings(self.scratch, key=b"secret-signing-key-" * 3))
        self.assertNotIn("secret-signing-key", shown)
        self.assertIn("max_input_bytes", shown)  # control: the rest is still shown

    def test_one_runs_and_two_wait_then_busy(self):
        for _ in range(3):
            self.service.take_place()
        self.assertRefused("busy", self.service.take_place)
        self.service.leave_place()
        self.service.take_place()  # control: one left, so one more may come, and no further
        self.assertRefused("busy", self.service.take_place)

    def test_file_type_comes_from_first_bytes(self):
        samples = {
            "glb": b"glTF\x02\x00\x00\x00",
            "blend": b"BLENDER-v405RENDH",
            "fbx": b"Kaydara FBX Binary  \x00\x1a\x00",
            "3ds": b"MM\x10\x00\x00\x00\x02\x00\x0a\x00",
            "obj": b"# made by a tool\n\nmtllib a.mtl\nv 0 0 0\n",
        }
        self.assertTrue(service.kind_matches("blend", b"\x28\xb5\x2f\xfd\x00\x00"))
        for kind, head in samples.items():
            for other in service.KINDS:
                with self.subTest(kind=kind, sent_as=other):
                    self.assertEqual(service.kind_matches(other, head), kind == other)
        for head in (b"v 0 0 0\x00\n", b"<html>\nv 0 0 0\n", b"", b"# only a comment\n"):
            self.assertFalse(service.kind_matches("obj", head))

    def test_facts_from_blender_are_rebuilt_and_bounded(self):
        cleaned = service.clean_facts(json.dumps(GOOD_FACTS).encode(), "blend")
        self.assertEqual(cleaned, {
            "units": {"known": True, "scale_to_metres": 1.0}, "size": [6.0, 3.0, 2.55],
            "counts": {"objects": 1, "triangles": 12},
            "objects": [{"name": "comp__1__floor", "type": "MESH", "size": [6.0, 3.0, 0.05], "properties": {"finish": "laminate"}}],
            "notes": ["units_unknown"],
        })

        def variant(**changes):
            facts = json.loads(json.dumps(GOOD_FACTS))
            facts.update(changes)
            return json.dumps(facts).encode()

        for raw in (variant(schema="other/1"), variant(kind="fbx"), b'{"size": NaN}', b"\xff\xfe", b"[]",
                    variant(size=[1, 2]), variant(size=None), variant(size="x")):
            with self.subTest(raw=raw[:40]):
                with self.assertRaises(service.Refused) as caught:
                    service.clean_facts(raw, "blend")
                self.assertEqual(caught.exception.code, "unreadable")
        noisy = service.clean_facts(variant(
            objects=[{"name": "a\x00b\x1f" + "n" * 300, "type": "MESH", "size": [-1, 2e7, True],
                      "properties": {f"p{i}": "v\x07" for i in range(40)}}] * 600,
            notes=["units_unknown", "Bad note", "x" * 41, 5],
            counts={"objects": True, "triangles": -1},
            units={"known": True}), "blend")
        first = noisy["objects"][0]
        self.assertEqual(len(noisy["objects"]), 500)
        self.assertEqual(first["name"], "a b " + "n" * 116)
        self.assertEqual(first["size"], [None, None, None])
        self.assertEqual(len(first["properties"]), 16)
        self.assertEqual(first["properties"]["p0"], "v ")
        self.assertEqual(noisy["notes"], ["units_unknown"])
        self.assertEqual(noisy["counts"], {"objects": None, "triangles": None})
        self.assertEqual(noisy["units"], {"known": False, "scale_to_metres": None})


@unittest.skipUnless(os.name == "posix", "The helper service runs only in its Linux container")
class FakeBlenderTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))
        fake = self.root / "blender"
        fake.write_text(f"#!{sys.executable}\nFACTS = {GOOD_FACTS!r}\n" + FAKE_BLENDER, encoding="ascii")
        fake.chmod(0o755)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.settings = settings(str(self.scratch), blender=str(fake), time_limit=2.0, file_size_limit=4 * 1024 * 1024)
        self.service = service.HelperService(self.settings)

    def run_mode(self, mode, kind="blend"):
        """Runs the fake Blender on an input whose text names the mode; returns (answer or Refused code, job dir)."""
        job = self.root / f"job-{mode}"
        job.mkdir()
        source = job / f"input.{kind}"
        source.write_text(f"BLENDER {mode}\n", encoding="ascii")
        try:
            return self.service.convert(kind, str(source), str(job)), job
        except service.Refused as refusal:
            return refusal.code, job

    def test_a_good_run_returns_checked_outputs_and_measurements(self):
        answer, _ = self.run_mode("ok")
        self.assertEqual(answer["kind"], "blend")
        self.assertEqual(answer["blender"], "5.2.6")
        self.assertEqual([view["name"] for view in answer["views"]], ["front", "left", "right", "top"])
        self.assertTrue(all(view["mime"] == "image/jpeg" for view in answer["views"]))
        self.assertTrue(base64.b64decode(answer["views"][0]["data"]).startswith(b"\xff\xd8\xff"))
        self.assertTrue(base64.b64decode(answer["glb"]).startswith(b"glTF"))
        self.assertEqual(answer["facts"]["size"], [6.0, 3.0, 2.55])
        self.assertGreater(answer["stats"]["seconds"], 0)
        self.assertGreater(answer["stats"]["peak_memory_bytes"], 0)

    def test_each_failure_maps_to_its_plain_refusal(self):
        expected = {"exit4": "nothing_to_show", "exit3": "unreadable", "missing": "unreadable",
                    "notjpeg": "unreadable", "notglb": "unreadable", "symlink": "unreadable",
                    "bigview": "output_too_large", "selfkill": "out_of_memory", "fsize": "output_too_large"}
        for mode, code in expected.items():
            with self.subTest(mode=mode):
                self.assertEqual(self.run_mode(mode)[0], code)

    def test_time_limit_kills_the_whole_process_group(self):
        started = time.monotonic()
        code, job = self.run_mode("sleep")
        self.assertEqual(code, "too_slow")
        self.assertLess(time.monotonic() - started, 10)
        grandchild = int((job / "grandchild.pid").read_text())
        for _ in range(50):
            if not alive(grandchild):
                break
            time.sleep(0.1)
        else:
            self.fail("a process the conversion started outlived the time limit")

    def test_blender_gets_no_secret_and_only_its_own_folders(self):
        with unittest.mock.patch.dict(os.environ, {"HELPER_SIGNING_KEY": "s" * 40}):
            code, job = self.run_mode("env")
        self.assertEqual(code, "unreadable")
        env = json.loads((job / "env.json").read_text())
        # Names the interpreter adds by itself on start (Blender's bundled Python adds MaterialX paths).
        own = subprocess.run([sys.executable, "-c", "import json, os; print(json.dumps(list(os.environ)))"],
                             env={}, capture_output=True, check=True)
        given = set(env) - set(json.loads(own.stdout))
        self.assertEqual(given, {"PATH", "LANG", "HOME", "TMPDIR", "BLENDER_USER_RESOURCES", "HELPER_ADDONS"})
        self.assertNotIn("HELPER_SIGNING_KEY", env)
        self.assertTrue(env["HOME"].startswith(str(job)) and env["TMPDIR"].startswith(str(job)))

    def test_blender_runs_with_limits_and_scripts_off(self):
        code, job = self.run_mode("limits")
        self.assertEqual(code, "unreadable")
        limits = json.loads((job / "limits.json").read_text())
        self.assertEqual(limits["CORE"], [0, 0])
        self.assertEqual(limits["FSIZE"], [4 * 1024 * 1024, 4 * 1024 * 1024])
        self.assertEqual(limits["NOFILE"], [256, 256])
        command = service.BlenderRunner(self.settings).command("blend", "/in", "/out")
        for flag in ("-b", "-Y", "--factory-startup", "--offline-mode"):
            self.assertIn(flag, command)
        self.assertNotIn("-y", command)
        self.assertLess(command.index("--python"), command.index("--"))
        self.assertEqual(command[-1], str(self.settings.facts_bytes))  # convert.py trims its facts to this


class _Runner:
    """Writes good outputs, or waits on an event first (the busy case)."""

    def __init__(self):
        self.release = threading.Event()
        self.release.set()
        self.entered = threading.Event()
        self.runs = 0
        self.exit_code = 0
        self.error = None
        self.seconds = 0.0
        self._lock = threading.Lock()
        self.running = 0
        self.most_at_once = 0

    def run(self, kind, input_path, job):
        with self._lock:
            self.runs += 1
            self.running += 1
            self.most_at_once = max(self.most_at_once, self.running)
        self.entered.set()
        try:
            time.sleep(self.seconds)
            self.release.wait(10)
            return self.outcome(kind, input_path, job)
        finally:
            with self._lock:
                self.running -= 1

    def outcome(self, kind, input_path, job):
        if self.error:
            raise self.error
        if self.exit_code:
            return service.Outcome(self.exit_code, False, 0.1, 0.1, 1024)
        out = Path(job) / "out"
        out.mkdir()
        for name in service.VIEW_NAMES:
            (out / f"view-{name}.jpg").write_bytes(b"\xff\xd8\xff0")
        # The model names the file it came from, so a test can tell whose answer it got.
        (out / "model.glb").write_bytes(b"glTF" + hashlib.sha256(Path(input_path).read_bytes()).digest())
        facts = dict(GOOD_FACTS, kind=kind)
        (out / "facts.json").write_text(json.dumps(facts), encoding="ascii")
        return service.Outcome(0, False, 0.1, 0.1, 1024)


@unittest.skipUnless(os.name == "posix", "The helper service runs only in its Linux container")
class HttpTests(unittest.TestCase):
    def start(self, clock=time.time, **overrides):
        scratch = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(scratch, ignore_errors=True))
        self.runner = _Runner()
        server = service.http.server.ThreadingHTTPServer(("127.0.0.1", 0), service.Handler)
        server.daemon_threads = True
        server.service = service.HelperService(settings(scratch, **overrides), runner=self.runner, clock=clock)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.service = server.service
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        self.port = server.server_address[1]
        self.scratch = scratch

    def raw(self, method, path, body=b"", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.putrequest(method, path)
        for name, value in (headers or {}).items():
            connection.putheader(name, value)
        connection.endheaders()
        if body:
            connection.send(body)
        response = connection.getresponse()
        answer = json.loads(response.read())
        connection.close()
        return response.status, answer

    def signed(self, kind, data, key=KEY, stamp=None):
        stamp = stamp or str(int(time.time()))
        return {"X-Helper-Kind": kind, "X-Helper-Time": stamp, "X-Helper-Nonce": NONCE,
                "Content-Length": str(len(data)),
                "X-Helper-Signature": client.sign(key, stamp, NONCE, kind, hashlib.sha256(data).hexdigest())}

    def assertError(self, reply, code):
        status, answer = reply
        self.assertEqual(status, service.ERRORS[code][0])
        self.assertEqual(answer, {"error": code, "message": service.ERRORS[code][1]})

    def test_signed_conversion_and_plain_refusals(self):
        self.start()
        status, answer = client.convert(self.url, KEY, "glb", b"glTF" + b"0" * 32)
        self.assertEqual(status, 200)
        self.assertEqual(sorted(answer), ["blender", "facts", "glb", "kind", "stats", "views"])
        self.assertError(client.convert(self.url, b"w" * 32, "glb", b"glTF0"), "unauthorised")
        self.assertError(client.convert(self.url, KEY, "glb", b"PK\x03\x04"), "wrong_kind")
        data = b"glTF" + b"1" * 8
        headers = self.signed("glb", data)
        self.assertEqual(self.raw("POST", "/v1/convert", data, headers)[0], 200)
        self.assertError(self.raw("POST", "/v1/convert", data, headers), "unauthorised")
        self.assertError(self.raw("POST", "/v1/convert", data, dict(headers, **{"X-Helper-Nonce": "1" * 32})),
                         "unauthorised")  # the nonce is signed
        unnamed = {name: value for name, value in headers.items() if name != "X-Helper-Nonce"}
        self.assertError(self.raw("POST", "/v1/convert", data, unnamed), "bad_request")
        self.assertEqual(os.listdir(self.scratch), [])  # every job folder removed

    def test_the_client_signs_each_request_apart(self):
        # The same bytes twice in one second: two requests, two conversions, not a replay.
        self.start()
        moment = time.time()
        for _ in range(2):
            status, answer = client.convert(self.url, KEY, "glb", b"glTF0", now=lambda: moment)
            self.assertEqual(status, 200, answer)
        self.assertEqual(self.runner.runs, 2)

    def test_requests_refused_before_the_body_is_read(self):
        self.start(max_input_bytes=1024)
        # The client asks first ("Expect: 100-continue"), so a too-large file is refused without being sent.
        sent = []
        original = service.Handler._receive
        with unittest.mock.patch.object(service.Handler, "_receive", lambda *a: sent.append(1) or original(*a)):
            self.assertError(client.convert(self.url, KEY, "glb", b"glTF" + b"0" * 4096), "too_large")
            self.assertError(client.convert(self.url, KEY, "glb", b"glTF0", now=lambda: 1), "unauthorised")
        self.assertEqual(sent, [])
        headers = self.signed("glb", b"x")
        headers["Content-Length"] = "4096"
        started = time.monotonic()
        self.assertError(self.raw("POST", "/v1/convert", b"", headers), "too_large")
        self.assertLess(time.monotonic() - started, 5)
        chunked = self.signed("glb", b"glTF")
        chunked.pop("Content-Length")
        chunked["Transfer-Encoding"] = "chunked"
        self.assertError(self.raw("POST", "/v1/convert", b"4\r\nglTF\r\n0\r\n\r\n", chunked), "bad_request")
        self.assertError(self.raw("POST", "/other", b""), "not_found")
        self.assertEqual(self.raw("GET", "/healthz"), (200, {"ok": True, "blender": "5.2.6"}))

    def test_second_request_is_busy_while_one_runs(self):
        self.start(max_waiting=0)
        self.runner.release.clear()
        first = {}
        thread = threading.Thread(target=lambda: first.update(reply=client.convert(self.url, KEY, "glb", b"glTF0")))
        thread.start()
        self.assertTrue(self.runner.entered.wait(10))
        self.assertError(client.convert(self.url, KEY, "glb", b"glTF1"), "busy")
        self.runner.release.set()
        thread.join(10)
        self.assertEqual(first["reply"][0], 200)

    def convert_together(self, files):
        """Each file from its own caller at the same moment; their (status, answer) in order."""
        replies = [None] * len(files)

        def one(index, data):
            replies[index] = client.convert(self.url, KEY, "glb", data, timeout=30.0)

        threads = [threading.Thread(target=one, args=item, daemon=True) for item in enumerate(files)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(40)
        return replies

    def test_files_sent_together_convert_one_at_a_time(self):
        self.start()
        self.runner.seconds = 0.3
        replies = self.convert_together([b"glTF" + mark for mark in (b"A", b"B", b"C")])
        self.assertEqual([status for status, _ in replies], [200, 200, 200])
        self.assertEqual(self.runner.runs, 3)
        self.assertEqual(self.runner.most_at_once, 1)

    def test_each_caller_gets_its_own_files_answer(self):
        # All three answers are ready before any is sent (each waits at its log line), so an answer that passes
        # through anything the requests share reaches the wrong caller.
        self.start()
        files = [b"glTF" + mark * 8 for mark in (b"A", b"B", b"C")]
        ready = threading.Barrier(len(files))
        note = service.Handler._note

        def wait_for_all(handler, status, *args):
            if status == 200:
                ready.wait(20)
            return note(handler, status, *args)

        with unittest.mock.patch.object(service.Handler, "_note", wait_for_all):
            replies = self.convert_together(files)
        for data, (status, answer) in zip(files, replies):
            self.assertEqual(status, 200, answer)
            self.assertEqual(base64.b64decode(answer["glb"]), b"glTF" + hashlib.sha256(data).digest())

    def test_log_lines_carry_no_file_content(self):
        self.start()
        marker = "SECRETPARTNAME"
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured):
            client.convert(self.url, KEY, "obj", f"# {marker}\nv 0 0 0\n".encode())
            client.convert(self.url, KEY, "obj", f"{marker}\n".encode())
        lines = captured.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(line.startswith("helper status=") for line in lines))
        self.assertNotIn(marker, captured.getvalue())

    def test_log_lines_name_the_failed_check_without_content(self):
        self.start()
        marker = "SECRETPARTNAME"
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured):
            self.runner.exit_code = 3
            self.assertError(client.convert(self.url, KEY, "glb", b"glTF6"), "unreadable")
            self.runner.exit_code = -signal.SIGSEGV
            self.assertError(client.convert(self.url, KEY, "glb", b"glTF7"), "unreadable")
            self.runner.exit_code = 0
            self.runner.error = RuntimeError(f"/scratch/job/{marker}.blend")
            self.assertError(client.convert(self.url, KEY, "glb", b"glTF8"), "failed")
        lines = captured.getvalue().splitlines()
        self.assertEqual(len(lines), 3, lines)
        self.assertIn(" result=unreadable cause=blender_exit_3 ", lines[0])
        self.assertIn(f" result=unreadable cause=blender_signal_{int(signal.SIGSEGV)} ", lines[1])
        self.assertIn(" result=failed cause=RuntimeError ", lines[2])
        self.assertNotIn(marker, captured.getvalue())

    def test_a_replay_across_the_window_edge_is_refused_and_converts_once(self):
        clock = Clock(int(time.time()))
        self.start(clock=clock)
        data = b"glTF" + b"2" * 8
        headers = self.signed("glb", data, stamp=str(clock.now))
        self.assertEqual(self.raw("POST", "/v1/convert", data, headers)[0], 200)
        # A byte-identical copy: its headers arrive 0.5 s before the window closes, its body ends 0.5 s after.
        clock.now += 119.5
        original = service.Handler._receive

        def slow_body(handler, *args):
            digest = original(handler, *args)
            clock.now += 1.0
            return digest

        with unittest.mock.patch.object(service.Handler, "_receive", slow_body):
            self.assertError(self.raw("POST", "/v1/convert", data, headers), "unauthorised")
        self.assertEqual(self.runner.runs, 1)

    def send_head(self, headers):
        connection = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.addCleanup(connection.close)
        lines = ["POST /v1/convert HTTP/1.1", "Host: helper"] + [f"{name}: {value}" for name, value in headers.items()]
        connection.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
        return connection

    def test_a_body_sent_a_byte_at_a_time_is_cut_at_the_window_and_frees_its_place(self):
        self.start(max_waiting=0)
        data = b"glTF" + b"3" * 60
        # About 2 s of the signature's window are left; sending the body takes 0.4 s a byte, about 26 s.
        connection = self.send_head(self.signed("glb", data, stamp=str(int(time.time()) - 118)))
        stop = threading.Event()
        self.addCleanup(stop.set)

        def trickle():
            for byte in data:
                if stop.wait(0.4):
                    return
                try:
                    connection.sendall(bytes([byte]))
                except OSError:
                    return

        threading.Thread(target=trickle, daemon=True).start()
        started = time.monotonic()
        response = http.client.HTTPResponse(connection)
        response.begin()  # the socket's 10 s timeout fails the test if the helper waits for the whole body
        stop.set()
        self.assertEqual((response.status, json.loads(response.read())["error"]), (401, "unauthorised"))
        self.assertLess(time.monotonic() - started, 6)
        self.assertEqual(client.convert(self.url, KEY, "glb", b"glTF4")[0], 200)  # its place was given back

    def test_a_busy_helper_refuses_before_asking_for_the_body(self):
        self.start(max_waiting=0)
        self.runner.release.clear()
        first = {}
        thread = threading.Thread(target=lambda: first.update(reply=client.convert(self.url, KEY, "glb", b"glTF0")))
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(self.runner.release.set)
        self.assertTrue(self.runner.entered.wait(10))
        headers = self.signed("glb", b"glTF5")
        headers["Expect"] = "100-continue"
        connection = self.send_head(headers)
        status_line = connection.makefile("rb").readline()
        self.assertTrue(status_line.startswith(b"HTTP/1.1 503 "), status_line)  # not "100 Continue"

    def ask(self, data):
        """Sends only the headers, asking first as the client does; (connection, its reader, the status line)."""
        connection = self.send_head(dict(self.signed("glb", data), Expect="100-continue"))
        reader = connection.makefile("rb")
        return connection, reader, reader.readline()

    def test_a_file_told_to_go_on_has_its_place(self):
        # Four large files at once: the last was told to go on, found the places gone and was cut off while it
        # was being sent, so its caller saw a broken connection instead of "busy". The go-on now takes the place.
        self.start(max_waiting=0)
        start_body, do_post = threading.Event(), service.Handler.do_POST
        self.addCleanup(start_body.set)

        def held(handler):  # the moment between the go-on and the body, made long enough to ask in
            start_body.wait(10)
            return do_post(handler)

        data = b"glTF" + b"6" * 8
        with unittest.mock.patch.object(service.Handler, "do_POST", held):
            connection, reader, line = self.ask(data)
            self.assertTrue(line.startswith(b"HTTP/1.1 100 "), line)
            _, _, line = self.ask(b"glTF7")
            self.assertTrue(line.startswith(b"HTTP/1.1 503 "), line)  # told before it sends anything
            self.assertError(client.convert(self.url, KEY, "glb", b"glTF7"), "busy")
            self.assertEqual(self.runner.runs, 0)
            start_body.set()
            connection.sendall(data)
            self.assertEqual(reader.readline(), b"\r\n")  # the end of "100 Continue"
            self.assertTrue(reader.readline().startswith(b"HTTP/1.1 200 "))
        for data in (b"glTF8", b"glTF9"):  # its place was given back, and only once
            self.assertEqual(client.convert(self.url, KEY, "glb", data)[0], 200)
        self.assertEqual(self.service._admitted, 0)

    def test_a_caller_gone_after_the_go_on_gives_its_place_back(self):
        self.start(max_waiting=0)
        for _ in range(3):
            connection, reader, line = self.ask(b"glTF9")
            self.assertTrue(line.startswith(b"HTTP/1.1 100 "), line)
            reader.close()
            connection.close()
            until = time.monotonic() + 10
            status = None
            while status != 200 and time.monotonic() < until:
                status, _ = client.convert(self.url, KEY, "glb", b"glTF0")
            self.assertEqual(status, 200)

    def test_a_go_on_that_cannot_be_sent_gives_its_place_back(self):
        self.start(max_waiting=0)
        with unittest.mock.patch.object(service.http.server.BaseHTTPRequestHandler, "handle_expect_100",
                                        side_effect=BrokenPipeError), \
                unittest.mock.patch.object(service.http.server.ThreadingHTTPServer, "handle_error"):
            _, _, line = self.ask(b"glTF9")
            self.assertEqual(line, b"")  # the connection ended without an answer
        self.assertEqual(client.convert(self.url, KEY, "glb", b"glTF0")[0], 200)


@unittest.skipUnless(os.name == "posix", "The helper service runs only in its Linux container")
class SweepTests(unittest.TestCase):
    def test_only_other_processes_of_the_helper_user_are_killed(self):
        with tempfile.TemporaryDirectory() as proc:
            for pid, uid in (("1", "10001"), ("50", "10001"), ("51", "0"), ("52", "10001")):
                os.mkdir(os.path.join(proc, pid))
                Path(proc, pid, "status").write_text(f"Name:\tx\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n", encoding="ascii")
            os.mkdir(os.path.join(proc, "53"))  # no status file: skipped
            os.mkdir(os.path.join(proc, "self"))
            killed = []
            count = service.sweep_strays(proc, own_pid=1, uid=10001, kill=lambda pid, sig: killed.append((pid, sig)))
        self.assertEqual(sorted(killed), [(50, signal.SIGKILL), (52, signal.SIGKILL)])
        self.assertEqual(count, 2)


def load_convert():
    """convert.py outside Blender: bpy and mathutils stand-ins are enough for its plain functions."""
    stand_ins = {"bpy": types.ModuleType("bpy"), "mathutils": types.ModuleType("mathutils")}
    stand_ins["mathutils"].Matrix = stand_ins["mathutils"].Vector = object
    with unittest.mock.patch.dict(sys.modules, stand_ins):
        return load("convert")


class FileObject:
    """An object of a made-up file. Asked for its parent without end, it fails the test instead of hanging it."""

    def __init__(self, name, parent=None, type="MESH", instance_type="NONE"):
        self.name, self.above, self.type, self.instance_type = name, parent, type, instance_type
        self.original = self.data = self
        self.modifiers, self.shape_keys, self.loop_triangles, self.asked = [], None, [0], 0
        self.library, self.parent_type, self.hide_render, self.show_instancer_for_render = None, "OBJECT", False, True
        self.hide_viewport, self.show_instancer_for_viewport = False, True
        self.visible_camera, self.material_slots = True, []
        self.is_shadow_catcher, self.indirect_only, self.is_holdout, self.in_holdout_collection = False, False, False, False

    @property
    def parent(self):
        self.asked += 1
        if self.asked > 1000:
            raise AssertionError("the walk up the parents does not end")
        return self.above

    def as_pointer(self):
        return id(self)

    def indirect_only_get(self):
        return self.indirect_only

    def holdout_get(self):  # as Blender answers: for its own setting or that of a collection it is in
        return self.is_holdout or self.in_holdout_collection


def painted(method="DISPLACEMENT", linked=True, output=True):
    """A material that moves the surface it is on, or one that lacks something for that."""
    return with_shader(output=output_node(linked) if output else None, method=method)


def with_shader(*nodes, output=None, method="BUMP"):
    """A material with these nodes, of which Blender takes that output."""
    material = InASet(displacement_method=method, node_tree=tree_of(*nodes, output=output))
    material.original = material
    return material


def tree_of(*nodes, output=None):
    return InASet(nodes=nodes, bl_idname="ShaderNodeTree", get_output_node=lambda target: output if target == "CYCLES" else None)


def output_node(linked=True, target="ALL"):
    """A material's output; linked says whether something moves the surface."""
    return types.SimpleNamespace(bl_idname="ShaderNodeOutputMaterial", target=target,
                                 inputs={"Displacement": types.SimpleNamespace(is_linked=linked)})


def shader_node(kind, linked=True, mute=False, **more):
    """A node of a material. Its second output is the one that is linked, or none is."""
    outputs = [types.SimpleNamespace(is_linked=False), types.SimpleNamespace(is_linked=linked)]
    return types.SimpleNamespace(bl_idname=kind, mute=mute, outputs=outputs, **more)


def holdout(**changes):
    return shader_node("ShaderNodeHoldout", **changes)


def group_of(*nodes, output=None, **changes):
    return shader_node("ShaderNodeGroup", node_tree=tree_of(*nodes, output=output), **changes)


class InASet(types.SimpleNamespace):
    """Unlike another SimpleNamespace, it can be in a set, as Blender's own things can."""
    __hash__, __eq__ = object.__hash__, object.__eq__


def worked_out(thing):
    """The mesh Blender works out for a text or a curve and lists right after it, one for each object."""
    mesh = FileObject(thing.name)
    mesh.original = thing
    return mesh


def placed_collection(name, parent=None):
    return FileObject(name, parent, type="EMPTY", instance_type="COLLECTION")


class Along:
    """A place so many metres along x."""

    def __init__(self, metres):
        self.metres = metres

    def copy(self):
        return self

    def __matmul__(self, corner):
        return (corner[0] + self.metres, corner[1], corner[2])


class AskedAtMost(tuple):
    """Nodes that fail the test when they are gone through more often than so many times, instead of hanging it."""

    def __new__(cls, times, *nodes):
        made = super().__new__(cls, nodes)
        made.left = times
        return made

    def __iter__(self):
        self.left -= 1
        if self.left < 0:
            raise AssertionError("the walk through the node groups does not end")
        return super().__iter__()


class DrawnTests(unittest.TestCase):
    """What convert.py makes of the list Blender draws, for files too odd or too large to build a fixture of."""

    def drawn(self, *instances, most=20_000, unlisted=(), materials=(), engine="CYCLES"):
        """Drawn from (object, metres along x[, what places it, copy number]); all are 1 m cubes. The file also holds
        the unlisted objects and the materials, and renders with the engine."""
        self.convert, unused = load_convert(), 2 ** 31 - 1
        self.convert.face_corners = lambda mesh: [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)] if mesh.loop_triangles else []
        self.convert.standing = lambda place: (place,)
        self.convert.MAX_NODES = most
        listed = [types.SimpleNamespace(object=thing, matrix_world=Along(metres), is_instance=bool(placed),
                                        parent=placed[0] if placed else None, particle_system=None, show_self=True,
                                        show_particles=any(modifier.type == "PARTICLE_SYSTEM" for modifier in thing.modifiers),
                                        persistent_id=((placed[1] if placed else ()) + (unused,) * 8)[:8])
                  for thing, metres, *placed in instances]
        self.convert.bpy.context = types.SimpleNamespace(
            evaluated_depsgraph_get=lambda: types.SimpleNamespace(object_instances=listed))
        self.convert.bpy.data = types.SimpleNamespace(
            objects=[*dict.fromkeys(thing.original for row in instances for thing in (row[0], *row[2:3])), *unlisted],
            materials=materials,
            meshes=types.SimpleNamespace(new_from_object=lambda obj: f"mesh of {obj.name}"))
        return self.convert.Drawn(engine)

    def tree(self, drawn):
        """(name, what it hangs from) in the order of the .glb."""
        found, waiting = [], list(reversed(drawn.top()))
        while waiting:
            node = waiting.pop()
            found.append((node.thing.name, node.above and node.above.thing.name))
            waiting.extend(reversed(node.below))
        return found

    def test_the_walk_up_a_loop_of_parents_ends(self):
        # In a placed copy hangs a part from two empties outside it, which hang from each other. Blender makes no such
        # file, but a damaged or hostile one can hold it.
        first, second = FileObject("first", type="EMPTY"), FileObject("second", type="EMPTY")
        first.above, second.above = second, first
        copy = placed_collection("copy")
        drawn = self.drawn((copy, 0), (FileObject("part", first), 3, copy, (0,)))
        self.assertEqual(self.tree(drawn), [("copy", None), ("part", "copy")])

    def test_parts_that_hang_from_each_other_are_all_kept(self):
        first, second = FileObject("first"), FileObject("second")
        first.above, second.above = second, first
        drawn = self.drawn((first, 0), (second, 2))
        self.assertEqual(self.tree(drawn), [("second", None), ("first", "second")])
        self.assertEqual([node.mesh for node in drawn.nodes], ["mesh of first", "mesh of second"])

    def test_a_copy_keeps_what_an_unlisted_object_in_it_places(self):
        # The copy places a cube that does not show itself and places a ball: only the ball is listed, two levels down.
        copy, empty_copy = placed_collection("copy"), placed_collection("empty_copy")
        drawn = self.drawn((copy, 0), (FileObject("ball"), 3, copy, (4, 0)), (empty_copy, 0),
                           (FileObject("tag", empty_copy), 1))
        self.assertEqual(self.tree(drawn), [("copy", None), ("ball", "copy"), ("tag", None)])  # a copy of nothing is out

    def test_two_things_on_the_same_corner_each_keep_what_they_place(self):
        # Blender gives the copies of both on one corner the same number: only its order tells whose the parts are.
        stand = FileObject("stand", instance_type="VERTS")
        chair, table, nothing = (placed_collection(name, stand) for name in ("chair", "table", "nothing"))
        seat, top, leg = FileObject("seat"), FileObject("top"), FileObject("leg")
        listed = [(stand, 0)]
        for thing, parts in ((nothing, ()), (chair, (seat,)), (table, (top, leg))):
            for corner in range(2):
                listed.append((thing, corner, stand, (corner,)))
                listed.extend((part, corner, stand, (index, corner)) for index, part in enumerate(parts))
        chairs, tables = [("chair", "stand"), ("seat", "chair")], [("table", "stand"), ("leg", "table"), ("top", "table")]
        self.assertEqual(self.tree(self.drawn(*listed)), [("stand", None)] + chairs * 2 + tables * 2)

    def test_each_copy_on_a_corner_keeps_its_own_child(self):
        cube, cup = FileObject("cube", instance_type="VERTS"), FileObject("cup")
        tray = cup.above = FileObject("tray", cube)
        drawn = self.drawn((cube, 0), *((thing, corner, cube, (corner,)) for thing in (tray, cup) for corner in range(3)))
        self.assertEqual(self.tree(drawn), [("cube", None)] + [("tray", "cube"), ("cup", "tray")] * 3)
        self.assertEqual([node.above.places[0].metres for node in drawn.nodes if node.thing is cup], [0, 1, 2])

    def test_each_copy_on_a_corner_keeps_its_own_child_in_a_collection_placed_whole(self):
        # Geometry Nodes places the collection: Blender counts on between the cube and what it places on its corners.
        scatter, cube, cup = FileObject("scatter"), FileObject("cube", instance_type="VERTS"), FileObject("cup")
        tray = cup.above = FileObject("tray", cube)
        drawn = self.drawn((scatter, 0), (cube, 0, scatter, (0, 0)),
                           *((thing, corner, scatter, (corner, 1, 0)) for thing in (tray, cup) for corner in range(3)))
        self.assertEqual([(node.above.thing.name, node.above.places[0].metres) for node in drawn.nodes if node.thing is cup],
                         [("tray", 0), ("tray", 1), ("tray", 2)])

    def test_a_thing_that_loses_what_it_places_in_a_collection_placed_whole_is_noted(self):
        # The numbers do not say that the shapes come from the thing before them: they stand beside it, so it is too small.
        lawn, shape = FileObject("lawn"), FileObject("shape")
        rail, plant, chair, box = FileObject("rail"), FileObject("plant"), placed_collection("chair"), FileObject("box")
        rail.modifiers, plant.modifiers = ([types.SimpleNamespace(type=kind, show_render=False)]
                                           for kind in ("NODES", "PARTICLE_SYSTEM"))
        for thing, noted in ((FileObject("cube", instance_type="VERTS"), True), (chair, True), (rail, True), (plant, True),
                             (box, False)):  # the box places nothing: the shape is one of the lawn's own
            with self.subTest(thing.name):
                self.assertEqual(self.drawn((lawn, 0), (thing, 0, lawn, (2, 7)), (shape, 3, lawn, (0, 3, 7))).missing, noted)
        for rows in (((chair, 0, lawn, (7,)), (shape, 3, lawn, (0, 7))),  # placed as a thing: its number says so
                     ((rail, 0, lawn, (2,)), (shape, 3, lawn, (0, 3))),  # placed one by one: the next one's shape
                     ((chair, 0, lawn, (2, 7)), (shape, 3, lawn, (0, 5, 7)), (shape, 4, lawn, (0, 3, 8)))):
            self.assertFalse(self.drawn((lawn, 0), *rows).missing)

    def test_a_thing_whose_parent_was_placed_several_times_keeps_its_own_shape(self):
        # Geometry Nodes places three chairs and a cup of the first chair's as one group: none of the three is the cup's.
        lawn, chair = FileObject("lawn"), FileObject("chair")
        cup = FileObject("cup", chair)
        drawn = self.drawn((lawn, 0), *((chair, index, lawn, (index, 0)) for index in range(3)), (cup, 9, lawn, (3, 0)))
        self.assertEqual([node.above.thing.name for node in drawn.nodes if node.thing is cup], ["lawn"])

    def test_what_places_unlisted_beside_another_on_a_corner_is_noted(self):
        # Show Instancer is off for the scatterer: Blender lists only the grass on it, by the number of the chair's seat.
        plane, seat, blade = FileObject("plane", instance_type="FACES"), FileObject("seat"), FileObject("blade")
        chair, scatterer = placed_collection("chair", plane), FileObject("scatterer", FileObject("pivot", plane, type="EMPTY"))
        rows = (plane, 0), (chair, 0, plane, (0,)), (seat, 0, plane, (0, 0)), (blade, 9, plane, (0, 0))
        scatterer.show_instancer_for_render = False
        self.assertTrue(self.drawn(*rows, unlisted=[scatterer]).missing)
        for name, value in (("show_instancer_for_render", True), ("hide_render", True), ("type", "EMPTY"), ("above", None)):
            with self.subTest(name):  # it is listed, not drawn, listed all the same, or on no corner
                kept = getattr(scatterer, name)
                setattr(scatterer, name, value)
                self.assertFalse(self.drawn(*rows, unlisted=[scatterer]).missing)
                setattr(scatterer, name, kept)
        scatterer.type, scatterer.modifiers = "EMPTY", [types.SimpleNamespace(type="NODES")]
        self.assertTrue(self.drawn(*rows, unlisted=[scatterer]).missing)  # its nodes can give an empty a shape: not listed
        scatterer.modifiers = []
        looped = FileObject("looped", scatterer)
        scatterer.above, looped.show_instancer_for_render = looped, False
        self.assertFalse(self.drawn(*rows, unlisted=[looped]).missing)  # a loop of parents, on no corner

    def test_particles_that_draw_more_than_is_listed_are_noted(self):
        # Of moving copies that only some show while working, Blender lists only those.
        for noted, renders, kind, render_type, percentage in (
                (True, True, "HAIR", "PATH", 100), (False, False, "HAIR", "PATH", 100), (False, True, "HAIR", "OBJECT", 100),
                (True, True, "EMITTER", "OBJECT", 50), (True, True, "EMITTER", "COLLECTION", 50),
                (False, True, "EMITTER", "OBJECT", 100), (False, True, "EMITTER", "HALO", 50),
                (False, False, "EMITTER", "OBJECT", 50)):
            with self.subTest(kind=kind, render_type=render_type, percentage=percentage, renders=renders):
                fountain = FileObject("fountain")
                settings = types.SimpleNamespace(type=kind, render_type=render_type, display_percentage=percentage)
                fountain.modifiers = [types.SimpleNamespace(type="PARTICLE_SYSTEM", show_render=renders,
                                                            particle_system=types.SimpleNamespace(settings=settings))]
                self.assertEqual(self.drawn((fountain, 0)).missing, noted)

    def test_an_object_on_particles_of_which_only_some_are_measured_is_noted(self):
        # A render shows all particles that stand still or are baked, and of the others as many as while working.
        for noted, changes in (
                (True, {}), (True, {"physics": "KEYED"}), (True, {"physics": "NEWTON", "baked": True}),
                (False, {"physics": "NEWTON"}), (False, {"shown": 100}), (False, {"renders": False}),
                (False, {"system": False}), (False, {"kind": "PARTICLE_SYSTEM", "renders": False}), (False, {"hidden": True})):
            with self.subTest(changes):
                case = {"kind": "PARTICLE_INSTANCE", "physics": "NO", "baked": False, "shown": 50, "renders": True,
                        "system": True, "hidden": False, **changes}
                system = types.SimpleNamespace(
                    settings=types.SimpleNamespace(type="EMITTER", render_type="NONE", physics_type=case["physics"],
                                                   display_percentage=case["shown"]),
                    point_cache=types.SimpleNamespace(is_baked=case["baked"]))
                part = FileObject("part")
                part.hide_render = case["hidden"]
                part.modifiers = [types.SimpleNamespace(type="ARRAY"), types.SimpleNamespace(
                    type=case["kind"], show_render=case["renders"], particle_system=system if case["system"] else None)]
                self.assertEqual(self.drawn((FileObject("floor"), 0), unlisted=[part]).missing, noted)

    def test_a_material_that_moves_the_surface_is_noted_where_it_is_drawn(self):
        for noted, material in ((True, painted()), (True, painted("BOTH")), (False, painted("BUMP")),
                                (False, painted(linked=False)), (False, painted(output=False))):
            with self.subTest(method=material.displacement_method, noted=noted):
                wall = FileObject("wall")
                wall.material_slots = [types.SimpleNamespace(material=None), types.SimpleNamespace(material=material)]
                self.assertEqual(self.drawn((wall, 0), materials=[material]).missing, noted)
        wall.material_slots, unused = [types.SimpleNamespace(material=painted("BUMP"))], painted()
        plain = InASet(displacement_method="DISPLACEMENT", node_tree=None)
        self.assertFalse(self.drawn((wall, 0), materials=[unused, plain]).missing)  # nothing drawn has it

    def test_a_material_whose_output_is_in_a_node_group_is_noted_when_that_moves_the_surface(self):
        # Blender takes one output of all that stand in the material and in its groups: one for Cycles alone before one for
        # every engine, then the closest.
        own, moves, still = output_node(linked=False), output_node(), output_node(linked=False)
        world = types.SimpleNamespace(bl_idname="ShaderNodeOutputWorld", target="ALL", inputs={})
        moved = shader_node("ShaderNodeDisplacement")
        not_here = shader_node("ShaderNodeGroup", node_tree=InASet(nodes=(), bl_idname="NodeTreeUndefined"))
        for noted, name, nodes, output in (
                (True, "in a group", (group_of(moved, output=moves, linked=False),), None),
                (True, "in a group in a group", (group_of(group_of(output=moves, linked=False), linked=False),), None),
                (True, "in the first of two groups", (group_of(output=moves), group_of(output=still)), None),
                (True, "in a group, for Cycles alone", (group_of(output=output_node(target="CYCLES")),), own),
                (True, "beside one of a world", (group_of(output=world), group_of(output=moves)), None),
                (False, "in the second of two groups", (group_of(output=still), group_of(output=moves)), None),
                (False, "in a group below the first one", (group_of(group_of(output=still)), group_of(output=moves)), None),
                (False, "in a group, with one of the material's own", (group_of(output=moves),), own),
                (False, "in a muted group", (group_of(output=moves, mute=True),), None),
                (False, "in a group, still", (group_of(output=still),), None),
                (False, "a group without one", (group_of(moved),), None),
                (True, "in a group, beside one from a file that is not here", (not_here, group_of(output=moves)), None),
                (False, "a group from a file that is not here", (not_here,), None),
                (False, "a group without one, with one of the material's own", (group_of(moved),), own)):
            for method in ("DISPLACEMENT", "BUMP"):
                with self.subTest(name, method=method):
                    wall, material = FileObject("wall"), with_shader(*nodes, output=output, method=method)
                    wall.material_slots = [types.SimpleNamespace(material=material)]
                    self.assertEqual(self.drawn((wall, 0), materials=[material]).missing, noted and method == "DISPLACEMENT")

    def test_what_no_camera_sees_is_out_with_what_it_places(self):
        # Of a copy, Blender's renderer asks the thing and the scene's own object that places it.
        card, tag, copy, chair = FileObject("card"), FileObject("tag"), placed_collection("copy"), placed_collection("chair")
        tag.above, frame, brush = card, FileObject("frame"), FileObject("brush")
        strands = types.SimpleNamespace(type="HAIR", render_type="PATH", display_percentage=100)
        brush.modifiers = [types.SimpleNamespace(type="PARTICLE_SYSTEM", show_render=True,
                                                 particle_system=types.SimpleNamespace(settings=strands))]
        for thing in (card, copy, frame, brush):
            thing.visible_camera = False
        drawn = self.drawn((card, 50), (tag, 1), (copy, 0), (FileObject("bulb"), 60, copy, (0,)), (chair, 0),
                           (frame, 70, chair, (0,)), (FileObject("seat"), 2, chair, (1,)), (brush, 80))
        self.assertEqual(self.tree(drawn), [("chair", None), ("seat", "chair"), ("tag", None)])
        self.assertEqual((drawn.box[1][0], set(drawn.boxes), drawn.missing), (2.5, {"tag", "chair"}, False))
        self.assertIsNone(self.drawn((card, 0)).box)

    def test_what_a_render_shows_only_a_shadow_of_is_out_with_what_it_places(self):
        # Cycles asks a thing and what places it whether it is a Shadow Catcher, and only the latter for Indirect Only.
        for setting, part_is_out in (("is_shadow_catcher", True), ("indirect_only", False)):
            with self.subTest(setting):
                ground, tag, copy, chair = FileObject("ground"), FileObject("tag"), placed_collection("copy"), placed_collection("chair")
                tag.above, mat = ground, FileObject("mat")
                for thing in (ground, copy, mat):
                    setattr(thing, setting, True)
                rows = ((ground, 50), (tag, 1), (copy, 0), (FileObject("bulb"), 60, copy, (0,)), (chair, 0),
                        (mat, 3, chair, (0,)), (FileObject("seat"), 2, chair, (1,)))
                parts = [("seat", "chair")] if part_is_out else [("mat", "chair"), ("seat", "chair")]
                drawn = self.drawn(*rows)
                self.assertEqual(self.tree(drawn), [("chair", None), *parts, ("tag", None)])
                self.assertEqual((drawn.box[1][0], set(drawn.boxes), drawn.missing),
                                 (2.5 if part_is_out else 3.5, {"tag", "chair"}, False))
                other = self.drawn(*rows, engine="BLENDER_EEVEE")  # its own render shows them
                self.assertEqual((self.tree(other), other.box, other.missing), (self.tree(drawn), drawn.box, True))

    def test_only_a_shape_that_another_engine_shows_is_noted(self):
        tag, lamp, rig, card = FileObject("tag"), FileObject("lamp", type="LIGHT"), FileObject("rig", type="EMPTY"), FileObject("card")
        for thing in (lamp, rig, card):
            thing.indirect_only = True
        card.visible_camera = False  # EEVEE asks this as well
        drawn = self.drawn((tag, 1), (lamp, 0), (rig, 0), (card, 9), engine="BLENDER_EEVEE")
        self.assertEqual((self.tree(drawn), drawn.missing), ([("tag", None)], False))

    def test_what_another_engine_shows_though_cycles_would_hide_it_from_the_camera_is_noted(self):
        # EEVEE asks a copy only for its own setting, not for that of what places it; Workbench asks neither.
        for hidden, engine, noted in (("lawn", "CYCLES", False), ("lawn", "BLENDER_EEVEE", True), ("lawn", "BLENDER_WORKBENCH", True),
                                      ("tuft", "CYCLES", False), ("tuft", "BLENDER_EEVEE", False), ("tuft", "BLENDER_WORKBENCH", True)):
            with self.subTest(hidden, engine=engine):
                floor, lawn, tuft = FileObject("floor"), placed_collection("lawn"), FileObject("tuft")
                {"lawn": lawn, "tuft": tuft}[hidden].visible_camera = False
                drawn = self.drawn((floor, 0), (lawn, 0), (tuft, 9, lawn, (0,)), engine=engine)
                self.assertEqual((self.tree(drawn), drawn.box[1][0], drawn.missing), ([("floor", None)], 0.5, noted))

    def test_a_shape_that_is_a_hole_in_the_pictures_or_the_files_own_render_is_measured_and_noted(self):
        # Cycles makes the pictures, whatever engine the file has. It asks the scene's own object, so of a copy only what
        # places it. EEVEE also asks a copy for its own setting.
        every = {"CYCLES", "BLENDER_EEVEE", "BLENDER_WORKBENCH"}
        for place, setting, engines in (("panel", "is_holdout", every), ("panel", "in_holdout_collection", every),
                                        ("copy", "is_holdout", every), ("copy", "in_holdout_collection", every),
                                        ("part", "is_holdout", {"BLENDER_EEVEE"}),
                                        ("part", "in_holdout_collection", set())):  # the collection it is copied from
            for engine in sorted(every):
                with self.subTest(place, setting=setting, engine=engine):
                    things = {"panel": FileObject("panel"), "copy": placed_collection("copy"), "part": FileObject("part")}
                    setattr(things[place], setting, True)
                    drawn = self.drawn((things["panel"], 3), (things["copy"], 0), (things["part"], 1, things["copy"], (0,)), engine=engine)
                    self.assertEqual(self.tree(drawn), [("copy", None), ("part", "copy"), ("panel", None)])
                    self.assertEqual((drawn.box[1][0], drawn.missing), (3.5, engine in engines))

    def test_a_hole_of_which_nothing_is_measured_is_not_noted(self):
        floor, rig, gone, bare = FileObject("floor"), FileObject("rig", type="EMPTY"), FileObject("gone"), FileObject("bare")
        for thing in (rig, gone, bare):
            thing.is_holdout = True
        gone.visible_camera, bare.loop_triangles = False, []
        for engine in ("CYCLES", "BLENDER_EEVEE"):  # Workbench shows the one that is hidden from the camera
            self.assertFalse(self.drawn((floor, 0), (rig, 0), (gone, 1), (bare, 2), engine=engine).missing, engine)

    def test_a_hole_in_a_collection_set_to_indirect_only_is_measured(self):
        for setting in ("is_holdout", "in_holdout_collection"):  # Cycles shows the hole all the same
            for engine in ("CYCLES", "BLENDER_EEVEE", "BLENDER_WORKBENCH"):
                with self.subTest(setting, engine=engine):
                    hole = FileObject("hole")
                    hole.indirect_only = True
                    setattr(hole, setting, True)
                    drawn = self.drawn((hole, 1), engine=engine)
                    self.assertEqual((self.tree(drawn), drawn.box[1][0], drawn.missing), ([("hole", None)], 1.5, True))

    def holdout_material_noted(self, material, engine="CYCLES"):
        """Whether a wall and a placed copy with the material are each noted; either way they are measured as they are."""
        noted = []
        for with_it in ("wall", "part"):
            floor, wall, copy, part = FileObject("floor"), FileObject("wall"), placed_collection("copy"), FileObject("part")
            {"wall": wall, "part": part}[with_it].material_slots = [types.SimpleNamespace(material=material)]
            drawn = self.drawn((floor, 0), (wall, 3), (copy, 0), (part, 5, copy, (0,)), materials=[material], engine=engine)
            self.assertEqual(self.tree(drawn), [("copy", None), ("part", "copy"), ("floor", None), ("wall", None)])
            self.assertEqual(drawn.box[1][0], 5.5)
            noted.append(drawn.missing)
        self.assertEqual(noted[0], noted[1])
        return noted[0]

    def test_a_holdout_material_is_noted_where_it_is_drawn_whatever_the_engine(self):
        shade = shader_node("ShaderNodeBsdfPrincipled")
        for name, nodes in (("direct", (shade, holdout())), ("in a group", (shade, group_of(shade, holdout()))),
                            ("in a group in a group", (group_of(group_of(holdout())),)),
                            ("in a group that holds the material's output", (group_of(holdout(), linked=False),)),
                            ("beside a muted one", (holdout(mute=True), group_of(holdout(), mute=True), holdout()))):
            for engine in ("CYCLES", "BLENDER_EEVEE", "BLENDER_WORKBENCH"):
                with self.subTest(name, engine=engine):
                    self.assertTrue(self.holdout_material_noted(with_shader(*nodes), engine))

    def test_a_holdout_that_a_material_does_not_use_is_not_noted(self):
        shade = shader_node("ShaderNodeBsdfPrincipled")
        for name, nodes in (("none", (shade, group_of(shade))), ("muted", (shade, holdout(mute=True))),
                            ("unlinked", (shade, holdout(linked=False))), ("in a muted group", (group_of(holdout(), mute=True),)),
                            ("muted in a group", (group_of(holdout(mute=True)),)),
                            ("in a group whose nodes are not here", (shader_node("ShaderNodeGroup", node_tree=None),))):
            with self.subTest(name):
                self.assertFalse(self.holdout_material_noted(with_shader(*nodes)))

    def test_a_holdout_material_that_nothing_drawn_has_is_not_noted(self):
        floor, hidden, bare = FileObject("floor"), FileObject("hidden"), FileObject("bare")
        material = with_shader(holdout())
        for thing in (hidden, bare):
            thing.material_slots = [types.SimpleNamespace(material=material)]
        hidden.visible_camera, bare.loop_triangles = False, []
        self.assertFalse(self.drawn((floor, 0), (hidden, 1), (bare, 2), materials=[material]).missing)

    def test_the_walk_through_a_loop_of_node_groups_ends(self):
        # Blender lets no one make such a file, but a damaged or hostile one can hold it.
        for inside, noted in (((), False), ((holdout(),), True)):
            with self.subTest(noted=noted):
                first, second = group_of(), group_of()
                first.node_tree.nodes, second.node_tree.nodes = AskedAtMost(9, second), AskedAtMost(9, first, *inside)
                self.assertEqual(self.holdout_material_noted(with_shader(first)), noted)

    def test_a_thing_that_only_its_copies_tell_of_is_not_named_when_a_render_shows_only_its_shadow(self):
        for setting in ("is_shadow_catcher", "indirect_only"):
            with self.subTest(setting):
                row = FileObject("row", type="EMPTY")
                setattr(row, setting, True)
                drawn = self.drawn((FileObject("knob"), 50, row, (0,)), (FileObject("tag", row), 1))
                self.assertEqual((self.tree(drawn), set(drawn.boxes)), ([("tag", None)], {"tag"}))

    def test_copies_that_no_camera_sees_cost_no_other_copy(self):
        # Blender can list more of them than the first cut waits for. They are not in the .glb, so nothing has to go.
        hall, chair, lawn, blade = (FileObject(name) for name in ("hall", "chair", "lawn", "blade"))
        blade.visible_camera = False
        crowd = [(lawn, 0), *((blade, 1, lawn, (index,)) for index in range(40))]
        chairs = [(hall, 0), *((chair, 1, hall, (index,)) for index in range(4))]
        for rows in (chairs + crowd, crowd + chairs, chairs + crowd[:20] + [(FileObject("knob"), 2, lawn, (50,))] + crowd[20:]):
            drawn = self.drawn(*rows, most=7)
            self.assertEqual((len(drawn.nodes), drawn.missing), (6 + (len(rows) - 46), False))
            for node in drawn.nodes:  # nor are they kept anywhere else, but for the last one: a file can list millions
                self.assertLessEqual(sum(not copy.thing.visible_camera for copy in node.placed), 1)

    def test_what_a_hidden_copy_places_goes_with_the_copy_that_holds_both(self):
        # In each tray stands a frame that no camera sees, with cups on it that it does see. Some trays go while Blender
        # still lists, the rest after: a cup never stays without its tray, and none goes without a note.
        hall, tray, frame, cup = (FileObject(name) for name in ("hall", "tray", "frame", "cup"))
        frame.visible_camera = False
        rows = [(hall, 0)]
        for index in range(6):
            rows += [(tray, 1, hall, (index,)), (frame, 1, hall, (0, index))]
            rows += [(cup, 1, hall, (number, 0, index)) for number in range(3)]
        drawn = self.drawn(*rows)
        self.assertEqual(self.tree(drawn), [("hall", None), *6 * [("tray", "hall"), *3 * [("cup", "tray")]]])
        for most in (2, 3, 4):
            drawn = self.drawn(*rows, most=most)
            self.assertTrue(drawn.missing)
            while True:
                hung = self.tree(drawn)
                self.assertEqual(len(hung), len(drawn.nodes))
                self.assertLessEqual(set(hung), {("hall", None), ("tray", "hall"), ("cup", "tray")})
                if not drawn.cut(1):
                    break
            self.assertEqual(hung, [("hall", None)])

    def test_a_crowd_that_hidden_copies_place_is_cut_before_any_other_copy(self):
        # On each of 60 stalks that no camera sees sits a flower that it does see. The flowers are the crowd, though each
        # is the only one on its stalk: they go before the chairs, and the stalks go with them.
        hall, chair, lawn, stalk, flower = (FileObject(name) for name in ("hall", "chair", "lawn", "stalk", "flower"))
        chairs = [(hall, 0), *((chair, 1, hall, (index,)) for index in range(4))]
        crowd = [(lawn, 0)]
        for index in range(60):
            crowd += [(stalk, 1, lawn, (index,)), (flower, 1, lawn, (0, index))]
        for setting, value in (("visible_camera", False), ("is_shadow_catcher", True)):
            setattr(stalk, setting, value)
            for rows in (chairs + crowd, crowd + chairs):
                with self.subTest(setting, first=rows[0][0].name):
                    drawn = self.drawn(*rows, most=12)
                    while len(drawn.nodes) > 12:
                        self.assertTrue(drawn.cut(len(drawn.nodes) - 12))
                    names = [node.thing.name for node in drawn.nodes]
                    self.assertEqual((names.count("chair"), names.count("flower"), len(names)), (4, 6, 12))
                    self.assertTrue(drawn.missing)
                    for node in drawn.nodes:  # nor does a stalk stay in memory without its flower
                        self.assertFalse([copy for copy in node.placed if copy.out and not copy.placed])
            setattr(stalk, setting, not value)

    def test_a_hidden_thing_that_only_its_copies_tell_of_is_not_named(self):
        # Blender lists its copies and not the thing itself, which does not show itself while it places them.
        row, tag = FileObject("row", type="EMPTY"), FileObject("tag")
        row.visible_camera, tag.above = False, row
        drawn = self.drawn((FileObject("knob"), 50, row, (0,)), (FileObject("knob"), 60, row, (1,)), (tag, 1))
        self.assertEqual((self.tree(drawn), set(drawn.boxes)), ([("tag", None)], {"tag"}))

    def test_a_thing_without_a_face_is_out_unless_something_belongs_to_it(self):
        # Its modifiers leave nothing of it when it renders: the app would list a part that no picture shows.
        gone, rail, table, brush = (FileObject(name) for name in ("gone", "rail", "table", "brush"))
        thread, sign = FileObject("thread", type="CURVE"), FileObject("sign", type="FONT")  # Blender lists no mesh for a thread
        for thing in (gone, rail, table, brush):
            thing.loop_triangles = []
        strands = types.SimpleNamespace(type="HAIR", render_type="PATH", display_percentage=100)
        brush.modifiers = [types.SimpleNamespace(type="PARTICLE_SYSTEM", show_render=True,
                                                 particle_system=types.SimpleNamespace(settings=strands))]
        drawn = self.drawn((gone, 0), (rail, 0), (FileObject("knob"), 1, rail, (0,)), (table, 0),
                           (FileObject("cup", table), 2), (brush, 3), (FileObject("marker", type="EMPTY"), 4),
                           (thread, 5), (sign, 6), (worked_out(sign), 6, sign, (0,)))
        self.assertEqual(self.tree(drawn), [("brush", None), ("marker", None), ("rail", None), ("knob", "rail"),
                                            ("sign", None), ("table", None), ("cup", "table")])
        drawn = self.drawn((rail, 0), *((FileObject("knob"), index, rail, (index,)) for index in range(3)))
        drawn.cut(3)  # copies too many: they still count in the rail's size, so it keeps its name
        self.assertEqual(self.tree(drawn), [("rail", None)])

    def test_a_chain_of_things_without_a_face_is_out_up_to_where_something_is_drawn(self):
        # Without the knob the lid holds nothing, and without the lid the crate. The shelf and the board hold a pot.
        crate, shelf = FileObject("crate"), FileObject("shelf")
        lid, board = FileObject("lid", crate), FileObject("board", shelf)
        knob, label, hook = FileObject("knob", lid), FileObject("label", board), FileObject("hook", shelf)
        for thing in (crate, lid, knob, shelf, board, label, hook):
            thing.loop_triangles = []
        chain = [(crate, 0), (lid, 0), (knob, 0), (shelf, 1), (board, 1), (label, 1), (FileObject("pot", board), 1), (hook, 1)]
        for rows in (chain, chain[::-1]):
            drawn = self.drawn(*rows)
            self.assertEqual(self.tree(drawn), [("shelf", None), ("board", "shelf"), ("pot", "board")])
            self.assertCountEqual([node.thing.name for node in drawn.nodes], ["shelf", "board", "pot"])
            self.assertEqual({node.thing.name: [below.thing.name for below in node.below] for node in drawn.nodes},
                             {"shelf": ["board"], "board": ["pot"], "pot": []})

    def test_a_copy_without_a_face_does_not_count_in_a_cut(self):
        # It is not in the .glb already: cutting it alone would leave the file too large, and the app would refuse it.
        lawn, blade, line = FileObject("lawn"), FileObject("blade"), FileObject("line")
        line.loop_triangles = []
        drawn = self.drawn((lawn, 0), *((blade, 1, lawn, (index,)) for index in range(20)),
                           *((line, 1, lawn, (20 + index,)) for index in range(3)))
        self.assertEqual((len(drawn.nodes), drawn.missing), (21, False))
        self.assertTrue(drawn.cut(1))
        self.assertEqual((len(drawn.nodes), drawn.missing), (20, True))

    def test_a_thing_that_places_only_things_without_a_face_is_out(self):
        crate, line, post = FileObject("crate"), FileObject("line"), FileObject("post")
        crate.loop_triangles = line.loop_triangles = post.loop_triangles = []
        drawn = self.drawn((crate, 0), (line, 1, crate, (0,)), (FileObject("cup"), 2), (post, 3), (FileObject("knob"), 4, post, (0,)))
        self.assertEqual(self.tree(drawn), [("cup", None), ("post", None), ("knob", "post")])
        copy, marked = placed_collection("copy"), placed_collection("marked")
        drawn = self.drawn((copy, 0), (line, 1, copy, (0,)), (marked, 0), (line, 1, marked, (0,)),
                           (FileObject("marker", type="EMPTY"), 1, marked, (1,)))
        self.assertEqual(self.tree(drawn), [("marked", None), ("marker", "marked")])

    def test_a_thing_keeps_its_name_when_what_it_placed_is_cut_and_not_when_that_drew_nothing(self):
        # The knob still counts in the shelf's size, also when it goes before the copy that placed it.
        shelf, copy, knob = FileObject("shelf"), placed_collection("copy"), FileObject("knob")
        shelf.loop_triangles = []
        drawn = self.drawn((shelf, 0), (copy, 1, shelf, (0,)), *((knob, 1, shelf, (index, 0)) for index in range(3)))
        for times in (2, 1, 1):
            drawn.cut(times)
        self.assertEqual((self.tree(drawn), drawn.missing), ([("shelf", None)], True))
        drawn = self.drawn((shelf, 0), *((FileObject("marker", type="EMPTY"), 1, shelf, (index,)) for index in range(3)))
        self.assertEqual(len(drawn.nodes), 4)
        drawn.cut(3)
        self.assertEqual((self.tree(drawn), drawn.missing), ([], False))

    def test_a_part_of_a_placed_collection_keeps_its_child(self):
        copy, seat = placed_collection("copy"), FileObject("seat")
        drawn = self.drawn((copy, 0), (seat, 1, copy, (0,)), (FileObject("back", seat), 2, copy, (1,)))
        self.assertEqual(self.tree(drawn), [("copy", None), ("seat", "copy"), ("back", "seat")])

    def test_a_part_does_not_take_in_what_an_unlisted_one_beside_it_places(self):
        # The pot does not show itself, so Blender lists only its leaves, right after the plant.
        copy, leaf = placed_collection("copy"), FileObject("leaf")
        drawn = self.drawn((copy, 0), (FileObject("plant"), 1, copy, (0,)), (leaf, 5, copy, (0, 1)), (leaf, 9, copy, (1, 1)))
        self.assertEqual(self.tree(drawn), [("copy", None), ("leaf", "copy"), ("leaf", "copy"), ("plant", "copy")])

    def test_a_text_in_a_collection_placed_whole_is_one_thing(self):
        # Geometry Nodes places the collection; Blender counts on between a thing in it and what that thing places.
        lawn, sign, chair = FileObject("lawn"), FileObject("sign", type="FONT"), FileObject("chair")
        rows = [((sign, copy, lawn, (0, copy)), (worked_out(sign), copy, lawn, (0, 1, copy)), (chair, copy, lawn, (2, copy)))
                for copy in range(2)]
        drawn = self.drawn((lawn, 0), *(row for copy in rows for row in copy))
        self.assertEqual(self.tree(drawn), [("lawn", None)] + [("sign", "lawn"), ("chair", "lawn")] * 2)
        self.assertTrue(all(node.mesh for node in drawn.nodes))

    def test_a_copy_listed_after_one_that_was_cut_is_not_taken_for_its_shape(self):
        # The third blade is one copy too many, so the lawn's last copies go while Blender still lists, the first text or
        # chair with them. The next one's number is that one's with one more before it, as its mesh has it.
        lawn, blade, sign, chair = (FileObject(name) for name in ("lawn", "blade", "sign", "chair"))
        sign.type, tag, cup = "FONT", FileObject("tag", sign), FileObject("cup", chair)
        texts = [(sign, 1, lawn, (9,)), (worked_out(sign), 1, lawn, (0, 9)), (sign, 5, lawn, (0, 3)),
                 (worked_out(sign), 5, lawn, (0, 0, 3)), (tag, 6, lawn, (1, 3))]
        chairs = [(chair, 1, lawn, (9,)), (chair, 5, lawn, (0, 3)), (cup, 6, lawn, (1, 3))]
        for rows, thing, held in ((texts, sign, tag), (chairs, chair, cup)):
            with self.subTest(thing.name):
                drawn = self.drawn((lawn, 0), *((blade, 0, lawn, (index,)) for index in range(3)), *rows, most=1)
                kept = {node.thing: node for node in drawn.nodes}
                self.assertEqual((kept[thing].places[0].metres, kept[thing].mesh, kept[thing].number),
                                 (5, f"mesh of {thing.name}", (0, 3)))
                self.assertIs(kept[held].above, kept[thing])
                self.assertTrue(drawn.missing)

    def test_two_copies_of_a_thing_with_a_mesh_of_its_own_are_two(self):
        # The second number is the first's with one more before it, as a text's own mesh has it; a chair's is another chair.
        lawn, chair = FileObject("lawn"), FileObject("chair")
        drawn = self.drawn((lawn, 0), (chair, 1, lawn, (0, 0)), (chair, 5, lawn, (0, 3, 0)))
        self.assertEqual([node.places[0].metres for node in drawn.nodes if node.thing is chair], [1, 5])

    def test_texts_that_follow_a_curve_or_hang_from_what_bends_them_share_no_mesh(self):
        for change in ({"follow_curve": FileObject("ring", type="CURVE")}, {"above": FileObject("cage", type="LATTICE"),
                                                                              "parent_type": "LATTICE"},
                       {"above": FileObject("rig", type="ARMATURE"), "parent_type": "ARMATURE"},
                       {"above": FileObject("bow", type="CURVE"), "parent_type": ""}):  # Blender has no name for this one
            with self.subTest(change):
                first, second = FileObject("first", type="FONT"), FileObject("second", type="FONT")
                second.data = first
                for name, value in change.items():
                    setattr(first, name, value)
                    setattr(second, name, value)
                drawn = self.drawn(*(row for text in (first, second) for row in ((text, 0), (worked_out(text), 0, text, (0,)))))
                self.assertEqual([node.mesh for node in drawn.nodes], ["mesh of first", "mesh of second"])

    def test_texts_that_only_stand_on_another_object_still_share_a_mesh(self):
        first, second = FileObject("first", FileObject("wall"), type="FONT"), FileObject("second", FileObject("post"), type="FONT")
        second.data = first
        drawn = self.drawn(*(row for text in (first, second) for row in ((text, 0), (worked_out(text), 0, text, (0,)))))
        self.assertEqual({node.mesh for node in drawn.nodes}, {"mesh of first"})

    def test_only_objects_with_the_same_text_and_nothing_of_their_own_share_a_mesh(self):
        first, second, bent, posed = (FileObject(name, type="FONT") for name in ("first", "second", "bent", "posed"))
        second.data = bent.data = first
        bent.modifiers = [types.SimpleNamespace(type="BEND")]
        posed.shape_keys, twin = object(), FileObject("twin", type="FONT")
        twin.data = posed
        texts = (first, second, bent, posed, twin)
        drawn = self.drawn(*(row for text in texts for row in ((text, 0), (worked_out(text), 0, text, (0,)))))
        self.assertEqual({node.thing.name: node.mesh for node in drawn.nodes},
                         {"first": "mesh of first", "second": "mesh of first", "bent": "mesh of bent",
                          "posed": "mesh of posed", "twin": "mesh of twin"})

    def test_parts_come_by_name_and_a_part_below_a_light_after_them(self):
        light = FileObject("lamp", type="LIGHT")
        things = [FileObject(name) for name in ("comp__10__b", "COMP__2__a", "comp__1__c")]
        drawn = self.drawn((FileObject("a_shade", light), 0), (light, 0), (FileObject("eye", type="CAMERA"), 0),
                           *((thing, 0) for thing in things))
        self.assertEqual([name for name, _ in self.tree(drawn)], ["comp__1__c", "COMP__2__a", "comp__10__b", "a_shade"])

    def test_the_limits_are_what_the_app_reads(self):
        convert = load_convert()
        self.assertEqual((convert.MAX_NODES, convert.MAX_DESCRIPTION),
                         (model_intake.LIMITS["nodes"], model_intake.LIMITS["json_bytes"]))

    def test_a_crowd_is_cut_before_any_placed_part(self):
        lawn, blade, copy = FileObject("lawn"), FileObject("blade"), placed_collection("counter")
        parts = [(FileObject(name), 1, copy, (index,)) for index, name in enumerate(("base", "top"))]
        drawn = self.drawn((lawn, 0), *((blade, 2 + index, lawn, (index,)) for index in range(100)), (copy, 1), *parts,
                           most=20)  # more than four times over: cut while Blender still lists, too
        self.assertTrue(drawn.cut(len(drawn.nodes) - 20))
        counter = [("counter", None), ("base", "counter"), ("top", "counter")]
        self.assertEqual(self.tree(drawn), counter + [("lawn", None)] + [("blade", "lawn")] * 16)
        self.assertEqual((drawn.missing, drawn.box[1][0]), (True, 101.5))  # what is cut is measured and noted
        self.assertEqual([node.places[0].metres for node in drawn.nodes if node.thing is blade], list(range(2, 18)))

    def test_a_cut_counts_only_what_the_glb_loses(self):
        lawn, blade, nothing = FileObject("lawn"), FileObject("blade"), placed_collection("nothing")
        drawn = self.drawn((lawn, 0), *((blade, 0, lawn, (index,)) for index in range(3)), (nothing, 0, lawn, (3,)))
        self.assertFalse(drawn.missing)
        self.assertTrue(drawn.cut(1))  # the copy of nothing is not in the .glb: a blade goes as well
        self.assertEqual((self.tree(drawn), drawn.missing), ([("lawn", None)] + [("blade", "lawn")] * 2, True))

    def test_many_placed_chairs_are_all_kept(self):
        chairs = [placed_collection(f"chair{index}") for index in range(20)]
        pieces = [FileObject(f"piece{index}") for index in range(45)]
        drawn = self.drawn(*(row for chair in chairs for row in
                             [(chair, 0), *((piece, 0, chair, (index,)) for index, piece in enumerate(pieces))]))
        self.assertEqual((len(drawn.nodes), drawn.missing), (20 * 46, False))

    def test_the_scenes_own_parts_are_never_cut(self):
        # Too many of them for the app: written as they are, once, and the app refuses the file.
        drawn = self.drawn(*((FileObject(f"part{index}"), 0) for index in range(30)), most=20)
        self.assertFalse(drawn.cut(10))
        self.assertEqual((len(drawn.nodes), drawn.missing), (30, False))
        written = []
        self.convert.bpy.data.scenes = types.SimpleNamespace(remove=lambda scene: None)
        self.convert.ExportScene = lambda drawn, metres: types.SimpleNamespace(
            scene=None, names=drawn.nodes, shapes=len(drawn.nodes), write=written.append)
        self.convert.described = lambda path: ([{"mesh": 0}] * 30, 5)
        self.assertFalse(self.convert.export_glb("out", drawn, 1.0))
        self.assertEqual(len(written), 1)


def keyed(path):
    """Key frames for the setting at this path, as Blender keeps them in a file."""
    strip = types.SimpleNamespace(channelbags=[types.SimpleNamespace(fcurves=[types.SimpleNamespace(data_path=path)])])
    return types.SimpleNamespace(layers=[types.SimpleNamespace(strips=[strip])])


def opened(mode="OBJECT", **things):
    """Has convert.py open a .blend saved in this mode with these things: the modes it sets, and its notes."""
    convert, modes = load_convert(), []
    scene = types.SimpleNamespace(unit_settings=types.SimpleNamespace(scale_length=1.0, system="METRIC"))
    active = types.SimpleNamespace(active=mode and types.SimpleNamespace(mode=mode))
    convert.bpy.context = types.SimpleNamespace(scene=scene, view_layer=types.SimpleNamespace(objects=active))
    convert.bpy.ops = types.SimpleNamespace(wm=types.SimpleNamespace(open_mainfile=lambda **options: None),
                                            object=types.SimpleNamespace(mode_set=lambda mode: modes.append(mode)))
    convert.bpy.data = types.SimpleNamespace(**{kind: things.get(kind, []) for kind in (
        "scenes", "libraries", "images", "texts", "actions", "objects", "particles", "curves", "metaballs", "node_groups")})
    return modes, convert.load("blend", "a file")[3]


def layer(name, *children, exclude=False, indirect_only=False, holdout=False):
    """What a view layer keeps of a collection and of those in it."""
    return types.SimpleNamespace(collection=types.SimpleNamespace(name_full=name), children=children,
                                 exclude=exclude, indirect_only=indirect_only, holdout=holdout)


class RenderSettingsTests(unittest.TestCase):
    """convert.py measures what the pictures show: of each setting a file keeps twice, the one for rendering."""

    def show(self, **things):
        """Has convert.py show only what renders of a file with these things. Returns the settings it changed."""
        convert = load_convert()
        convert.bpy.data = types.SimpleNamespace(**{kind: things.get(kind, []) for kind in (
            "collections", "objects", "particles", "curves", "metaballs", "node_groups")})
        parts = [thing for kind in things.values() for thing in kind]
        parts += [part for thing in parts for held in ("modifiers", "splines", "nodes") for part in getattr(thing, held, ())]
        before = [dict(vars(part)) for part in parts]
        convert.show_only_what_renders()
        return {name for part, was in zip(parts, before) for name in was if vars(part)[name] != was[name]}

    def test_the_new_view_layer_takes_over_what_the_files_own_leaves_out_or_hides(self):
        own = layer("all", layer("spare", exclude=True), layer("lights", layer("cards", indirect_only=True), layer("cut", holdout=True)),
                    layer("gone"))
        new = layer("all", layer("lights", layer("cards"), layer("cut")), layer("spare", holdout=True))
        load_convert().copy_layer_settings(own, new)
        lights, spare = new.children
        self.assertEqual([(each.exclude, each.indirect_only, each.holdout) for each in (lights, *lights.children, spare)],
                         [(False, False, False), (False, True, False), (False, False, True), (True, False, False)])

    def assert_noted_when_keyed(self, changed):
        """Blender works out a key frame again after the helper has set the setting: sizes and pictures may still differ."""
        self.assertTrue(changed)
        for name in sorted(changed):
            with self.subTest("a key frame", setting=name):
                self.assertEqual(opened(actions=[keyed(name)])[1], {"parts_missing"})

    @staticmethod
    def thing(**settings):
        return types.SimpleNamespace(**{"library": None, **settings})

    def test_a_modifier_works_as_it_renders(self):
        modifiers = {
            "off while working": ({"show_viewport": False, "show_render": True}, {"show_viewport": True}),
            "off for rendering": ({"show_viewport": True, "show_render": False}, {"show_viewport": False}),
            "finer for rendering": ({"levels": 0, "render_levels": 2}, {"levels": 2}),
            "coarser for rendering": ({"levels": 3, "render_levels": 0}, {"levels": 0}),
            "smoothed in the pictures alone": ({"levels": 0, "render_levels": 0, "use_adaptive_subdivision": True},
                                               {"use_adaptive_subdivision": False}),
            "more turns": ({"steps": 3, "render_steps": 16}, {"steps": 16}),
            "finer waves": ({"viewport_resolution": 2, "resolution": 7}, {"viewport_resolution": 7}),
        }
        items = {name: self.thing(**{"show_viewport": True, "show_render": True, **before})
                 for name, (before, _) in modifiers.items()}
        linked = self.thing(show_viewport=True, show_render=False)
        library = FileObject("linked")
        library.library, library.modifiers = object(), [linked]
        thing = FileObject("thing")
        thing.modifiers = list(items.values())
        changed = self.show(objects=[thing, library])
        for name, (before, after) in modifiers.items():
            with self.subTest(name):
                self.assertEqual({key: getattr(items[name], key) for key in after}, after)
                rendering = {key: value for key, value in before.items() if key not in after}
                self.assertEqual({key: getattr(items[name], key) for key in rendering}, rendering)  # never the other way
        self.assertTrue(linked.show_viewport)
        self.assert_noted_when_keyed(changed)

    def test_what_shows_is_what_renders(self):
        shown, off = FileObject("shown"), FileObject("off")
        empty, shaped = FileObject("empty", type="EMPTY"), FileObject("shaped", type="EMPTY")
        shaped.modifiers = [self.thing(type="NODES")]
        shown.hide_viewport = off.hide_render = True
        off.show_instancer_for_render = empty.show_instancer_for_render = shaped.show_instancer_for_render = False
        shown.show_instancer_for_viewport = empty.show_instancer_for_viewport = False
        group = self.thing(hide_viewport=False, hide_render=True)
        changed = self.show(objects=[shown, off, empty, shaped], collections=[group])
        self.assertEqual((shown.hide_viewport, off.hide_viewport, group.hide_viewport), (False, True, True))
        # An empty draws nothing: it is listed so that it keeps its name and what it places. Geometry Nodes can give one a
        # shape, which would then be measured and is in no picture.
        self.assertEqual([thing.show_instancer_for_viewport for thing in (shown, off, empty, shaped)],
                         [True, False, True, False])
        self.assert_noted_when_keyed(changed)

    def test_particles_curves_and_balls_work_as_they_render(self):
        hair, drops = (self.thing(type=kind, display_method="NONE", display_percentage=10, child_percent=10,
                                  rendered_child_count=100) for kind in ("HAIR", "EMITTER"))
        patch, hidden = self.thing(hide=False), self.thing(hide=True)
        rough, plain = (self.thing(resolution_u=2, render_resolution_u=number, resolution_v=3, render_resolution_v=number,
                                   splines=[patch, hidden]) for number in (24, 0))
        ball = self.thing(resolution=0.4, render_resolution=0.2, update_method="NEVER")
        changed = self.show(particles=[hair, drops], curves=[rough, plain], metaballs=[ball])
        self.assertEqual((hair.display_method, hair.display_percentage, hair.child_percent), ("RENDER", 100, 100))
        self.assertEqual((drops.display_method, drops.display_percentage, drops.child_percent), ("RENDER", 10, 100))
        self.assertEqual((rough.resolution_u, rough.resolution_v, plain.resolution_u, plain.resolution_v), (24, 24, 2, 3))
        self.assertEqual((ball.resolution, ball.update_method), (0.2, "UPDATE_ALWAYS"))
        self.assertEqual((patch.hide, hidden.hide), (False, False))  # hidden while editing alone: a render draws both
        self.assert_noted_when_keyed(changed)

    def test_nodes_that_ask_for_the_viewport_get_the_answer_of_a_render(self):
        asks, other = (types.SimpleNamespace(bl_idname=name, mute=False) for name in (
            "GeometryNodeIsViewport", "GeometryNodeMeshCube"))
        told = []
        trees = [self.thing(nodes=nodes, update_tag=lambda name=name: told.append(name))
                 for name, nodes in (("asks", [asks, other]), ("does not", [other]))]
        changed = self.show(node_groups=trees)
        self.assertEqual((asks.mute, other.mute), (True, False))
        self.assertEqual(told, ["asks"])  # Blender sees no change in it, and would keep the shape it has worked out
        self.assert_noted_when_keyed(changed)


class OpenedFileTests(unittest.TestCase):
    """What convert.py does with a .blend as it opens it, and what it notes."""

    def test_a_file_saved_while_someone_was_editing_it_is_taken_out_of_that(self):
        for mode, set_to in (("EDIT", ["OBJECT"]), ("SCULPT", ["OBJECT"]), ("OBJECT", []), ("POSE", []), (None, [])):
            with self.subTest(mode):  # a pose is drawn and rendered alike, and a hidden rig cannot leave it; None: no object
                self.assertEqual(opened(mode)[0], set_to)

    def test_a_part_that_stays_in_edit_or_sculpt_mode_is_noted(self):
        # Only the active object and those of its kind leave the mode with it. What is left is not listed as it renders.
        for mode, noted in (("EDIT", {"parts_missing"}), ("SCULPT", {"parts_missing"}), ("POSE", set()), ("OBJECT", set())):
            with self.subTest(mode):
                self.assertEqual(opened(objects=[types.SimpleNamespace(mode=mode, animation_data=None)])[1], noted)

    def test_a_key_frame_or_driver_on_a_setting_kept_twice_is_noted(self):
        # Blender works it out again after the helper has set it, so sizes and pictures may still differ. The settings the
        # helper changes are checked with each test above; these are the ones it takes the values from.
        rendering = ("hide_render", "show_instancer_for_render", 'modifiers["a.b"].show_render', "render_levels",
                     "render_steps", "resolution", "render_resolution", "rendered_child_count", "render_resolution_u",
                     "render_resolution_v")
        for path in (*rendering, "location", 'modifiers["a.levels"]["Socket_2"]'):
            with self.subTest("a key frame", path=path):
                self.assertEqual(opened(actions=[keyed(path)])[1], {"parts_missing"} if path in rendering else set())
        still, turned, switched = (types.SimpleNamespace(mode="OBJECT", animation_data=path and types.SimpleNamespace(
            drivers=[types.SimpleNamespace(data_path=path)]), bl_idname="") for path in (None, "location", "hide_render"))
        for kind in ("objects", "particles", "curves", "metaballs", "node_groups"):
            with self.subTest("a driver", kind=kind):
                self.assertEqual(opened(**{kind: [still, turned, switched]})[1], {"parts_missing"})
        self.assertEqual(opened(objects=[still, turned])[1], set())

    def test_nodes_that_ask_for_a_camera_are_noted(self):
        # None is there while measuring, and each picture has its own. The compositor, which can ask too, is left out.
        def tree(name="GeometryNodeInputActiveCamera", mute=False, linked=True, kind="GeometryNodeTree"):
            node = types.SimpleNamespace(bl_idname=name, mute=mute, outputs=[types.SimpleNamespace(is_linked=linked)])
            return types.SimpleNamespace(bl_idname=kind, nodes=[node], animation_data=None)
        for noted, asks in ((True, {}), (True, {"name": "GeometryNodeCameraInfo"}), (False, {"name": "GeometryNodeMeshCube"}),
                            (False, {"mute": True}), (False, {"linked": False}), (False, {"kind": "CompositorNodeTree"})):
            with self.subTest(asks):
                self.assertEqual(opened(node_groups=[tree("GeometryNodeMeshCube"), tree(**asks)])[1],
                                 {"parts_missing"} if noted else set())


class FactsCapTests(unittest.TestCase):
    """convert.py keeps its facts within the service's cap instead of losing the whole conversion."""

    def test_facts_over_the_cap_lose_properties_then_objects(self):
        convert = load_convert()
        objects = [{
            "name": f"comp__{index}__part" if index < 5 else f"\u5c55\u53f0\u90e8\u4ef6{index:04d}",
            "type": "MESH", "size": [0.1, 0.1, 0.1],
            "properties": {f"\u5c5e\u6027{number:02d}": "\u6750\u6599" * 60 for number in range(16)},
        } for index in range(500)]
        facts = dict(GOOD_FACTS, objects=objects, counts={"objects": 500, "triangles": 6000})
        limit = 1024 * 1024
        self.assertGreater(len(json.dumps(facts)), 4 * limit)  # control: several times the cap as written

        text = convert.fit_facts(facts, limit)
        self.assertLessEqual(len(text.encode("ascii")), limit)
        fitted = json.loads(text)
        self.assertEqual(fitted["notes"], ["objects_truncated", "units_unknown"])
        self.assertEqual(fitted["counts"], {"objects": 500, "triangles": 6000})
        self.assertEqual(len(fitted["objects"]), 500)  # dropping properties was enough here
        self.assertEqual(fitted["objects"][0]["properties"], objects[0]["properties"])  # the first keep theirs
        self.assertEqual(fitted["objects"][-1]["properties"], {})
        self.assertEqual(len(objects[-1]["properties"]), 16)  # the caller's facts are not changed
        if os.name == "posix":
            self.assertEqual(len(service.clean_facts(text.encode("ascii"), "blend")["objects"]), 500)

        tight = convert.fit_facts(facts, 20_000)
        self.assertLessEqual(len(tight), 20_000)
        fitted = json.loads(tight)
        self.assertTrue(0 < len(fitted["objects"]) < 500)
        self.assertTrue(all(item["properties"] == {} for item in fitted["objects"]))
        self.assertEqual(fitted["objects"][0]["name"], "comp__0__part")  # objects go from the end
        self.assertIn("objects_truncated", fitted["notes"])

        self.assertEqual(json.loads(convert.fit_facts(GOOD_FACTS, limit)), GOOD_FACTS)  # within the cap: as is


class DockerfileTests(unittest.TestCase):
    def test_base_image_is_one_literal_pinned_line_dependabot_can_read(self):
        lines = (ROOT / "blender_helper" / "Dockerfile").read_text(encoding="utf-8").splitlines()
        stages, outside = set(), []
        for words in (line.split() for line in lines):
            if words[:1] != ["FROM"]:
                continue
            words = [word for word in words[1:] if not word.startswith("--")]
            image = words[0]
            self.assertNotIn("$", image, "a FROM built from a build argument is invisible to Dependabot")
            if image not in stages and image != "scratch":
                outside.append(image)
            if len(words) >= 3 and words[1].upper() == "AS":
                stages.add(words[2])
        self.assertEqual(len(outside), 1, outside)
        self.assertRegex(outside[0], r"\A[a-z0-9][a-z0-9./-]*:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}\Z")


if __name__ == "__main__":
    unittest.main()
