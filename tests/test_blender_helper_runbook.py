"""What the release runbook says about the 3D helper, held to the scripts and files it speaks of.

docs/internal-uat-coolify-deploy.md is followed by hand, also at night, so a sentence that no longer fits is a fault.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from scripts import check_rehearsal_map as checker
from scripts import live_rollback
from webapp import design_converter, server

ROOT = Path(__file__).resolve().parents[1]
RUNBOOK = (ROOT / "docs" / "internal-uat-coolify-deploy.md").read_text(encoding="utf-8")
FLAT = re.sub(r"\s+", " ", RUNBOOK)
HOST_SCRIPT = (ROOT / "scripts" / "blender_helper_host.sh").read_text(encoding="utf-8")
BASH = shutil.which("bash")
# The shape of live's own file on deployment/internal (step 8.3), before it has a helper.
LIVE_COMPOSE = ('# Application image source: 1111\nservices:\n  quote-internal:\n    image: "sha256:abc"\n    pull_policy: never\n'
                '    expose:\n      - "8765"\n')
LIVE = checker.read_helper_instances(ROOT / checker.HELPER_INSTANCES)["live"]


def between(start: str, end: str, text: str = RUNBOOK) -> str:
    """The text from one heading or phrase to the next. Each must stand there once from the start on."""
    _, found, rest = text.partition(start)
    if not found or end not in rest:
        raise AssertionError(f"the runbook lost {start!r} or {end!r}")
    return found + rest.split(end, 1)[0]


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def yaml_blocks(text: str) -> list[str]:
    return [textwrap.dedent(block) for block in re.findall(r"(?ms)^ *```yaml\n(.*?)^ *```$", text)]


def with_helper_lines(compose: str) -> str:
    """Live's file once a person has put in the lines of step 8.3: the service's beside its image, the rest at the end."""
    (block,) = yaml_blocks(between("**8.3 Switch live**", "**8.4 Pass B"))
    service, network = block.split("  quote-internal:\n", 1)[1].split("networks:\n  blender-helper:\n    external", 1)
    return compose.replace("    pull_policy: never\n", service + "    pull_policy: never\n") + "networks:\n  blender-helper:\n    external" + network


class LiveComposeCheckTests(unittest.TestCase):
    """The check of live's own file before its push: with a fault in these lines Coolify leaves live down."""

    def check(self, text: str | bytes | None) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "compose.yaml"
            if text is not None:
                path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = checker.main(["--live-compose", str(path)])
        self.assertIn(f'"status": "{"fail" if code else "ok"}"', out.getvalue())
        return code, out.getvalue()

    def test_the_lines_of_the_runbook_pass(self) -> None:
        self.assertEqual(self.check(with_helper_lines(LIVE_COMPOSE))[0], 0)
        self.assertEqual(self.check(with_helper_lines(LIVE_COMPOSE).replace("\n", "\r\n"))[0], 0)

    def test_every_fault_that_takes_live_down_is_refused_in_plain_words(self) -> None:
        right = with_helper_lines(LIVE_COMPOSE)
        copy = checker.read_helper_instances(ROOT / checker.HELPER_INSTANCES)["rehearsal-copy"]
        for label, text, words in (
            ("the helper's address", right.replace(LIVE.app, LIVE.helper), LIVE.app),
            ("the copy's address", right.replace(LIVE.app, copy.app), LIVE.app),
            ("another letter in the network", right.replace(LIVE.network, "sqag-blender-helper-Live"), LIVE.network),
            ("the copy's network", right.replace(LIVE.network, copy.network), LIVE.network),
            ("no lines", LIVE_COMPOSE, LIVE.network),
            ("only the service's lines", right.split("networks:\n  blender-helper:\n    external")[0], LIVE.network),
            ("no external", right.replace("    external: true\n", ""), LIVE.network),
            ("another service", right.replace("  quote-internal:", "  quote:"), "quote-internal"),
            ("no services", "networks: x\n", "quote-internal"),
            ("a service without lines", "services:\n  quote-internal: x\n", "quote-internal"),
            ("a tab", right.replace("    image", "\timage"), "cannot be read"),
            ("not text", b"\xff\xfe\x00", "cannot be read"),
            ("no file", None, "cannot be read"),
        ):
            with self.subTest(label):
                self.assertNotEqual(text, right)
                code, said = self.check(text)
                self.assertEqual(code, 1)
                self.assertIn(words, said)

    def test_a_file_that_cannot_be_read_is_told_with_its_line_and_the_reason(self) -> None:
        right = with_helper_lines(LIVE_COMPOSE)
        where = {line.strip(): number for number, line in enumerate(right.splitlines(), 1)}
        address, name = f'ipv4_address: "{LIVE.app}"', f'name: "{LIVE.network}"'
        for label, text, line, reason in (
            ("a wrong indent", right.replace("      blender-helper:\n", "       blender-helper:\n", 1).replace(f"        {address}", f"      {address}"),
             where[address], "unexpected indentation"),
            ("a missing space", right.replace("ipv4_address: ", "ipv4_address:"), where[address], "expected 'key: value'"),
            ("a tab", right.replace("    image", "\timage"), 4, "tab indentation"),
            ("lines in one row", right.replace("  quote-internal:", "  quote-internal: {}"), 3, "unsupported YAML value"),
            ("an open quote", right.replace(name, name[:-1]), where[name], "unterminated double-quoted string"),
            ("a bad escape", right.replace(name, name.replace("sqag", "\\q")), where[name], "double-quoted string that cannot be read"),
            ("the same name twice", right + "services:\n", len(right.splitlines()) + 1, "duplicate key"),
            ("a first line too far in", " a: 1\n" + right, 3, "less indented than the first line"),
            ("a mark at the front", "\ufeff" + right, 1, "expected 'key: value'"),
            ("Windows line ends", right.replace("    image", "\timage").replace("\n", "\r\n"), 4, "tab indentation"),
            ("not text", right.encode() + b"\xff\n", len(right.splitlines()) + 1, "not UTF-8 text"),
        ):
            with self.subTest(label):
                code, said = self.check(text)
                self.assertEqual(code, 1)
                self.assertIn(f"live's compose file cannot be read: line {line}: {reason}", json.loads(said)["errors"][0])
        (error,) = json.loads(self.check(None)[1])["errors"]
        self.assertRegex(error, r"cannot be read: (?!line)\w+ \w+")  # the system's own reason, such as "No such file"

    def test_nothing_of_a_faulty_line_is_printed(self) -> None:
        # A key typed into the file by mistake must not reach the screen, whatever is wrong with its line.
        value = "made-up-value-7Q"
        right = with_helper_lines(LIVE_COMPOSE)
        for label, line, reason in (
            ("too far in", f"    extra: 1\n      {value}: 1", "unexpected indentation"),
            ("no name", f"    {value}", "expected 'key: value'"),
            ("in a list", f"    extra:\n      - a\n      {value}: 1", "expected a list item"),
            ("a kind it does not take", f"    extra: *{value}", "unsupported YAML value"),
            ("a row of that kind", f"    *{value}", "unsupported YAML construct"),
            ("twice", f"    {value}: 1\n    {value}: 2", "duplicate key"),
            ("an open quote", f'    extra: "{value}', "unterminated double-quoted string"),
            ("an open single quote", f"    extra: '{value}", "unterminated single-quoted string"),
            ("a bad escape", f'    extra: "\\q{value}"', "double-quoted string that cannot be read"),
            ("a tab", f"\t{value}: 1", "tab indentation"),
        ):
            with self.subTest(label):
                code, said = self.check(right.replace("  quote-internal:\n", f"  quote-internal:\n{line}\n", 1))
                self.assertEqual(code, 1)
                self.assertRegex(said, rf"cannot be read: line \d+: {re.escape(reason)}")
                self.assertNotIn(value[:5], said)

    def test_the_runbook_asks_it_before_the_push_and_looks_at_the_server_before_the_deploy(self) -> None:
        step = between("**8.3 Switch live**", "**8.4 Pass B")
        order = [step.index(words) for words in (
            r"python scripts\check_rehearsal_map.py --live-compose", "and push it", "check --instance live",
            "Environment Variables", "- Deploy in Coolify.")]
        self.assertEqual(order, sorted(order))
        look = flat(between("**Right before the deploy", "- Deploy in Coolify.", step))
        self.assertIn("a kept one too", look)
        for name in (design_converter.URL_SETTING, design_converter.KEY_SETTING):
            self.assertIn(name, look)


class WayBackTests(unittest.TestCase):
    """When live is down because of its network lines, the version before stops at them too."""

    PASSAGE = "**Live is down because of the 3D helper's network lines.**"

    def test_the_lines_that_go_out_are_those_that_went_in(self) -> None:
        (lines,) = yaml_blocks(between(self.PASSAGE, "- **A rollback by hand** goes"))
        service, _, network = lines.partition("networks:\n  blender-helper:\n    external")
        text = with_helper_lines(LIVE_COMPOSE)
        for part in (textwrap.indent(textwrap.dedent(service), "    "), "networks:\n  blender-helper:\n    external" + network):
            self.assertEqual(text.count(part), 1, part)
            text = text.replace(part, "")
        self.assertEqual(text, LIVE_COMPOSE)

    def test_the_reader_knows_the_case_by_the_words_docker_says(self) -> None:
        # Seen on Docker 28 and 29 (evidence of pull request 847, out-night-28.txt and out-night3-29.txt).
        passage = flat(between(self.PASSAGE, "- **A rollback by hand** goes"))
        for words in ("Address already in use", "no configured subnet contains IP address", "declared as external, but could not be found"):
            self.assertIn(words, passage)
        # Seen from Docker itself, not yet in Coolify's log: the rehearsal looks.
        self.assertIn("nobody has seen yet that Coolify prints them unchanged",
                      flat(between("**Look at the helper beside its app.**", "**Seed on the current image.**")))

    def test_each_way_back_leads_there(self) -> None:
        by_hand = flat(between("- **A rollback by hand** goes", "Keep the previous version's branch"))
        self.assertIn("network lines", by_hand)
        self.assertIn("network lines", flat(between("**Look at live's 3D helper**", "**8.4 Pass B")))
        self.assertIn("network lines", flat(between("**The 3D helper stays through a rollback:**", self.PASSAGE)))
        # Where the script sends a person whose rollback stopped at the same lines.
        self.assertIn("step 8.5, 'A rollback by hand'", live_rollback.BY_HAND)

    def test_a_failed_deployment_sends_the_reader_there(self) -> None:
        deployed = flat(between("- Deploy in Coolify.", "- Ask live.", between("**8.3 Switch live**", "**8.4 Pass B")))
        self.assertIn("If it failed, open live. When it does not answer, go back at once (8.5): "
                      f"{self.PASSAGE.removesuffix('.**')}** when the deployment's log says so, else **A rollback by hand**.", deployed)

    def test_the_stay_of_the_helper_names_its_one_exception(self) -> None:
        stays = flat(between("**The 3D helper stays through a rollback:**", "- **3D files off without a rollback**"))
        self.assertIn(f"The one exception is the point {self.PASSAGE.removesuffix('.**')}** below.", stays)


class NightStepTests(unittest.TestCase):
    SECTION = between("### 3D files are refused on live", "### No site on the server answers")

    @unittest.skipUnless(BASH, "bash is required")
    def test_the_last_five_files_are_the_newest_with_their_time(self) -> None:
        (command,) = re.findall(r"bash -lc '(grep -rh design_file_read [^\n]*)'\"\n", self.SECTION)
        with tempfile.TemporaryDirectory() as folder:
            # Made so that a folder read in the order of its making, or of its names backwards, gives another order.
            first = datetime(2026, 12, 25, 1, 0, tzinfo=timezone.utc)
            days = [first + timedelta(days=day) for day in range(12)]
            for day in days[6:] + days[:6]:
                with mock.patch.object(server.dt, "datetime", mock.Mock(wraps=datetime, now=lambda zone=None, day=day: day)):
                    self.assertTrue(server.write_local_log("design_file_read", {
                        "kind": "blend", "how": "refused", "seconds": 1.0, "code": "converter_failed", "cause": f"helper_day{day.day}",
                        "error_reference": "ERR-fixture"}, Path(folder)))
            done = subprocess.run([BASH, "-c", command.replace("`$", "$")], env={**os.environ, "QUOTE_LOG_ROOT": Path(folder).as_posix()},
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stderr, "")
        self.assertEqual(re.findall(r"helper_day(\d+)", done.stdout), ["1", "2", "3", "4", "5"])
        self.assertEqual(re.findall(r"2027-01-0(\d) \d\d:\d\d:\d\d", done.stdout), ["1", "2", "3", "4", "5"])
        self.assertLess(done.stdout.rindex("2027-01-05"), done.stdout.rindex("helper_day5"))

    def test_every_word_of_check_has_its_line(self) -> None:
        # What "check" can say, from the script itself, up to its first name or value.
        # A fault that names something in its middle ("the network $NETWORK is missing") has the words on both sides in one saying.
        table = [line.split("|")[1] for line in self.SECTION.splitlines() if line.startswith("| ")]
        sayings = re.findall(r'"([^"]+)"', " ".join(table))
        faults = re.findall(r'\bfault "([^"\n]+)', HOST_SCRIPT)
        self.assertGreater(len(faults), 12)
        for fault in faults:
            with self.subTest(fault):
                words = [part.strip().rstrip(":").removesuffix(" for") for part in re.split(r"\$(?:\(.*|\{[^}]*\}|\w+)", fault) if part.strip()]
                self.assertTrue(any(re.search(".*".join(map(re.escape, words)), saying) for saying in sayings), words)

    def test_a_new_key_at_night_has_a_folder_for_its_record(self) -> None:
        self.assertIn("$out = ", self.SECTION)
        self.assertLess(self.SECTION.index("$out = "), self.SECTION.index("then deploy live."))


class SentenceTests(unittest.TestCase):
    def test_the_standing_ok_does_not_cover_the_helper(self) -> None:
        # The map's half is held by scripts/check_rehearsal_map.py (HELPER_APPROVAL).
        standing = flat(between("The owner's standing scope confirmation", "### Per-release order"))
        self.assertIn("It does not cover the 3D helper either: a test app's helper, its network, its key and its two settings each "
                      "need the owner's own OK for that release (INT-SQAG-202612310007).", standing)

    def test_the_one_question_names_every_part_of_lives_helper(self) -> None:
        question = flat(between("**Ask the owner once**", "The candidate leaves out nothing live has."))
        for part in ("a helper, its network, its key and its two settings", "lines in live's compose file", "restart of Coolify's proxy"):
            self.assertIn(part, question)

    def test_a_label_that_names_the_helper_is_not_called_harmless(self) -> None:
        look = flat(between("**Look at live's 3D helper**", "**8.4 Pass B"))
        self.assertNotIn("A fault here does not stop pictures and PDFs", look)
        self.assertIn("nobody reaches live", look)

    def test_the_times_an_analysis_can_take_are_those_of_the_code(self) -> None:
        count = flat(between("Count what runs on live.", "Give live its helper."))
        self.assertIn(f"up to {int(design_converter.DEADLINE_SECONDS // 60)} minutes", count)
        settings = (ROOT / "deploy" / "internal" / "release-settings.json").read_text(encoding="utf-8")
        seconds = int(re.search(r'"OPENROUTER_REQUEST_TIMEOUT_SECONDS": "(\d+)"', settings)[1])
        self.assertIn(f"up to {seconds // 60} minutes", count.split("AI", 1)[1])
        self.assertIn("Re message", count)
        self.assertIn("cut off", count)


if __name__ == "__main__":
    unittest.main()
