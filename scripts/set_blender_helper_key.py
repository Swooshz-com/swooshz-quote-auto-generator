#!/usr/bin/env python3
"""Give one app and its Blender helper the same new signing key, so that both sides always agree.

Runs on the laptop. In this order:

  1. read the app's name in Coolify and refuse any other app than the one --app names;
  2. make a new key in memory and start the helper with it on the server, over ssh, the key on stdin
     (scripts/blender_helper_host.sh start, which also makes the helper's network and checks both);
  3. write SQAG_BLENDER_HELPER_URL and SQAG_BLENDER_HELPER_SIGNING_KEY to that one app through Coolify's API;
  4. read the names of the app's settings back from Coolify and require both.

    node <toolkit>/repo/scripts/toolkit-env.cjs run --names COOLIFY_SWOOSHZ_API_URL,COOLIFY_SWOOSHZ_API_TOKEN -- \\
      python scripts/set_blender_helper_key.py --app rehearsal --app-uuid <uuid> --image sha256:<id> \\
        --host-folder /root/sqag-helper-build-<short> --result <helper-key.json> --execute

Without --execute it prints the plan and calls nothing. The app must exist in Coolify. It takes the settings only when
it is deployed next: until then the two sides differ, and one setting without the other stops the app's start, so
deploy only after this script has passed.

The key is stored nowhere but in the helper and the app, and nobody can look it up: it is in no argument, output,
record or error text. If a run stops at any step, run the same command again: both sides get a new key. Where it named
a fault on the server (a container that does not belong there, a wrong network), put that right first. A record whose
status is still "running" is of a run that was cut off (Ctrl-C), so the same holds for it.

--app rehearsal and rehearsal-copy are the Coolify services quote-rehearsal and quote-rehearsal-copy; live is the
Coolify application quote-internal and nothing else.

Exit codes: 0 pass or plan; 2 refused before anything changed; 1 stopped after that, or an unexpected error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import live_rollback  # noqa: E402 (needs the path setup above)
from scripts import neon_branch_guard as guard  # noqa: E402
from scripts import rehearsal_database_url  # noqa: E402
from webapp.design_converter import KEY_SETTING, URL_SETTING  # noqa: E402

SCHEMA = "sqag-blender-helper-key/v1"
HOST_SCHEMA = "sqag-blender-helper-host/v1"
INSTANCES = ROOT / "deploy" / "blender-helper" / "instances.txt"
LIVE = "live"
SSH_HOST = "swooshz-vps"
# The service's name and port in deploy/blender-helper/compose.yaml; the same for every app, each on its own network.
HELPER_URL = "http://blender-helper:8080"
HOST_FOLDER_RE = re.compile(r"/[A-Za-z0-9._/-]{1,200}")
START_TIMEOUT_S = 300
STARTED, WRITTEN, READ_BACK = "helper started with the new key", "both settings written", "both settings read back"


class Stopped(Exception):
    """A step after the first change failed. Its words are this script's own."""


def app_services() -> dict[str, str]:
    """Each helper's name and its app's name, from deploy/blender-helper/instances.txt."""
    rows = [line.split() for line in INSTANCES.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    return {row[0]: row[-1] for row in rows}


def coolify_path(app: str, uuid: str) -> str:
    return f"/{'applications' if app == LIVE else 'services'}/{uuid}"


def require_app(coolify: Any, app: str, uuid: str) -> str:
    """The app's name in Coolify, refused unless it is the one --app stands for."""
    wanted = app_services()[app]
    try:
        if app == LIVE:
            if wanted != live_rollback.LIVE_APP_NAME or coolify.app_name(uuid) != wanted:
                raise guard.GuardRefusal(f"the Coolify application is not {live_rollback.LIVE_APP_NAME}")
            return wanted
        allowed = rehearsal_database_url.rehearsal_service_names(guard.load_map(guard.DEFAULT_MAP)) & {wanted}
        return rehearsal_database_url.require_rehearsal_service(coolify, uuid, allowed)
    except live_rollback.CoolifyHttpError as exc:
        if exc.status == 404:
            raise guard.GuardRefusal(f"Coolify has no {'application' if app == LIVE else 'service'} with this uuid") from None
        raise


def ssh_command(args: argparse.Namespace) -> list[str]:
    # The remote shell reads one line, so every part of it is of a checked form.
    remote = f"bash {args.host_folder}/scripts/blender_helper_host.sh start --instance {args.app} --image {args.image}"
    return ["ssh", "-o", "BatchMode=yes", args.ssh_host, remote]


def run_ssh(command: list[str], key: str) -> subprocess.CompletedProcess:
    return subprocess.run(command, input=key.encode("ascii") + b"\n", capture_output=True, timeout=START_TIMEOUT_S, check=False)


def start_helper(args: argparse.Namespace, key: str, runner: Callable) -> None:
    try:
        done = runner(ssh_command(args), key)
    except subprocess.TimeoutExpired:
        raise Stopped("the server did not answer in time") from None
    lines = done.stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        said = json.loads(lines[-1]) if lines else None
    except ValueError:
        said = None
    if done.returncode == 0 and isinstance(said, dict) and (said.get("schema"), said.get("result"), said.get("instance"),
                                                            said.get("image")) == (HOST_SCHEMA, "pass", args.app, args.image):
        return
    # The host script's own words, never the key: it is taken out should anything ever have repeated it.
    words = done.stderr.decode("utf-8", "replace").replace(key, "[key]")
    for line in words.splitlines():
        if line.startswith("blender_helper_host: "):
            print(line, file=sys.stderr)
    raise Stopped(f"the helper did not start as it should (ssh exit {done.returncode})")


def write_settings(coolify: Any, path: str, key: str) -> None:
    # One call for both, so that a stop cannot leave the app with one of them. The key is for running, never for building.
    flags = {"is_literal": True, "is_buildtime": False, "is_runtime": True}
    coolify.call("PATCH", f"{path}/envs/bulk", {"data": [{"key": URL_SETTING, "value": HELPER_URL, **flags},
                                                         {"key": KEY_SETTING, "value": key, **flags}]})


def setting_names(coolify: Any, path: str) -> set[str]:
    """The names of the app's own settings; those of preview deployments are left out and every value is dropped."""
    listed = coolify.call("GET", f"{path}/envs")
    return {str(item.get("key")) for item in listed if isinstance(item, dict) and not item.get("is_preview")} if isinstance(listed, list) else set()


def check_inputs(args: argparse.Namespace) -> None:
    if live_rollback.UUID_RE.fullmatch(args.app_uuid) is None:
        raise guard.GuardRefusal("--app-uuid must be a Coolify uuid (letters and digits)")
    if live_rollback.IMAGE_RE.fullmatch(args.image) is None:
        raise guard.GuardRefusal("--image must be the helper image's id, sha256:<64 hex>")
    if HOST_FOLDER_RE.fullmatch(args.host_folder) is None or ".." in args.host_folder:
        raise guard.GuardRefusal("--host-folder must be the full path of the helper's build folder on the server")
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", args.ssh_host) is None:
        raise guard.GuardRefusal("--ssh-host must be a host alias of this computer's ssh settings")


def execute(args: argparse.Namespace, env: Mapping[str, str], coolify_factory: Callable, runner: Callable, record: dict) -> None:
    def step(name: str) -> None:
        record["steps"].append(name)
        record["under_way"] = None
        save(args.result, record)

    def begin(name: str) -> None:
        record.update(status="running", under_way=name)  # what stands in the file when the run is cut off here
        save(args.result, record)

    coolify = coolify_factory(env)
    record["app_name"] = require_app(coolify, args.app, args.app_uuid)
    path = coolify_path(args.app, args.app_uuid)
    key = secrets.token_urlsafe(48)
    begin(STARTED)
    start_helper(args, key, runner)
    step(STARTED)
    begin(WRITTEN)
    write_settings(coolify, path, key)
    step(WRITTEN)
    begin(READ_BACK)
    missing = sorted({URL_SETTING, KEY_SETTING} - setting_names(coolify, path))
    if missing:
        raise Stopped(f"Coolify does not list {' and '.join(missing)} for the app: do not deploy it")
    step(READ_BACK)


def save(path: Path, record: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")


def plan(args: argparse.Namespace) -> None:
    print(f"PLAN require that {coolify_path(args.app, args.app_uuid)} in Coolify is {app_services()[args.app]}")
    print(f"PLAN make a new key in memory; on its stdin: {' '.join(ssh_command(args))}")
    print(f"PLAN write {URL_SETTING} and {KEY_SETTING} to that app through Coolify's API and read both names back")
    print("PLAN nothing was called; add --execute to do it")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Give one app and its Blender helper the same new signing key.")
    parser.add_argument("--app", choices=sorted(app_services()), required=True)
    parser.add_argument("--app-uuid", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--host-folder", required=True)
    parser.add_argument("--ssh-host", default=SSH_HOST)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None,
         coolify_factory: Callable = live_rollback.Coolify, runner: Callable = run_ssh) -> int:
    args = parse_args(argv)
    record: dict[str, Any] = {"schema": SCHEMA, "status": "refused", "reason": None, "app": args.app, "app_uuid": args.app_uuid,
                              "image": args.image, "settings": [URL_SETTING, KEY_SETTING], "steps": [], "under_way": None}
    try:
        check_inputs(args)
        if not args.execute:
            plan(args)
            return 0
        execute(args, os.environ if env is None else env, coolify_factory, runner, record)
        record["status"] = "pass"
        code = 0
        print("both sides have the new key; the app takes it when it is deployed next", file=sys.stderr)
    except (guard.GuardRefusal, live_rollback.Refusal) as exc:
        record["reason"], code = str(exc), 2
        print(f"refused: {exc}", file=sys.stderr)
    except Exception as exc:  # any other failure: this script's own words or the type's name, never a foreign message
        own = isinstance(exc, (Stopped, live_rollback.CoolifyHttpError))
        record.update(status="stopped", reason=str(exc) if own else f"error: {type(exc).__name__}")
        print(f"stopped: {record['reason']}. If a line above names a fault, put that right first. Run the same command again: "
              "both sides get a new key.", file=sys.stderr)
        code = 1
    try:
        save(args.result, record)
    except OSError:
        print("result file could not be written", file=sys.stderr)
        return code or 1
    return code


if __name__ == "__main__":
    sys.exit(main())
