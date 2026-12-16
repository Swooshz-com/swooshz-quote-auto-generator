"""Weekly check for a newer Blender patch or 3D add-on version than the Blender helper pins.

    python scripts/check_blender_helper_updates.py            # print what it found
    python scripts/check_blender_helper_updates.py --issue    # also open or update the tracking issue

Reads blender_helper/dist.lock for the pinned Blender (blender-X.Y.Z-linux-x64.tar.xz) and the pinned
.3ds add-on (add-on-autodesk-3ds-format-vA.B.C.zip). Then reads two public listings:
Blender's release tags for the pinned X.Y series on projects.blender.org (Blender's own source host, which
names releases vX.Y.Z), and extensions.blender.org's add-on list for the pinned Blender on linux-x64
(the list Blender itself reads, so it holds only versions that run on it). It does not read
download.blender.org: that host answers some of GitHub's runners with a browser check (HTTP 403).
Limit: a release Blender builds but never tags is not seen, so the check says "Up to date." It has happened
once in 147 Linux builds (2.90 to 5.3): 3.3.15, January 2024. docs/current-cicd-status.md has the details.
A newer patch in the pinned series, a newer add-on version, the add-on on the extensions site's block list
(the site then leaves it out of the list), or a pinned version no longer listed is an update to look at. A new
Blender series is not: moving series is a planned change (docs/blender-helper.md, Pinned outside files).

With --issue (the "Blender helper updates" workflow), when there is an update it opens one tracking issue,
or updates the open one with the same title and comments on it when its text changed (an edit alone can go
unseen), through the GitHub CLI (`gh`, using GH_TOKEN). When there is none it writes nothing. A listing or
lock it cannot read is a failure, never "up to date".

Exit codes: 0 checked (up to date, or update reported); 2 the lock, a listing or the issue step failed.
Standard library only.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import http.client
import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "blender_helper" / "dist.lock"
ADDON_ID = "autodesk_3ds_format"
BLENDER_LISTING = "https://projects.blender.org/api/v1/repos/blender/blender/git/refs/tags/v{major}.{minor}."
BLENDER_DOWNLOADS = "https://download.blender.org/release/Blender{major}.{minor}/"
ADDON_LISTING = "https://extensions.blender.org/api/v1/extensions/?blender_version={version}&platform=linux-x64"
ADDON_PAGE = "https://extensions.blender.org/add-ons/autodesk-3ds-format/"
LISTING_HOSTS = ("projects.blender.org", "extensions.blender.org")
ISSUE_TITLE = "Blender helper: pinned Blender or .3ds add-on needs attention"
ISSUE_MARKER = "<!-- sqag-blender-helper-updates -->"
# A plain client name: extensions.blender.org refuses Python's default one.
USER_AGENT = "sqag-blender-helper-update-check/1"
LISTING_LIMIT = 8 * 1024 * 1024
TIMEOUT = 30

_LOCK_LINE = re.compile(r"([0-9a-f]{64}) ([A-Za-z0-9._-]+) (https://\S+)", re.ASCII)
_BLENDER_FILE = re.compile(r"blender-(\d{1,3})\.(\d{1,3})\.(\d{1,3})-linux-x64\.tar\.xz", re.ASCII)
_BLENDER_TAG = re.compile(r"refs/tags/v(\d{1,3})\.(\d{1,3})\.(\d{1,3})", re.ASCII)
_ADDON_FILE = re.compile(r"add-on-autodesk-3ds-format-v(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.zip", re.ASCII)
_VERSION = re.compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})", re.ASCII)


class CheckFailed(Exception):
    """Something the check needs could not be read. Never treated as "up to date"."""


def text_version(version):
    return ".".join(str(part) for part in version)


@dataclass(frozen=True)
class Pinned:
    blender: tuple
    addon: tuple

    @classmethod
    def from_lock(cls, text):
        blender, addon = [], []
        for line in text.splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            match = _LOCK_LINE.fullmatch(line.strip())
            if not match:
                raise CheckFailed("dist.lock has a line this check cannot read")
            name = match.group(2)
            for pattern, found in ((_BLENDER_FILE, blender), (_ADDON_FILE, addon)):
                version = pattern.fullmatch(name)
                if version:
                    found.append(tuple(int(part) for part in version.groups()))
        if len(blender) != 1 or len(addon) != 1:
            raise CheckFailed("dist.lock must pin exactly one Blender and one .3ds add-on")
        return cls(blender[0], addon[0])


@dataclass(frozen=True)
class Findings:
    pinned: Pinned
    newest_blender: tuple
    newest_addon: tuple | None  # None only when the add-on is on the block list and so not listed
    addon_blocked: bool

    @property
    def updates(self):
        found = []
        pinned = self.pinned
        if self.newest_blender > pinned.blender:
            found.append(f"Blender {text_version(self.newest_blender)} is out "
                         f"(pinned: {text_version(pinned.blender)}).")
        elif self.newest_blender < pinned.blender:
            found.append(f"The pinned Blender {text_version(pinned.blender)} is no longer listed; the newest "
                         f"listed in its series is {text_version(self.newest_blender)}.")
        if self.addon_blocked:
            found.append("The .3ds add-on is on the extensions site's block list.")
        if self.newest_addon is not None and self.newest_addon > pinned.addon:
            found.append(f"The .3ds add-on {text_version(self.newest_addon)} is out "
                         f"(pinned: {text_version(pinned.addon)}).")
        elif self.newest_addon is not None and self.newest_addon < pinned.addon:
            found.append(f"The pinned .3ds add-on {text_version(pinned.addon)} is no longer listed for Blender "
                         f"{text_version(pinned.blender)}; the newest listed is {text_version(self.newest_addon)}.")
        return found

    def issue_body(self):
        major, minor = self.pinned.blender[:2]
        lines = [ISSUE_MARKER, "The weekly Blender helper update check found:", ""]
        lines += [f"- {item}" for item in self.updates]
        lines += [
            "",
            "The helper opens untrusted 3D files with Blender and this add-on, so patch releases matter.",
            "Follow \"Pinned outside files\" in `docs/blender-helper.md`: update `blender_helper/dist.lock`"
            " (and the Dockerfile's version and file names), read the add-on's source changes first, and let"
            " the `Blender helper` CI job rebuild and test the image.",
            "",
            f"- Blender {major}.{minor} downloads: {BLENDER_DOWNLOADS.format(major=major, minor=minor)}",
            f"- Add-on page: {ADDON_PAGE}",
            "",
            "This issue is updated, with a comment when its text changes, by the \"Blender helper updates\""
            " workflow while updates are pending. Close it once the pins are current.",
        ]
        return "\n".join(lines) + "\n"

    def change_comment(self):
        return "\n".join(["The weekly check's findings changed. It now finds:", "",
                          *(f"- {item}" for item in self.updates)]) + "\n"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could leave the two listing hosts, so it is reported as a failure (HTTP 30x), not followed."""

    def redirect_request(self, *args):
        return None


class Listings:
    """Reads a public listing from one of LISTING_HOSTS over HTTPS, size-capped.

    `handlers` are extra urllib handlers; the test suite passes a stand-in for the connection.
    """

    def __init__(self, handlers=()):
        self._opener = urllib.request.build_opener(_NoRedirect, *handlers)

    def get(self, url):
        address = urllib.parse.urlsplit(url)
        if address.scheme != "https" or address.netloc not in LISTING_HOSTS:
            raise CheckFailed("the listing address is not one this check reads")
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with self._opener.open(request, timeout=TIMEOUT) as response:
                data = response.read(LISTING_LIMIT + 1)
        except urllib.error.HTTPError as error:
            raise CheckFailed(f"could not read {url} (HTTP {error.code})") from None
        except (OSError, http.client.HTTPException) as error:
            raise CheckFailed(f"could not read {url} ({type(error).__name__})") from None
        if len(data) > LISTING_LIMIT:
            raise CheckFailed(f"{url} is larger than this check reads")
        return data.decode("utf-8", errors="replace")


def newest_blender(listing, series):
    """The newest release of the pinned series from the release tags on Blender's source host."""
    try:
        tags = json.loads(listing)
    except ValueError:
        raise CheckFailed("the Blender release tags are not JSON") from None
    if not isinstance(tags, list) or not all(isinstance(tag, dict) and isinstance(tag.get("ref"), str)
                                             for tag in tags):
        raise CheckFailed("the Blender release tags are not in the expected shape")
    matches = [_BLENDER_TAG.fullmatch(tag["ref"]) for tag in tags]  # other tags (release candidates) are ignored
    versions = {tuple(int(part) for part in match.groups()) for match in matches if match}
    in_series = {version for version in versions if version[:2] == series}
    if not in_series:
        raise CheckFailed("the Blender release tags name no release of the pinned series")
    return max(in_series)


def newest_addon(listing):
    """(newest listed version or None, on the block list) for the .3ds add-on from the extensions site's JSON list.

    The site sends block-list items as objects ({"id": ..., "reason": ...}) and leaves a blocked extension out
    of "data", so a blocked add-on has no listed version. The reason text is not kept: no listing text reaches
    the issue or the log.
    """
    try:
        document = json.loads(listing)
    except ValueError:
        raise CheckFailed("the extensions listing is not JSON") from None
    entries = document.get("data") if isinstance(document, dict) else None
    blocklist = document.get("blocklist") if isinstance(document, dict) else None
    if not isinstance(entries, list) or not isinstance(blocklist, list):
        raise CheckFailed("the extensions listing is not in the expected shape")
    blocked = False
    for item in blocklist:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise CheckFailed("the extensions listing has a block-list item this check cannot read")
        blocked = blocked or item["id"] == ADDON_ID
    versions = set()
    for entry in entries:
        if isinstance(entry, dict) and entry.get("id") == ADDON_ID:
            match = _VERSION.fullmatch(entry.get("version") if isinstance(entry.get("version"), str) else "")
            if not match:
                raise CheckFailed("the extensions listing gives the add-on a version this check cannot read")
            versions.add(tuple(int(part) for part in match.groups()))
    if not versions and not blocked:
        raise CheckFailed("the extensions listing does not list the .3ds add-on for the pinned Blender")
    return (max(versions) if versions else None), blocked


def check(lock_text, listings):
    pinned = Pinned.from_lock(lock_text)
    major, minor, _ = pinned.blender
    blender = newest_blender(listings.get(BLENDER_LISTING.format(major=major, minor=minor)), (major, minor))
    addon, blocked = newest_addon(listings.get(ADDON_LISTING.format(version=text_version(pinned.blender))))
    return Findings(pinned, blender, addon, blocked)


class GitHubIssues:
    """The tracking issue through the GitHub CLI (`gh`, authenticated by GH_TOKEN, repository from GH_REPO)."""

    def __init__(self, run=subprocess.run):
        self._run = run

    def _gh(self, *args, body=None):
        try:
            result = self._run(["gh", *args], input=body, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise CheckFailed(f"gh {args[0]} {args[1]} could not run ({type(error).__name__})") from None
        if result.returncode != 0:
            raise CheckFailed(f"gh {args[0]} {args[1]} failed ({result.returncode})")
        return result.stdout

    def find_open(self, title):
        """(number, body) of the open issue with exactly this title, or None."""
        output = self._gh("issue", "list", "--state", "open", "--search", f'"{title}" in:title',
                          "--json", "number,title,body", "--limit", "50")
        try:
            listed = json.loads(output)
        except ValueError:
            raise CheckFailed("gh issue list gave an answer this check cannot read") from None
        if not isinstance(listed, list):
            raise CheckFailed("gh issue list gave an answer this check cannot read")
        matches = [item for item in listed if isinstance(item, dict) and item.get("title") == title
                   and isinstance(item.get("number"), int)]
        if not matches:
            return None
        first = min(matches, key=lambda item: item["number"])
        return first["number"], first.get("body") or ""

    def create(self, title, body):
        self._gh("issue", "create", "--title", title, "--body-file", "-", body=body)

    def update(self, number, body):
        self._gh("issue", "edit", str(number), "--body-file", "-", body=body)

    def comment(self, number, body):
        self._gh("issue", "comment", str(number), "--body-file", "-", body=body)


def report(findings, issues=None, out=None):
    """Prints the findings; with issues, opens or updates the tracking issue when there is an update."""
    out = out or sys.stdout
    pinned = findings.pinned
    out.write(f"Pinned: Blender {text_version(pinned.blender)}, .3ds add-on {text_version(pinned.addon)}\n")
    addon = "not listed" if findings.newest_addon is None else text_version(findings.newest_addon)
    out.write(f"Newest: Blender {text_version(findings.newest_blender)}, .3ds add-on {addon}\n")
    if not findings.updates:
        out.write("Up to date.\n")
        return "up_to_date"
    for item in findings.updates:
        out.write(f"Update: {item}\n")
    if issues is None:
        return "reported"
    body = findings.issue_body()
    existing = issues.find_open(ISSUE_TITLE)
    if existing is None:
        issues.create(ISSUE_TITLE, body)
        out.write("Opened the tracking issue.\n")
        return "opened"
    number, current = existing
    if current.replace("\r\n", "\n") == body:
        out.write(f"Tracking issue #{number} already says this.\n")
        return "unchanged"
    # Comment first: if the edit then fails, the next run still sees a changed text and comments again.
    issues.comment(number, findings.change_comment())
    issues.update(number, body)
    out.write(f"Updated tracking issue #{number} and commented on it.\n")
    return "updated"


def main(argv=None, listings=None, issues=None):
    parser = argparse.ArgumentParser(description="Check for newer Blender and .3ds add-on versions.")
    parser.add_argument("--issue", action="store_true", help="open or update the tracking issue")
    args = parser.parse_args(argv)
    try:
        findings = check(LOCK.read_text(encoding="utf-8"), listings or Listings())
        report(findings, (issues or GitHubIssues()) if args.issue else None)
    except CheckFailed as failure:
        sys.stderr.write(f"Blender helper update check failed: {failure}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
