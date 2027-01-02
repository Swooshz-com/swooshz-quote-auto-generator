"""Staff release notes ("What's new", #198 S1): the source file, its checker and the signed-in read route.

Synthetic data only. HTTP cases drive the real server in internal password mode (as live runs) and
the other auth modes; reader cases call the same reader the server and `scripts/check_whats_new.py`
use. A refusal must name the place and the rule and never echo the entry's text.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from webapp import server as webapp
from webapp import whats_new
from webapp.whats_new import WhatsNewError, WhatsNewSource, parse_whats_new
# Imported as a module, never by class name: a TestCase class in this namespace would run its tests here again.
import tests.test_internal_password_auth_webapp as auth_webapp

ROOT = Path(__file__).resolve().parents[1]
TODAY = dt.date(2026, 12, 13)
MARKER = "Zebracake"  # appears in every bad value; a refusal must never repeat it
# Python's json parser raises a plain ValueError (not JSONDecodeError) for an integer past its digit limit.
HUGE_NUMBER_FILE = b'{"schema": "sqag-whats-new/v2", "entries": [' + b"7" * 5000 + b"]}"


def document(*entries, schema=whats_new.SCHEMA):
    return {"schema": schema, "entries": list(entries)}


def change(text="Saved quotes open faster.", **more):
    return {"text": text, **more}


def place(*changes, place="everywhere"):
    return {"place": place, "changes": list(changes or [change()])}


def entry(date="2026-12-10", *places):
    return {"date": date, "places": list(places or [place()])}


def with_text(value):
    """An entry whose only change has this text."""
    return entry("2026-12-10", place(change(value)))


def shown(date, *places):
    """What the app answers for one update: (id, name, [(text, note, before), ...]) for each place."""
    return {"date": date, "places": [
        {"id": id, "name": name, "changes": [{"text": text, "note": note, "before": before} for text, note, before in changes]}
        for id, name, changes in places]}


def encoded(value) -> bytes:
    return json.dumps(value).encode("utf-8")


class ReaderRulesTest(unittest.TestCase):
    """A3, A4, A6 and the hostile shapes: refused with a plain reason naming the entry, nothing echoed."""

    def refused(self, raw: bytes, expected: str):
        with self.assertRaises(WhatsNewError) as caught:
            parse_whats_new(raw, TODAY)
        message = str(caught.exception)
        self.assertIn(expected, message)
        self.assertNotIn(MARKER, message)
        return message

    def test_an_update_keeps_its_places_changes_notes_and_what_it_was_before(self):
        entries = parse_whats_new(encoded(document(
            entry("2026-12-13", place(change(f"Newest {MARKER}", note="Two – “quoted” & <b>kept</b> as text.", before="Three."),
                                      change("No more to say."), place="start"),
                  place(change("Only what it was.", before="Four."), place="settings")),
            entry("2026-11-26"),
        )), TODAY)
        self.assertEqual([item.date for item in entries], ["2026-12-13", "2026-11-26"])
        self.assertEqual(entries[0].public(), shown(
            "2026-12-13",
            ("start", "Check these first", [(f"Newest {MARKER}", "Two – “quoted” & <b>kept</b> as text.", "Three."),
                                            ("No more to say.", "", "")]),
            ("settings", "Settings", [("Only what it was.", "", "Four.")])))
        self.assertEqual(entries[0].line(), {"date": "2026-12-13", "changes": 3})

    def test_an_update_holds_every_change_whatever_their_number(self):
        # The owner wants every change in the note (INT-SQAG-202612290012); six a date was too few for a version of 60.
        many = [place(*[change(f"Change {number}.") for number in range(40)], place=name) for name in whats_new.PLACES]
        entries = parse_whats_new(encoded(document(entry("2026-12-13", *many))), TODAY)
        self.assertEqual(entries[0].line()["changes"], 40 * len(whats_new.PLACES))

    def test_the_file_holds_years_of_updates(self):
        full = json.loads(whats_new.DEFAULT_PATH.read_bytes())["entries"][0]["places"]
        days = [(TODAY - dt.timedelta(days=14 * number)).isoformat() for number in range(4 * 26)]
        raw = json.dumps(document(*[{"date": day, "places": full} for day in days]), indent=2).encode()
        self.assertEqual(len(parse_whats_new(whats_new.within_size(raw), TODAY)), 4 * 26)

    def test_A6_empty_entries_are_fine(self):
        self.assertEqual(parse_whats_new(encoded(document()), TODAY), ())

    def test_A3_order_dates_shape_and_lengths(self):
        cases = {
            "unsorted": (document(entry("2026-11-01"), entry("2026-12-01")), "Entry 2: its date must be older than entry 1's"),
            "duplicate date": (document(entry("2026-12-01"), entry("2026-12-01")), "Entry 2: its date must be older"),
            "date too far ahead": (document(entry("2027-01-14")),
                                   "Entry 1: the date is more than 31 days ahead. Check its month and year."),
            "impossible date": (document(entry("2026-02-30")), "Entry 1: the date must be a real date"),
            "short date": (document(entry("2026-1-5")), "Entry 1: the date must be a real date"),
            "number date": (document(entry(20261210)), "Entry 1: the date must be a real date"),
            "no places": (document({"date": "2026-12-10", "places": []}), 'Entry 1: "places" must be a list of at least one place.'),
            "places as text": (document({"date": "2026-12-10", "places": MARKER}), "a list of at least one place."),
            "place not object": (document(entry("2026-12-10", MARKER)), 'Entry 1: place 1: it must have exactly "place" and "changes".'),
            "unknown place": (document(entry("2026-12-10", place(place=MARKER))), "Entry 1: place 1: the place must be one of: start, everywhere,"),
            "place not text": (document(entry("2026-12-10", place(place=[MARKER]))), "Entry 1: place 1: the place must be one of"),
            "unknown place key": (document(entry("2026-12-10", {**place(), "name": MARKER})), "Entry 1: place 1: it must have exactly"),
            "place twice": (document(entry("2026-12-10", place(), place())), "Entry 1: place 2 is out of order or repeated."),
            "places out of order": (document(entry("2026-12-10", place(), place(place="start"))),
                                    "Entry 1: place 2 is out of order or repeated. The order is: start, everywhere, dashboard,"),
            "no changes": (document(entry("2026-12-10", {"place": "start", "changes": []})), 'place 1: "changes" must be a list of at least one change.'),
            "changes as text": (document(entry("2026-12-10", {"place": "start", "changes": MARKER})), "a list of at least one change."),
            "change not object": (document(entry("2026-12-10", place(MARKER))), 'Entry 1: place 1, change 1: it must have "text"'),
            "no text": (document(entry("2026-12-10", place({"note": MARKER}))), 'place 1, change 1: it must have "text"'),
            "unknown change key": (document(entry("2026-12-10", place(change(link=MARKER)))), 'change 1: it must have "text", and may have'),
            "blank text": (document(entry(), entry("2026-12-01", place(change(), change("")))), "Entry 2: place 1, change 2: the text is blank."),
            "padded text": (document(with_text(f" {MARKER}")), "Entry 1: place 1, change 1: the text has extra spaces."),
            "long text": (document(with_text(MARKER + "x" * 80)), "change 1: the text is longer than 80 characters."),
            "number text": (document(with_text(5)), "change 1: the text must be text."),
            "bool text": (document(with_text(True)), "change 1: the text must be text."),
            "long note": (document(entry("2026-12-10", place(change(note=MARKER + "y" * 240)))), "change 1: the note is longer than 240"),
            "blank note": (document(entry("2026-12-10", place(change(note="")))), "change 1: the note is blank."),
            "null note": (document(entry("2026-12-10", place(change(note=None)))), "change 1: the note must be text."),
            "long before": (document(entry("2026-12-10", place(change(before=MARKER + "y" * 240)))), 'change 1: "before" is longer than 240'),
            "blank before": (document(entry("2026-12-10", place(change(before=" ")))), 'change 1: "before" is blank.'),
            "unknown entry key": (document({**entry(), "title": MARKER}), 'Entry 1: it must have exactly "date" and "places".'),
            "missing entry key": (document({"date": "2026-12-10"}), "Entry 1: it must have exactly"),
            "the former format": ({"schema": "sqag-whats-new/v1", "entries": [{"date": "2026-12-10", "title": MARKER, "points": [MARKER]}]},
                                  'The schema must be "sqag-whats-new/v2".'),
            "entry not object": (document(MARKER), "Entry 1: it must have exactly"),
            "unknown top key": ({**document(), "extra": MARKER}, 'exactly "schema" and "entries"'),
            "wrong schema": (document(schema=MARKER), "The schema must be"),
            "entries not list": ({"schema": whats_new.SCHEMA, "entries": {MARKER: 1}}, '"entries" must be a list.'),
            "top not object": ([MARKER], 'exactly "schema" and "entries"'),
        }
        for name, (value, expected) in cases.items():
            with self.subTest(name):
                self.refused(encoded(value), expected)

    def test_a_date_is_taken_up_to_31_days_ahead(self):
        # A version is tested before its release day with the note it goes live with (owner, INT-SQAG-202612280001).
        for name, day in (("tomorrow", "2026-12-14"), ("31 days ahead", "2027-01-13")):
            with self.subTest(name):
                entries = parse_whats_new(encoded(document(entry(day), entry("2026-12-10"))), TODAY)
                self.assertEqual([item.date for item in entries], [day, "2026-12-10"])

    def test_A4_internal_content_is_refused_in_every_text(self):
        cases = {
            "short hash": (f"{MARKER} 6edbdc4", "a commit hash"),
            "full hash": (f"{MARKER} " + "28b7755" + "0" * 33, "a commit hash"),
            "hash number": (f"{MARKER} #198", "an issue or pull request number"),
            "pr number": (f"{MARKER} PR 504", "an issue or pull request number"),
            "issue number": (f"{MARKER} issue 12", "an issue or pull request number"),
            "url": (f"{MARKER} https://quote.example.test/x", "a link"),
            "bare domain": (f"{MARKER} see quote.example.com", "a link"),
            "www": (f"{MARKER} www.example", "a link"),
            "email": (f"{MARKER} " + "staff" + "@" + "example.test", "an email address or handle"),
            "env name": (f"{MARKER} set SQAG_AUTH_MODE", "a setting or code name"),
            "code name": (f"{MARKER} quote_session", "a setting or code name"),
            "record code": (f"{MARKER} INT-SQAG-202612130004", "a record, error or release code"),
            "error reference": (f"{MARKER} ERR-1A2B3C4D", "a record, error or release code"),
            "version": (f"{MARKER} v1.2.3", "a record, error or release code"),
            "gate label": (f"{MARKER} after G2", "a record, error or release code"),
            "provider": (f"{MARKER} via OpenRouter", "an internal name"),
            "model": (f"{MARKER} Claude drafts", "an internal name"),
            "host": (f"{MARKER} on Coolify", "an internal name"),
            "database": (f"{MARKER} the Postgres move", "an internal name"),
            "neon database": (f"{MARKER} Neon database", "an internal name"),
            "storage": (f"{MARKER} files in R2", "an internal name"),
        }
        for name, (text, label) in cases.items():
            for where, value in (("the text", change(text)), ("the note", change(note=text)), ('"before"', change(before=text))):
                with self.subTest(name, where=where):
                    message = self.refused(encoded(document(entry("2026-12-10", place(change("Fine."), value)))),
                                           f"Entry 1: place 1, change 2: {where} contains {label}.")
                    self.assertNotIn(text.split(" ", 1)[1], message)

    def test_product_wording_is_not_refused(self):
        fine = [
            "Booth floors priced per sqm now show 2 decimal places.",
            "Neon sign lines keep their LED price.",
            "Quotes with 10 or more lines open faster — about 3× quicker…",
            "Excel files keep the company logo inside its box (A4 page).",
            "Prices like S$1,250.00 and 12.5 sqm are unchanged.",
        ]
        entries = parse_whats_new(encoded(document(entry("2026-12-10", place(*map(change, fine))))), TODAY)
        self.assertEqual([item.text for item in entries[0].places[0].changes], fine)

    def test_hostile_characters_and_shapes(self):
        hidden = {
            "carriage return": "\r", "line feed": "\n", "next line": "\u0085", "line separator": " ",
            "paragraph separator": " ", "tab": "\t", "zero width space": "​", "byte order mark": "﻿",
            "no-break space": " ", "ideographic space": "　", "right-to-left override": "‮",
            "nul": "\u0000", "cyrillic look-alike": "С", "fullwidth number sign": "＃",
            "non-breaking hyphen": "‑",
        }
        for name, char in hidden.items():
            with self.subTest(name):
                # The hidden character splits a refused word, so a reader that drops it would let the word through.
                self.refused(encoded(document(with_text(f"{MARKER} Clau{char}de"))),
                             "Entry 1: place 1, change 1: the text has a character outside plain text.")
        raw_cases = {
            "byte order mark before the file": (b"\xef\xbb\xbf" + encoded(document()), "not valid JSON"),
            "not utf-8": (b'{"schema": "\xff"}', "not UTF-8"),
            "trailing text": (encoded(document()) + MARKER.encode(), "not valid JSON (line 1)"),
            "duplicate key": (b'{"schema": "sqag-whats-new/v2", "entries": [], "entries": []}', "repeats a field name"),
            "duplicate entry key": (('{"schema": "sqag-whats-new/v2", "entries": [{"date": "2026-12-10", "places": [],'
                                     ' "places": ["' + MARKER + '"]}]}').encode(), "repeats a field name"),
            "nan": (b'{"schema": "sqag-whats-new/v2", "entries": [NaN]}', "NaN or Infinity"),
            "deep nesting": (b'{"schema": "sqag-whats-new/v2", "entries": ' + b"[" * 50000 + b"]" * 50000 + b"}",
                             "too deeply"),
            "number past the digit limit": (HUGE_NUMBER_FILE, "The file is not valid JSON."),
        }
        for name, (raw, expected) in raw_cases.items():
            with self.subTest(name):
                self.refused(raw, expected)

    def test_size_and_entry_limits(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "whats_new.json"
            path.write_bytes(encoded(document(with_text(MARKER))) + b" " * whats_new.MAX_FILE_BYTES)
            with self.assertRaises(WhatsNewError) as caught:
                WhatsNewSource(path, today=lambda: TODAY).entries()
            self.assertIn("larger than 2 MB", str(caught.exception))
            with self.assertRaises(WhatsNewError) as caught:
                WhatsNewSource(Path(folder) / "missing.json", today=lambda: TODAY).entries()
            self.assertEqual(str(caught.exception), "The release notes file is missing.")
        start = dt.date(2025, 1, 1)
        many = [entry((start - dt.timedelta(days=n)).isoformat())
                for n in range(whats_new.MAX_ENTRIES + 1)]
        self.refused(encoded(document(*many)), "more than 500 entries")

    def test_dates_are_singapore_days(self):
        # A CI runner on UTC must agree with the Singapore day the entry was written on.
        self.assertEqual(whats_new.SINGAPORE.utcoffset(None), dt.timedelta(hours=8))
        before = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
        self.assertIn(whats_new.singapore_today(), {before, before + dt.timedelta(days=1)})


class CheckerTest(unittest.TestCase):
    """A5: the repository's own file passes; a bad file fails without quoting it."""

    def run_checker(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "check_whats_new.py"), *args],
                              capture_output=True, text=True, cwd=ROOT, timeout=60)

    def test_A5_repository_file_passes(self):
        result = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"^Release notes OK: \d+ entr(y|ies)\.$")
        self.assertEqual(whats_new.DEFAULT_PATH, ROOT / "webapp" / "whats_new.json")

    def test_the_repository_file_passes_before_its_newest_entrys_day(self):
        newest = dt.date.fromisoformat(json.loads(whats_new.DEFAULT_PATH.read_bytes())["entries"][0]["date"])
        entries = WhatsNewSource(today=lambda: newest - dt.timedelta(days=2)).entries()
        self.assertEqual(entries[0].date, newest.isoformat())

    # What a line says of the app, and the limit it has to name with it (#198 row 17): without it the line says more than
    # the app does.
    LIMITS = (
        ("Prices you typed stay", "unless the currency changed"),
        ("Each ends with a short code", "hints beside a field have none"),
        ("you see both taxes", "change it, unless you typed the tax yourself or can only view the quote. No total"),
        ("Press Re on that line within 10 minutes", "unless you changed or left the quote first"),
        ("Exactly half a cent now always rounds up", "A line an older quote already holds keeps its amount"),
        ("choose the quote template for each pricing reference", "A built-in pricing reference has no choice"),
        ("Download Excel on an unchanged quote", "after a change to the quote, its company profile or its quote template, and at the "
                                                 "first press after an app update"),
        ("A changed pricing reference counts", "once you choose it on Customer and confirm again"),
    )

    def test_a_line_of_the_repository_file_names_the_limit_of_what_it_says(self):
        notes = json.loads(whats_new.DEFAULT_PATH.read_bytes())
        lines = [f"{one['text']} {one.get('note', '')}" for update in notes["entries"] for place in update["places"]
                 for one in place["changes"]]
        for says, limit in self.LIMITS:
            for line in (line for line in lines if says in line):
                with self.subTest(says):
                    self.assertIn(limit, line)
        # Never again: the reference does not count by itself, and this sentence read as if staff get no new file.
        self.assertFalse([line for line in lines if "pricing reference or quote template, and you get a new one" in line
                          or "So does the first press after an app update" in line])

    def test_bad_file_fails_naming_the_place_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "notes.json"
            path.write_bytes(encoded(document(entry("2026-12-10", place(change("Fine."), change(f"{MARKER} via OpenRouter"))))))
            result = self.run_checker("--file", str(path))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.strip(), "Release notes refused: Entry 1: place 1, change 2: the text contains an internal name.")
        self.assertNotIn(MARKER, result.stdout + result.stderr)

    def test_number_past_the_digit_limit_gives_one_refusal_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "notes.json"
            path.write_bytes(HUGE_NUMBER_FILE)
            result = self.run_checker("--file", str(path))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout.strip(), "Release notes refused: The file is not valid JSON.")
        self.assertEqual(result.stderr, "")


PLATFORM_ENV = {
    "SQAG_DISABLE_DOTENV": "1", "SQAG_TRUSTED_PROXY_CIDRS": "127.0.0.1/32", "APP_MODE": "deploy",
    "AUTH_REQUIRED": "true", "SQAG_AUTH_MODE": "platform",
    "SESSION_SECRET": "synthetic-session-secret-with-enough-entropy", "SQAG_PLATFORM_LAUNCH_MODE": "platform",
    "SQAG_PLATFORM_SERVICE_SECRET": "synthetic-platform-service-secret",
    "SQAG_TRACKING_HMAC_KEY": "synthetic-dedicated-tracking-key", "SQAG_TRACKING_HMAC_KEY_VERSION": "test-v1",
    "SQAG_PLATFORM_BASE_URL": webapp.PRODUCTION_PLATFORM_ORIGIN, "SQAG_PUBLIC_BASE_URL": webapp.PRODUCTION_SQAG_ORIGIN,
}


class ReleaseEntryTest(unittest.TestCase):
    """The release preflight refuses a candidate whose notes have no entry newer than the release live runs."""

    PIN = "deploy/internal/compose.yaml"
    BRANCH = "deployment/internal"
    NOT_ONE_SOURCE = "Release notes refused: live's image pin does not name exactly one full source commit."

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        self.git("remote", "add", "origin", ".")  # this repository plays GitHub too
        # 17:00 UTC on 1 December is already 2 December in Singapore, where entries are dated.
        self.live = self.commit("2026-12-01T17:00:00+00:00", entries=[entry("2026-11-20")])
        self.pin(self.live)

    def git(self, *args, date="2026-12-01T00:00:00+00:00"):
        identity = {f"GIT_{who}_{field}": value for who in ("AUTHOR", "COMMITTER")
                    for field, value in (("NAME", "Synthetic"), ("EMAIL", "synthetic@example.test"), ("DATE", date))}
        return subprocess.run(["git", "-C", str(self.repo), *args], env={**os.environ, **identity},
                              capture_output=True, text=True, check=True, timeout=60).stdout.strip()

    def commit(self, date, *, entries=None, files=None):
        files = dict(files or {})
        if entries is not None:
            files["webapp/whats_new.json"] = encoded(document(*entries))
        for name, content in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "synthetic", date=date)
        return self.git("rev-parse", "HEAD")

    def pin(self, source, text="# Application image source: {}\nservices: {{}}\n"):
        """The deployment branch's pin on origin, fetched as the runbook does; the checkout goes back to where it was."""
        head = self.git("rev-parse", "HEAD")
        pinned = self.commit("2026-12-03T00:00:00+00:00", files={self.PIN: text.format(source).encode()})
        self.git("update-ref", f"refs/heads/{self.BRANCH}", pinned)
        self.git("reset", "-q", "--hard", head)
        self.git("fetch", "-q", "origin", f"+refs/heads/{self.BRANCH}:refs/remotes/origin/{self.BRANCH}")

    def release_without_the_panel(self, date):
        """A release from before What's New existed: no notes file, now or in its history."""
        self.git("checkout", "-q", "--orphan", "before-whats-new")
        self.git("rm", "-rfq", ".")
        return self.commit(date, files={"app.txt": b"before\n"})

    def clone(self, *args):
        """Another computer's clone of origin, holding only what it fetched."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.git("clone", "-q", "--no-local", *args, self.repo.as_uri(), folder.name)
        return Path(folder.name)

    def check(self, commit, repository=None, **settings):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "check_whats_new.py"), "--repository", str(repository or self.repo),
             "--release", commit],
            env={**os.environ, **settings}, capture_output=True, text=True, cwd=ROOT, timeout=60)
        self.assertEqual(result.stderr, "")
        return result.returncode, result.stdout.strip()

    def test_entry_after_the_live_release_passes(self):
        candidate = self.commit("2026-12-05T00:00:00+00:00", entries=[entry("2026-12-03"), entry("2026-11-20")])
        self.assertEqual(self.check(candidate), (0, "Release notes OK: 2 entries, the newest (2026-12-03) after the release live runs (2026-12-02)."))

    def test_no_newer_entry_is_refused(self):
        refusal = ("Release notes refused: no entry is dated after the release live runs (2026-12-02). "
                   "Add one to webapp/whats_new.json before building.")
        for name, entries in (
            ("no entries", []),
            ("only what live already has", [entry("2026-11-20")]),
            ("late entry for an older release", [entry("2026-12-01"), entry("2026-11-20")]),
            ("the live release's own Singapore day", [entry("2026-12-02"), entry("2026-11-20")]),
        ):
            with self.subTest(name):
                self.assertEqual(self.check(self.commit("2026-12-05T00:00:00+00:00", entries=entries)), (1, refusal))

    def test_an_entry_live_already_has_is_no_new_entry(self):
        # Live's commit is from 2 December and its entry was dated ahead, so that entry is after the day live was cut.
        self.pin(self.commit("2026-12-01T18:00:00+00:00", entries=[entry("2026-12-04"), entry("2026-11-20")]))
        refusal = ("Release notes refused: the newest entry ({}) is not newer than the newest one live already has (2026-12-04). "
                   "Add one to webapp/whats_new.json before building.")
        for name, day, answer in (
            ("only live's own entry", "2026-12-04", (1, refusal.format("2026-12-04"))),
            ("an entry older than live's newest", "2026-12-03", (1, refusal.format("2026-12-03"))),
            ("an entry of its own", "2026-12-05",
             (0, "Release notes OK: 2 entries, the newest (2026-12-05) after the release live runs (2026-12-02).")),
        ):
            with self.subTest(name):
                candidate = self.commit("2026-12-06T00:00:00+00:00", entries=[entry(day), entry("2026-11-20")])
                self.assertEqual(self.check(candidate), answer)
                self.assertEqual(self.check(candidate, self.repo / "webapp"), answer)

    def test_a_live_commit_without_an_entry_leaves_only_the_day_rule(self):
        for name, live in (
            ("no entries yet", lambda: self.commit("2026-12-01T18:00:00+00:00", entries=[])),
            ("never had the notes file", lambda: self.release_without_the_panel("2026-12-01T18:00:00+00:00")),
        ):
            with self.subTest(name):
                self.pin(live())
                for day, code in (("2026-12-02", 1), ("2026-12-03", 0)):
                    candidate = self.commit("2026-12-05T00:00:00+00:00", entries=[entry(day)])
                    self.assertEqual(self.check(candidate)[0], code)

    def test_a_live_commit_that_lost_its_notes_file_is_refused(self):
        # The entry is dated ahead, so the day alone would pass a candidate that carries only what staff already read.
        read = [entry("2026-12-04"), entry("2026-11-20")]
        had = self.commit("2026-12-01T18:00:00+00:00", entries=read, files={"app.txt": b"live\n"})
        candidate = self.commit("2026-12-05T00:00:00+00:00", files={"app.txt": b"next\n"})
        self.pin(had)
        self.assertEqual(self.check(candidate)[0], 1)
        self.git("checkout", "-q", "-b", "live", had)
        self.git("rm", "-q", "webapp/whats_new.json")
        deleted = self.commit("2026-12-02T00:00:00+00:00")
        self.release_without_the_panel("2026-11-01T00:00:00+00:00")
        self.git("merge", "-q", "--allow-unrelated-histories", "-s", "ours", "-m", "synthetic", had, date="2026-12-02T00:00:00+00:00")
        dropped = self.git("rev-parse", "HEAD")
        for name, live in (("deleted", deleted), ("dropped in a merge", dropped)):
            with self.subTest(name):
                self.pin(live)
                self.assertEqual(self.check(candidate), (
                    1, "Release notes refused: the commit live runs no longer has webapp/whats_new.json, but its history "
                       "does, so staff may already have read this candidate's newest entry. Compare it by hand with the "
                       "last notes in that history, and ask the owner before building."))

    def test_lives_notes_that_cannot_be_read_are_named_as_lives(self):
        candidate = self.commit("2026-12-05T00:00:00+00:00", entries=[entry("2026-12-04")])
        for name, raw, reason in (
            ("not JSON", MARKER.encode(), "The file is not valid JSON (line 1)."),
            ("no list of entries", encoded({"entries": MARKER}), '"entries" must be a list.'),
            ("an entry without a date", encoded(document(entry("2026-12-02"), {"title": MARKER})),
             "Entry 2: the date must be a real date written YYYY-MM-DD."),
        ):
            with self.subTest(name):
                self.pin(self.commit("2026-12-01T18:00:00+00:00", files={"webapp/whats_new.json": raw}))
                self.assertEqual(self.check(candidate), (1, f"Release notes refused: in the notes of the commit live runs: {reason}"))

    def test_lives_notes_may_be_in_the_format_of_an_earlier_release(self):
        # Live runs the release before the format changed until the first release that has it is out.
        former = {"schema": "sqag-whats-new/v1", "entries": [
            {"date": "2026-12-04", "title": "Faster quote list", "points": ["Saved quotes open faster."]},
            {"date": "2026-11-20", "title": "Clearer prices", "points": ["Square-metre prices show sqm."]}]}
        self.pin(self.commit("2026-12-01T18:00:00+00:00", files={"webapp/whats_new.json": encoded(former)}))
        for day, answer in (
            ("2026-12-04", (1, "Release notes refused: the newest entry (2026-12-04) is not newer than the newest one live already "
                               "has (2026-12-04). Add one to webapp/whats_new.json before building.")),
            ("2026-12-05", (0, "Release notes OK: 1 entry, the newest (2026-12-05) after the release live runs (2026-12-02).")),
        ):
            with self.subTest(day):
                self.assertEqual(self.check(self.commit("2026-12-06T00:00:00+00:00", entries=[entry(day)])), answer)

    def test_the_named_commit_is_read_not_the_checkout(self):
        without = self.commit("2026-12-05T00:00:00+00:00")
        self.commit("2026-12-06T00:00:00+00:00", entries=[entry("2026-12-06")])
        self.assertEqual(self.check(without)[0], 1)

    def test_a_bad_entry_in_the_candidate_is_refused(self):
        bad = self.commit("2026-12-05T00:00:00+00:00", entries=[with_text(f"{MARKER} via OpenRouter")])
        self.assertEqual(self.check(bad), (1, "Release notes refused: Entry 1: place 1, change 1: the text contains an internal name."))

    def test_what_cannot_be_read_is_refused_never_passed(self):
        good = self.commit("2026-12-05T00:00:00+00:00", entries=[entry("2026-12-04")])
        self.assertEqual(self.check(good)[0], 0)
        with self.subTest("not a full commit"):
            self.assertIn("40-character", self.check("HEAD")[1])
        with self.subTest("unknown candidate"):
            code, line = self.check("0" * 40)
            self.assertEqual((code, line), (1, "Release notes refused: the candidate commit could not be read. "
                                               f"Run: git fetch origin {'0' * 40}"))
        # Each pin names the real live commit, so only the pin's own rule can refuse it, never the date.
        for name, text in (
            ("no source line", "services: {{}}\n"),
            ("short source", f"# Application image source: {self.live[:7]}\n"),
            ("two source lines", "# Application image source: {0}\n# Application image source: {0}\n"),
        ):
            with self.subTest(name):
                self.pin(self.live, text)
                self.assertEqual(self.check(good), (1, self.NOT_ONE_SOURCE))

    def test_an_old_copy_of_lives_pin_is_never_trusted(self):
        candidate = self.commit("2026-12-05T00:00:00+00:00", entries=[entry("2026-12-03")])
        self.assertEqual(self.check(candidate)[0], 0)
        with self.subTest("live moved on and nobody fetched"):
            newer = self.commit("2026-12-04T00:00:00+00:00")
            old = self.git("rev-parse", f"refs/remotes/origin/{self.BRANCH}")
            self.pin(newer)
            self.git("update-ref", f"refs/remotes/origin/{self.BRANCH}", old)
            code, line = self.check(candidate)
            self.assertEqual((code, "the release live runs (2026-12-04)" in line), (1, True), line)
            self.pin(self.live)
        with self.subTest("the fetch fails"):
            self.git("remote", "set-url", "origin", "./no-such-repository")
            self.assertEqual(self.check(candidate), (
                1, "Release notes refused: live's image pin could not be fetched. Run: git fetch origin deployment/internal"))

    def test_the_fetch_it_names_brings_a_live_commit_that_is_on_no_fetched_branch(self):
        main = self.git("rev-parse", "--abbrev-ref", "HEAD")
        self.git("checkout", "-q", "-b", "live-fix")
        fix = self.commit("2026-12-03T00:00:00+00:00")
        self.git("checkout", "-q", main)
        self.pin(fix)
        candidate = self.commit("2026-12-05T00:00:00+00:00", entries=[entry("2026-12-04")])
        here = self.clone("--single-branch", "--branch", main)
        code, line = self.check(candidate, here)
        self.assertEqual((code, line), (
            1, f"Release notes refused: the commit live runs could not be read. Run: git fetch origin {fix}"))
        subprocess.run(["git", "-C", str(here), *line.split("Run: git ", 1)[1].split()], check=True, capture_output=True, timeout=60)
        self.assertEqual(self.check(candidate, here)[0], 0)

    def test_a_fix_to_a_release_without_the_panel_needs_no_note(self):
        self.pin(self.release_without_the_panel("2026-11-26T00:00:00+00:00"))
        fix = self.commit("2026-12-05T00:00:00+00:00", files={"app.txt": b"fixed\n"})
        self.assertEqual(self.check(fix), (0, "Release notes OK: none needed. Neither this commit nor the release live "
                                              "runs has ever had webapp/whats_new.json, so staff have no What's New panel."))

    def test_a_missing_notes_file_is_refused_wherever_the_panel_exists(self):
        missing = ("Release notes refused: webapp/whats_new.json in the candidate could not be read. "
                   "Put the file back before building.")
        had = self.git("rev-parse", "HEAD")
        with self.subTest("live has the panel and the candidate was cut before it"):
            old = self.release_without_the_panel("2026-11-01T00:00:00+00:00")
            self.assertEqual(self.check(old), (
                1, "Release notes refused: the candidate was cut before What's New, but the release live runs has it. "
                   "Cut the candidate from that release or a later one."))
        # Live's own release has no panel from here on, so only the candidate's history can refuse it.
        self.pin(old)
        with self.subTest("a merge that dropped it"):
            self.git("merge", "-q", "--allow-unrelated-histories", "-s", "ours", "-m", "synthetic", had)
            self.assertEqual(self.check(self.git("rev-parse", "HEAD")), (1, missing))
        with self.subTest("deleted"):
            self.git("checkout", "-q", "-b", "deleted", had)
            self.git("rm", "-q", "webapp/whats_new.json")
            self.commit("2026-12-05T00:00:00+00:00")
            deleted = self.commit("2026-12-06T00:00:00+00:00", files={"app.txt": b"later\n"})
            self.assertEqual(self.check(deleted), (1, missing))
        with self.subTest("deleted before a shallow clone begins"):
            self.assertEqual(self.check(deleted, self.clone("--depth", "1", "--branch", "deleted")), (
                1, "Release notes refused: this clone holds only part of the history. Run: git fetch --unshallow origin"))

    def test_an_id_that_is_not_a_commit_is_refused(self):
        # Live's own release has no panel, so "none needed" is within reach of a full release given by the wrong id.
        release = self.commit("2026-12-05T00:00:00+00:00", entries=[entry("2026-12-04")])
        self.git("tag", "-a", "-m", "synthetic", "release", release)
        ids = {"its tree": f"{release}^{{tree}}", "its notes file": f"{release}:webapp/whats_new.json", "a tag on it": "release"}
        ids = {name: self.git("rev-parse", rev) for name, rev in ids.items()}
        old = self.release_without_the_panel("2026-11-26T00:00:00+00:00")
        self.pin(old)
        self.assertEqual(self.check(release)[0], 0)
        for name, wrong in ids.items():
            with self.subTest(name):
                self.assertEqual(self.check(wrong), (
                    1, "Release notes refused: the id given as the candidate commit is not a commit."))
        with self.subTest("live's pin names a tree"):
            self.pin(self.git("rev-parse", f"{old}^{{tree}}"))
            self.assertEqual(self.check(release), (
                1, "Release notes refused: the id given as the commit live runs is not a commit."))

    def test_a_folder_inside_the_repository_answers_as_its_top_does(self):
        release = self.commit("2026-12-05T00:00:00+00:00", entries=[entry("2026-12-04")], files={"docs/guide.txt": b"guide\n"})
        without = self.commit("2026-12-06T00:00:00+00:00", entries=[])
        self.pin(self.release_without_the_panel("2026-11-26T00:00:00+00:00"))
        fix = self.commit("2026-12-05T00:00:00+00:00", files={"docs/guide.txt": b"fixed\n"})
        for name, commit, code in (("a release with its note", release, 0), ("a release without one", without, 1),
                                   ("a fix from before the panel", fix, 0)):
            with self.subTest(name):
                top = self.check(commit)
                self.assertEqual(top[0], code, top)
                self.assertEqual(self.check(commit, self.repo / "docs"), top)

    def test_a_repository_that_is_not_one_is_named_as_the_problem(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "file.txt").write_bytes(b"synthetic")
        for name, wrong in (("a plain folder", folder), ("no such folder", folder / "missing"), ("a file", folder / "file.txt")):
            with self.subTest(name):
                self.assertEqual(self.check(self.live, wrong), (
                    1, "Release notes refused: this repository could not be read. Check --repository."))

    def test_git_path_settings_in_the_environment_do_not_change_the_answer(self):
        # Live's own release has no panel, so a setting that hides the notes file from Git brings "none needed".
        old = self.release_without_the_panel("2026-11-26T00:00:00+00:00")
        self.pin(old)
        other_case = self.commit("2026-12-04T00:00:00+00:00", files={"webapp/Whats_New.json": b"{}"})
        self.git("checkout", "-q", "-f", "-b", "deleted", self.live)
        self.git("rm", "-q", "webapp/whats_new.json")
        self.commit("2026-12-05T00:00:00+00:00")
        deleted = self.commit("2026-12-06T00:00:00+00:00", files={"docs/guide.txt": b"later\n"})
        elsewhere = Path(self.enterContext(tempfile.TemporaryDirectory()))
        subprocess.run(["git", "init", "-q", str(elsewhere)], check=True, capture_output=True, timeout=60)
        absent = subprocess.run(["git", "-C", str(elsewhere), "hash-object", "-t", "commit", "-w", "--stdin"], check=True,
                                input=subprocess.run(["git", "-C", str(self.repo), "cat-file", "commit", deleted], check=True,
                                                     capture_output=True, timeout=60).stdout + b"not here\n",
                                capture_output=True, timeout=60).stdout.decode("ascii").strip()
        (elsewhere / "no-parent").write_text(f"{deleted}\n", encoding="ascii", newline="\n")
        answers = {
            deleted: (1, "Release notes refused: webapp/whats_new.json in the candidate could not be read. "
                         "Put the file back before building."),
            other_case: (0, "Release notes OK: none needed. Neither this commit nor the release live runs has ever had "
                            "webapp/whats_new.json, so staff have no What's New panel."),
            absent: (1, f"Release notes refused: the candidate commit could not be read. Run: git fetch origin {absent}"),
        }
        for commit, settings in (
            (deleted, {}),
            (other_case, {}),
            (deleted, {"GIT_LITERAL_PATHSPECS": "1"}),
            (deleted, {"GIT_GLOB_PATHSPECS": "1", "GIT_NOGLOB_PATHSPECS": "1"}),
            (other_case, {"GIT_ICASE_PATHSPECS": "1"}),
            (deleted, {"GIT_DIR": str(elsewhere / ".git")}),
            (deleted, {"GIT_COMMON_DIR": str(elsewhere / ".git")}),
            (deleted, {"GIT_WORK_TREE": str(elsewhere)}),
            (deleted, {"GIT_OBJECT_DIRECTORY": str(elsewhere / ".git" / "objects")}),
            (absent, {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(elsewhere / ".git" / "objects")}),
            (deleted, {"GIT_GRAFT_FILE": str(elsewhere / "no-parent")}),
            (deleted, {"GIT_SHALLOW_FILE": str(elsewhere / "no-parent")}),
            (deleted, {"GIT_CEILING_DIRECTORIES": str(self.repo)}),
        ):
            with self.subTest(" and ".join(settings) or "none"):
                self.assertEqual(self.check(commit, self.repo / "docs", **settings), answers[commit])

    def test_replace_refs_do_not_hide_the_history(self):
        # Live's own release has no panel, so a candidate whose history seems never to have had the notes needs none.
        old = self.release_without_the_panel("2026-11-26T00:00:00+00:00")
        self.pin(old)
        self.git("checkout", "-q", "-f", "-b", "deleted", self.live)
        self.git("rm", "-q", "webapp/whats_new.json")
        deleted = self.commit("2026-12-05T00:00:00+00:00")
        refusal = (1, "Release notes refused: webapp/whats_new.json in the candidate could not be read. "
                      "Put the file back before building.")
        self.assertEqual(self.check(deleted), refusal)
        self.git("replace", "--graft", deleted)  # Git now shows it without its parents
        self.assertEqual(self.git("log", "--format=%H", deleted), deleted)
        with self.subTest("a replace ref in the clone"):
            self.assertEqual(self.check(deleted), refusal)
        self.git("update-ref", f"refs/elsewhere/{deleted}", f"refs/replace/{deleted}")
        self.git("update-ref", "-d", f"refs/replace/{deleted}")
        with self.subTest("replace refs kept under another name"):
            self.assertEqual(self.check(deleted, GIT_REPLACE_REF_BASE="refs/elsewhere/"), refusal)

    def graft(self, commit):
        """The clone's own graft file: Git shows the commit without its parents."""
        grafts = self.repo / ".git" / "info" / "grafts"
        grafts.parent.mkdir(exist_ok=True)
        grafts.write_text(f"{commit}\n", encoding="ascii", newline="\n")
        self.assertEqual(self.git("log", "--format=%H", commit), commit)

    def test_a_graft_file_in_the_clone_does_not_hide_the_candidates_history(self):
        self.pin(self.release_without_the_panel("2026-11-26T00:00:00+00:00"))
        self.git("checkout", "-q", "-f", "-b", "deleted", self.live)
        self.git("rm", "-q", "webapp/whats_new.json")
        deleted = self.commit("2026-12-05T00:00:00+00:00")
        self.graft(deleted)
        self.assertEqual(self.check(deleted), (1, "Release notes refused: webapp/whats_new.json in the candidate could not be "
                                                  "read. Put the file back before building."))

    def test_a_graft_file_in_the_clone_does_not_hide_lives_history(self):
        self.git("rm", "-q", "webapp/whats_new.json")
        lost = self.commit("2026-12-02T00:00:00+00:00")
        self.pin(lost)
        candidate = self.commit("2026-12-05T00:00:00+00:00", entries=[entry("2026-12-05"), entry("2026-11-20")])
        self.graft(lost)
        code, line = self.check(candidate)
        self.assertEqual(code, 1, line)
        self.assertIn("the commit live runs no longer has webapp/whats_new.json, but its history does", line)

    def signed(self, commit):
        """The same commit with a signature, as GitHub's merge commits have one."""
        raw = subprocess.run(["git", "-C", str(self.repo), "cat-file", "commit", commit], check=True, capture_output=True,
                             timeout=60).stdout
        head, message = raw.split(b"\n\n", 1)
        signature = b"\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n c3ludGhldGlj\n -----END PGP SIGNATURE-----\n\n"
        return subprocess.run(["git", "-C", str(self.repo), "hash-object", "-t", "commit", "-w", "--stdin"], check=True,
                              input=head + signature + message, capture_output=True, timeout=60).stdout.decode("ascii").strip()

    def test_a_signed_commit_is_read_without_its_signature(self):
        # log.showSignature has Git run the signing program and print its lines before its own answer.
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        program, asked = folder / "signing-program.sh", folder / "asked.txt"
        program.write_text(f"#!/bin/sh\necho asked >> '{asked.as_posix()}'\necho 'gpg: Signature made some day' >&2\n",
                           encoding="ascii", newline="\n")
        program.chmod(0o755)
        self.git("config", "log.showSignature", "true")
        self.git("config", "gpg.program", program.as_posix())
        live = self.signed(self.live)
        self.assertIn("gpg: Signature made some day", self.git("show", "-s", "--format=%ct", live))
        asked.unlink()
        self.pin(live)
        candidate = self.signed(self.commit("2026-12-05T00:00:00+00:00", entries=[entry("2026-12-03"), entry("2026-11-20")]))
        self.assertEqual(self.check(candidate), (
            0, "Release notes OK: 2 entries, the newest (2026-12-03) after the release live runs (2026-12-02)."))
        self.assertFalse(asked.exists(), "the check had the signing program run")

    def listen(self):
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)
        server.settimeout(60)
        return server, server.getsockname()[1]

    def accept(self, server):
        connection, _ = server.accept()
        self.addCleanup(connection.close)
        return connection

    def start_check(self, repository, port):
        """The check on a repository whose origin is the server on this port, and the file its answer goes to."""
        subprocess.run(["git", "-C", str(repository), "remote", "set-url", "origin", f"http://127.0.0.1:{port}/stalled.git"],
                       check=True, capture_output=True, timeout=60)
        # The limit is shortened only to keep the test short; a check that does not keep it runs on to the 60 seconds.
        short = ("import sys; from scripts import check_whats_new as check; check.GIT_LIMIT_SECONDS = 10; "
                 "raise SystemExit(check.main(sys.argv[1:]))")
        output = Path(self.enterContext(tempfile.TemporaryDirectory())) / "output.txt"
        with output.open("wb") as sink:
            check = subprocess.Popen([sys.executable, "-c", short, "--repository", str(repository), "--release", self.live],
                                     stdout=sink, stderr=subprocess.STDOUT, cwd=ROOT)
        self.addCleanup(check.wait)
        self.addCleanup(check.kill)
        return check, output

    def assert_stopped(self, check, output, connection, program):
        """The check refuses, and the program that holds the connection is gone: only then does the server see it close."""
        try:
            code = check.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.fail("the check was still waiting for a fetch nobody answers, long past its limit")
        self.assertEqual((code, output.read_text(encoding="utf-8").strip()), (
            1, "Release notes refused: live's image pin could not be fetched. Run: git fetch origin deployment/internal"))
        connection.settimeout(10)
        try:
            while connection.recv(4096):
                pass  # what it sent before the limit
        except ConnectionError:
            pass  # closed without a goodbye
        except TimeoutError:
            self.fail(f"{program} was left running")

    def test_a_fetch_that_is_never_answered_is_stopped_with_all_it_started(self):
        """Two fetches at once, so the limit is waited out once: a silent server holds the program Git started for the
        network; a server that asks for a password holds the helper Git started through a shell, which never answers."""
        silent, silent_port = self.listen()
        asking, asking_port = self.listen()
        helper_home, helper_port = self.listen()
        helper = Path(self.enterContext(tempfile.TemporaryDirectory())) / "helper.py"
        helper.write_text(f"import socket\nsocket.create_connection(('127.0.0.1', {helper_port})).recv(1)\n", encoding="ascii")
        here = self.clone()
        # A shell in a shell: on Windows the helper is then no longer listed as anything Git started.
        for value in ("", f"""!sh -c '"{Path(sys.executable).as_posix()}" "{helper.as_posix()}"; true'; true"""):
            subprocess.run(["git", "-C", str(here), "config", "--add", "credential.helper", value],
                           check=True, capture_output=True, timeout=60)
        network = self.start_check(self.repo, silent_port)
        through_shell = self.start_check(here, asking_port)
        network_connection = self.accept(silent)
        question = self.accept(asking)
        question.recv(4096)
        question.sendall(b'HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Basic realm="synthetic"\r\nContent-Length: 0\r\n\r\n')
        helper_connection = self.accept(helper_home)
        with self.subTest("the program for the network"):
            self.assert_stopped(*network, network_connection, "the program Git started for the fetch")
        with self.subTest("a helper started through a shell"):
            self.assert_stopped(*through_shell, helper_connection, "the helper Git started through a shell")

    def test_the_runbook_runs_it_before_the_build(self):
        runbook = (ROOT / "docs" / "internal-uat-coolify-deploy.md").read_text(encoding="utf-8")
        steps = runbook.split("### Per-release order", 1)[1]
        preflight, build = steps.split("\n2. **Build.**", 1)
        self.assertIn("python scripts\\check_whats_new.py --release <candidate commit>", preflight)
        self.assertIn("`webapp/whats_new.json`", preflight)
        self.assertNotIn("check_whats_new.py", build)


class WhatsNewRouteTest(unittest.TestCase):
    """A1, A2, A7, A9 and the rate limit over real HTTP."""

    http = auth_webapp.InternalPasswordAuthWebappTest.http
    cookie = auth_webapp.InternalPasswordAuthWebappTest.cookie
    start = auth_webapp.InternalPasswordAuthWebappTest.start
    login = auth_webapp.InternalPasswordAuthWebappTest.login
    stop = auth_webapp.InternalPasswordAuthWebappTest.stop

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.notes = self.folder / "whats_new.json"
        self.notes.write_bytes(encoded(document(
            entry("2026-12-10", place(change(note="Most of all with many quotes."), change("The list keeps its order."), place="dashboard"),
                  place(change("Totals line up.", before="They did not."), place="output")),
            entry("2026-11-26", place(change("Square-metre prices show sqm."))),
        )))
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.dict(os.environ, auth_webapp.internal_env(), clear=True))
        self.logs = self.stack.enter_context(mock.patch.object(webapp, "write_local_log"))
        webapp.RATE_LIMIT_BUCKETS.clear()
        webapp.RATE_LIMIT_OVERFLOW_BUCKETS.clear()
        self.addCleanup(webapp.RATE_LIMIT_BUCKETS.clear)
        self.addCleanup(webapp.RATE_LIMIT_OVERFLOW_BUCKETS.clear)
        self.serve()

    def serve(self):
        self.server = webapp.ThreadingHTTPServer(
            ("127.0.0.1", 0), webapp.QuoteRunnerHandler, whats_new=WhatsNewSource(self.notes, today=lambda: TODAY))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def signed_in(self):
        status, headers, _ = self.login()
        self.assertEqual(status, 302)
        return {"Cookie": webapp.SESSION_COOKIE_NAME + "=" + self.cookie(headers, webapp.SESSION_COOKIE_NAME)}

    def get_notes(self, headers=None, query=""):
        status, response_headers, body = self.http("GET", "/api/whats-new" + query, headers)
        return status, response_headers, json.loads(body)

    LATEST = shown("2026-12-10",
                   ("dashboard", "Dashboard", [("Saved quotes open faster.", "Most of all with many quotes.", ""),
                                               ("The list keeps its order.", "", "")]),
                   ("output", "Output", [("Totals line up.", "", "They did not.")]))
    OLDER = shown("2026-11-26", ("everywhere", "Everywhere", [("Square-metre prices show sqm.", "", "")]))

    def test_A1_signed_in_reads_the_newest_update_and_one_line_for_every_update(self):
        status, headers, body = self.get_notes(self.signed_in())
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"].split(";")[0], "application/json")
        # The first answer stays small: an older update is only its date and number of changes.
        self.assertEqual(body, {"latest": self.LATEST, "updates": [
            {"date": "2026-12-10", "changes": 3}, {"date": "2026-11-26", "changes": 1}]})

    def test_one_update_is_read_by_its_date(self):
        cookie = self.signed_in()
        for date, update in (("2026-11-26", self.OLDER), ("2026-12-10", self.LATEST)):
            with self.subTest(date):
                self.assertEqual(self.get_notes(cookie, f"?date={date}")[::2], (200, {"update": update}))

    def test_a_date_without_an_update_is_not_found(self):
        cookie = self.signed_in()
        for query in ("?date=2026-11-27", "?date=", "?date=..%2Fwhats_new.json", f"?date={MARKER}"):
            with self.subTest(query):
                self.assertEqual(self.get_notes(cookie, query)[::2], (404, {"error": "Not found", "error_code": "NOT_FOUND"}))

    def test_a_changed_file_is_read_again_and_an_unchanged_one_is_checked_once(self):
        cookie = self.signed_in()
        with mock.patch.object(whats_new, "parse_whats_new", wraps=parse_whats_new) as check:
            first = self.get_notes(cookie)[2]
            self.assertEqual(self.get_notes(cookie)[2], first)
            self.get_notes(cookie, "?date=2026-11-26")
            self.assertEqual(check.call_count, 1)
            self.notes.write_bytes(encoded(document(entry("2026-12-11"))))
            self.assertEqual(self.get_notes(cookie)[2]["updates"], [{"date": "2026-12-11", "changes": 1}])
            # A broken file is refused each time, never answered from what was read before it.
            self.notes.write_bytes(b"{")
            self.assertEqual([self.get_notes(cookie)[0] for _ in range(2)], [500, 500])

    def test_an_entry_dated_ahead_is_shown_before_its_day(self):
        ahead = (TODAY + dt.timedelta(days=2)).isoformat()
        self.notes.write_bytes(encoded(document(entry(ahead))))
        status, _, body = self.get_notes(self.signed_in())
        self.assertEqual((status, body["latest"]["date"], body["updates"]), (200, ahead, [{"date": ahead, "changes": 1}]))

    def test_A6_empty_file_answers_an_empty_list(self):
        self.notes.write_bytes(encoded(document()))
        self.assertEqual(self.get_notes(self.signed_in())[::2], (200, {"latest": None, "updates": []}))

    def test_A2_signed_out_gets_the_same_refusal_as_other_api_routes_in_each_auth_mode(self):
        # name: (settings, status). Signed out answers 401; a deploy with no sign-in setup refuses every host first.
        modes = {
            "internal password": (auth_webapp.internal_env(), 401),
            "platform launch": (PLATFORM_ENV, 401),
            "local with sign-in required": ({"SQAG_DISABLE_DOTENV": "1", "APP_MODE": "local", "AUTH_REQUIRED": "true",
                                             "SESSION_SECRET": "synthetic-session-secret-with-enough-entropy"}, 401),
            "deploy without a sign-in setup": ({"SQAG_DISABLE_DOTENV": "1", "APP_MODE": "deploy", "AUTH_REQUIRED": "true",
                                                "SQAG_TRUSTED_PROXY_CIDRS": "127.0.0.1/32",
                                                "SQAG_PUBLIC_BASE_URL": "https://internal-alpha.example.test"}, 403),
        }
        for name, (env, expected) in modes.items():
            # Each mode answers only its own host: loopback in local mode, the public base URL's host in deploy.
            public = env.get("SQAG_PUBLIC_BASE_URL", "")
            host = {"Host": f"127.0.0.1:{self.server.server_port}" if env["APP_MODE"] == "local"
                    else public.split("://", 1)[1]}
            with self.subTest(name), mock.patch.dict(os.environ, env, clear=True):
                webapp.RATE_LIMIT_BUCKETS.clear()
                status, _, body = self.http("GET", "/api/whats-new", host)
                older = self.http("GET", "/api/whats-new?date=2026-11-26", host)
                other_status, _, other_body = self.http("GET", "/api/profiles", host)
                self.assertEqual(status, expected)
                self.assertEqual((status, json.loads(body)), (other_status, json.loads(other_body)))
                self.assertEqual((older[0], json.loads(older[2])), (status, json.loads(body)))
                self.assertNotIn(b"Saved quotes open faster", body)

    def test_A7_broken_file_answers_a_generic_error_whose_reference_is_in_the_server_log(self):
        cookie = self.signed_in()
        broken = {
            "rule broken": (encoded(document(with_text(f"{MARKER} via OpenRouter"))),
                            "Entry 1: place 1, change 1: the text contains an internal name."),
            "not json": (b'{"schema": "sqag-whats-new/v2", "entries": [' + MARKER.encode(), "The file is not valid JSON (line 1)."),
        }
        for name, (raw, reason) in broken.items():
            with self.subTest(name):
                self.notes.write_bytes(raw)
                self.logs.reset_mock()
                status, _, body = self.get_notes(cookie)
                self.assertEqual(status, 500)
                self.assertEqual(body["status"], "failed")
                self.assertNotIn("latest", body)
                self.assertNotIn(MARKER, json.dumps(body))
                reference = body["error_reference"]
                self.assertRegex(reference, r"^ERR-[0-9A-F]{8}$")
                self.assertIn(f"Reference: {reference}.", body["errors"][0])
                self.logs.assert_any_call("whats_new_failed", {
                    "error_reference": reference, "error_type": "WhatsNewError", "reason": reason})
                self.assertNotIn(MARKER, repr(self.logs.call_args_list))
        self.notes.unlink()
        self.logs.reset_mock()
        status, _, body = self.get_notes(cookie)
        self.assertEqual(status, 500)
        self.logs.assert_any_call("whats_new_failed", {
            "error_reference": body["error_reference"], "error_type": "WhatsNewError",
            "reason": "The release notes file is missing."})
        # Any other failure is generic too, with no reason text logged.
        self.notes.write_bytes(encoded(document()))
        self.logs.reset_mock()
        with mock.patch.object(WhatsNewSource, "public_payload", side_effect=RuntimeError(MARKER)):
            status, _, body = self.get_notes(cookie)
        self.assertEqual(status, 500)
        self.logs.assert_any_call("whats_new_failed", {"error_reference": body["error_reference"], "error_type": "RuntimeError"})
        self.assertNotIn(MARKER, json.dumps(body) + repr(self.logs.call_args_list))

    def test_A9_the_file_is_not_served_as_a_static_file(self):
        self.assertFalse((webapp.STATIC_DIR / "whats_new.json").exists())
        self.assertFalse(any(path.name == "whats_new.json" for path in webapp.STATIC_DIR.rglob("*")))
        for path in ("/static/whats_new.json", "/static/../whats_new.json", "/static/%2e%2e/whats_new.json",
                     "/static/..%2fwhats_new.json", "/whats_new.json", "/webapp/whats_new.json"):
            with self.subTest(path):
                status, _, body = self.http("GET", path)
                self.assertNotEqual(status, 200)
                self.assertNotIn(b"sqag-whats-new", body)

    def test_reads_are_rate_limited_per_client(self):
        cookie = self.signed_in()
        with mock.patch.dict(webapp.POST_RATE_LIMITS, {"/api/whats-new": 3}):
            answers = [self.get_notes(cookie) for _ in range(4)]
        self.assertEqual([status for status, _, _ in answers], [200, 200, 200, 429])
        self.assertEqual(answers[-1][2], {
            "status": "blocked", "errors": ["Too many requests in a short time. Wait a minute, then try again."],
            "error_code": "RATE_LIMITED"})
        self.logs.assert_any_call("abuse_signal", {"reason": "rate_limit", "path": "/api/whats-new", "status": 429})
        self.assertEqual(webapp.POST_RATE_LIMITS["/api/whats-new"], 60)

    def test_default_server_reads_the_repository_file(self):
        default = WhatsNewSource()
        self.assertEqual(default.path, ROOT / "webapp" / "whats_new.json")
        server = webapp.ThreadingHTTPServer(("127.0.0.1", 0), webapp.QuoteRunnerHandler)
        try:
            self.assertEqual(server.whats_new.path, default.path)
        finally:
            server.server_close()


if __name__ == "__main__":
    unittest.main()
