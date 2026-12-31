"""Automatic rollback when the live-data walk (Pass B) fails: scripts/live_rollback.py.

Offline: git and Coolify are fakes that record every call, so the tests prove
the decision, the refusals before any effect and the order of the effects.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import scripts.live_rollback as rollback  # noqa: E402

CANDIDATE = "sha256:" + "c" * 64
PREVIOUS = "sha256:" + "p" * 0 + "a" * 64
CANDIDATE_SRC = "1" * 40
PREVIOUS_SRC = "2" * 40
COMPOSE = (
    f"# Application image source: {CANDIDATE_SRC}\n"
    "# Coolify supplies the runtime environment file and proxy routing.\n"
    "services:\n  quote-internal:\n"
    f'    image: "{CANDIDATE}"\n'
    "    pull_policy: never\n"
)
# The same once live has a Blender helper (runbook, step 8.3): the app names the helper's network.
HELPER_NETWORK = ('    networks:\n      blender-helper:\n        ipv4_address: "10.213.47.19"\n'
                  'networks:\n  blender-helper:\n    external: true\n    name: "sqag-blender-helper-live"\n')
APP_UUID = "abc123def456"
LIVE_URL = "https://quote-internal.example.test"
SWITCHED_AT = "2026-11-21T03:00:00Z"
WALK_FACTS = {"walked_origin_sha256": hashlib.sha256(LIVE_URL.encode("utf-8")).hexdigest(),
              "started_at": "2026-11-21T03:05:00.000Z", "downloaded_files": False, "compared_with_pass_a": True}
PASSING_STEPS = ["sign in", "quote list loads", "quote list matches the dashboard", "walk targets",
                 "quote 1 reopens read-only", "served app.js", "no write attempted"]


class FakeGit:
    def __init__(self, calls: list, branch: str = "deployment/internal", clean: bool = True, fail: str = "", pages=("app.js",)) -> None:
        self.calls, self._branch, self._clean, self.fail, self.pages = calls, branch, clean, fail, pages

    def branch(self) -> str:
        return self._branch

    def clean(self) -> bool:
        return self._clean

    def changed_page_files(self, candidate: str, previous: str) -> dict[str, tuple[str, str]]:
        return {name: (candidate, previous) for name in self.pages}

    def commit_all(self, message: str) -> str:
        self.calls.append(("commit", message))
        return "f" * 40

    def push(self) -> None:
        if self.fail == "push":
            raise RuntimeError("git push failed (exit 1)")
        self.calls.append(("push",))


class FakeCoolify:
    def __init__(self, calls: list, name: str = "quote-internal", statuses=("in_progress", "finished")) -> None:
        self.calls, self.name, self.statuses = calls, name, list(statuses)
        self.held = "d" * 40

    def app_name(self, uuid: str) -> str:
        self.calls.append(("app_name", uuid))
        return self.name

    def held_commit(self, uuid: str) -> str:
        self.calls.append(("held_commit", uuid))
        return self.held

    def hold_commit(self, uuid: str, commit: str) -> None:
        self.calls.append(("hold_commit", uuid, commit))
        self.held = commit

    def deploy(self, uuid: str) -> str:
        self.calls.append(("deploy", uuid))
        return "dep123"

    def deployment_status(self, deployment: str) -> str:
        self.calls.append(("status", deployment))
        return self.statuses.pop(0) if self.statuses else "in_progress"


class FakeLive:
    def __init__(self, calls: list, new: tuple[str, ...] = ()) -> None:
        self.calls, self.new = calls, new

    def page_file(self, name: str) -> str:
        self.calls.append(("live", name))
        return CANDIDATE_SRC if name in self.new else PREVIOUS_SRC


class LiveRollbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.checkout = self.base / "deploy-checkout"
        (self.checkout / "deploy" / "internal").mkdir(parents=True)
        self.compose = self.checkout / "deploy" / "internal" / "compose.yaml"
        self.compose.write_text(COMPOSE, encoding="utf-8")
        self.result = self.base / "live-walk.json"
        self.record = self.base / "rollback.json"
        self.calls: list = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def walk(self, result: str = "pass", steps=PASSING_STEPS, failed: str = "", **extra) -> None:
        body = {"schema": "sqag-rehearsal-check/v1", "profile": "live-readonly", "result": result,
                "steps": [{"name": name, "status": "fail" if name == failed else "pass"} for name in steps], **WALK_FACTS, **extra}
        self.result.write_text(json.dumps(body), encoding="utf-8")

    def go(self, *extra: str, git=None, coolify=None, live=None, **overrides: str) -> tuple[int, dict]:
        values = {"--candidate-image": CANDIDATE, "--candidate-source": CANDIDATE_SRC, "--previous-image": PREVIOUS,
                  "--previous-source": PREVIOUS_SRC, "--live-app-uuid": "abc123def456",
                  "--live-url": LIVE_URL, "--switched-at": SWITCHED_AT, **overrides}
        argv = ["--pass-b-result", str(self.result), "--deploy-checkout", str(self.checkout), "--record", str(self.record)]
        for key, value in values.items():
            argv += [key, value]
        git = git or FakeGit(self.calls)
        coolify = coolify or FakeCoolify(self.calls)
        return rollback.run(argv + list(extra), {}, git_factory=lambda _: git, coolify_factory=lambda _: coolify,
                            live_factory=lambda _: live or FakeLive(self.calls),
                            sleep=lambda _: None, clock=iter(range(0, 10**6, 5)).__next__)

    def test_a_full_passing_walk_keeps_the_candidate_and_does_nothing(self) -> None:
        self.walk()
        code, record = self.go("--execute")
        self.assertEqual((code, record["decision"], record["status"], record["not_done"]), (0, "keep", "not_needed", []))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.compose.read_text(encoding="utf-8"), COMPOSE)

    def test_anything_short_of_a_full_pass_rolls_back(self) -> None:
        cases = {
            "walk failed": lambda: self.walk(result="fail"),
            "missing result": lambda: self.result.unlink(missing_ok=True),
            "unreadable result": lambda: self.result.write_text("{", encoding="utf-8"),
            "other profile": lambda: self.walk(profile="seed"),
            "walk not run (no manifest)": lambda: self.walk(steps=["sign in", "quote list loads", "served app.js", "no write attempted"]),
            "write refused": lambda: self.walk(failed="no write attempted"),
            "no quote reopened": lambda: self.walk(steps=[s for s in PASSING_STEPS if not s.startswith("quote 1")]),
            "walked another host (the copy)": lambda: self.walk(walked_origin_sha256=hashlib.sha256(b"https://quote-rehearsal-copy.example.test").hexdigest()),
            "walked before the switch (an old result)": lambda: self.walk(started_at="2026-11-21T02:59:59.000Z"),
            "no start time": lambda: self.walk(started_at=None),
            "Pass A result (downloaded files)": lambda: self.walk(downloaded_files=True, compared_with_pass_a=False),
            "not compared with Pass A": lambda: self.walk(compared_with_pass_a=False),
        }
        for label, prepare in cases.items():
            with self.subTest(label):
                self.calls.clear()
                self.compose.write_text(COMPOSE, encoding="utf-8")
                prepare()
                code, record = self.go()
                self.assertEqual((code, record["decision"], record["status"]), (3, "rollback", "planned"), label)
                self.assertEqual(self.calls, [], "a plan without --execute has no effect")

    def test_live_url_and_switch_time_must_be_well_formed(self) -> None:
        self.walk()
        self.assertEqual(self.go("--execute")[0], 0)
        # The same origin written with a trailing slash or default port is still live's.
        self.assertEqual(self.go("--execute", **{"--live-url": "https://QUOTE-INTERNAL.example.test:443/"})[0], 0)
        for overrides in ({"--live-url": "http://quote-internal.example.test"}, {"--live-url": "https://quote-internal.example.test/app"},
                          {"--switched-at": "yesterday"}, {"--switched-at": "2026-11-21T03:00:00"}):
            with self.subTest(overrides):
                self.calls.clear()
                code, record = self.go("--execute", **overrides)
                self.assertEqual((code, record["status"]), (2, "refused"))
                self.assertEqual(self.calls, [])

    def test_rollback_pins_the_previous_image_then_pushes_then_deploys(self) -> None:
        self.walk(result="fail")
        code, record = self.go("--execute")
        self.assertEqual((code, record["status"]), (10, "rolled_back"), record)
        self.assertEqual([call[0] for call in self.calls], ["app_name", "held_commit", "commit", "push", "hold_commit", "held_commit", "deploy", "status", "status", "live"])
        text = self.compose.read_text(encoding="utf-8")
        self.assertEqual(text, COMPOSE.replace(CANDIDATE_SRC, PREVIOUS_SRC).replace(CANDIDATE, PREVIOUS))
        self.assertIn(PREVIOUS_SRC[:7], self.calls[2][1])
        self.assertEqual(self.calls[4][2], "f" * 40)
        saved = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "rolled_back")
        self.assertNotIn("http", self.record.read_text(encoding="utf-8"))

    def test_a_rollback_leaves_the_network_of_the_blender_helper_as_it_is(self) -> None:
        # The helper, its network and the two settings stay for the way forward; the version before starts beside them.
        self.compose.write_text(COMPOSE + HELPER_NETWORK, encoding="utf-8")
        self.walk(result="fail")
        code, record = self.go("--execute")
        self.assertEqual((code, record["status"]), (10, "rolled_back"), record)
        text = self.compose.read_text(encoding="utf-8")
        self.assertEqual(text, COMPOSE.replace(CANDIDATE_SRC, PREVIOUS_SRC).replace(CANDIDATE, PREVIOUS) + HELPER_NETWORK)

    def test_refusals_happen_before_any_effect(self) -> None:
        self.walk(result="fail")
        cases = [
            ("wrong branch", {"git": FakeGit(self.calls, branch="main")}, {}),
            ("dirty checkout", {"git": FakeGit(self.calls, clean=False)}, {}),
            ("not live's app", {"coolify": FakeCoolify(self.calls, name="quote-rehearsal")}, {}),
            ("same image", {}, {"--previous-image": CANDIDATE}),
            ("short commit", {}, {"--previous-source": "2222222"}),
            ("bad image id", {}, {"--previous-image": "latest"}),
            ("bad uuid", {}, {"--live-app-uuid": "../x"}),
        ]
        for label, fakes, overrides in cases:
            with self.subTest(label):
                self.calls.clear()
                code, record = self.go("--execute", **fakes, **overrides)
                self.assertEqual((code, record["status"]), (2, "refused"), label)
                self.assertEqual([c for c in self.calls if c[0] != "app_name"], [], label)
                self.assertEqual(self.compose.read_text(encoding="utf-8"), COMPOSE, label)

    def test_nothing_begins_without_a_place_for_the_record(self) -> None:
        self.walk(result="fail")
        self.record = self.base / "no-such-folder" / "rollback.json"
        with self.assertRaises(FileNotFoundError):
            self.go("--execute")
        self.assertEqual([call[0] for call in self.calls], ["app_name", "held_commit"])
        self.assertEqual(self.compose.read_text(encoding="utf-8"), COMPOSE)

    def test_a_checkout_not_pinned_to_the_candidate_is_refused(self) -> None:
        self.walk(result="fail")
        self.compose.write_text(COMPOSE.replace(CANDIDATE, "sha256:" + "e" * 64), encoding="utf-8")
        code, record = self.go("--execute")
        self.assertEqual((code, record["status"]), (2, "refused"))
        self.assertIn("not pinned to the candidate", record["error"])
        self.assertEqual(self.calls, [])

    def test_one_page_file_of_the_previous_version_is_not_enough(self) -> None:
        self.walk(result="fail")
        pages = ("app.js", "styles.css")
        self.assertEqual(self.go("--execute", git=FakeGit(self.calls, pages=pages))[0], 10)
        for new in pages:
            with self.subTest(still_new=new):
                self.compose.write_text(COMPOSE, encoding="utf-8")
                self.record.unlink()
                code, record = self.go("--execute", git=FakeGit(self.calls, pages=pages), live=FakeLive(self.calls, new=(new,)))
                self.assertEqual((code, record["status"]), (1, "failed"))
                self.assertIn("neither version", record["error"])

    def test_a_record_that_cannot_be_written_for_a_moment_does_not_stop_the_rollback(self) -> None:
        self.walk(result="fail")
        write, writes = rollback.LiveRollback.save, []

        def locked_for_a_moment(run) -> None:
            writes.append(run.record["under_way"])
            if run.record["under_way"] in ("pin pushed", "deploy started"):
                raise PermissionError("the record is open in another program")
            write(run)

        with mock.patch.object(rollback.LiveRollback, "save", locked_for_a_moment):
            code, record = self.go("--execute")
        self.assertEqual((code, record["status"]), (10, "rolled_back"))
        self.assertTrue({"pin pushed", "deploy started"} <= set(writes))
        self.assertEqual(json.loads(self.record.read_text(encoding="utf-8")), record)

    def test_only_the_type_of_an_unexpected_error_is_kept(self) -> None:
        self.walk(result="fail")
        coolify = FakeCoolify(self.calls)
        coolify.deploy = mock.Mock(side_effect=ValueError("a private text at https://coolify.example.test"))
        code, record = self.go("--execute", coolify=coolify)
        self.assertEqual((code, record["error"]), (1, "ValueError"))
        self.assertNotIn("private", self.record.read_text(encoding="utf-8"))

    def test_a_file_that_is_no_record_of_this_script_is_never_written_over(self) -> None:
        self.walk(result="fail")
        own = {"schema": "sqag-live-rollback/v1", "status": "failed", "steps": [], "under_way": None, "not_done": []}
        for label, text in {
            "empty, as after a cut-off write": "", "broken": "{", "a list": "[]", "another schema": json.dumps({**own, "schema": "other/v1"}),
            "no schema": "{}", "a status it never writes": json.dumps({**own, "status": "done"}),
            "steps it cannot read": json.dumps({**own, "steps": ["pin pushed"]}), "no steps": json.dumps({**own, "steps": None}),
            "an effect it does not know": json.dumps({**own, "under_way": "something else"}),
            "an effect left that it does not know": json.dumps({**own, "not_done": ["something else"]}),
            "nothing on what is left": json.dumps({**own, "not_done": None}),
            "from before under_way": json.dumps({key: value for key, value in own.items() if key != "under_way"}),
        }.items():
            for extra in ((), ("--execute",)):
                with self.subTest(label, extra=extra):
                    self.record.write_text(text, encoding="utf-8")
                    code, said = self.go(*extra)
                    self.assertEqual((code, said["status"], self.calls), (2, "refused", []))
                    self.assertIn("not a record this script can read", said["error"])
                    self.assertIn("ask live", said["next"])
                    self.assertEqual(self.record.read_text(encoding="utf-8"), text)
        self.record.write_bytes(b"\xff\xfe not text")
        self.assertEqual(self.go("--execute")[0], 2)
        self.record.unlink()
        self.record.mkdir()
        self.assertEqual((self.go("--execute")[0], self.calls), (2, []))

    def test_a_stop_between_two_steps_is_kept_too_and_names_the_next_one(self) -> None:
        self.walk(result="fail")
        text = json.dumps({"schema": "sqag-live-rollback/v1", "status": "failed", "under_way": None,
                           "steps": [{"name": "pin commit", "status": "pass"}], "not_done": list(rollback.EFFECTS[1:])})
        self.record.write_text(text, encoding="utf-8")
        code, said = self.go("--execute")
        self.assertEqual((code, said["status"], self.calls), (2, "refused", []))
        self.assertIn("beginning with 'pin pushed'", said["next"])
        self.assertEqual(self.record.read_text(encoding="utf-8"), text)

    def test_a_record_of_a_run_that_began_nothing_is_written_over_as_before(self) -> None:
        self.walk(result="fail")
        self.assertEqual(self.go()[0], 3)
        self.assertEqual(self.go("--execute", git=FakeGit(self.calls, clean=False))[0], 2)
        unreachable = FakeCoolify(self.calls)
        unreachable.app_name = mock.Mock(side_effect=rollback.CoolifyHttpError("GET", 503))
        code, record = self.go("--execute", coolify=unreachable)
        self.assertEqual((code, record["under_way"], record["not_done"]), (1, None, list(rollback.EFFECTS)))
        self.assertIn("This run changed nothing", record["next"])
        self.walk()
        self.assertEqual(self.go("--execute")[0], 0)
        self.walk(result="fail")
        self.assertEqual(self.go("--execute")[0], 10)

    def test_the_record_of_a_finished_rollback_is_kept_and_the_message_says_what_it_holds(self) -> None:
        self.walk(result="fail")
        self.assertEqual(self.go("--execute")[0], 10)
        kept = self.record.read_bytes()
        self.calls.clear()
        for passed, extra in ((False, ("--execute",)), (False, ()), (True, ("--execute",))):
            with self.subTest(passed=passed, extra=extra):
                self.walk(result="pass" if passed else "fail")
                code, said = self.go(*extra)
                self.assertEqual((code, said["status"], self.calls), (2, "refused", []))
                self.assertIn(f"a finished rollback, from {CANDIDATE} to {PREVIOUS}", said["error"])
                self.assertIn("another --record file", said["next"])
                self.assertNotIn("by hand", said["next"])
                self.assertEqual(self.record.read_bytes(), kept)
        # A later rollback, of another release, has a record of its own.
        self.walk(result="fail")
        self.compose.write_text(COMPOSE, encoding="utf-8")
        finished, self.record = self.record, self.base / "later-rollback.json"
        self.assertEqual(self.go("--execute")[0], 10)
        self.assertEqual(finished.read_bytes(), kept)

    def test_a_finished_record_that_names_no_two_images_is_not_this_scripts_own(self) -> None:
        own = {"schema": "sqag-live-rollback/v1", "status": "rolled_back", "steps": [], "under_way": None, "not_done": [],
               "candidate_image": CANDIDATE, "previous_image": PREVIOUS}
        for change in ({"candidate_image": "a private text"}, {"previous_image": PREVIOUS + "\n"}, {"previous_image": None}):
            with self.subTest(change):
                self.record.write_text(json.dumps({**own, **change}), encoding="utf-8")
                code, said = self.go("--execute")
                self.assertEqual((code, self.calls), (2, []))
                self.assertIn("not a record this script can read", said["error"])
                self.assertNotIn("private", json.dumps(said))

    def test_a_record_another_start_left_since_the_first_look_stops_the_run_before_its_first_change(self) -> None:
        self.walk(result="fail")
        other = {"schema": "sqag-live-rollback/v1", "candidate_image": CANDIDATE, "previous_image": PREVIOUS, "steps": [],
                 "status": "running", "under_way": "pin commit", "not_done": list(rollback.EFFECTS[1:])}
        for label, record, says in (("begun", other, "may still be working"),
                                    ("finished", {**other, "status": "rolled_back", "under_way": None, "not_done": []}, "a finished rollback")):
            with self.subTest(label):
                self.calls.clear()
                self.record.unlink(missing_ok=True)
                text, coolify = json.dumps(record), FakeCoolify(self.calls)

                def held_commit(uuid: str) -> str:  # this run's last question before its first change
                    self.record.write_text(text, encoding="utf-8")
                    return "d" * 40

                coolify.held_commit = held_commit
                code, said = self.go("--execute", coolify=coolify)
                self.assertEqual((code, said["status"], [call[0] for call in self.calls]), (2, "refused", ["app_name"]))
                self.assertIn(says, said["error"] + said["next"])
                self.assertEqual(self.record.read_text(encoding="utf-8"), text)
                self.assertEqual(self.compose.read_text(encoding="utf-8"), COMPOSE)

    def test_a_failed_push_stops_before_deploy_and_a_failed_deploy_is_urgent(self) -> None:
        self.walk(result="fail")
        code, record = self.go("--execute", git=FakeGit(self.calls, fail="push"))
        self.assertEqual((code, record["status"]), (1, "failed"))
        self.assertNotIn("deploy", [call[0] for call in self.calls])
        self.compose.write_text(COMPOSE, encoding="utf-8")
        self.calls.clear()
        self.record.unlink()
        code, record = self.go("--execute", coolify=FakeCoolify(self.calls, statuses=("in_progress", "failed")))
        self.assertEqual((code, record["status"]), (1, "failed"))
        self.assertIn("ended: failed", record["error"])

    def test_a_deployment_that_ended_any_other_way_stops_the_wait_at_once(self) -> None:
        self.walk(result="fail")
        for status, shown in (("skipped", "skipped"), ("cancelled-by-user", "cancelled-by-user"), ("superseded", "superseded"),
                              ("", "an unknown status"), ("see https://coolify.example.test", "an unknown status")):
            with self.subTest(status):
                self.calls.clear()
                self.compose.write_text(COMPOSE, encoding="utf-8")
                self.record.unlink(missing_ok=True)
                code, record = self.go("--execute", coolify=FakeCoolify(self.calls, statuses=("queued", "in_progress", status)))
                self.assertEqual((code, record["status"]), (1, "failed"))
                self.assertEqual([call[0] for call in self.calls].count("status"), 3, "no more waiting after an end")
                self.assertNotIn("live", [call[0] for call in self.calls])
                self.assertEqual(record["error"], f"RuntimeError: the rollback deployment ended: {shown}")
                self.assertEqual((record["steps"][-1]["name"], record["under_way"], record["not_done"]),
                                 ("deploy started", "deploy finished", ["live answers with the previous version"]))
                self.assertIn("by hand at once", record["next"])
                self.assertIn("beginning with 'deploy finished'", record["next"])
                # The previous version stops at the 3D helper's network lines too, so a second deployment alone does not help.
                self.assertIn("take the 3D helper's network lines out first", record["next"])
                self.assertNotIn("http", self.record.read_text(encoding="utf-8"))

    def test_a_deploy_that_never_finishes_times_out(self) -> None:
        self.walk(result="fail")
        code, record = self.go("--execute", coolify=FakeCoolify(self.calls, statuses=()))
        self.assertEqual((code, record["status"]), (1, "failed"))
        self.assertIn("did not finish within 15 minutes", record["error"])

    def test_coolify_settings_come_from_the_environment_only(self) -> None:
        with self.assertRaises(rollback.Refusal):
            rollback.Coolify({})
        with self.assertRaises(rollback.Refusal):
            rollback.Coolify({"COOLIFY_SWOOSHZ_API_URL": "http://coolify.example.test", "COOLIFY_SWOOSHZ_API_TOKEN": "x"})
        client = rollback.Coolify({"COOLIFY_SWOOSHZ_API_URL": "https://coolify.example.test/", "COOLIFY_SWOOSHZ_API_TOKEN": "x"})
        self.assertEqual(client.base, "https://coolify.example.test/api/v1")


def git(where: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, encoding="utf-8", check=True, timeout=60)
    return done.stdout.strip()


class MadeUpHosts:
    """Coolify and live as one: a deploy builds the commit that Coolify holds, and live then serves the version pinned there.

    It stands in for the network only, below the script's own Coolify and live clients, so `running` is the truth a
    claim of "rolled back" is held against.
    """

    COOLIFY = "https://coolify.example.test"
    TOKEN = "made-up-token"

    def __init__(self, origin: Path, versions: dict[str, dict[str, bytes]], fixed: object) -> None:
        self.origin, self.versions, self.fixed = origin, versions, fixed
        self.running = CANDIDATE
        self.calls: list[tuple] = []
        self.patch_status = 200
        self.ignores_the_move = False  # answers 200 and keeps its commit
        self.keeps_running = False  # the deploy finishes and live stays as it was
        self.live_answer = None  # what live does instead of serving its files
        self.live_requests: list = []
        self.on_deploy = lambda: None

    def build_opener(self, *handlers) -> "MadeUpHosts":
        assert rollback._NoRedirect in handlers, "a redirect must never be followed"
        return self

    def open(self, request, timeout: float):
        url = urllib.parse.urlsplit(request.full_url)
        if f"{url.scheme}://{url.netloc}" == LIVE_URL:
            self.live_requests.append(request)
            return self.live(url.path)
        assert f"{url.scheme}://{url.netloc}" == self.COOLIFY and request.get_header("Authorization") == f"Bearer {self.TOKEN}"
        body = json.loads(request.data) if request.data else None
        self.calls.append((request.get_method(), url.path.removeprefix("/api/v1") + (f"?{url.query}" if url.query else ""), body))
        return self.answer(self.coolify(*self.calls[-1]))

    @staticmethod
    def answer(body: object):
        return contextlib.closing(io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")))

    @staticmethod
    def refusal(status: int) -> urllib.error.HTTPError:
        return urllib.error.HTTPError("https://secret-address.example.test", status, "a private reason", {}, io.BytesIO(b"a private body"))

    def coolify(self, method: str, path: str, body: object) -> object:
        if (method, path) == ("GET", f"/applications/{APP_UUID}"):
            return {"name": "quote-internal", **({} if self.fixed is None else {"git_commit_sha": self.fixed})}
        if (method, path) == ("PATCH", f"/applications/{APP_UUID}"):
            if self.patch_status != 200:
                raise self.refusal(self.patch_status)
            if not self.ignores_the_move:
                self.fixed = body["git_commit_sha"]
            return {"uuid": APP_UUID}
        if (method, path) == ("POST", f"/deploy?uuid={APP_UUID}"):
            self.on_deploy()
            commit = git(self.origin, "rev-parse", "deployment/internal") if self.fixed == "HEAD" else self.fixed
            pinned = git(self.origin, "show", f"{commit}:deploy/internal/compose.yaml")
            if not self.keeps_running:
                self.running = next(image for image in self.versions if image in pinned)
            return {"deployments": [{"deployment_uuid": "dep123"}]}
        if (method, path) == ("GET", "/deployments/dep123"):
            return {"status": "finished"}
        raise AssertionError(f"unexpected Coolify call {method} {path}")

    def live(self, path: str):
        if self.live_answer is not None:
            answer = self.live_answer()
            if isinstance(answer, BaseException):
                raise answer
            return self.answer(answer)
        name = path.removeprefix("/static/")
        assert name != path, "only what live serves without a sign-in"
        if name not in self.versions[self.running]:
            raise self.refusal(404)
        return self.answer(self.versions[self.running][name])


class RolledBackMeansLiveIsBackTests(unittest.TestCase):
    """The whole script with real git and its real clients; only the network is made up."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.made = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.made.cleanup)
        base = Path(cls.made.name)
        work = base / "work"
        (work / "webapp" / "static").mkdir(parents=True)
        git(work, "init", "-q", "--template=", "-b", "main")
        for key, value in {"user.name": "Test", "user.email": "test@example.test", "core.autocrlf": "false",
                           "commit.gpgsign": "false", "core.hooksPath": "no-hooks"}.items():
            git(work, "config", key, value)
        cls.commits, static = {}, work / "webapp" / "static"
        # The third version has the candidate's page files: only the server differs.
        cls.pages = {"previous": {"app.js": b"old();\n", "gone.js": b"old only\n", "same.css": b"same\n"},
                     "candidate": {"app.js": b"new();\n", "added.js": b"new only\n", "same.css": b"same\n"}}
        cls.pages["same pages"] = cls.pages["candidate"]
        for label, files in cls.pages.items():
            shutil.rmtree(static)
            static.mkdir()
            for name, body in files.items():
                (static / name).write_bytes(body)
            (work / "webapp" / "server.py").write_text(label, encoding="utf-8")
            git(work, "add", "-A")
            if label == "same pages":  # another mode is no difference in what live serves
                git(work, "update-index", "--chmod=+x", "webapp/static/app.js")
            git(work, "commit", "-q", "-m", label)
            cls.commits[label] = git(work, "rev-parse", "HEAD")
        git(work, "checkout", "-q", "--orphan", "deployment/internal")
        git(work, "rm", "-rfq", ".")
        (work / "deploy" / "internal").mkdir(parents=True)
        (work / "deploy" / "internal" / "compose.yaml").write_bytes(COMPOSE.replace(CANDIDATE_SRC, cls.commits["candidate"]).encode("utf-8"))
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "Pin the candidate")
        cls.candidate_pin = git(work, "rev-parse", "HEAD")
        git(base, "clone", "-q", "--template=", "--bare", "work", "origin.git")
        git(work, "remote", "add", "origin", "../origin.git")

    def setUp(self) -> None:
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("work", "origin.git"):
            shutil.copytree(Path(self.made.name) / name, self.base / name)
        self.checkout, self.origin, self.record = self.base / "work", self.base / "origin.git", self.base / "rollback.json"
        self.hosts = MadeUpHosts(self.origin, {CANDIDATE: self.pages["candidate"], PREVIOUS: self.pages["previous"]}, self.candidate_pin)

    def run_script(self, *extra: str, previous: str = "previous") -> tuple[int, dict]:
        argv = ["--pass-b-result", str(self.base / "no-result.json"), "--deploy-checkout", str(self.checkout), "--record", str(self.record),
                "--candidate-image", CANDIDATE, "--candidate-source", self.commits["candidate"], "--previous-image", PREVIOUS,
                "--previous-source", self.commits.get(previous, previous), "--live-app-uuid", APP_UUID, "--live-url", LIVE_URL,
                "--switched-at", SWITCHED_AT, *extra]
        env = {"COOLIFY_SWOOSHZ_API_URL": self.hosts.COOLIFY, "COOLIFY_SWOOSHZ_API_TOKEN": self.hosts.TOKEN}
        with mock.patch.object(rollback.urllib.request, "build_opener", self.hosts.build_opener):
            return rollback.run(argv, env, sleep=lambda _: None, clock=iter(range(0, 10**6, 5)).__next__)

    def go(self, *extra: str, previous: str = "previous") -> tuple[int, dict]:
        code, record = self.run_script(*extra, previous=previous)
        if code == 10 or record["status"] == "rolled_back":
            self.assertEqual(self.hosts.running, PREVIOUS, "the script says rolled back, but live runs the new version")
        text = self.record.read_text(encoding="utf-8")
        self.assertEqual(json.loads(text), record)
        for private in ("http", "example.test", self.hosts.TOKEN, "a private", APP_UUID, "old();", "new();"):
            self.assertNotIn(private, text)
        return code, record

    def asked(self) -> list[str]:
        return [method for method, _path, _body in self.hosts.calls if method != "GET"]

    def tip(self) -> str:
        return git(self.origin, "rev-parse", "deployment/internal")

    @staticmethod
    def effects(record: dict) -> list[str]:
        return [step["name"] for step in record["steps"] if step["name"] in rollback.EFFECTS]

    def assert_stopped(self, outcome: tuple[int, dict], done: list[str], under_way: str, not_done: list[str], error: str) -> None:
        code, record = outcome
        self.assertEqual((code, record["status"]), (1, "failed"))
        self.assertEqual(self.effects(record), done)
        self.assertEqual((record["under_way"], record["not_done"]), (under_way, not_done))
        self.assertIn(error, record["error"])
        self.assertIn(f"Do not run this again. Go back by hand at once: {rollback.BY_HAND}, beginning with '{under_way}'.", record["next"])
        self.assert_a_second_run_keeps(record)

    def assert_a_second_run_keeps(self, record: dict) -> None:
        """The same command again, with and without --execute: nothing asked, nothing written, the first run's next step."""
        kept, hosts, tip = self.record.read_bytes(), self.hosts, self.tip()
        for extra in ((), ("--execute",)):
            with mock.patch.object(hosts, "open", side_effect=AssertionError("nothing may be asked")):
                code, said = self.run_script(*extra)
            self.assertEqual((code, said["status"]), (2, "refused"))
            self.assertIn("an earlier run began this rollback and did not end as rolled back", said["error"])
            begin = record["under_way"]
            self.assertIn(f"Go back by hand at once: {rollback.BY_HAND}, beginning with '{begin}'.", said["next"])
            self.assertNotIn("changed nothing", said["next"])
            self.assertEqual("may still be working" in said["next"], record["status"] == "running")
            self.assertEqual((said["under_way"], said["not_done"]), (begin, record["not_done"]))
            self.assertEqual((self.record.read_bytes(), self.tip()), (kept, tip))

    def test_the_commit_coolify_holds_is_moved_to_the_rollback_before_the_deploy(self) -> None:
        code, record = self.go("--execute")
        self.assertEqual((code, record["status"], self.hosts.running), (10, "rolled_back", PREVIOUS), record)
        self.assertNotEqual(self.tip(), self.candidate_pin)
        app = f"/applications/{APP_UUID}"
        self.assertEqual([call for call in self.hosts.calls if call[1] == app][-2:],
                         [("PATCH", app, {"git_commit_sha": self.tip()}), ("GET", app, None)])
        self.assertEqual(self.asked(), ["PATCH", "POST"])
        self.assertEqual((record["under_way"], record["not_done"]), (None, []))
        self.assertNotIn("next", record)
        moved = next(step for step in record["steps"] if step["name"] == "Coolify's fixed commit moved")
        self.assertEqual((moved["was"], moved["now"]), (self.candidate_pin[:7], self.tip()[:7]))

    def test_without_a_fixed_commit_coolify_takes_the_branch_and_nothing_is_moved(self) -> None:
        self.hosts.fixed = "HEAD"
        code, record = self.go("--execute")
        self.assertEqual((code, record["status"], self.hosts.running), (10, "rolled_back", PREVIOUS), record)
        self.assertEqual((self.asked(), self.hosts.fixed), (["POST"], "HEAD"))
        self.assertIn(("Coolify's fixed commit moved", "not needed"), [(step["name"], step["status"]) for step in record["steps"]])

    def test_a_stop_at_the_very_first_step_counts_as_begun(self) -> None:
        lock = self.checkout / ".git" / "index.lock"
        lock.touch()  # another git at work there: the pin is written, and git takes no commit
        self.assert_stopped(self.go("--execute"), [], "pin commit", list(rollback.EFFECTS[1:]), "git add failed")
        self.assertEqual((self.asked(), self.tip(), self.hosts.running), ([], self.candidate_pin, CANDIDATE))
        self.assertIn(PREVIOUS, (self.checkout / rollback.COMPOSE).read_text(encoding="utf-8"), "the checkout was changed")

    def test_of_two_starts_at_one_moment_the_one_that_changed_nothing_leaves_the_others_record(self) -> None:
        """The second start looks at the file first; then the other one runs and stops, and only then does it go on."""
        self.hosts.patch_status = 422
        look, others = rollback.Git.branch, []

        def branch(of) -> str:
            if not others:
                others.append(None)
                others[0] = (*self.run_script("--execute"), self.record.read_bytes())
            return look(of)

        with mock.patch.object(rollback.Git, "branch", branch):
            code, said = self.run_script("--execute")
        first_code, first, kept = others[0]
        self.assertEqual((first_code, first["under_way"]), (1, "Coolify's fixed commit moved"))
        self.assertEqual((code, said["status"], said["next"]), (2, "refused", first["next"]))
        self.assertEqual(self.record.read_bytes(), kept)
        self.assertEqual(self.asked(), ["PATCH"])

    def test_no_deploy_when_coolify_refuses_the_move(self) -> None:
        later = ["deploy started", "deploy finished", "live answers with the previous version"]
        self.hosts.patch_status = 422
        self.assert_stopped(self.go("--execute"), ["pin commit", "pin pushed"], "Coolify's fixed commit moved", later, "PATCH returned HTTP 422")
        self.assertEqual((self.asked(), self.hosts.running), (["PATCH"], CANDIDATE))

    def test_no_deploy_when_coolify_says_yes_but_keeps_its_commit(self) -> None:
        self.hosts.ignores_the_move = True
        self.assert_stopped(self.go("--execute"), ["pin commit", "pin pushed"], "Coolify's fixed commit moved",
                            ["deploy started", "deploy finished", "live answers with the previous version"], "still holds another commit")
        self.assertEqual(self.asked(), ["PATCH"])

    def test_a_finished_deploy_is_no_rollback_until_live_answers_with_the_previous_version(self) -> None:
        self.hosts.keeps_running = True
        done = ["pin commit", "pin pushed", "Coolify's fixed commit moved", "deploy started", "deploy finished"]
        self.assert_stopped(self.go("--execute"), done, "live answers with the previous version", [], "live still answers with the new version")

    def test_live_that_is_down_or_shows_another_page_is_no_rollback(self) -> None:
        for label, answer, error in (("down", lambda: urllib.error.URLError("no route"), "live does not answer"),
                                     ("another page", lambda: b"<html>Under maintenance</html>", "neither version")):
            with self.subTest(label):
                self.setUp()
                self.hosts.live_answer = answer
                code, record = self.go("--execute")
                self.assertEqual((code, record["status"], record["under_way"]), (1, "failed", "live answers with the previous version"))
                self.assertIn(error, record["error"])

    def test_live_is_asked_past_any_cache(self) -> None:
        with (mock.patch.object(rollback.urllib.request, "build_opener", self.hosts.build_opener),
              mock.patch.object(rollback.time, "time_ns", side_effect=[1, 2])):
            for _ in range(2):
                rollback.LiveApp(LIVE_URL).page_file("app.js")
        first, second = self.hosts.live_requests
        self.assertNotEqual(first.full_url, second.full_url, "a cache answers the same address from its copy")
        self.assertEqual([request.get_header("Cache-control") for request in (first, second)], ["no-cache"] * 2)

    def test_the_record_of_a_killed_run_is_kept(self) -> None:
        def killed() -> None:
            raise SystemExit  # not caught: what is on the disk is what a killed script leaves

        self.hosts.on_deploy = killed
        with self.assertRaises(SystemExit):
            self.run_script("--execute")
        record = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual((record["status"], record["under_way"]), ("running", "deploy started"))
        self.assert_a_second_run_keeps(record)

    def test_only_a_whole_page_file_counts_as_an_answer_of_live(self) -> None:
        def ask() -> str | None:
            with mock.patch.object(rollback.urllib.request, "build_opener", self.hosts.build_opener):
                return rollback.LiveApp(LIVE_URL).page_file("app.js")

        self.assertEqual(ask(), git(self.origin, "rev-parse", f"{self.commits['candidate']}:webapp/static/app.js"))
        for answer in (self.hosts.refusal(502), self.hosts.refusal(302), self.hosts.refusal(404), TimeoutError(),
                       http.client.IncompleteRead(b"new")):
            with self.subTest(repr(answer)):
                self.hosts.live_answer = lambda answer=answer: answer
                self.assertIsNone(ask())

    def test_live_may_need_a_moment_after_the_deploy(self) -> None:
        answers = [urllib.error.URLError("starting"), self.hosts.refusal(503), b"new();\n"]

        def starting():
            answer = answers.pop(0)
            if not answers:
                self.hosts.live_answer = None
            return answer

        self.hosts.live_answer = starting
        self.assertEqual(self.go("--execute")[0], 10)

    def test_versions_with_the_same_page_files_are_never_claimed(self) -> None:
        self.hosts.versions[PREVIOUS] = self.pages["same pages"]
        code, record = self.go(previous="same pages")
        self.assertEqual((code, record["status"]), (3, "planned"))
        self.assertIn(("live's answer can tell the two versions apart", "no"), [(step["name"], step["status"]) for step in record["steps"]])
        code, record = self.go("--execute", previous="same pages")
        self.assertEqual((code, record["status"], self.hosts.running), (1, "failed", PREVIOUS))
        self.assertIn("same page files", record["error"])

    def test_refused_before_any_effect_when_the_outcome_could_not_be_known(self) -> None:
        for label, fixed, previous, error in (("Coolify names no commit", None, "previous", "which commit"),
                                              ("an empty commit", "", "previous", "which commit"),
                                              ("a version git does not have", self.candidate_pin, "3" * 40, "fetch")):
            with self.subTest(label):
                self.hosts.fixed = fixed
                code, record = self.go("--execute", previous=previous)
                self.assertEqual((code, record["status"], record["under_way"]), (2, "refused", None))
                self.assertIn(error, record["error"])
                self.assertEqual(record["not_done"], list(rollback.EFFECTS))
                self.assertIn("This run changed nothing and did not ask live", record["next"])
                self.assertEqual((self.asked(), self.tip(), git(self.checkout, "status", "--porcelain")), ([], self.candidate_pin, ""))

    def test_a_stop_by_hand_or_a_dead_script_still_leaves_what_was_done(self) -> None:
        on_disk = []

        def interrupted() -> None:
            on_disk.append(json.loads(self.record.read_text(encoding="utf-8")))
            raise KeyboardInterrupt

        self.hosts.on_deploy = interrupted
        outcome = self.go("--execute")
        done = ["pin commit", "pin pushed", "Coolify's fixed commit moved"]
        later = ["deploy finished", "live answers with the previous version"]
        self.assert_stopped(outcome, done, "deploy started", later, "stopped by hand")
        # What a script that is killed at this moment leaves behind.
        self.assertEqual((on_disk[0]["status"], on_disk[0]["under_way"], on_disk[0]["not_done"]), ("running", "deploy started", later))
        self.assertEqual(self.effects(on_disk[0]), done)


if __name__ == "__main__":
    unittest.main()
