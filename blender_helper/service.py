"""Blender helper service: one signed request in, one 3D file converted by a fresh Blender process, one answer out.

Runs only inside the helper container (blender_helper/Dockerfile) with Blender's own Python and the standard
library. The SQAG app is the only caller, on an internal network; every request is signed with the shared
HELPER_SIGNING_KEY (client.py). The file itself is untrusted: its type is checked from its first bytes, it is
opened by a new Blender process per request (convert.py, scripts off), that process gets no secret, its own
empty folders, CPU threads, file-size and open-file limits and a time limit, and its whole process group is
killed when the time runs out. Its outputs are checked again here before they are returned. Contract, controls
and measurements: docs/blender-helper.md.

POST /v1/convert   body: the file; headers X-Helper-Kind, X-Helper-Time, X-Helper-Nonce,
                   X-Helper-Signature
GET  /healthz      {"ok": true, "blender": "<version>"}
"""
from __future__ import annotations

import base64
import contextlib
from dataclasses import dataclass, field
import hashlib
import hmac
import http.server
import json
import math
import os
import re
import resource
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time

SIGNATURE_VERSION = "sqag-helper-v2"
KINDS = ("blend", "fbx", "3ds", "obj", "glb")
# The saved upload's file name per kind: fixed names, never built from request text.
INPUT_NAMES = {kind: f"input.{kind}" for kind in KINDS}
VIEW_NAMES = ("front", "left", "right", "top")
FACTS_SCHEMA = "sqag.helper-facts/1"
EXIT_UNREADABLE = 3
EXIT_EMPTY = 4
CHUNK = 1024 * 1024
TEXT_LIMIT = 120
MAX_OBJECTS = 500
MAX_PROPERTIES = 16
PR_SET_DUMPABLE = 4
_HEX64 = re.compile(r"[0-9a-f]{64}", re.ASCII)
_NONCE = re.compile(r"[0-9a-f]{32}", re.ASCII)
_DIGITS = re.compile(r"[0-9]{1,12}", re.ASCII)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_CAUSE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}", re.ASCII)
_OBJ_KEYWORDS = frozenset(
    b"v vt vn vp f l p o g s mtllib usemtl cstype deg curv curv2 surf parm trim hole scrv sp end".split())

ERRORS = {
    "bad_request": (400, "The request is not a valid conversion request."),
    "unauthorised": (401, "The request is not signed correctly or has expired."),
    "not_found": (404, "Not found."),
    "too_large": (413, "The 3D file is larger than the helper accepts."),
    "wrong_kind": (415, "The file does not match the 3D file type it was sent as."),
    "unreadable": (422, "The 3D file could not be opened."),
    "nothing_to_show": (422, "The 3D file has nothing that can be measured or shown."),
    "too_slow": (422, "The 3D file took too long to convert."),
    "out_of_memory": (422, "The 3D file needs more memory than the helper has."),
    "output_too_large": (422, "The converted pictures or model are larger than the helper returns."),
    "busy": (503, "The helper is busy. Try again shortly."),
    "failed": (500, "The helper could not finish the conversion."),
}


class Refused(Exception):
    """A plain refusal. The code maps to a fixed status and message; file content is never echoed.

    cause: an optional content-free code for the log line only (which check failed), never sent to the caller.
    """

    def __init__(self, code, cause=None):
        super().__init__(code)
        self.code = code
        self.cause = cause
        self.status, self.message = ERRORS[code]


@dataclass(frozen=True)
class Settings:
    key: bytes = field(repr=False)
    blender: str
    blender_version: str
    convert_script: str
    addons: str
    scratch: str
    max_input_bytes: int = 128 * 1024 * 1024
    time_limit: float = 600.0
    threads: int = 2
    max_waiting: int = 2
    clock_skew: int = 120
    view_bytes: int = 1024 * 1024
    glb_bytes: int = 64 * 1024 * 1024
    facts_bytes: int = 1024 * 1024
    file_size_limit: int = 256 * 1024 * 1024
    open_files: int = 256
    sweep_strays: bool = False

    @classmethod
    def from_environ(cls, env):
        key = env.get("HELPER_SIGNING_KEY", "")
        if len(key) < 32:
            raise SystemExit("HELPER_SIGNING_KEY must be set to at least 32 characters.")

        def number(name, default, kind=int):
            value = env.get(name)
            return default if value in (None, "") else kind(value)

        return cls(
            key=key.encode("utf-8"),
            blender=env["BLENDER_BIN"],
            blender_version=env["BLENDER_VERSION"],
            convert_script=env.get("HELPER_CONVERT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "convert.py")),
            addons=env["HELPER_ADDONS"],
            scratch=env["HELPER_SCRATCH"],
            max_input_bytes=number("HELPER_MAX_INPUT_BYTES", cls.max_input_bytes),
            time_limit=number("HELPER_TIME_LIMIT", cls.time_limit, float),
            threads=number("HELPER_THREADS", cls.threads),
            max_waiting=number("HELPER_MAX_WAITING", cls.max_waiting),
            sweep_strays=env.get("HELPER_SWEEP_STRAYS") == "1",
        )


def signature(key: bytes, timestamp: str, nonce: str, kind: str, digest: str) -> str:
    """The request signature; client.py computes the same. The nonce, random per request, tells the same file
    sent twice in one second from a copied request."""
    message = f"{SIGNATURE_VERSION}\n{timestamp}\n{nonce}\n{kind}\n{digest}".encode("ascii")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def kind_matches(kind: str, head: bytes) -> bool:
    """Whether the file's first bytes are the declared type (never the name)."""
    if kind == "glb":
        return head.startswith(b"glTF")
    if kind == "blend":
        return head.startswith((b"BLENDER", b"\x28\xb5\x2f\xfd"))
    if kind == "fbx":
        return head.startswith(b"Kaydara FBX Binary  \x00")
    if kind == "3ds":
        return head[:2] == b"MM" and len(head) >= 8 and head[6:8] in (b"\x02\x00", b"\x3d\x3d")
    if kind == "obj":
        if b"\x00" in head:
            return False
        for line in head.splitlines()[:-1] or head.splitlines():
            words = line.split()
            if not words or words[0].startswith(b"#"):
                continue
            return words[0] in _OBJ_KEYWORDS
        return False
    return False


def plain(value):
    return _CONTROL.sub(" ", value)[:TEXT_LIMIT] if isinstance(value, str) else None


def size_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value) if 0 <= value <= 1e7 else None


def _reject_constant(_):
    raise ValueError("non-finite number")


def clean_facts(raw: bytes, kind: str) -> dict:
    """Facts written by the Blender process, checked and rebuilt; that process handled an untrusted file."""
    try:
        facts = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refused("unreadable", cause="facts_not_json") from None
    if not isinstance(facts, dict) or facts.get("schema") != FACTS_SCHEMA or facts.get("kind") != kind:
        raise Refused("unreadable", cause="facts_invalid")
    units = facts.get("units") if isinstance(facts.get("units"), dict) else {}
    known = units.get("known") is True
    scale = size_number(units.get("scale_to_metres")) if known else None
    size = facts.get("size")
    if not (isinstance(size, list) and len(size) == 3):
        raise Refused("unreadable", cause="facts_invalid")
    counts = facts.get("counts") if isinstance(facts.get("counts"), dict) else {}
    objects = []
    for item in facts.get("objects", [])[:MAX_OBJECTS] if isinstance(facts.get("objects"), list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("size"), list) or len(item["size"]) != 3:
            continue
        properties = {}
        raw_properties = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        for name, value in list(raw_properties.items())[:MAX_PROPERTIES]:
            if isinstance(value, str):
                properties[plain(name)] = plain(value)
            elif isinstance(value, bool) or (isinstance(value, (int, float)) and math.isfinite(value) and abs(value) < 2 ** 53):
                properties[plain(name)] = value
        objects.append({
            "name": plain(item.get("name")) or "",
            "type": plain(item.get("type")) or "",
            "size": [size_number(v) for v in item["size"]],
            "properties": properties,
        })

    def count(name):
        value = counts.get(name)
        return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2 ** 53 else None

    notes = facts.get("notes") if isinstance(facts.get("notes"), list) else []
    return {
        "units": {"known": known and scale is not None, "scale_to_metres": scale},
        "size": [size_number(v) for v in size],
        "counts": {"objects": count("objects"), "triangles": count("triangles")},
        "objects": objects,
        "notes": sorted({plain(note) for note in notes if isinstance(note, str) and re.fullmatch(r"[a-z_]{1,40}", note)}),
    }


def _limits(settings):
    def apply():
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_FSIZE, (settings.file_size_limit, settings.file_size_limit))
        resource.setrlimit(resource.RLIMIT_NOFILE, (settings.open_files, settings.open_files))
        with contextlib.suppress(OSError):
            # The kernel's out-of-memory killer then picks Blender, not the service.
            with open("/proc/self/oom_score_adj", "w", encoding="ascii") as handle:
                handle.write("1000")
    return apply


def _kill_group(pid):
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def sweep_strays(proc_root="/proc", own_pid=None, uid=None, kill=os.kill):
    """Kills every other process of this user: nothing a conversion started outlives it. Container only."""
    own_pid = os.getpid() if own_pid is None else own_pid
    uid = os.getuid() if uid is None else uid
    killed = 0
    for entry in os.listdir(proc_root):
        if not entry.isdigit() or int(entry) == own_pid:
            continue
        try:
            with open(os.path.join(proc_root, entry, "status"), encoding="ascii", errors="replace") as handle:
                owner = next((line.split()[1] for line in handle if line.startswith("Uid:")), None)
        except OSError:
            continue
        if owner == str(uid):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                kill(int(entry), signal.SIGKILL)
                killed += 1
    return killed


@dataclass(frozen=True)
class Outcome:
    exit_code: int
    timed_out: bool
    seconds: float
    cpu_seconds: float
    peak_memory_bytes: int


class BlenderRunner:
    """Starts one Blender process for one file and waits for it within the time limit."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def command(self, kind, input_path, out_dir):
        return [
            self.settings.blender, "-b", "-Y", "--factory-startup", "--offline-mode",
            "--python-exit-code", str(EXIT_UNREADABLE), "--python", self.settings.convert_script,
            "--", kind, input_path, out_dir, str(self.settings.threads), str(self.settings.facts_bytes),
        ]

    def environment(self, job):
        """Only what Blender needs. No signing key or other secret reaches the process that opens the file."""
        home = os.path.join(job, "home")
        return {
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "HOME": home,
            "TMPDIR": os.path.join(job, "tmp"),
            "BLENDER_USER_RESOURCES": os.path.join(home, "blender"),
            "HELPER_ADDONS": self.settings.addons,
        }

    def run(self, kind, input_path, job) -> Outcome:
        out_dir = os.path.join(job, "out")
        for name in ("out", "home", "tmp"):
            os.makedirs(os.path.join(job, name), mode=0o700, exist_ok=True)
        started = time.monotonic()
        with open(os.path.join(job, "blender.log"), "wb") as log:
            process = subprocess.Popen(
                self.command(kind, input_path, out_dir), env=self.environment(job), cwd=job,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, close_fds=True,
                start_new_session=True, preexec_fn=_limits(self.settings))
        timed_out = threading.Event()

        def stop():
            timed_out.set()
            _kill_group(process.pid)

        timer = threading.Timer(self.settings.time_limit, stop)
        timer.daemon = True
        timer.start()
        try:
            _, status, usage = os.wait4(process.pid, 0)
        finally:
            timer.cancel()
            _kill_group(process.pid)
        process.returncode = os.waitstatus_to_exitcode(status)
        return Outcome(
            exit_code=process.returncode,
            timed_out=timed_out.is_set(),
            seconds=round(time.monotonic() - started, 2),
            cpu_seconds=round(usage.ru_utime + usage.ru_stime, 2),
            peak_memory_bytes=usage.ru_maxrss * 1024,
        )


class HelperService:
    """Admission, signature checks and one conversion at a time; owns the scratch folder and the replay record."""

    def __init__(self, settings: Settings, runner: BlenderRunner | None = None, clock=time.time):
        self.settings = settings
        self.runner = runner or BlenderRunner(settings)
        self.clock = clock
        self._state = threading.Lock()
        self._one_at_a_time = threading.Lock()
        self._admitted = 0
        self._seen: dict[str, float] = {}

    def take_place(self):
        """One conversion runs and at most max_waiting wait; anyone else is told the helper is busy. Whoever
        takes a place gives it back with leave_place()."""
        with self._state:
            if self._admitted >= 1 + self.settings.max_waiting:
                raise Refused("busy")
            self._admitted += 1

    def leave_place(self):
        with self._state:
            self._admitted -= 1

    def check_headers(self, kind, timestamp, nonce, signature_value, length):
        if kind not in KINDS or not isinstance(timestamp, str) or not _DIGITS.fullmatch(timestamp):
            raise Refused("bad_request")
        if not isinstance(nonce, str) or not _NONCE.fullmatch(nonce):
            raise Refused("bad_request")
        if not isinstance(signature_value, str) or not _HEX64.fullmatch(signature_value):
            raise Refused("unauthorised")
        if abs(self.clock() - int(timestamp)) > self.settings.clock_skew:
            raise Refused("unauthorised")
        if length is None or not _DIGITS.fullmatch(length) or int(length) < 1:
            raise Refused("bad_request")
        if int(length) > self.settings.max_input_bytes:
            raise Refused("too_large")
        return int(length)

    def receive_seconds(self, timestamp):
        """How long the body may take: until the signature's time window closes. verify() refuses after that
        anyway, so a slow body cannot hold an admission place for longer."""
        return max(0.0, int(timestamp) + self.settings.clock_skew - self.clock())

    def verify(self, kind, timestamp, nonce, signature_value, digest):
        """After the body: the signature matches, is still inside its time window, and was not used before."""
        expected = signature(self.settings.key, timestamp, nonce, kind, digest)
        if not hmac.compare_digest(expected, signature_value):
            raise Refused("unauthorised", cause="signature")
        now = self.clock()
        if abs(now - int(timestamp)) > self.settings.clock_skew:
            raise Refused("unauthorised", cause="expired")
        with self._state:
            # A record is kept for as long as its signature passes the time check above (now <= until), so
            # no replay outlives its record.
            self._seen = {seen: until for seen, until in self._seen.items() if until >= now}
            if signature_value in self._seen:
                raise Refused("unauthorised", cause="replay")
            self._seen[signature_value] = int(timestamp) + self.settings.clock_skew

    @contextlib.contextmanager
    def job(self):
        path = os.path.join(self.settings.scratch, "job-" + secrets.token_hex(8))
        os.makedirs(path, mode=0o700)
        try:
            yield path
        finally:
            shutil.rmtree(path, ignore_errors=True)

    def convert(self, kind, input_path, job) -> dict:
        with self._one_at_a_time:
            try:
                outcome = self.runner.run(kind, input_path, job)
            finally:
                if self.settings.sweep_strays:
                    sweep_strays()
        stats = {"seconds": outcome.seconds, "cpu_seconds": outcome.cpu_seconds,
                 "peak_memory_bytes": outcome.peak_memory_bytes}
        if outcome.timed_out:
            raise Refused("too_slow")
        if outcome.exit_code == -signal.SIGKILL:
            raise Refused("out_of_memory")
        if outcome.exit_code == -signal.SIGXFSZ:
            raise Refused("output_too_large")
        if outcome.exit_code == EXIT_EMPTY:
            raise Refused("nothing_to_show")
        if outcome.exit_code != 0:
            code = outcome.exit_code
            raise Refused("unreadable", cause=f"blender_signal_{-code}" if code < 0 else f"blender_exit_{code}")
        out = os.path.join(job, "out")
        facts = clean_facts(self._read(os.path.join(out, "facts.json"), self.settings.facts_bytes), kind)
        views = []
        for name in VIEW_NAMES:
            data = self._read(os.path.join(out, f"view-{name}.jpg"), self.settings.view_bytes)
            if not data.startswith(b"\xff\xd8\xff"):
                raise Refused("unreadable", cause="view_not_jpeg")
            views.append({"name": name, "mime": "image/jpeg", "data": base64.b64encode(data).decode("ascii")})
        model = self._read(os.path.join(out, "model.glb"), self.settings.glb_bytes)
        if not model.startswith(b"glTF"):
            raise Refused("unreadable", cause="model_not_glb")
        return {
            "kind": kind,
            "blender": self.settings.blender_version,
            "facts": facts,
            "views": views,
            "glb": base64.b64encode(model).decode("ascii"),
            "stats": stats,
        }

    @staticmethod
    def _read(path, limit):
        try:
            if os.path.islink(path) or not os.path.isfile(path):
                raise Refused("unreadable", cause="output_missing")
            if os.path.getsize(path) > limit:
                raise Refused("output_too_large")
            with open(path, "rb") as handle:
                return handle.read(limit + 1)
        except OSError:
            raise Refused("unreadable", cause="output_unreadable") from None


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "sqag-helper"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60
    _has_place = False  # this request holds one of the service's places

    @property
    def service(self) -> HelperService:
        return self.server.service

    def do_GET(self):
        if self.path != "/healthz":
            return self._refuse(Refused("not_found"))
        self._send(200, {"ok": True, "blender": self.service.settings.blender_version})

    def _checked_headers(self):
        if self.command != "POST" or self.path != "/v1/convert":
            raise Refused("not_found")
        if "Transfer-Encoding" in self.headers:
            raise Refused("bad_request")
        return self.service.check_headers(
            self.headers.get("X-Helper-Kind"), self.headers.get("X-Helper-Time"), self.headers.get("X-Helper-Nonce"),
            self.headers.get("X-Helper-Signature"), self.headers.get("Content-Length"))

    def handle_one_request(self):
        try:
            super().handle_one_request()
        finally:
            self._leave_place()  # a caller told to go on may be gone before its body is read

    def _take_place(self):
        if not self._has_place:
            self.service.take_place()
            self._has_place = True

    def _leave_place(self):
        if self._has_place:
            self._has_place = False
            self.service.leave_place()

    @contextlib.contextmanager
    def _admitted(self):
        """Holds a place for the conversion: the one its go-on took, or one taken now."""
        self._take_place()
        try:
            yield
        finally:
            self._leave_place()

    def handle_expect_100(self):
        """A client that sends "Expect: 100-continue" hears a header or busy refusal before it sends the body.
        Telling it to go on takes its place, so no other request can while the body is on its way."""
        try:
            self._checked_headers()
            self._take_place()
        except Refused as refusal:
            self._note(refusal.status, refusal.code, None, time.monotonic(), refusal.cause)
            self._refuse(refusal)
            return False
        return super().handle_expect_100()

    def do_POST(self):
        started = time.monotonic()
        try:
            length = self._checked_headers()
            kind = self.headers.get("X-Helper-Kind")
            timestamp = self.headers.get("X-Helper-Time")
            nonce = self.headers.get("X-Helper-Nonce")
            signed = self.headers.get("X-Helper-Signature")
            deadline = time.monotonic() + self.service.receive_seconds(timestamp)
            with self._admitted(), self.service.job() as job:
                input_path = os.path.join(job, INPUT_NAMES[kind])
                digest = self._receive(input_path, length, deadline)
                self.service.verify(kind, timestamp, nonce, signed, digest)
                with open(input_path, "rb") as handle:
                    if not kind_matches(kind, handle.read(65536)):
                        raise Refused("wrong_kind")
                result = self.service.convert(kind, input_path, job)
            self._note(200, kind, length, started)
            self._send(200, result)
        except Refused as refusal:
            self._note(refusal.status, refusal.code, None, started, refusal.cause)
            self._refuse(refusal)
        except Exception as error:  # noqa: BLE001 - a fixed, content-free answer; details stay out of logs and replies
            # Only the exception's class name goes to the log: never its message, which may hold names or paths.
            name = type(error).__name__
            self._note(500, "failed", None, started, name if _CAUSE.fullmatch(name) else "other")
            self._refuse(Refused("failed"))

    def _receive(self, path, length, deadline):
        """Reads the body within the deadline: each wait for data is cut to the time left, and read1 takes
        what one wait brings, so a body sent a byte at a time cannot run past it."""
        digest = hashlib.sha256()
        remaining = length
        try:
            with open(path, "wb") as handle:
                while remaining:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise Refused("unauthorised", cause="body_too_slow")
                    self.connection.settimeout(min(self.timeout, left))
                    try:
                        chunk = self.rfile.read1(min(CHUNK, remaining))
                    except TimeoutError:
                        raise Refused("unauthorised", cause="body_too_slow") from None
                    if not chunk:
                        raise Refused("bad_request", cause="body_short")
                    digest.update(chunk)
                    handle.write(chunk)
                    remaining -= len(chunk)
        finally:
            self.connection.settimeout(self.timeout)  # the answer is sent with the usual timeout
        return digest.hexdigest()

    def _refuse(self, refusal):
        self.close_connection = True
        self._send(refusal.status, {"error": refusal.code, "message": refusal.message})

    def _send(self, status, payload):
        body = json.dumps(payload, separators=(",", ":")).encode("ascii")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _note(self, status, label, length, started, cause=None):
        """One content-free line per request: no file names, object names or file content. cause is a fixed
        code naming the check that failed (or an exception's class name), for support."""
        size = f" bytes={length}" if length is not None else ""
        reason = f" cause={cause}" if cause else ""
        sys.stderr.write(
            f"helper status={status} result={label}{reason}{size} seconds={time.monotonic() - started:.1f}\n")

    def log_message(self, *args):
        return


def make_non_dumpable():
    """Other processes of this user (Blender included) then cannot read this process's environment or memory."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise SystemExit("Could not protect the service process.")


def main():
    settings = Settings.from_environ(os.environ)
    os.environ.pop("HELPER_SIGNING_KEY", None)
    make_non_dumpable()
    server = http.server.ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("HELPER_PORT", "8080"))), Handler)
    server.daemon_threads = True
    server.service = HelperService(settings)
    sys.stderr.write(f"helper ready blender={settings.blender_version}\n")
    server.serve_forever()


if __name__ == "__main__":
    main()
