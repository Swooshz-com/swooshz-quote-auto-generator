"""Release settings record and names-only checker tests."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import scripts.check_release_settings as checker  # noqa: E402
from scripts.set_blender_helper_key import HELPER_URL  # noqa: E402
from webapp.ai_gateway import INPUT_TOKENS_KEYS, input_tokens_value  # noqa: E402
from webapp.design_converter import KEY_SETTING, URL_SETTING, HelperConverter  # noqa: E402
from webapp.draft_input_budget import DRAFT_INPUT_RESERVE_TOKENS  # noqa: E402

SETTINGS = ROOT / "deploy" / "internal" / "release-settings.json"
TEMPLATE = ROOT / "deploy" / "internal-uat" / "coolify" / "sqag.uat.env.example"


def run_checker(*args: str) -> tuple[int, str]:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = checker.main(list(args))
    return code, buffer.getvalue()


class ReleaseSettingsFileTests(unittest.TestCase):
    def test_repo_file_passes(self) -> None:
        code, out = run_checker()
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["status"], "ok")

    def test_re_uses_one_route_and_no_model_is_below_gpt_6_luna(self) -> None:
        # Owner (INT-SQAG-202611260011): no AI route below gpt-6-luna, and Re has one route (BASIS_LINE).
        shared = json.loads(SETTINGS.read_text(encoding="utf-8"))["shared"]
        models = {name: value for name, value in shared.items() if name.startswith("OPENROUTER_") and name.endswith("_MODEL")}
        self.assertEqual(set(models.values()) - {"openai/gpt-6-luna", "openai/gpt-6.1-sol"}, set(), models)
        self.assertEqual(models["OPENROUTER_BASIS_LINE_MODEL"], "openai/gpt-6-luna")
        self.assertFalse([name for name in shared if name.startswith("OPENROUTER_BASIS_ANSWER_")])
        self.assertEqual(shared["OPENROUTER_BASIS_LINE_REASONING_EFFORT"], "high")

    def test_names_cover_the_env_template_exactly(self) -> None:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        self.assertEqual(checker.settings_names(data), set(checker.parse_template(TEMPLATE)))

    def test_require_complete_fails_while_values_are_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_settings(Path(tmp), lambda d: d["shared"].__setitem__("OPENROUTER_DRAFT_INPUT_TOKENS", None))
            settings = ("--settings", str(path), "--template", str(TEMPLATE))
            self.assertEqual(run_checker(*settings)[0], 0)
            code, out = run_checker(*settings, "--require-complete")
        self.assertEqual(code, 1)
        self.assertIn("OPENROUTER_DRAFT_INPUT_TOKENS", json.loads(out)["pending"])

    def test_both_draft_input_sizes_are_recorded_and_accepted_by_the_app(self) -> None:
        # Owner (INT-SQAG-202612230007): 922000 for both. Without a usable value an app stops every AI feature.
        shared = json.loads(SETTINGS.read_text(encoding="utf-8"))["shared"]
        for name in INPUT_TOKENS_KEYS.values():
            with self.subTest(name=name):
                self.assertEqual(shared[name], "922000")
                self.assertEqual(input_tokens_value(shared[name]), 922000)
        pending = json.loads(run_checker("--require-complete")[1])["pending"]
        self.assertFalse(set(pending) & set(INPUT_TOKENS_KEYS.values()), pending)

    def test_the_blender_helpers_address_is_shared_and_its_key_is_only_a_name(self) -> None:
        # One of the two alone stops the app's start, so a release that lacks either must be told before its deploy.
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        self.assertEqual(data["shared"].get(URL_SETTING), HELPER_URL)
        self.assertIsInstance(HelperConverter(data["shared"][URL_SETTING], b"k" * 48), HelperConverter)
        self.assertIn(KEY_SETTING, data["never_in_git"])
        self.assertFalse({URL_SETTING, KEY_SETTING} & set(data["optional"]))
        every = checker.settings_names(data)
        for name in (URL_SETTING, KEY_SETTING):
            self.assertEqual(checker.compare_env_names(data, every - {name}, set())["missing"], [name])

    def write_settings(self, folder: Path, mutate) -> Path:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        mutate(data)
        path = folder / "settings.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_secret_like_shared_value_is_refused_without_echo(self) -> None:
        planted = "sk-or-v1-" + "a1b2c3d4" * 6
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_settings(Path(tmp), lambda d: d["shared"].__setitem__("OPENROUTER_DRAFT_MODEL", planted))
            code, out = run_checker("--settings", str(path), "--template", str(TEMPLATE))
        self.assertEqual(code, 1)
        self.assertNotIn(planted, out)

    def check_shared_value(self, name: str, value: str) -> tuple[int, list[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_settings(Path(tmp), lambda d: d["shared"].__setitem__(name, value))
            code, out = run_checker("--settings", str(path), "--template", str(TEMPLATE))
        return code, [error for error in json.loads(out)["errors"] if name in error]

    def test_draft_input_sizes_are_values_the_app_accepts(self) -> None:
        # PR 526 G2 L2: a size the gateway refuses would stop every AI feature once set on the app, and one at or
        # below the reserve would fail every draft, so a release cannot record either.
        names = sorted(INPUT_TOKENS_KEYS.values())
        self.assertEqual(names, ["OPENROUTER_DRAFT_HIGH_QUALITY_INPUT_TOKENS", "OPENROUTER_DRAFT_INPUT_TOKENS"])
        for name in names:
            for value in ("272,000", "272k", "0272000", "+272000", " 272000", "272000 ", "272000.0", "2.72e5", "0", "-1",
                          "1000000000", "\u0662\u0667\u0662\u0660\u0660\u0660"):
                with self.subTest(name=name, refused=value):
                    code, errors = self.check_shared_value(name, value)
                    self.assertEqual(code, 1)
                    self.assertEqual(len(errors), 1, errors)
                    self.assertIn("a whole number from 1 to 999,999,999", errors[0])
                    self.assertIsNone(input_tokens_value(value))
            for value in ("1", str(DRAFT_INPUT_RESERVE_TOKENS)):
                with self.subTest(name=name, too_small=value):
                    code, errors = self.check_shared_value(name, value)
                    self.assertEqual(code, 1)
                    self.assertIn(f"above {DRAFT_INPUT_RESERVE_TOKENS:,}", errors[0])
            for value in (str(DRAFT_INPUT_RESERVE_TOKENS + 1), "999999999"):
                with self.subTest(name=name, accepted=value):
                    self.assertEqual(self.check_shared_value(name, value), (0, []))

    def test_an_empty_draft_input_size_is_refused_once(self) -> None:
        code, errors = self.check_shared_value("OPENROUTER_DRAFT_INPUT_TOKENS", "")
        self.assertEqual((code, len(errors)), (1, 1), errors)

    def test_name_in_two_groups_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_settings(Path(tmp), lambda d: d["per_app"].append("SESSION_SECRET"))
            code, out = run_checker("--settings", str(path), "--template", str(TEMPLATE))
        self.assertEqual(code, 1)
        self.assertIn("SESSION_SECRET", out)

    def test_fixed_template_value_must_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_settings(Path(tmp), lambda d: d["shared"].__setitem__("APP_MODE", "local"))
            code, out = run_checker("--settings", str(path), "--template", str(TEMPLATE))
        self.assertEqual(code, 1)
        self.assertIn("APP_MODE", out)


class EnvNamesComparisonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        self.all_names = sorted(checker.settings_names(self.data))
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def names_file(self, lines: list[str], name: str = "names.txt") -> Path:
        path = self.folder / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_full_name_list_passes(self) -> None:
        code, out = run_checker("--env-names", str(self.names_file(self.all_names)))
        self.assertEqual(code, 0, out)
        report = json.loads(out)
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["unexpected"], [])

    def test_missing_zdr_is_named(self) -> None:
        names = [n for n in self.all_names if n != "OPENROUTER_ZDR"]
        code, out = run_checker("--env-names", str(self.names_file(names)))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["missing"], ["OPENROUTER_ZDR"])

    def test_optional_names_may_be_absent(self) -> None:
        names = [n for n in self.all_names if n not in self.data["optional"]]
        code, out = run_checker("--env-names", str(self.names_file(names)))
        self.assertEqual(code, 0, out)

    def test_value_line_is_refused_without_echo(self) -> None:
        planted = "hunter2-very-private-value"
        names = self.all_names + [f"SESSION_SECRET={planted}"]
        code, out = run_checker("--env-names", str(self.names_file(names)))
        self.assertEqual(code, 1)
        self.assertIn("contains '='", out)
        self.assertNotIn(planted, out)

    def test_unexpected_and_must_be_unset_names_fail(self) -> None:
        names = self.all_names + ["SOMETHING_NEW", "OIDC_CLIENT_ID", "OPENROUTER_DRAFT_SCHEMA_ENABLED"]
        code, out = run_checker("--env-names", str(self.names_file(names)))
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["unexpected"], ["SOMETHING_NEW"])
        self.assertEqual(report["must_be_unset_present"], ["OIDC_CLIENT_ID", "OPENROUTER_DRAFT_SCHEMA_ENABLED"])

    def test_retired_re_answer_route_names_must_be_removed_from_an_app(self) -> None:
        # The live app still holds them until the deploy that ships the one-route Re removes them.
        retired = ["OPENROUTER_BASIS_ANSWER_MODEL", "OPENROUTER_BASIS_ANSWER_PROVIDER_ONLY", "OPENROUTER_BASIS_ANSWER_REASONING_EFFORT"]
        code, out = run_checker("--env-names", str(self.names_file(self.all_names + retired)))
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["must_be_unset_present"], retired)
        self.assertEqual(report["unexpected"], [])

    def test_platform_and_image_names_are_ignored(self) -> None:
        names = self.all_names + ["HOSTNAME", "COOLIFY_FQDN", "PATH", "NIXPACKS_PATH"]
        ignore = self.names_file(["PATH", "NIXPACKS_PATH"], "image.txt")
        code, out = run_checker("--env-names", str(self.names_file(names)), "--ignore-names", str(ignore))
        self.assertEqual(code, 0, out)


    def test_coolify_predefined_names_are_platform_names(self) -> None:
        # Coolify sets SOURCE_COMMIT (the deployed commit) and HOST (0.0.0.0
        # when unset) on every app; the d07c910 live check flagged both.
        names = self.all_names + ["HOST", "SOURCE_COMMIT"]
        code, out = run_checker("--env-names", str(self.names_file(names)))
        self.assertEqual(code, 0, out)


class AppNeverReadsSettingsTests(unittest.TestCase):
    def test_webapp_source_never_names_the_settings_file(self) -> None:
        for path in (ROOT / "webapp").rglob("*"):
            if path.is_file() and path.suffix in {".py", ".js", ".html", ".json", ".css"}:
                text = path.read_text(encoding="utf-8", errors="ignore")
                self.assertNotIn("release-settings", text, str(path))
                self.assertNotIn("release_settings", text, str(path))

    def test_server_config_load_never_opens_the_settings_file(self) -> None:
        probe = (
            "import sys\n"
            "def hook(event, args):\n"
            "    if event == 'open' and args and 'release-settings' in str(args[0]):\n"
            "        raise SystemExit('opened release settings')\n"
            "sys.addaudithook(hook)\n"
            "sys.path.insert(0, 'webapp')\n"
            "import server\n"
            "status = server.deploy_uat_preflight_status()\n"
            "print('checks', len(status['checks']))\n"
        )
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("SQAG_", "OPENROUTER_", "QUOTE_", "AUTH_", "APP_MODE", "SESSION_"))
        }
        env.update({"SQAG_DISABLE_DOTENV": "1", "APP_MODE": "deploy", "PYTHONDONTWRITEBYTECODE": "1"})
        result = subprocess.run(
            [sys.executable, "-c", probe], cwd=ROOT, env=env, capture_output=True, text=True, timeout=180
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("checks", result.stdout)


if __name__ == "__main__":
    unittest.main()
