"""Signing client for the Blender helper (standard library only): the reference for how the app calls it.

    HELPER_SIGNING_KEY=... python client.py http://helper:8080 blend - < booth.blend > answer.json

Prints the helper's JSON answer (or its refusal) and exits 0 on success, 1 on a refusal.
"""
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request

SIGNATURE_VERSION = "sqag-helper-v1"


def sign(key: bytes, timestamp: str, kind: str, digest: str) -> str:
    message = f"{SIGNATURE_VERSION}\n{timestamp}\n{kind}\n{digest}".encode("ascii")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def convert(base_url: str, key: bytes, kind: str, data: bytes, *, timeout: float = 900.0, now=time.time):
    """Returns (HTTP status, decoded JSON answer)."""
    timestamp = str(int(now()))
    request = urllib.request.Request(
        base_url.rstrip("/") + "/v1/convert", data=data, method="POST",
        headers={
            "Content-Type": "application/octet-stream",
            "X-Helper-Kind": kind,
            "X-Helper-Time": timestamp,
            "X-Helper-Signature": sign(key, timestamp, kind, hashlib.sha256(data).hexdigest()),
        })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def main(argv):
    base_url, kind, path = argv
    data = sys.stdin.buffer.read() if path == "-" else open(path, "rb").read()
    status, answer = convert(base_url, os.environ["HELPER_SIGNING_KEY"].encode("utf-8"), kind, data)
    json.dump({"status": status, "answer": answer}, sys.stdout)
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
