"""The download of the Blender helper's pinned files (scripts/fetch_blender_helper_dist.py).

The real pin (blender_helper/dist.lock) with made-up file content; only the connection is a stand-in, which
answers by host. Nothing here reaches the network.
"""
from __future__ import annotations

import contextlib
import email.message
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.response

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_blender_helper_dist as dist  # noqa: E402

HOME = "download.blender.org"
CONTENT = b"made-up Blender build" * 1000
PINS = dist.entries(dist.LOCK.read_text(encoding="ascii"))
_, NAME, ADDRESS = next(pin for pin in PINS if pin[1].startswith("blender-"))
LOCK_LINE = f"{hashlib.sha256(CONTENT).hexdigest()} {NAME} {ADDRESS}\n"


def headers(length):
    message = email.message.Message()
    message["Content-Length"] = str(length)
    return message


class Hosts:
    """Stands in for urllib's opener: home is what download.blender.org does, rest what any other host does.
    Each is the bytes it sends, an HTTP status it refuses with, an error, or (bytes, declared length)."""

    def __init__(self, home, rest=CONTENT):
        self.home, self.rest, self.asked = home, rest, []

    def __call__(self, request, timeout):
        host = urllib.parse.urlsplit(request.full_url).hostname
        self.asked.append(host)
        does = self.home if host == HOME else self.rest
        if isinstance(does, int):
            raise urllib.error.HTTPError(request.full_url, does, "refused", headers(0), io.BytesIO(b""))
        if isinstance(does, Exception):
            raise does
        body, length = does if isinstance(does, tuple) else (does, len(does))
        return urllib.response.addinfourl(io.BytesIO(body), headers(length), request.full_url, 200)


class FetchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.said = io.StringIO()

    def fetch(self, hosts):
        with contextlib.redirect_stdout(self.said):
            dist.fetch(self.folder, LOCK_LINE, opener=hosts)

    def assertFails(self, hosts):
        with self.assertRaises(SystemExit) as caught:
            self.fetch(hosts)
        self.assertNotIn(caught.exception.code, (None, 0))
        self.assertIn(NAME, str(caught.exception.code))
        self.assertEqual(list(self.folder.iterdir()), [])  # neither the file nor a partial one is left behind
        return str(caught.exception.code)

    def test_the_home_address_is_asked_first_and_alone_when_it_answers(self):
        hosts = Hosts(CONTENT)
        self.fetch(hosts)
        self.assertEqual(hosts.asked, [HOME])
        self.assertEqual([path.name for path in self.folder.iterdir()], [NAME])
        self.fetch(hosts)  # a file already there with the right hash is kept
        self.assertEqual(hosts.asked, [HOME])

    def test_a_runner_the_home_host_turns_away_gets_the_same_file_from_a_mirror(self):
        # Blender's host refuses some GitHub runners with HTTP 403 on every path, so asking it again cannot help.
        for does in (403, 429, 503, urllib.error.URLError("connection refused"), TimeoutError("timed out"),
                     ConnectionResetError("reset"), (CONTENT[:100], len(CONTENT))):
            with self.subTest(does=str(does)[:60]):
                for path in self.folder.iterdir():
                    path.unlink()
                hosts = Hosts(does)
                self.fetch(hosts)
                self.assertEqual(hosts.asked[0], HOME)
                self.assertEqual(len(hosts.asked), 2)
                self.assertEqual((self.folder / NAME).read_bytes(), CONTENT)
                self.assertIn(hosts.asked[1], self.said.getvalue())  # the log names where the file came from

    def test_a_mirror_that_fails_is_passed_over_and_all_failing_fails_the_job(self):
        hosts = Hosts(403, rest=404)
        message = self.assertFails(hosts)
        self.assertGreaterEqual(len(hosts.asked), 3)  # home and more than one mirror
        self.assertEqual(len(set(hosts.asked)), len(hosts.asked))  # each once
        for host in hosts.asked:
            self.assertIn(host, message)
        self.assertIn("403", message)

    def test_a_file_that_does_not_match_its_pin_fails_at_once(self):
        # Wrong bytes are never a refusal: from the home host no mirror is asked, and a mirror's are not used.
        hosts = Hosts(b"something else")
        self.assertIn("SHA-256", self.assertFails(hosts))
        self.assertEqual(hosts.asked, [HOME])
        hosts = Hosts(403, rest=b"something else")
        self.assertIn("SHA-256", self.assertFails(hosts))
        self.assertEqual(len(hosts.asked), 2)

    def test_a_pinned_file_gone_from_the_home_host_fails_at_once(self):
        for status in (404, 410):
            with self.subTest(status=status):
                hosts = Hosts(status)
                self.assertIn(str(status), self.assertFails(hosts))
                self.assertEqual(hosts.asked, [HOME])

    def test_mirrors_are_https_and_keep_the_pinned_path(self):
        addresses = dist.addresses(ADDRESS)
        self.assertEqual(addresses[0], ADDRESS)
        tail = ADDRESS.split("/release/", 1)[1]
        for address in addresses[1:]:
            self.assertTrue(address.startswith("https://"), address)
            self.assertTrue(address.endswith(f"/release/{tail}"), address)
        addon = next(url for _, name, url in PINS if name != NAME)
        self.assertEqual(dist.addresses(addon), [addon])  # the add-on's host has no mirror


if __name__ == "__main__":
    unittest.main()
