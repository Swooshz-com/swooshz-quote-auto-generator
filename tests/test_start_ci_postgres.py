"""CI's test database starts from the first registry that serves the pinned image, or the job fails.

A stand-in for the docker program runs as a real process: it holds one image per registry, refuses,
hangs or holds another image as told, and writes down every command it gets.
"""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import start_ci_postgres as starter  # noqa: E402

DIGEST = starter.pinned_digest(starter.PIN.read_text(encoding="utf-8"))
SETTINGS = {"SQAG_TEST_POSTGRES_USER": "cloud_admin", "SQAG_TEST_POSTGRES_DB": "postgres", "SQAG_TEST_POSTGRES_PORT": "5432"}
STAND_IN = """
    import json, sys, time
    from pathlib import Path
    folder = Path(sys.argv[1])
    args = sys.argv[2:]
    calls = folder / "calls.json"
    made = json.loads(calls.read_text()) if calls.exists() else []
    calls.write_text(json.dumps(made + [args]))
    plan = json.loads((folder / "plan.json").read_text())
    def refuse(text):
        sys.stderr.write("some earlier line\\n" + text + "\\n")
        sys.exit(1)
    if args[0] == "pull":
        name, _, digest = args[-1].partition("@")
        answer = plan["registries"][name.split("/")[0]]
        if answer == "hang":
            time.sleep(60)
        if answer == "refuse":
            refuse("Error response from daemon: toomanyrequests: Data limit exceeded")
        # A registry answers a request by digest only with exactly that image.
        if digest != (plan["digest"] if answer == "serve" else answer):
            refuse("Error response from daemon: manifest unknown")
    elif args[0] == "run":
        if ["pull", "--quiet", args[-1]] not in made:
            refuse("the image was not downloaded first")
        if plan.get("run") == "refuse":
            refuse("Error response from daemon: port is already allocated")
    elif args[0] == "exec":
        if sum(call[0] == "exec" for call in made) < plan.get("answers_after", 0):
            refuse("no response")
    elif args[0] == "logs":
        sys.stderr.write("FATAL: the database's own last words\\n")
    else:
        refuse("the stand-in does not know " + args[0])
"""


class StartTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / "docker.py").write_text(textwrap.dedent(STAND_IN), encoding="utf-8")

    def start(self, answers, settings=SETTINGS, pull_seconds=20.0, ready_seconds=20.0, **plan):
        """Run the step; answers are what Amazon, Google and Docker Hub do. Returns exit code, output and commands."""
        hosts = ("public.ecr.aws", "mirror.gcr.io", "docker.io")
        (self.folder / "plan.json").write_text(json.dumps(
            {"digest": DIGEST, "registries": dict(zip(hosts, answers, strict=True)), **plan}), encoding="utf-8")
        (self.folder / "calls.json").unlink(missing_ok=True)
        docker = starter.Docker((sys.executable, str(self.folder / "docker.py"), str(self.folder)))
        out = io.StringIO()
        environment = {key: value for key, value in os.environ.items() if key not in SETTINGS}
        with mock.patch.dict(os.environ, {**environment, **settings}, clear=True), redirect_stdout(out):
            code = starter.main(docker, pull_seconds=pull_seconds, ready_seconds=ready_seconds, pause=0.01)
        calls = self.folder / "calls.json"
        return code, out.getvalue(), json.loads(calls.read_text()) if calls.exists() else []

    def pulled(self, calls):
        return [call[-1].split("/")[0] for call in calls if call[0] == "pull"]

    def test_the_first_registry_that_serves_the_pinned_image_is_used(self):
        code, out, calls = self.start(("serve", "serve", "serve"))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.pulled(calls), ["public.ecr.aws"])
        self.assertEqual([call[0] for call in calls], ["pull", "run", "exec"])
        self.assertEqual(calls[1], [
            "run", "--detach", "--name", "sqag-ci-postgres", "--env", "POSTGRES_USER=cloud_admin", "--env", "POSTGRES_DB=postgres",
            "--env", "POSTGRES_HOST_AUTH_METHOD=trust", "--publish", "5432:5432", f"public.ecr.aws/docker/library/postgres@{DIGEST}"])

    def test_a_refusal_a_hang_or_another_image_moves_on_to_the_next_registry(self):
        other = "sha256:" + "0" * 64
        for answers, tried, reason in (
                (("refuse", "serve", "serve"), ["public.ecr.aws", "mirror.gcr.io"], "toomanyrequests: Data limit exceeded"),
                (("refuse", "refuse", "serve"), ["public.ecr.aws", "mirror.gcr.io", "docker.io"], "toomanyrequests"),
                ((other, "serve", "serve"), ["public.ecr.aws", "mirror.gcr.io"], "manifest unknown"),
                (("hang", "serve", "serve"), ["public.ecr.aws", "mirror.gcr.io"], "no answer in 8 s")):
            with self.subTest(answers=answers):
                code, out, calls = self.start(answers, pull_seconds=8.0 if "hang" in answers else 20.0)
                self.assertEqual(code, 0, out)
                self.assertEqual(self.pulled(calls), tried)
                self.assertIn("public.ecr.aws/docker/library/postgres did not serve it: ", out)
                self.assertIn(reason, out)
                self.assertTrue(next(call for call in calls if call[0] == "run")[-1].startswith(tried[-1] + "/"))
                self.assertTrue(all(call[-1].endswith("@" + DIGEST) for call in calls if call[0] in ("pull", "run")))

    def test_no_registry_serving_the_image_fails_the_step_and_names_each(self):
        code, out, calls = self.start(("refuse", "sha256:" + "0" * 64, "refuse"))
        self.assertEqual(code, 1)
        self.assertEqual(self.pulled(calls), ["public.ecr.aws", "mirror.gcr.io", "docker.io"])
        self.assertFalse([call for call in calls if call[0] == "run"])
        last = out.strip().splitlines()[-1]
        self.assertTrue(last.startswith("::error::"), last)
        for host in ("public.ecr.aws", "mirror.gcr.io", "docker.io"):
            self.assertIn(host, last)

    def test_the_step_waits_until_the_database_answers(self):
        code, out, calls = self.start(("serve", "serve", "serve"), answers_after=3)
        self.assertEqual(code, 0, out)
        asked = [call for call in calls if call[0] == "exec"]
        self.assertEqual(len(asked), 4)
        # Over the network: while it sets itself up, the image answers on its local socket only.
        self.assertEqual(asked[0], ["exec", "sqag-ci-postgres", "pg_isready", "-h", "127.0.0.1", "-U", "cloud_admin", "-d", "postgres"])

    def test_a_database_that_does_not_start_or_answer_fails_the_step(self):
        code, out, _ = self.start(("serve", "serve", "serve"), run="refuse")
        self.assertEqual(code, 1)
        self.assertIn("port is already allocated", out)
        code, out, _ = self.start(("serve", "serve", "serve"), answers_after=10 ** 6, ready_seconds=0.5)
        self.assertEqual(code, 1)
        self.assertIn("did not answer", out)
        self.assertIn("the database's own last words", out)

    def test_a_missing_setting_or_docker_fails_the_step(self):
        for name in SETTINGS:
            with self.subTest(missing=name):
                code, out, calls = self.start(("serve", "serve", "serve"), settings={**SETTINGS, name: " "})
                self.assertEqual((code, calls), (1, []))
                self.assertIn(name, out)
        out = io.StringIO()
        with mock.patch.dict(os.environ, SETTINGS), redirect_stdout(out):
            code = starter.main(starter.Docker((str(self.folder / "no-such-program"),)))
        self.assertEqual(code, 1)
        self.assertIn("::error::", out.getvalue())


class PinTest(unittest.TestCase):
    def test_the_pin_is_one_literal_postgres_17_line_with_a_digest(self):
        self.assertRegex(DIGEST, r"\Asha256:[0-9a-f]{64}\Z")
        good = f"# a note\n\nFROM postgres:17@{DIGEST}\n"
        self.assertEqual(starter.pinned_digest(good), DIGEST)
        for text in ("", "FROM postgres:17\n", f"FROM postgres:18@{DIGEST}\n", f"FROM postgres@{DIGEST}\n", good + good,
                     f"FROM postgres:17@{DIGEST[:-1]}\n", f"FROM other/postgres:17@{DIGEST}\n", good + "RUN true\n"):
            with self.subTest(text=text), self.assertRaises(starter.StartError):
                starter.pinned_digest(text)

    def test_the_same_official_image_is_listed_in_several_registries(self):
        self.assertEqual(starter.SOURCES, ("public.ecr.aws/docker/library/postgres", "mirror.gcr.io/library/postgres",
                                           "docker.io/library/postgres"))

    def test_the_weekly_docker_update_check_watches_the_pin_and_stays_on_17(self):
        text = (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
        entry = next(part for part in re.split(r"(?m)^  - package-ecosystem: ", text) if part.startswith('"docker"'))
        folder = starter.PIN.parent.relative_to(ROOT).as_posix()
        self.assertIn(f'      - "/{folder}"\n', entry)
        self.assertIn('      - "/blender_helper"\n', entry)
        self.assertIn('      - dependency-name: "postgres"\n        update-types: ["version-update:semver-major"]\n', entry)


if __name__ == "__main__":
    unittest.main()
