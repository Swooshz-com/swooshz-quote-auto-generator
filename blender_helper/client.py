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
import select
import socket
import sys
import time
import urllib.parse

SIGNATURE_VERSION = "sqag-helper-v1"
CONTINUE_WAIT = 10.0
CHUNK = 1024 * 1024
# The largest answer read: four 1 MiB pictures and a 64 MiB .glb in base64 (about 91 MiB), the facts
# (1 MiB) and room for JSON.
MAX_ANSWER_BYTES = 100 * 1024 * 1024


def sign(key: bytes, timestamp: str, kind: str, digest: str) -> str:
    message = f"{SIGNATURE_VERSION}\n{timestamp}\n{kind}\n{digest}".encode("ascii")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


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

    timeout bounds the whole call, every wait included: past it, TimeoutError. An answer without a length
    or longer than max_answer_bytes raises ValueError before it is read."""
    deadline = time.monotonic() + timeout

    def left():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("the helper call ran past its time limit")
        return remaining

    url = urllib.parse.urlsplit(base_url)
    timestamp = str(int(now()))
    connection = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=left())
    try:
        connection.putrequest("POST", url.path.rstrip("/") + "/v1/convert", skip_accept_encoding=True)
        for name, value in (
                ("Content-Type", "application/octet-stream"),
                ("Content-Length", str(len(data))),
                ("Expect", "100-continue"),
                ("X-Helper-Kind", kind),
                ("X-Helper-Time", timestamp),
                ("X-Helper-Signature", sign(key, timestamp, kind, hashlib.sha256(data).hexdigest()))):
            connection.putheader(name, value)
        connection.endheaders()
        if _interim_continue(connection.sock, min(CONTINUE_WAIT, left())) or \
                not select.select([connection.sock], [], [], 0)[0]:
            connection.sock.settimeout(left())  # sendall: the time limit for the whole body
            connection.send(data)
        connection.sock.settimeout(left())
        response = connection.getresponse()
        length = response.getheader("Content-Length", "")
        if not (length.isascii() and length.isdigit() and len(length) <= 12) or int(length) > max_answer_bytes:
            raise ValueError("the helper's answer has no length or is too large")
        body = bytearray()
        while len(body) < int(length):
            connection.sock.settimeout(left())
            chunk = response.read1(min(CHUNK, int(length) - len(body)))
            if not chunk:
                break
            body += chunk
        return response.status, json.loads(bytes(body) or b"{}")
    finally:
        connection.close()


def main(argv):
    base_url, kind, path = argv
    data = sys.stdin.buffer.read() if path == "-" else open(path, "rb").read()
    status, answer = convert(base_url, os.environ["HELPER_SIGNING_KEY"].encode("utf-8"), kind, data)
    json.dump({"status": status, "answer": answer}, sys.stdout)
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
