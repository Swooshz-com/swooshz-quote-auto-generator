#!/usr/bin/env python3
"""Roll live back to the recorded previous image when the live-data walk (Pass B) fails.

Step 8 of docs/internal-uat-coolify-deploy.md runs this right after Pass B,
on the laptop, from a clean checkout of the deployment/internal branch:

    node <toolkit>/repo/scripts/toolkit-env.cjs run --names COOLIFY_SWOOSHZ_API_URL,COOLIFY_SWOOSHZ_API_TOKEN -- \
      python scripts/live_rollback.py --pass-b-result <live-walk.json> \
        --live-url https://<live host> --switched-at <UTC time the live deploy finished> \
        --candidate-image sha256:<id> --candidate-source <40-char commit> \
        --previous-image sha256:<id> --previous-source <40-char commit> \
        --deploy-checkout <deployment/internal checkout> --live-app-uuid <uuid> \
        --record <rollback.json> --execute

Only an explicit pass of the full walk keeps the candidate; a missing,
unreadable or partial result rolls back, and so does a result that did not
walk live's host (--live-url, compared by hash), started before the switch
(--switched-at), downloaded files or did not compare them with Pass A. Before any effect it checks that the
checkout is the clean deployment/internal branch pinned to the candidate and
that the Coolify app is live's (named quote-internal), and reads which commit
Coolify holds for it. Then: rewrite the pin to the previous image, commit, push
(never forced), move the commit Coolify holds to that new commit and read it
back (skipped when Coolify takes the branch's newest), deploy the app with
Coolify's deploy API, wait for the deployment to finish, and ask live itself.
Without --execute it only prints the plan.

It says "rolled back" only when live answers with the previous version: every
page file under /static/ that both versions have and that differs between them
is served exactly as the previous version's commit holds it. Live serves those
files without a sign-in. That shows which version's page files live runs; it
does not show the image id or the settings. When no page file differs, live's
answer cannot tell the versions apart: the plan says so, and the rollback is
done but never claimed (exit 1).

The record holds ids, statuses and timings only, and is written at every step:
`steps` is what was done, `under_way` the effect the script stopped in (it may
or may not have happened), `not_done` the effects after it. A record of a run
that began is never written over: the same command again is refused before it
reads or changes anything else, and gives that run's next step, or says that
the file holds a finished rollback. So is any file that is not a record of
this script. A run that has not begun looks at the file again each time before
it writes there, the last time just before its first change, so of two starts
at one moment the later one stops. Only two that look within about a hundredth
of a second of each other can both go on; git then takes one of their pushes.

Exit codes: 0 walk passed, nothing done; 10 rolled back; 3 rollback needed but
not executed (no --execute); 2 refused before any effect; 1 rollback failed or
not proved (live may still run the candidate: act at once).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

IMAGE_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
UUID_RE = re.compile(r"^[A-Za-z0-9]{8,64}$")
REOPEN_STEP_RE = re.compile(r"^quote [0-9]+ reopens read-only$")
BRANCH = "deployment/internal"
COMPOSE = Path("deploy") / "internal" / "compose.yaml"
LIVE_APP_NAME = "quote-internal"
SOURCE_LINE = "# Application image source: {}\n"
IMAGE_LINE = '    image: "{}"\n'
# Coolify's statuses of a deployment. Any other one (failed, cancelled-by-user, skipped, or one it gets later) is an end
# without a rollback.
DEPLOY_RUNNING = {"queued", "in_progress"}
DEPLOY_DONE = "finished"
STATUS_RE = re.compile(r"^[a-z][a-z_-]{0,39}$")
DEPLOY_TIMEOUT_S = 15 * 60
LIVE_ANSWER_TIMEOUT_S = 5 * 60
POLL_S = 10
PAGE_FILES = "webapp/static"
NO_FIXED_COMMIT = "HEAD"  # what Coolify holds when an app takes its branch's newest commit
PIN_COMMIT, PIN_PUSHED, COMMIT_MOVED = "pin commit", "pin pushed", "Coolify's fixed commit moved"
DEPLOY_STARTED, DEPLOY_FINISHED = "deploy started", "deploy finished"
LIVE_IS_BACK = "live answers with the previous version"
EFFECTS = (PIN_COMMIT, PIN_PUSHED, COMMIT_MOVED, DEPLOY_STARTED, DEPLOY_FINISHED, LIVE_IS_BACK)
SCHEMA = "sqag-live-rollback/v1"
STATUSES = ("running", "not_needed", "planned", "refused", "failed", "rolled_back")
BY_HAND = "docs/internal-uat-coolify-deploy.md, step 8.5, 'A rollback by hand'"


class Refusal(Exception):
    pass


class RecordKept(Exception):
    """The --record file is another run's, or not this script's: nothing is done, and nothing is written there."""

    def __init__(self, said: dict[str, Any]) -> None:
        super().__init__(said["error"])
        self.said = said


def live_origin(url: str) -> str:
    """The URL's origin as the walk reads it (JavaScript's URL.origin)."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise Refusal("--live-url must be live's https origin with no path")
    port = parts.port
    return f"https://{host}" + (f":{port}" if port and port != 443 else "")


def utc_time(text: str, label: str) -> datetime:
    try:
        value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        raise Refusal(f"{label} is not an ISO time") from None
    if value.tzinfo is None:
        raise Refusal(f"{label} must say its time zone (UTC)")
    return value.astimezone(timezone.utc)


def walk_passed(result_path: Path, live_origin_sha256: str, switched_at: datetime) -> tuple[bool, str]:
    """True only for a complete, passing live-data walk of live, run after the switch."""
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False, "the Pass B result is missing or unreadable"
    if not isinstance(result, dict) or result.get("schema") != "sqag-rehearsal-check/v1" or result.get("profile") != "live-readonly":
        return False, "the Pass B result is not a live-readonly result"
    if result.get("result") != "pass":
        return False, "the Pass B walk failed"
    if result.get("walked_origin_sha256") != live_origin_sha256:
        return False, "the Pass B result did not walk live's host"
    try:
        started = utc_time(result.get("started_at"), "the Pass B start time")
    except Refusal:
        return False, "the Pass B result has no start time"
    if started < switched_at:
        return False, "the Pass B walk started before live switched to the candidate"
    if result.get("downloaded_files") is not False or result.get("compared_with_pass_a") is not True:
        return False, "the Pass B walk downloaded files or did not compare them with Pass A"
    steps = {step.get("name"): step.get("status") for step in result.get("steps") or [] if isinstance(step, dict)}
    for needed in ("walk targets", "served app.js", "no write attempted"):
        if steps.get(needed) != "pass":
            return False, f"the Pass B walk has no passing '{needed}' step"
    if not any(REOPEN_STEP_RE.match(name) and status == "pass" for name, status in steps.items() if isinstance(name, str)):
        return False, "the Pass B walk reopened no quote"
    return True, "the Pass B walk passed"


class Git:
    def __init__(self, checkout: Path) -> None:
        self.checkout = checkout

    def run(self, *args: str) -> str:
        done = subprocess.run(["git", "-C", str(self.checkout), *args], capture_output=True, encoding="utf-8", timeout=120)
        if done.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed (exit {done.returncode})")
        return done.stdout.strip()

    def branch(self) -> str:
        return self.run("rev-parse", "--abbrev-ref", "HEAD")

    def clean(self) -> bool:
        return self.run("status", "--porcelain") == ""

    def changed_page_files(self, candidate: str, previous: str) -> dict[str, tuple[str, str]]:
        """Page file name -> (candidate's blob id, previous version's), for each file both have and that differs."""
        fields = self.run("diff-tree", "-r", "-z", "--diff-filter=M", candidate, previous, "--", PAGE_FILES).split("\0")
        changed = {}
        for entry, path in zip(fields[::2], fields[1::2]):
            _old_mode, _new_mode, old, new, _status = entry.split()
            if old != new:
                changed[path.removeprefix(PAGE_FILES + "/")] = (old, new)
        return changed

    def commit_all(self, message: str) -> str:
        self.run("add", "--", str(COMPOSE))
        self.run("commit", "-m", message)
        return self.run("rev-parse", "HEAD")

    def push(self) -> None:
        self.run("push", "origin", f"HEAD:refs/heads/{BRANCH}")


class CoolifyHttpError(RuntimeError):
    """A Coolify call answered with an HTTP error. Only the method and status are kept, never the body."""

    def __init__(self, method: str, status: int) -> None:
        super().__init__(f"Coolify {method} returned HTTP {status}")
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would resend the token to another address, so it becomes an error instead."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


class Coolify:
    def __init__(self, env: dict[str, str]) -> None:
        base = str(env.get("COOLIFY_SWOOSHZ_API_URL") or "").rstrip("/")
        token = str(env.get("COOLIFY_SWOOSHZ_API_TOKEN") or "")
        if not base.startswith("https://") or not token:
            raise Refusal("set COOLIFY_SWOOSHZ_API_URL (https) and COOLIFY_SWOOSHZ_API_TOKEN through toolkit env run")
        self.base = base if base.endswith("/api/v1") else base + "/api/v1"
        self.token = token

    def call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=60) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            raise CoolifyHttpError(method, exc.code) from None

    def app_name(self, uuid: str) -> str:
        return str(self.call("GET", f"/applications/{uuid}").get("name") or "")

    def held_commit(self, uuid: str) -> str:
        """The commit Coolify deploys for this app: a fixed one, NO_FIXED_COMMIT, or "" when it does not say."""
        return str(self.call("GET", f"/applications/{uuid}").get("git_commit_sha") or "")

    def hold_commit(self, uuid: str, commit: str) -> None:
        self.call("PATCH", f"/applications/{uuid}", {"git_commit_sha": commit})

    def deploy(self, uuid: str) -> str:
        body = self.call("POST", f"/deploy?uuid={uuid}")
        deployments = body.get("deployments") if isinstance(body, dict) else None
        deployment = deployments[0].get("deployment_uuid") if deployments and isinstance(deployments[0], dict) else None
        if not deployment:
            raise RuntimeError("Coolify did not return a deployment id")
        return str(deployment)

    def deployment_status(self, deployment: str) -> str:
        return str(self.call("GET", f"/deployments/{deployment}").get("status") or "")


class LiveApp:
    """What live serves without a sign-in: its page files, byte for byte as the version's commit holds them."""

    def __init__(self, origin: str) -> None:
        self.origin = origin

    def page_file(self, name: str) -> str | None:
        """The git blob id of the file as live serves it now, or None without a usable answer."""
        # The query changes on every call, so a cache on the way cannot answer for live.
        request = urllib.request.Request(f"{self.origin}/static/{urllib.parse.quote(name)}?asked={time.time_ns()}",
                                         headers={"Cache-Control": "no-cache", "User-Agent": "sqag-live-rollback"})
        try:
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=30) as response:
                body = response.read()
        except (OSError, http.client.HTTPException):
            return None
        return hashlib.sha1(b"blob %d\0" % len(body) + body, usedforsecurity=False).hexdigest()


class LiveRollback:
    """Owns the rollback's checks and the order of its effects."""

    def __init__(self, args: argparse.Namespace, git: Git, coolify_factory: Callable[[], Coolify],
                 live_factory: Callable[[str], LiveApp] = LiveApp,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self.args = args
        self.git = git
        self.coolify_factory = coolify_factory
        self.live_factory = live_factory
        self.sleep = sleep
        self.clock = clock
        self.record: dict[str, Any] = {
            "schema": SCHEMA, "candidate_image": args.candidate_image,
            "previous_image": args.previous_image, "status": "running", "steps": [],
            "under_way": None, "not_done": list(EFFECTS),
        }

    def look_at_record(self) -> None:
        said = refusal_to_write_over(self.args.record)
        if said:
            raise RecordKept(said)

    def save(self) -> None:
        if not began(self.record):  # until then the file may have become another run's
            self.look_at_record()
        self.args.record.write_text(json.dumps(self.record, indent=2) + "\n", encoding="utf-8")

    def begin(self, effect: str) -> None:
        self.record["under_way"] = effect
        self.record["not_done"] = list(EFFECTS[EFFECTS.index(effect) + 1:])
        # A record that cannot be written for a moment must not stop a rollback half way; the last save is strict.
        with contextlib.suppress(OSError):
            self.save()

    def step(self, name: str, status: str = "pass", **detail: Any) -> None:
        if name == self.record["under_way"]:
            self.record["under_way"] = None
        self.record["steps"].append({"name": name, "status": status, **detail})

    def check_inputs(self) -> None:
        a = self.args
        if not (IMAGE_RE.match(a.candidate_image) and IMAGE_RE.match(a.previous_image)):
            raise Refusal("images must be sha256:<64 hex> ids")
        if not (COMMIT_RE.match(a.candidate_source) and COMMIT_RE.match(a.previous_source)):
            raise Refusal("sources must be full 40-character commits")
        if a.candidate_image == a.previous_image:
            raise Refusal("the previous image equals the candidate")
        if not UUID_RE.match(a.live_app_uuid):
            raise Refusal("--live-app-uuid is not a Coolify uuid")

    def rolled_back_text(self) -> str:
        compose = (self.args.deploy_checkout / COMPOSE).read_text(encoding="utf-8").replace("\r\n", "\n")
        a = self.args
        expected = (SOURCE_LINE.format(a.candidate_source), IMAGE_LINE.format(a.candidate_image))
        if any(compose.count(line) != 1 for line in expected) or not compose.startswith(expected[0]):
            raise Refusal("the deployment checkout is not pinned to the candidate, so the switch was not made from it")
        return compose.replace(expected[0], SOURCE_LINE.format(a.previous_source)).replace(expected[1], IMAGE_LINE.format(a.previous_image))

    def check_checkout(self) -> str:
        if self.git.branch() != BRANCH:
            raise Refusal(f"the deployment checkout is not on {BRANCH}")
        if not self.git.clean():
            raise Refusal("the deployment checkout has uncommitted changes")
        return self.rolled_back_text()

    def changed_page_files(self) -> dict[str, tuple[str, str]]:
        try:
            changed = self.git.changed_page_files(self.args.candidate_source, self.args.previous_source)
        except RuntimeError:
            raise Refusal("the deployment checkout does not have both versions' commits: fetch them there "
                          "(git fetch origin <commit>), then run this again") from None
        self.step("live's answer can tell the two versions apart", "pass" if changed else "no", page_files=len(changed))
        return changed

    def move_held_commit(self, coolify: Coolify, held: str, commit: str) -> None:
        """Coolify builds the commit it holds, whatever the branch says, so that one must be the rollback."""
        self.begin(COMMIT_MOVED)
        if held == NO_FIXED_COMMIT:
            self.step(COMMIT_MOVED, "not needed")
            return
        coolify.hold_commit(self.args.live_app_uuid, commit)
        if coolify.held_commit(self.args.live_app_uuid) != commit:
            raise RuntimeError("Coolify still holds another commit than the rollback's")
        self.step(COMMIT_MOVED, was=held[:7], now=commit[:7])

    def deploy(self, coolify: Coolify) -> None:
        self.begin(DEPLOY_STARTED)
        deployment = coolify.deploy(self.args.live_app_uuid)
        self.step(DEPLOY_STARTED)
        self.begin(DEPLOY_FINISHED)
        started = self.clock()
        while True:
            status = coolify.deployment_status(deployment)
            if status == DEPLOY_DONE:
                break
            if status not in DEPLOY_RUNNING:
                raise RuntimeError(f"the rollback deployment ended: {status if STATUS_RE.match(status) else 'an unknown status'}")
            if self.clock() - started > DEPLOY_TIMEOUT_S:
                raise RuntimeError(f"the rollback deployment did not finish within {DEPLOY_TIMEOUT_S // 60} minutes")
            self.sleep(POLL_S)
        self.step(DEPLOY_FINISHED, seconds=round(self.clock() - started))

    @staticmethod
    def why_live_is_not_back(live: LiveApp, changed: Mapping[str, tuple[str, str]]) -> str:
        """Empty when live serves the previous version's page files, else what it does instead."""
        served = {}
        for name in changed:
            served[name] = live.page_file(name)
            if served[name] is None:
                return "live does not answer"
        if all(served[name] == previous for name, (_candidate, previous) in changed.items()):
            return ""
        if all(served[name] == candidate for name, (candidate, _previous) in changed.items()):
            return "live still answers with the new version"
        return "live answers with the page files of neither version"

    def wait_for_live(self, live: LiveApp, changed: Mapping[str, tuple[str, str]]) -> None:
        self.begin(LIVE_IS_BACK)
        if not changed:
            raise RuntimeError("the deploy finished, but both versions have the same page files, so live's answer cannot show "
                               "which one runs: look at the image live runs")
        started = self.clock()
        while why := self.why_live_is_not_back(live, changed):
            if self.clock() - started > LIVE_ANSWER_TIMEOUT_S:
                raise RuntimeError(f"the deploy finished, but {why}")
            self.sleep(POLL_S)
        self.step(LIVE_IS_BACK, page_files=len(changed), seconds=round(self.clock() - started))

    def run(self) -> int:
        origin = live_origin(self.args.live_url)
        passed, reason = walk_passed(self.args.pass_b_result, hashlib.sha256(origin.encode("utf-8")).hexdigest(),
                                     utc_time(self.args.switched_at, "--switched-at"))
        self.record["decision"] = "keep" if passed else "rollback"
        self.record["reason"] = reason
        if passed:
            self.record.update(status="not_needed", not_done=[])
            return 0
        self.check_inputs()
        text = self.check_checkout()
        self.step("checkout pinned to the candidate")
        changed = self.changed_page_files()
        if not self.args.execute:
            self.record["status"] = "planned"
            return 3
        coolify = self.coolify_factory()
        if coolify.app_name(self.args.live_app_uuid) != LIVE_APP_NAME:
            raise Refusal(f"the Coolify app is not {LIVE_APP_NAME}")
        self.step("Coolify app is live's")
        held = coolify.held_commit(self.args.live_app_uuid)
        if not held:
            raise Refusal("Coolify does not say which commit it holds for live, so a deploy could start the new version again")
        self.save()  # strict: without a record of its own there is no rollback to begin
        self.begin(PIN_COMMIT)
        (self.args.deploy_checkout / COMPOSE).write_bytes(text.encode("utf-8"))
        commit = self.git.commit_all(f"Roll back internal image to {self.args.previous_source[:7]} after the live check failed")
        self.step(PIN_COMMIT, commit=commit[:7])
        self.begin(PIN_PUSHED)
        self.git.push()
        self.step(PIN_PUSHED)
        self.move_held_commit(coolify, held, commit)
        self.deploy(coolify)
        self.wait_for_live(self.live_factory(origin), changed)
        self.record["status"] = "rolled_back"
        return 10


def began(record: Mapping[str, Any]) -> bool:
    return record["under_way"] is not None or any(step["name"] in EFFECTS for step in record["steps"])


def next_step(record: Mapping[str, Any]) -> str:
    """What a person does after a run that did not end as rolled back. It says only what that run knows about live."""
    if not began(record):
        return ("This run changed nothing and did not ask live, which may run either version. When an earlier run left a record, "
                f"go on from that one. Else correct this and run it again, or go back by hand: {BY_HAND}.")
    begin = record["under_way"] or next(iter(record["not_done"]), None)
    where = f"{BY_HAND}, beginning with '{begin}'" if begin else BY_HAND
    lines = (" When that deployment's log names the 3D helper's network or address, take the 3D helper's network lines out first, "
             "as the point before it says.") if begin == DEPLOY_FINISHED else ""
    return f"Live may still run the new version. Do not run this again. Go back by hand at once: {where}.{lines}"


def is_own_record(record: Any) -> bool:
    if not isinstance(record, dict) or record.get("schema") != SCHEMA or record.get("status") not in STATUSES:
        return False
    if record["status"] == "rolled_back" and not all(IMAGE_RE.fullmatch(str(record.get(key))) for key in ("candidate_image", "previous_image")):
        return False
    steps, not_done = record.get("steps"), record.get("not_done")
    return (isinstance(steps, list) and all(isinstance(step, dict) and isinstance(step.get("name"), str) for step in steps)
            and isinstance(not_done, list) and all(effect in EFFECTS for effect in not_done)
            and "under_way" in record and record["under_way"] in (None, *EFFECTS))


def refusal_to_write_over(path: Path) -> dict[str, Any] | None:
    """What to say instead of running when this run would destroy what an earlier one left at `path`, or None."""
    try:
        earlier = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        earlier = None
    if not is_own_record(earlier):
        return {"error": "the --record file is not a record this script can read, so it was left as it is",
                "next": "It may be all that an earlier run left: read it, and ask live which version it runs "
                        f"({BY_HAND}, the last step). Then give another --record file, or go on by hand."}
    if earlier["status"] == "rolled_back":
        return {"error": f"the --record file holds a finished rollback, from {earlier['candidate_image']} to {earlier['previous_image']}; "
                         "live answered with the previous version then. It was left as it is",
                "next": "This run changed nothing and did not ask live. Keep that record with its release. "
                        "For another rollback, give another --record file."}
    if not began(earlier):
        return None
    look_first = "That run may still be working: first make sure that it has ended. " if earlier["status"] == "running" else ""
    return {"error": "an earlier run began this rollback and did not end as rolled back; its record was left as it is",
            "under_way": earlier["under_way"], "not_done": earlier["not_done"], "next": look_first + next_step(earlier)}


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Roll live back to the previous image when Pass B fails.")
    parser.add_argument("--pass-b-result", type=Path, required=True)
    parser.add_argument("--live-url", required=True, help="live's https origin, as Pass B walked it")
    parser.add_argument("--switched-at", required=True, help="UTC time the candidate's live deploy finished")
    parser.add_argument("--candidate-image", required=True)
    parser.add_argument("--candidate-source", required=True)
    parser.add_argument("--previous-image", required=True)
    parser.add_argument("--previous-source", required=True)
    parser.add_argument("--deploy-checkout", type=Path, required=True)
    parser.add_argument("--live-app-uuid", required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args(argv)


def run(argv: list[str] | None, env: dict[str, str], git_factory=Git, coolify_factory=Coolify, **timing: Any) -> tuple[int, dict[str, Any]]:
    args = parse_args(argv)
    rollback = LiveRollback(args, git_factory(args.deploy_checkout), lambda: coolify_factory(env), **timing)
    try:
        rollback.look_at_record()
        code = attempt(rollback)
        rollback.save()
    except RecordKept as kept:
        return 2, {"status": "refused", **kept.said}
    return code, rollback.record


def attempt(rollback: LiveRollback) -> int:
    """Run it, and put how it ended in its record. After a RecordKept the save that follows looks again and raises it."""
    try:
        return rollback.run()
    except Refusal as exc:
        rollback.record.update(status="refused", error=str(exc), next=next_step(rollback.record))
        return 2
    except (Exception, KeyboardInterrupt) as exc:  # names only: messages may carry URLs or paths
        error = f"{type(exc).__name__}: {exc}" if isinstance(exc, RuntimeError) else type(exc).__name__
        rollback.record.update(status="failed", error="stopped by hand" if isinstance(exc, KeyboardInterrupt) else error,
                               next=next_step(rollback.record))
        return 1


def main(argv: list[str] | None = None) -> int:
    code, record = run(argv, dict(os.environ))
    shown = ("decision", "status", "error", "under_way", "not_done", "next")
    print(json.dumps({key: record.get(key) for key in shown}))
    return code


if __name__ == "__main__":
    sys.exit(main())
