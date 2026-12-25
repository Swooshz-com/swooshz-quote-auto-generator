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

    @property
    def parent(self):
        self.asked += 1
        if self.asked > 1000:
            raise AssertionError("the walk up the parents does not end")
        return self.above

    def as_pointer(self):
        return id(self)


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


class DrawnTests(unittest.TestCase):
    """What convert.py makes of the list Blender draws, for files too odd or too large to build a fixture of."""

    def drawn(self, *instances, most=20_000):
        """Drawn from (object, metres along x[, what places it, copy number]); all are 1 m cubes."""
        self.convert, unused = load_convert(), 2 ** 31 - 1
        self.convert.face_corners = lambda mesh: [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        self.convert.standing = lambda place: (place,)
        self.convert.MAX_NODES = most
        listed = [types.SimpleNamespace(object=thing, matrix_world=Along(metres), is_instance=bool(placed),
                                        parent=placed[0] if placed else None, particle_system=None, show_self=True,
                                        show_particles=False,
                                        persistent_id=((placed[1] if placed else ()) + (unused,) * 8)[:8])
                  for thing, metres, *placed in instances]
        self.convert.bpy.context = types.SimpleNamespace(
            evaluated_depsgraph_get=lambda: types.SimpleNamespace(object_instances=listed))
        self.convert.bpy.data = types.SimpleNamespace(
            meshes=types.SimpleNamespace(new_from_object=lambda obj: f"mesh of {obj.name}"))
        return self.convert.Drawn()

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
