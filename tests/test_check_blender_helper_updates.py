"""The weekly Blender helper update check (scripts/check_blender_helper_updates.py) and its workflow.

Listings are stand-ins shaped like the real ones (the release tags on projects.blender.org and the extensions
site's JSON list); the web reader runs for real with only the connection replaced; the GitHub CLI is a recorded
stand-in. Nothing here reaches the network or GitHub.
"""
from __future__ import annotations

import contextlib
import email.message
import http.client
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest import mock
import urllib.error
import urllib.request
import urllib.response

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_blender_helper_updates as updates  # noqa: E402

LOCK = (ROOT / "blender_helper" / "dist.lock").read_text(encoding="utf-8")
WORKFLOW = ROOT / ".github" / "workflows" / "blender-helper-updates.yml"


def tag_ref(name):
    api = "https://projects.blender.org/api/v1/repos/blender/blender/git"
    return {"ref": f"refs/tags/{name}", "url": f"{api}/refs/tags/{name}",
            "object": {"type": "commit", "sha": "a" * 40, "url": f"{api}/commits/{'a' * 40}"}}


def blender_listing(*patches, series="5.2", more=()):
    """The forge's answer for the tags that start with the series, as Blender names its releases (v5.2.5)."""
    return json.dumps([tag_ref(f"v{series}.{patch}") for patch in patches] + list(more))


def addon_entry(version):
    return {
        "id": "autodesk_3ds_format", "schema_version": "1.0.0", "name": "Autodesk 3D Studio (.3ds)",
        "version": version, "type": "add-on", "blender_version_min": "4.2.0", "maintainer": "NRGSille",
        "archive_hash": "sha256:" + "b" * 64, "archive_size": 209342,
        "archive_url": f"https://extensions.blender.org/download/sha256:{'b' * 64}/add-on-autodesk-3ds-format-v{version}.zip",
        "license": ["SPDX:GPL-3.0-or-later"], "permissions": {"files": "Import-Export Autodesk 3DS files"},
    }


def addon_listing(*versions, blocked=()):
    """The extensions site's listing. As the site builds it (extensions-website extensions/views/api.py,
    ExtensionsAPIView.get), each block-list item is an object, and a blocked extension is not in "data"
    (only approved, listed extensions are), so pass no version for a blocked add-on."""
    other = {"id": "another_addon", "version": "9.9.9", "type": "add-on"}
    return json.dumps({"version": "v1", "blocklist": [{"id": name, "reason": "Blocked by staff"} for name in blocked],
                       "data": [other] + [addon_entry(version) for version in versions]})


class FakeListings:
    def __init__(self, blender, addon):
        self.pages = {"projects.blender.org": blender, "extensions.blender.org": addon}
        self.asked = []

    def get(self, url):
        self.asked.append(url)
        page = self.pages[url.split("/")[2]]
        if isinstance(page, Exception):
            raise page
        return page


class FakeIssues:
    def __init__(self, existing=None):
        self.existing = existing
        self.calls = []

    def find_open(self, title):
        self.calls.append(("find", title))
        return self.existing

    def create(self, title, body):
        self.calls.append(("create", title, body))

    def update(self, number, body):
        self.calls.append(("update", number, body))

    def comment(self, number, body):
        self.calls.append(("comment", number, body))


def run_check(blender, addon, issues=None, lock=LOCK):
    out = io.StringIO()
    findings = updates.check(lock, FakeListings(blender, addon))
    return updates.report(findings, issues, out), out.getvalue(), findings


class UpdateCheckTests(unittest.TestCase):
    def test_reads_the_pins_from_the_real_lock(self):
        pinned = updates.Pinned.from_lock(LOCK)
        self.assertEqual((pinned.blender, pinned.addon), ((5, 2, 5), (3, 0, 2)))
        listings = FakeListings(blender_listing(5), addon_listing("3.0.2"))
        updates.check(LOCK, listings)
        self.assertEqual(listings.asked, [
            "https://projects.blender.org/api/v1/repos/blender/blender/git/refs/tags/v5.2.",
            "https://extensions.blender.org/api/v1/extensions/?blender_version=5.2.5&platform=linux-x64",
        ])

    def test_same_versions_are_quiet_and_write_nothing(self):
        issues = FakeIssues()
        outcome, text, _ = run_check(blender_listing(4, 5), addon_listing("3.0.1", "3.0.2"), issues)
        self.assertEqual(outcome, "up_to_date")
        self.assertIn("Up to date.", text)
        self.assertEqual(issues.calls, [])

    def test_newer_blender_patch_opens_one_tracking_issue(self):
        issues = FakeIssues()
        outcome, text, _ = run_check(blender_listing(4, 5, 6), addon_listing("3.0.2"), issues)
        self.assertEqual(outcome, "opened")
        self.assertIn("Update: Blender 5.2.6 is out (pinned: 5.2.5).", text)
        (_, title), (kind, created_title, body) = issues.calls
        self.assertEqual((kind, created_title, title), ("create", updates.ISSUE_TITLE, updates.ISSUE_TITLE))
        self.assertTrue(body.startswith(updates.ISSUE_MARKER))
        self.assertIn("- Blender 5.2.6 is out (pinned: 5.2.5).", body)
        self.assertIn("https://download.blender.org/release/Blender5.2/", body)
        self.assertNotIn("add-on 3.0", body)

    def test_a_two_digit_patch_is_newer_than_a_one_digit_one(self):
        # Long-term series reach two digits (4.2.23). As text, "5.2.9" sorts after "5.2.10".
        pinned_at_9 = LOCK.replace("blender-5.2.5-", "blender-5.2.9-")
        _, text, findings = run_check(blender_listing(10, 5, 9), addon_listing("3.0.2"), lock=pinned_at_9)
        self.assertEqual(findings.updates, ["Blender 5.2.10 is out (pinned: 5.2.9)."])
        self.assertNotIn("Up to date.", text)
        _, _, findings = run_check(blender_listing(5), addon_listing("3.0.9", "3.0.10"))
        self.assertEqual(findings.updates, ["The .3ds add-on 3.0.10 is out (pinned: 3.0.2)."])

    def test_newer_add_on_is_an_update(self):
        _, text, findings = run_check(blender_listing(5), addon_listing("3.0.2", "3.1.0"))
        self.assertEqual(findings.updates, ["The .3ds add-on 3.1.0 is out (pinned: 3.0.2)."])

    def test_a_blocked_add_on_in_the_sites_real_shape_opens_the_issue(self):
        # The site lists the blocked add-on only in "blocklist", as an object, and leaves it out of "data".
        issues = FakeIssues()
        outcome, text, findings = run_check(blender_listing(5), addon_listing(blocked=["autodesk_3ds_format"]),
                                            issues)
        self.assertEqual(findings.updates, ["The .3ds add-on is on the extensions site's block list."])
        self.assertEqual(outcome, "opened")
        self.assertIn("Newest: Blender 5.2.5, .3ds add-on not listed", text)
        self.assertIn("- The .3ds add-on is on the extensions site's block list.", issues.calls[-1][2])
        self.assertNotIn("Blocked by staff", issues.calls[-1][2])  # no listing text reaches the issue
        # Another add-on's block is not ours.
        _, _, findings = run_check(blender_listing(5), addon_listing("3.0.2", blocked=["another_addon"]))
        self.assertEqual(findings.updates, [])

    def test_every_block_list_item_is_read(self):
        ours, other, third = "autodesk_3ds_format", "another_addon", "third_addon"
        for names in ((ours, other), (other, ours), (other, ours, third)):
            with self.subTest(names=names):
                _, _, findings = run_check(blender_listing(5), addon_listing(blocked=names))
                self.assertEqual(findings.updates, ["The .3ds add-on is on the extensions site's block list."])
        _, _, findings = run_check(blender_listing(5), addon_listing("3.0.2", blocked=(other, third)))
        self.assertEqual(findings.updates, [])
        # An unreadable item after ours still fails: the list is not what this check knows.
        document = json.loads(addon_listing(blocked=(ours, other)))
        del document["blocklist"][1]["id"]
        with self.assertRaises(updates.CheckFailed):
            run_check(blender_listing(5), json.dumps(document))

    def test_unreadable_block_list_items_fail(self):
        entry = addon_entry("3.0.2")
        for item in ("autodesk_3ds_format", {"reason": "Blocked by staff"}, {"id": 7, "reason": "x"}, None):
            with self.subTest(item=item):
                listing = json.dumps({"version": "v1", "blocklist": [item], "data": [entry]})
                with self.assertRaises(updates.CheckFailed):
                    run_check(blender_listing(5), listing)

    def test_a_pin_no_longer_listed_is_reported_not_up_to_date(self):
        # The pinned add-on 3.0.2 pulled (the site lists one version per add-on: the newest that runs).
        issues = FakeIssues()
        outcome, text, findings = run_check(blender_listing(5), addon_listing("3.0.1"), issues)
        self.assertEqual(findings.updates, [
            "The pinned .3ds add-on 3.0.2 is no longer listed for Blender 5.2.5; the newest listed is 3.0.1."])
        self.assertEqual(outcome, "opened")
        self.assertNotIn("Up to date.", text)
        # The pinned Blender 5.2.5's release tag removed.
        outcome, text, findings = run_check(blender_listing(3, 4), addon_listing("3.0.2"), FakeIssues())
        self.assertEqual(findings.updates, [
            "The pinned Blender 5.2.5 is no longer listed; the newest listed in its series is 5.2.4."])
        self.assertEqual(outcome, "opened")
        self.assertNotIn("Up to date.", text)

    def test_open_issue_is_updated_only_when_its_text_changes_and_a_comment_says_so(self):
        _, _, findings = run_check(blender_listing(6), addon_listing(blocked=["autodesk_3ds_format"]))
        body = findings.issue_body()
        same = FakeIssues(existing=(812, body.replace("\n", "\r\n")))  # GitHub may hand the body back with CRLF
        self.assertEqual(updates.report(findings, same, io.StringIO()), "unchanged")
        self.assertEqual([call[0] for call in same.calls], ["find"])
        older = FakeIssues(existing=(812, updates.ISSUE_MARKER + "\nBlender 5.2.6 was out.\n"))
        self.assertEqual(updates.report(findings, older, io.StringIO()), "updated")
        # The comment goes first: if the edit then fails, next week's run tells watchers again, never not at all.
        self.assertEqual([call[0] for call in older.calls], ["find", "comment", "update"])
        (_, number, comment), update = older.calls[1:]
        self.assertEqual(number, 812)
        self.assertIn("- Blender 5.2.6 is out (pinned: 5.2.5).", comment)
        self.assertIn("- The .3ds add-on is on the extensions site's block list.", comment)
        self.assertLess(len(comment), len(body))
        self.assertEqual(update, ("update", 812, body))

    def test_the_issue_title_fits_every_case(self):
        # One title for all: a newer version, a blocked add-on and a pin no longer listed.
        self.assertEqual(updates.ISSUE_TITLE, "Blender helper: pinned Blender or .3ds add-on needs attention")
        cases = ((blender_listing(6), addon_listing("3.0.2")), (blender_listing(5), addon_listing("3.1.0")),
                 (blender_listing(5), addon_listing(blocked=["autodesk_3ds_format"])),
                 (blender_listing(4), addon_listing("3.0.1")))
        for blender, addon in cases:
            issues = FakeIssues()
            _, _, findings = run_check(blender, addon, issues)
            with self.subTest(findings.updates):
                self.assertEqual(issues.calls[-1][:2], ("create", updates.ISSUE_TITLE))

    def test_other_series_and_odd_names_are_ignored(self):
        listing = blender_listing(5, more=[tag_ref(name) for name in (
            "v5.3.0", "v15.2.7", "v5.2.99999", "v5.2.7-rc1", "v5.2.8.1", "v5.2", "5.2.9", "v5.2.9\n")])
        _, _, findings = run_check(listing, addon_listing("3.0.2"))
        self.assertEqual(findings.newest_blender, (5, 2, 5))
        self.assertEqual(findings.updates, [])

    def test_anything_unreadable_fails_and_is_never_up_to_date(self):
        cases = {
            "listing unreachable": (updates.CheckFailed("could not read (URLError)"), addon_listing("3.0.2")),
            "no build of the series": (blender_listing(0, series="5.3"), addon_listing("3.0.2")),
            "empty page": ("", addon_listing("3.0.2")),
            "no tags": ("[]", addon_listing("3.0.2")),
            "tags not JSON": ("<html>Just a moment...</html>", addon_listing("3.0.2")),
            "tags wrong shape": (json.dumps({"message": "not found"}), addon_listing("3.0.2")),
            "a tag without a name": (blender_listing(5, more=[{"object": {}}]), addon_listing("3.0.2")),
            "a tag that is not an object": (blender_listing(5, more=["refs/tags/v5.2.6"]), addon_listing("3.0.2")),
            "extensions not JSON": (blender_listing(5), "<html>maintenance</html>"),
            "extensions wrong shape": (blender_listing(5), json.dumps({"data": "x", "blocklist": []})),
            "no blocklist": (blender_listing(5), json.dumps({"data": [addon_entry("3.0.2")]})),
            "add-on not listed": (blender_listing(5), addon_listing()),
            "odd add-on version": (blender_listing(5), addon_listing("3.0.2", "3.1")),
            "add-on unreachable": (blender_listing(5), updates.CheckFailed("could not read (TimeoutError)")),
        }
        for name, (blender, addon) in cases.items():
            with self.subTest(name):
                with self.assertRaises(updates.CheckFailed):
                    run_check(blender, addon, FakeIssues())
        for lock in (LOCK + LOCK.splitlines()[2] + "\n", LOCK + "not a lock line\n",
                     "\n".join(line for line in LOCK.splitlines() if "add-on" not in line)):
            with self.subTest(lock=lock[-40:]):
                with self.assertRaises(updates.CheckFailed):
                    updates.Pinned.from_lock(lock)

    def test_main_exits_2_on_a_failure_and_writes_no_issue(self):
        issues = FakeIssues()
        stderr = io.StringIO()
        original, sys.stderr = sys.stderr, stderr
        try:
            code = updates.main(["--issue"], FakeListings(updates.CheckFailed("could not read (URLError)"),
                                                           addon_listing("3.0.2")), issues)
        finally:
            sys.stderr = original
        self.assertEqual(code, 2)
        self.assertIn("Blender helper update check failed", stderr.getvalue())
        self.assertEqual(issues.calls, [])

    def test_main_touches_the_issue_only_with_the_flag(self):
        listings = FakeListings(blender_listing(6), addon_listing("3.0.2"))
        issues = FakeIssues()
        original, sys.stdout = sys.stdout, io.StringIO()
        try:
            self.assertEqual(updates.main([], listings, issues), 0)
            self.assertEqual(issues.calls, [])
            self.assertEqual(updates.main(["--issue"], listings, issues), 0)
        finally:
            sys.stdout = original
        self.assertEqual([call[0] for call in issues.calls], ["find", "create"])


class Body(io.BytesIO):
    """An answer's body: counts the bytes taken and, like a real one, cannot be read once closed. With an
    error, the connection fails partway: the bytes arrive, then reading on raises it."""

    def __init__(self, data, error=None):
        super().__init__(data)
        self.error = error
        self.taken = 0

    def read(self, size=-1):
        data = super().read(size)
        self.taken += len(data)
        if self.error and (size < 0 or len(data) < size):
            raise self.error
        return data


class FakeWeb(urllib.request.HTTPSHandler):
    """Answers HTTPS requests in place of the network; urllib's own status and redirect handling still runs.

    `answers` maps an address to (status, headers, body), or to an error raised while connecting. The body is
    bytes, or a Body that fails partway.
    """

    def __init__(self, answers):
        super().__init__()
        self.answers = answers
        self.asked = []
        self.sent = []

    def https_open(self, request):
        self.asked.append((request.full_url, request.get_header("User-agent"), request.timeout))
        answer = self.answers[request.full_url]
        if isinstance(answer, Exception):
            raise answer
        status, headers, body = answer
        message = email.message.Message()
        for name, value in headers.items():
            message[name] = value
        stream = body if isinstance(body, Body) else Body(body)
        self.sent.append(stream)
        response = urllib.response.addinfourl(stream, message, request.full_url, status)
        response.msg = "stand-in"
        return response


class WebReaderTests(unittest.TestCase):
    URL = "https://extensions.blender.org/api/v1/extensions/?blender_version=5.2.5&platform=linux-x64"

    def read(self, answers, url=URL):
        self.web = FakeWeb(answers)
        return updates.Listings([self.web]).get(url)

    def test_reads_a_listing_with_a_plain_name_and_a_time_limit(self):
        self.assertEqual(self.read({self.URL: (200, {}, b'{"data": []}')}), '{"data": []}')
        self.assertEqual(self.web.asked, [(self.URL, updates.USER_AGENT, updates.TIMEOUT)])

    def test_only_the_two_listing_hosts_are_read_and_only_over_https(self):
        for url in ("http://projects.blender.org/api/v1/repos/blender/blender/git/refs/tags/v5.2.",
                    "https://example.com/", "https://extensions.blender.org.example.com/",
                    "https://extensions.blender.org@example.com/", "https://extensions.blender.org:8443/", "file:///x"):
            with self.subTest(url=url):
                with self.assertRaisesRegex(updates.CheckFailed, "not one this check reads"):
                    self.read({url: (200, {}, b"{}")}, url)
                self.assertEqual(self.web.asked, [])

    def test_a_redirect_is_refused_and_not_followed(self):
        for target in ("https://example.com/list", "https://extensions.blender.org/elsewhere"):
            with self.subTest(target=target):
                with self.assertRaisesRegex(updates.CheckFailed, r"\(HTTP 302\)"):
                    self.read({self.URL: (302, {"Location": target}, b""), target: (200, {}, b"{}")})
                self.assertEqual([url for url, _, _ in self.web.asked], [self.URL])

    def test_a_listing_over_the_size_cap_is_refused_unread(self):
        with mock.patch.object(updates, "LISTING_LIMIT", 64):
            self.assertEqual(self.read({self.URL: (200, {}, b"x" * 64)}), "x" * 64)
            with self.assertRaisesRegex(updates.CheckFailed, "larger than this check reads"):
                self.read({self.URL: (200, {}, b"x" * 5000)})
            self.assertEqual(self.web.sent[0].taken, 65)  # it stopped one byte past the cap

    def test_a_failed_connection_is_a_failed_check(self):
        for error in (urllib.error.URLError("no route"), TimeoutError("slow"), ConnectionResetError("gone"),
                      http.client.BadStatusLine("junk")):
            with self.subTest(type(error).__name__):
                with self.assertRaisesRegex(updates.CheckFailed, r"could not read .* \((\w+Error|BadStatusLine)\)"):
                    self.read({self.URL: error})

    def test_a_connection_lost_partway_through_the_answer_is_a_failed_check(self):
        tags = updates.BLENDER_LISTING.format(major=5, minor=2)
        first_bytes = blender_listing(4, 5).encode("utf-8")[:200]
        for error in (ConnectionResetError("gone"), TimeoutError("slow"), http.client.IncompleteRead(b"", 900)):
            name = type(error).__name__
            with self.subTest(name):
                web = FakeWeb({tags: (200, {}, Body(first_bytes, error))})
                issues, out, stderr = FakeIssues(), io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(stderr):
                    code = updates.main(["--issue"], updates.Listings([web]), issues)
                self.assertEqual(web.sent[0].taken, len(first_bytes))  # it failed while reading, not connecting
                self.assertEqual(code, 2)
                self.assertEqual(stderr.getvalue(),
                                 f"Blender helper update check failed: could not read {tags} ({name})\n")
                self.assertEqual((out.getvalue(), issues.calls), ("", []))

    def test_a_refusal_names_its_http_status(self):
        for code in (403, 429, 503):
            with self.subTest(code=code):
                with self.assertRaisesRegex(updates.CheckFailed, rf"could not read .*\(HTTP {code}\)"):
                    self.read({self.URL: (code, {}, b"refused")})


class GitHubIssuesTests(unittest.TestCase):
    def recorder(self, outputs):
        calls = []

        def run(argv, **kwargs):
            calls.append((argv, kwargs.get("input")))
            code, out = outputs.pop(0)
            return subprocess.CompletedProcess(argv, code, stdout=out, stderr="")

        return calls, run

    def test_finds_the_exact_title_and_sends_bodies_on_standard_input(self):
        listed = [{"number": 9, "title": updates.ISSUE_TITLE + " (old)", "body": "x"},
                  {"number": 31, "title": updates.ISSUE_TITLE, "body": "b31"},
                  {"number": 12, "title": updates.ISSUE_TITLE, "body": "b12"}]
        calls, run = self.recorder([(0, json.dumps(listed)), (0, ""), (0, ""), (0, "")])
        issues = updates.GitHubIssues(run)
        self.assertEqual(issues.find_open(updates.ISSUE_TITLE), (12, "b12"))
        issues.update(12, "new body")
        issues.create(updates.ISSUE_TITLE, "first body")
        issues.comment(12, "what changed")
        self.assertEqual(calls[0][0][:4], ["gh", "issue", "list", "--state"])
        self.assertIn(f'"{updates.ISSUE_TITLE}" in:title', calls[0][0])
        self.assertEqual(calls[1], (["gh", "issue", "edit", "12", "--body-file", "-"], "new body"))
        self.assertEqual(calls[2], (["gh", "issue", "create", "--title", updates.ISSUE_TITLE, "--body-file", "-"],
                                    "first body"))
        self.assertEqual(calls[3], (["gh", "issue", "comment", "12", "--body-file", "-"], "what changed"))

    def test_no_match_failures_and_unreadable_answers(self):
        _, run = self.recorder([(0, json.dumps([{"number": 3, "title": "Something else"}]))])
        self.assertIsNone(updates.GitHubIssues(run).find_open(updates.ISSUE_TITLE))
        for output in ((1, ""), (0, "not json"), (0, json.dumps({"number": 1}))):
            with self.subTest(output=output):
                _, run = self.recorder([output])
                with self.assertRaises(updates.CheckFailed):
                    updates.GitHubIssues(run).find_open(updates.ISSUE_TITLE)

        def missing_gh(argv, **kwargs):
            raise FileNotFoundError("gh")

        with self.assertRaises(updates.CheckFailed):
            updates.GitHubIssues(missing_gh).create(updates.ISSUE_TITLE, "body")

    def test_a_failed_issue_write_fails_the_run(self):
        # gh exits non-zero with empty output, as on a 403 when the token lacks issue write.
        # A failed comment stops before the edit, so the next run still sees a changed text and comments.
        old = [{"number": 12, "title": updates.ISSUE_TITLE, "body": "old"}]
        for existing, answers, verb in (([], [(1, "")], "create"), (old, [(1, "")], "comment"),
                                        (old, [(0, ""), (1, "")], "edit")):
            with self.subTest(verb=verb):
                calls, run = self.recorder([(0, json.dumps(existing)), *answers])
                listings = FakeListings(blender_listing(6), addon_listing("3.0.2"))
                stderr = io.StringIO()
                original = sys.stdout, sys.stderr
                sys.stdout, sys.stderr = io.StringIO(), stderr
                try:
                    code = updates.main(["--issue"], listings, updates.GitHubIssues(run))
                finally:
                    sys.stdout, sys.stderr = original
                self.assertEqual(calls[-1][0][2], verb)
                self.assertEqual(len(calls), 1 + len(answers))
                self.assertEqual(code, 2)
                self.assertIn(f"gh issue {verb} failed (1)", stderr.getvalue())


class WorkflowTests(unittest.TestCase):
    """The workflow runs weekly and on demand, and only its one job may write issues."""

    def test_schedule_and_least_privilege(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertIn("  schedule:", lines)
        self.assertIn("  workflow_dispatch:", lines)
        self.assertNotIn("pull_request", text)  # never runs code from a pull request with write access
        # Nothing by default: one permission named as none sets every unnamed one to none too.
        self.assertRegex(text, r"(?m)^permissions:\n  contents: none\n(?!  )")
        self.assertEqual([line.strip() for line in lines if line.strip().endswith(": write")], ["issues: write"])
        self.assertEqual(len(re.findall(r"(?m)^  [a-z0-9_-]+:\n    name:", text)), 1)  # one job
        for use in re.findall(r"uses: (\S+)", text):
            with self.subTest(use=use):
                self.assertRegex(use, r"@[0-9a-f]{40}\Z")  # actions pinned to a full commit
        self.assertIn("persist-credentials: false", text)
        # It writes the issue unless someone running it by hand ticks "report only" (off by default, and empty
        # on the schedule), which is how a change to the check is tried from its branch.
        self.assertIn("python scripts/check_blender_helper_updates.py ${{ !inputs.report_only && '--issue' || '' }}",
                      text)
        self.assertRegex(text, r"report_only:\n +description: [^\n]+\n +type: boolean\n +default: false\n")


if __name__ == "__main__":
    unittest.main()
