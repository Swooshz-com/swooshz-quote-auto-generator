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
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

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
GOOD_FACTS = {
    "schema": "sqag.helper-facts/1", "blender": "5.2.5 LTS", "kind": "blend",
    "units": {"known": True, "scale_to_metres": 1.0}, "size": [6.0, 3.0, 2.55],
    "counts": {"objects": 1, "triangles": 12},
    "objects": [{"name": "comp__1__floor", "type": "MESH", "size": [6.0, 3.0, 0.05], "properties": {"finish": "laminate"}}],
    "views": ["front", "left", "right", "top"], "notes": ["units_unknown"],
}
FAKE_BLENDER = r'''
import json, os, resource, signal, subprocess, sys, time
kind, source, out, threads = sys.argv[sys.argv.index("--") + 1:]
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
    values = dict(key=KEY, blender=sys.executable, blender_version="5.2.5", convert_script="/dev/null",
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
        base = client.sign(KEY, "1800000000", "blend", digest)
        self.assertEqual(base, service.signature(KEY, "1800000000", "blend", digest))
        for changed in (client.sign(b"x" * 32, "1800000000", "blend", digest),
                        client.sign(KEY, "1800000001", "blend", digest),
                        client.sign(KEY, "1800000000", "fbx", digest),
                        client.sign(KEY, "1800000000", "blend", hashlib.sha256(b"other").hexdigest())):
            self.assertNotEqual(changed, base)

    def test_headers_are_checked_before_the_body_is_read(self):
        good = ("blend", str(self.clock.now), "a" * 64, "10")
        for kind in service.KINDS:
            self.assertEqual(self.service.check_headers(kind, *good[1:]), 10)
        cases = [
            ("bad_request", ("dae",) + good[1:]), ("bad_request", (None,) + good[1:]),
            ("bad_request", ("blend", "", "a" * 64, "10")), ("bad_request", ("blend", "abc", "a" * 64, "10")),
            ("bad_request", ("blend", "1" * 13, "a" * 64, "10")), ("bad_request", ("blend", "-5", "a" * 64, "10")),
            ("unauthorised", ("blend", good[1], "A" * 64, "10")), ("unauthorised", ("blend", good[1], "a" * 63, "10")),
            ("unauthorised", ("blend", good[1], None, "10")),
            ("unauthorised", ("blend", str(self.clock.now - 121), "a" * 64, "10")),
            ("unauthorised", ("blend", str(self.clock.now + 121), "a" * 64, "10")),
        ]
        for length in (None, "0", "-1", "1e3", " 5"):
            cases.append(("bad_request", ("blend", good[1], "a" * 64, length)))
        for code, args in cases:
            with self.subTest(args=args):
                self.assertRefused(code, self.service.check_headers, *args)

    def test_input_cap_is_128_mib_by_default(self):
        cap = service.Settings.max_input_bytes
        self.assertEqual(cap, 128 * 1024 * 1024)
        self.assertEqual(self.service.check_headers("blend", str(self.clock.now), "a" * 64, str(cap)), cap)
        self.assertRefused("too_large", self.service.check_headers, "blend", str(self.clock.now), "a" * 64, str(cap + 1))

    def test_signature_must_match_and_cannot_be_replayed(self):
        stamp, digest = str(self.clock.now), "b" * 64
        good = service.signature(KEY, stamp, "obj", digest)
        self.assertRefused("unauthorised", self.service.verify, "obj", stamp, service.signature(b"z" * 32, stamp, "obj", digest), digest)
        self.service.verify("obj", stamp, good, digest)
        self.assertRefused("unauthorised", self.service.verify, "obj", stamp, good, digest)
        self.clock.now += 200  # past its expiry the record is dropped (the time check then refuses it anyway)
        self.service.verify("obj", stamp, good, digest)

    def test_one_runs_and_two_wait_then_busy(self):
        with contextlib.ExitStack() as stack:
            for _ in range(3):
                stack.enter_context(self.service.admitted())
            self.assertRefused("busy", self.service.admitted().__enter__)
        with self.service.admitted():
            pass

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
        self.assertEqual(answer["blender"], "5.2.5")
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


class _Runner:
    """Writes good outputs, or waits on an event first (the busy case)."""

    def __init__(self):
        self.release = threading.Event()
        self.release.set()
        self.entered = threading.Event()

    def run(self, kind, input_path, job):
        self.entered.set()
        self.release.wait(10)
        out = Path(job) / "out"
        out.mkdir()
        for name in service.VIEW_NAMES:
            (out / f"view-{name}.jpg").write_bytes(b"\xff\xd8\xff0")
        (out / "model.glb").write_bytes(b"glTF0")
        facts = dict(GOOD_FACTS, kind=kind)
        (out / "facts.json").write_text(json.dumps(facts), encoding="ascii")
        return service.Outcome(0, False, 0.1, 0.1, 1024)


@unittest.skipUnless(os.name == "posix", "The helper service runs only in its Linux container")
class HttpTests(unittest.TestCase):
    def start(self, **overrides):
        scratch = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(scratch, ignore_errors=True))
        self.runner = _Runner()
        server = service.http.server.ThreadingHTTPServer(("127.0.0.1", 0), service.Handler)
        server.daemon_threads = True
        server.service = service.HelperService(settings(scratch, **overrides), runner=self.runner)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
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
        return {"X-Helper-Kind": kind, "X-Helper-Time": stamp, "Content-Length": str(len(data)),
                "X-Helper-Signature": client.sign(key, stamp, kind, hashlib.sha256(data).hexdigest())}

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
        self.assertEqual(os.listdir(self.scratch), [])  # every job folder removed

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
        self.assertEqual(self.raw("GET", "/healthz"), (200, {"ok": True, "blender": "5.2.5"}))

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


if __name__ == "__main__":
    unittest.main()
