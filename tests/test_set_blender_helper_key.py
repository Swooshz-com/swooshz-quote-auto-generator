"""scripts/set_blender_helper_key.py with a made-up server and a made-up Coolify that remember what they were given.

Offline. Ids, the token and the server's name are fakes. The key must reach the helper and the app and nothing else.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import live_rollback
from scripts import set_blender_helper_key as helper_key

IMAGE = "sha256:" + "a" * 64
APP_UUIDS = {"rehearsal": "fakeservice000001", "rehearsal-copy": "fakeservice000002", "live": "fakeapplication01"}
PATHS = {"rehearsal": "/services/fakeservice000001", "rehearsal-copy": "/services/fakeservice000002", "live": "/applications/fakeapplication01"}
NAMES = {"rehearsal": "quote-rehearsal", "rehearsal-copy": "quote-rehearsal-copy", "live": "quote-internal"}
TOKEN = "fake-coolify-token-planted"
ENV = {"COOLIFY_SWOOSHZ_API_URL": "https://coolify.example.com", "COOLIFY_SWOOSHZ_API_TOKEN": TOKEN}
OTHER_VALUE = "another-setting-value-planted"
URL, KEY = "SQAG_BLENDER_HELPER_URL", "SQAG_BLENDER_HELPER_SIGNING_KEY"


class MadeUpCoolify(live_rollback.Coolify):
    """The shared client with Coolify's answers in place of its network call; it keeps each app's settings."""

    settings: dict[str, dict[str, str]]
    names: dict[str, str]
    calls: list[tuple[str, str]]
    fail: tuple[str, int] | None = None
    drops: str | None = None
    cut_off = False

    def call(self, method, path, body=None):
        self.calls.append((method, path))
        if self.fail and self.fail[0] == method + " " + path.rsplit("/", 1)[-1]:
            raise live_rollback.CoolifyHttpError(method, self.fail[1])
        if self.cut_off and method == "PATCH":
            raise KeyboardInterrupt
        base = path.split("/envs")[0]
        if base not in self.names:
            raise live_rollback.CoolifyHttpError(method, 404)
        if path == base:
            return {"name": self.names[base]}
        if (method, path) == ("PATCH", base + "/envs/bulk"):
            for item in body["data"]:
                assert (item["is_literal"], item["is_buildtime"], item["is_runtime"]) == (True, False, True)
                if item["key"] != self.drops:
                    self.settings[base][item["key"]] = item["value"]
            return [{"key": item["key"], "value": item["value"]} for item in body["data"]]
        assert (method, path) == ("GET", base + "/envs")
        return [{"key": key, "value": value, "is_preview": False} for key, value in self.settings[base].items()] + [
            {"key": KEY, "value": "preview", "is_preview": True}]


class MadeUpServer:
    """The host script behind ssh: it keeps the key each helper was started with."""

    def __init__(self):
        self.keys: dict[str, str] = {}
        self.commands: list[list[str]] = []
        self.answer: dict = {}
        self.exit = 0
        self.raises: Exception | None = None

    def __call__(self, command, key):
        self.commands.append(command)
        if self.raises:
            raise self.raises
        words = command[-1].split()
        instance, image = words[words.index("--instance") + 1], words[words.index("--image") + 1]
        if self.exit == 0:
            self.keys[instance] = key
        said = {"schema": helper_key.HOST_SCHEMA, "result": "pass" if self.exit == 0 else "fail", "instance": instance, "image": image, **self.answer}
        errors = f"Warning: planted server words\nblender_helper_host: fault: no room {key}\n"
        return subprocess.CompletedProcess(command, self.exit, ("starting\n" + json.dumps(said) + "\n").encode(), errors.encode())


class SetKeyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.record = Path(folder.name) / "key.json"
        self.server = MadeUpServer()
        self.coolify = type("Coolify", (MadeUpCoolify,), {
            "settings": {path: {"OTHER": OTHER_VALUE} for path in PATHS.values()},
            "names": {PATHS[app]: NAMES[app] for app in PATHS}, "calls": []})

    def run_it(self, app="rehearsal", uuid=None, *more, execute=True, image=IMAGE, folder="/root/sqag-helper-build-aaaaaaa", runner=None):
        out, err = io.StringIO(), io.StringIO()
        arguments = ["--app", app, "--app-uuid", uuid or APP_UUIDS[app], "--image", image, "--host-folder", folder,
                     "--ssh-host", "server.example.com", "--result", str(self.record), *more]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = helper_key.main(arguments + ["--execute"] * execute, ENV, self.coolify, runner or self.server)
        text = self.record.read_text(encoding="utf-8") if execute else "null"
        keys = {*self.server.keys.values(), *(kept[KEY] for kept in self.coolify.settings.values() if KEY in kept)}
        for shown in (out.getvalue(), err.getvalue(), text, json.dumps(self.server.commands)):
            for secret in (*keys, TOKEN, OTHER_VALUE):
                self.assertNotIn(secret, shown)
        self.said = out.getvalue() + err.getvalue()
        return code, json.loads(text)

    def assert_both_sides_agree(self, app):
        kept = self.coolify.settings[PATHS[app]]
        self.assertEqual((kept[URL], kept[KEY]), ("http://blender-helper:8080", self.server.keys[app]))
        self.assertRegex(kept[KEY], r"^[A-Za-z0-9_-]{64}$")

    def test_each_app_and_its_helper_get_one_new_key_and_no_other_app_is_touched(self):
        for app in PATHS:
            with self.subTest(app):
                code, record = self.run_it(app)
                self.assertEqual((code, record["status"], record["app_name"]), (0, "pass", NAMES[app]), self.said)
                self.assertEqual(record["steps"], [helper_key.STARTED, helper_key.WRITTEN, helper_key.READ_BACK])
                self.assert_both_sides_agree(app)
        self.assertEqual(len(set(self.server.keys.values())), 3)
        before = dict(self.server.keys)
        self.run_it("rehearsal")
        self.assertNotEqual(self.server.keys["rehearsal"], before["rehearsal"])
        self.assertEqual({**self.server.keys, "rehearsal": ""}, {**before, "rehearsal": ""})
        self.assertEqual(self.server.commands[0], ["ssh", "-o", "BatchMode=yes", "server.example.com",
                         f"bash /root/sqag-helper-build-aaaaaaa/scripts/blender_helper_host.sh start --instance rehearsal --image {IMAGE}"])

    def test_no_app_takes_another_ones_uuid(self):
        for app in PATHS:
            for other in PATHS:
                if other != app:
                    with self.subTest(app=app, uuid_of=other):
                        code, record = self.run_it(app, APP_UUIDS[other])
                        self.assertEqual((code, record["status"], record["steps"]), (2, "refused", []))
        self.assertEqual((self.server.commands, {method for method, _ in self.coolify.calls}), ([], {"GET"}))

    def test_live_is_only_the_application_with_lives_name(self):
        self.coolify.names[PATHS["live"]] = "another-app"
        code, record = self.run_it("live")
        self.assertEqual((code, record["reason"], self.server.commands), (2, "the Coolify application is not quote-internal", []))

    def test_a_run_stopped_at_any_step_is_put_right_by_the_same_command(self):
        self.assertEqual(self.run_it()[0], 0)
        old = self.server.keys["rehearsal"]

        def server_time_out():
            self.server.raises = subprocess.TimeoutExpired(["ssh"], 300)

        def server_fault():
            self.server.exit = 1

        def another_image():
            self.server.answer = {"image": "sha256:" + "b" * 64}

        def no_write():
            self.coolify.fail = ("PATCH bulk", 500)

        def no_read_back():
            self.coolify.fail = ("GET envs", 503)

        def lost_answer():
            self.coolify.settings[PATHS["rehearsal"]].pop(KEY)
            self.coolify.drops = KEY

        for stop, steps, under_way, words in (
                (server_time_out, [], helper_key.STARTED, "did not answer in time"),
                (server_fault, [], helper_key.STARTED, "did not start as it should (ssh exit 1)"),
                (another_image, [], helper_key.STARTED, "did not start as it should"),
                (no_write, [helper_key.STARTED], helper_key.WRITTEN, "500"),
                (no_read_back, [helper_key.STARTED, helper_key.WRITTEN], helper_key.READ_BACK, "503"),
                (lost_answer, [helper_key.STARTED, helper_key.WRITTEN], helper_key.READ_BACK, f"does not list {KEY}")):
            with self.subTest(stop.__name__):
                stop()
                code, record = self.run_it()
                self.assertEqual((code, record["status"], record["steps"], record["under_way"]), (1, "stopped", steps, under_way))
                self.assertIn(words, record["reason"])
                self.assertIn("Run the same command again", self.said)
                self.assertNotIn("planted", self.said)
                self.server.raises, self.server.exit, self.server.answer = None, 0, {}
                self.coolify.fail = self.coolify.drops = None
                self.assertEqual(self.run_it()[0], 0)
                self.assert_both_sides_agree("rehearsal")
                self.assertNotEqual(self.server.keys["rehearsal"], old)

    def test_a_run_that_is_cut_off_does_not_say_that_nothing_changed(self):
        # Ctrl-C, or the end of the program: the record is what the step before it wrote.
        for step, stop in ((helper_key.STARTED, lambda: setattr(self.server, "raises", KeyboardInterrupt())),
                           (helper_key.WRITTEN, lambda: setattr(self.coolify, "cut_off", True))):
            with self.subTest(step):
                stop()
                with self.assertRaises(KeyboardInterrupt):
                    self.run_it()
                record = json.loads(self.record.read_text(encoding="utf-8"))
                self.assertEqual((record["status"], record["under_way"]), ("running", step))
                self.server.raises, self.coolify.cut_off = None, False
                self.assertEqual(self.run_it()[1]["status"], "pass")
                self.assert_both_sides_agree("rehearsal")

    def test_the_servers_own_fault_is_shown_without_the_key(self):
        self.server.exit = 1  # the made-up server repeats the key it was given in its fault line
        with mock.patch.object(helper_key.secrets, "token_urlsafe", return_value="planted-key-" + "k" * 52):
            self.run_it()
        self.assertIn("blender_helper_host: fault: no room [key]", self.said)
        # The same command would only end there again, until that fault is put right.
        self.assertIn("If a line above names a fault, put that right first. Run the same command again", self.said)
        self.assertNotIn("planted-key", self.said)

    def test_the_plan_and_a_wrong_input_call_nothing(self):
        code, _ = self.run_it(execute=False)
        self.assertEqual((code, self.record.exists()), (0, False))
        self.assertIn("PLAN nothing was called", self.said)
        for label, given in (("uuid", {"uuid": "../services/x"}), ("tag for an image", {"image": "sqag-blender-helper:latest"}),
                             ("folder", {"folder": "/root/x;reboot"}), ("folder up", {"folder": "/root/../etc"}), ("short folder", {"folder": "x"})):
            with self.subTest(label):
                code, record = self.run_it(**given)
                self.assertEqual((code, record["status"]), (2, "refused"))
        self.assertEqual((self.coolify.calls, self.server.commands), ([], []))

    def test_no_coolify_sign_in_is_refused_before_the_server(self):
        with mock.patch.dict(ENV, {"COOLIFY_SWOOSHZ_API_TOKEN": ""}):
            with contextlib.redirect_stderr(io.StringIO()):
                code = helper_key.main(["--app", "live", "--app-uuid", APP_UUIDS["live"], "--image", IMAGE, "--host-folder", "/root/x",
                                        "--result", str(self.record), "--execute"], ENV, live_rollback.Coolify, self.server)
        self.assertEqual((code, self.server.commands), (2, []))

    @unittest.skipUnless(os.name == "posix", "a stand-in ssh program needs a shell script on PATH")
    def test_the_real_call_gives_ssh_the_key_on_its_input_only(self):
        tools = self.record.parent / "bin"
        tools.mkdir()
        ssh = tools / "ssh"
        said = json.dumps({"schema": helper_key.HOST_SCHEMA, "result": "pass", "instance": "rehearsal", "image": IMAGE})
        ssh.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{tools}/argv'\nenv > '{tools}/env'\ncat > '{tools}/stdin'\necho '{said}'\n", encoding="utf-8")
        ssh.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{tools}:{os.environ['PATH']}"}):
            code, _ = self.run_it(runner=helper_key.run_ssh)
        key = self.coolify.settings[PATHS["rehearsal"]][KEY]
        self.assertEqual((code, (tools / "stdin").read_text(encoding="ascii")), (0, key + "\n"))
        self.assertNotIn(key, (tools / "argv").read_text(encoding="utf-8") + (tools / "env").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
