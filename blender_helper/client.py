"""Signing client for the Blender helper (standard library only): how the app calls it.

    HELPER_SIGNING_KEY=... python client.py http://helper:8080 blend - < booth.blend > answer.json

Prints the helper's JSON answer (or its refusal) and exits 0 on success, 1 on a refusal.
The request carries "Expect: 100-continue", so a refusal from the headers alone (too large, bad signature
format, expired time, busy) arrives before the body is sent instead of as a reset connection.
The app imports convert() from here (webapp/design_converter.py), so the signing has one implementation;
the helper image runs this same file for its container tests.
"""
import hashlib
import hmac
import http.client
import json
import os
import secrets
import select
import socket
import sys
import time
import urllib.parse

SIGNATURE_VERSION = "sqag-helper-v2"
CONTINUE_WAIT = 10.0
CHUNK = 1024 * 1024
# The largest answer read: four 1 MiB pictures and a 64 MiB .glb in base64 (about 91 MiB), the facts
# (1 MiB) and room for JSON.
MAX_ANSWER_BYTES = 100 * 1024 * 1024
# The most "[", "{" and "," characters an answer may hold. The helper caps its facts at 1 MiB, so a real
# answer holds far fewer, and the largest one (91 MiB, plain ASCII) peaks at 182 MiB while parsed. The worst
# 100 MiB answer found within this limit peaks at about 1.4 GiB (traced, the 100 MiB itself not counted): one
# character outside the Basic Multilingual Plane makes Python keep the whole text at 4 bytes a character,
# with 2 Mi nested objects on top; one such string alone is 800 to 1,000 MiB. Without the limit it would be
# higher still: 100 MiB of empty lists alone parses to about 2.2 GiB.
MAX_ANSWER_ITEMS = 2 * 1024 * 1024


def sign(key: bytes, timestamp: str, nonce: str, kind: str, digest: str) -> str:
    message = f"{SIGNATURE_VERSION}\n{timestamp}\n{nonce}\n{kind}\n{digest}".encode("ascii")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


class _DeadlineSocket(socket.socket):
    """A connected socket whose every read and send may take only the time left of the whole call: left()
    gives those seconds, or raises TimeoutError once there are none."""

    def __init__(self, connected, left):
        super().__init__(connected.family, connected.type, connected.proto, fileno=connected.detach())
        self._left = left

    def recv(self, *args):
        self.settimeout(self._left())
        return super().recv(*args)

    def recv_into(self, *args):  # every read of the answer, its status line and headers included
        self.settimeout(self._left())
        return super().recv_into(*args)

    def sendall(self, *args):
        self.settimeout(self._left())  # one limit for everything sent, not one per part
        return super().sendall(*args)


def _interim_continue(sock, wait):
    """True once the helper says "100 Continue" (consumed here); False if it answered finally or stayed quiet."""
    deadline = time.monotonic() + wait
    head = b""
    while len(head) < 12:
        if not select.select([sock], [], [], max(0.0, deadline - time.monotonic()))[0]:
            return False
        head = sock.recv(64, socket.MSG_PEEK)  # peek: a final answer stays for getresponse
        if not head:
            return False
        if len(head) < 12:
            time.sleep(0.01)
    if not head.startswith((b"HTTP/1.1 100", b"HTTP/1.0 100")):
        return False
    seen = b""
    while not seen.endswith(b"\r\n\r\n"):
        byte = sock.recv(1)
        if not byte:
            return False
        seen += byte
    return True


def convert(base_url: str, key: bytes, kind: str, data: bytes, *, timeout: float = 900.0, now=time.time,
            max_answer_bytes: int = MAX_ANSWER_BYTES):
    """Returns (HTTP status, decoded JSON answer).

    timeout bounds the whole call: past it, TimeoutError. Each wait gets only what is left of it
    (_DeadlineSocket), so bytes sent slowly cannot stretch the call. Two waits before the connection is made
    are outside it: looking the name up, and trying each further address of a name that has several.
    ValueError, before the answer is read: it has no length, is longer than max_answer_bytes, or closes the
    connection (Connection: close or HTTP/1.0), which the helper never does. ValueError after: it ended
    early, has more than MAX_ANSWER_ITEMS structure characters, or is nested too deeply to parse.
    Every call signs its own random nonce, so the same file can be sent again at once; only a copied request
    is a replay."""
    deadline = time.monotonic() + timeout

    def left():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("the helper call ran past its time limit")
        return remaining

    url = urllib.parse.urlsplit(base_url)
    timestamp, nonce = str(int(now())), secrets.token_hex(16)
    connection = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=left())
    try:
        connection.connect()
        connection.sock = _DeadlineSocket(connection.sock, left)
        connection.putrequest("POST", url.path.rstrip("/") + "/v1/convert", skip_accept_encoding=True)
        for name, value in (
                ("Content-Type", "application/octet-stream"),
                ("Content-Length", str(len(data))),
                ("Expect", "100-continue"),
                ("X-Helper-Kind", kind),
                ("X-Helper-Time", timestamp),
                ("X-Helper-Nonce", nonce),
                ("X-Helper-Signature", sign(key, timestamp, nonce, kind, hashlib.sha256(data).hexdigest()))):
            connection.putheader(name, value)
        connection.endheaders()
        if _interim_continue(connection.sock, min(CONTINUE_WAIT, left())) or \
                not select.select([connection.sock], [], [], 0)[0]:
            connection.send(data)
        response = connection.getresponse()
        length = response.getheader("Content-Length", "")
        if not (length.isascii() and length.isdigit() and len(length) <= 12) or int(length) > max_answer_bytes:
            raise ValueError("the helper's answer has no length or is too large")
        if response.will_close:
            raise ValueError("the answer closes the connection, so it is not the helper's")
        body = bytearray()
        while len(body) < int(length):
            chunk = response.read1(min(CHUNK, int(length) - len(body)))
            if not chunk:
                raise ValueError("the helper's answer ended early")
            body += chunk
        return response.status, _parsed(body)
    finally:
        connection.close()


def _parsed(body: bytearray):
    """The answer's JSON, its cost bounded before parsing: every list, object and item needs one of the
    counted characters, so MAX_ANSWER_ITEMS caps what the parser builds (strings stay within the byte cap)."""
    if sum(body.count(mark) for mark in (b"[", b"{", b",")) > MAX_ANSWER_ITEMS:
        raise ValueError("the helper's answer has too many parts")
    try:
        return json.loads(body or b"{}")
    except RecursionError:
        raise ValueError("the helper's answer is nested too deeply") from None


def main(argv):
    base_url, kind, path = argv
    data = sys.stdin.buffer.read() if path == "-" else open(path, "rb").read()
    status, answer = convert(base_url, os.environ["HELPER_SIGNING_KEY"].encode("utf-8"), kind, data)
    json.dump({"status": status, "answer": answer}, sys.stdout)
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
