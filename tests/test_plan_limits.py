"""The one list of what a plan could change (webapp/plan_limits.py), its page, and the guard that keeps it the only one (#884).

What the guard cannot see: a plan limit under a name that says nothing of a limit, such as `MAX_PROFILES = 5` (about ten
technical `MAX_` names come or move each week, so checking them all would only teach everybody to wave it through); a
setting whose name is put together while the app runs; and a number on the page in words the patterns below do not know.
`docs/repo-map.md` names the list as the one home, and a review checks the rest.
"""
import ast
import contextlib
import dataclasses
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import build_plan_limits_page, quote_template
from webapp import (
    draft_input_budget, internal_password_auth, model_intake, plan_limits, quote_api_composition,
    quote_api_registry, server,
)

ROOT = Path(__file__).resolve().parents[1]
LIST_FILE = "webapp/plan_limits.py"
MIB = 1024 * 1024

# Today's values, written out once: a release that means to change none must leave this as it is.
# key: (value, least, most, kept)
TODAY = {
    "quote_templates": (10, 0, 100, True),
    "files_per_quote": (8, 1, 8, True),
    "pdf_pages_per_quote": (96, 1, 96, True),
    "upload_mib_per_quote": (128, 1, 128, True),
    "price_list_rows": (500, 1, 500, True),
    "api_requests_per_day": (100, 1, 100, True),
    "api_requests_per_minute": (15, 1, 15, True),
    "api_jobs_at_once": (2, 1, 2, True),
    "api_reads_per_minute": (120, 1, 120, True),
    "saved_quotes": (None, 1, None, False),
    "company_profiles": (None, 1, None, False),
    "price_lists": (None, 1, None, False),
    "ai_uses": (None, 0, None, False),
    "storage_mib": (None, 1, None, False),
}
# The names the app reads each listed number under, where each stands, and its value today.
NAMES = {
    "MAX_REFERENCE_IMAGES": (draft_input_budget, 8),
    "MAX_DRAFT_PDF_PAGES": (server, 96),
    "MAX_DRAFT_SOURCE_BYTES": (server, 128 * MIB),
    "MAX_PRICING_REFERENCE_ROWS": (server, 500),
    "QUOTE_TEMPLATE_LIMIT_ENV_NAME": (server, "SQAG_QUOTE_TEMPLATE_LIMIT"),
    "QUOTE_TEMPLATE_DEFAULT_LIMIT": (server, 10),
    "QUOTE_TEMPLATE_MAX_LIMIT": (server, 100),
    "CREATES_PER_MINUTE_PER_TENANT": (quote_api_registry, 15),
    "ACCEPTED_REQUESTS_PER_UTC_DAY_PER_TENANT": (quote_api_registry, 100),
    "ACTIVE_JOBS_PER_TENANT": (quote_api_registry, 2),
    "POLLS_PER_MINUTE_PER_CALLER": (quote_api_registry, 120),
}

LIMIT_NAME = re.compile(
    r"[A-Z0-9_]*(?:_PER_(?:MINUTE|HOUR|DAY|UTC_DAY|MONTH|TENANT|CALLER|WORKSPACE|QUOTE|PERSON|JOB)|_LIMIT)")
LIMIT_SETTING = re.compile(r"SQAG_[A-Z0-9_]*(?:LIMIT|MAX|QUOTA)[A-Z0-9_]*")
# Limits that are no plan's, with the reason each stands outside the list.
OUTSIDE_THE_LIST = {
    "MAX_RUNNING_LIMIT": "how many API jobs one server runs at once: protects the server",
    "MAX_SENDS_PER_JOB": "AI sends of one API job: the analysis's own send budget, pinned to it by a test",
    "RATE_LIMITED_PER_PERSON": "which pages count requests by person: protects against abuse, and no number",
    "SQAG_QUOTE_API_MAX_RUNNING_JOBS": "how many API jobs one server runs at once: protects the server",
}
# The numbers the page still holds itself: (file, how it stands there, key, how many times). Each goes once the page reads
# it from the server; until then it must be the list's number, and no further copy may come.
APP_JS, INDEX = "webapp/static/app.js", "webapp/static/index.html"
PAGE_COPIES = (
    (APP_JS, r"\bMAX_REFERENCE_IMAGES = (\d+)", "files_per_quote", 1),
    (APP_JS, r"\bMAX_REFERENCE_TOTAL_MIB = (\d+)", "upload_mib_per_quote", 1),
    (APP_JS, r"\bMAX_REFERENCE_PDF_PAGES = (\d+)", "pdf_pages_per_quote", 1),
    (APP_JS, r"\b(\d+) (?:reference files|references)\b", "files_per_quote", 0),
    (APP_JS, r"\b(\d+) pages\b", "pdf_pages_per_quote", 2),
    (APP_JS, r"\b(\d+) MiB in total\b", "upload_mib_per_quote", 1),
    (APP_JS, r"\b(\d+) rows\b", "price_list_rows", 0),
    (APP_JS, r"\blimit ?: (\d+)", "quote_templates", 2),
    (APP_JS, r"\b(\d+) (?:saved|quote) templates\b", "quote_templates", 0),
    (INDEX, r"\b(\d+) (?:reference files|references)\b", "files_per_quote", 1),
    (INDEX, r"\b(\d+) pages\b", "pdf_pages_per_quote", 1),
    (INDEX, r"\b(\d+) MiB in total\b", "upload_mib_per_quote", 1),
)
PAGE_NAME = re.compile(r"\b(?:const|let|var) ([A-Z][A-Z0-9_]*) =")


def app_files() -> dict[str, str]:
    files = [*(ROOT / "webapp").glob("*.py"), ROOT / APP_JS, ROOT / INDEX]
    return {path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8") for path in files}


def given_names(node: ast.AST):
    """(name, what it is given) of an assignment; a tuple's names each with the whole right side."""
    if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
        for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
            for item in ast.walk(target):
                if isinstance(item, (ast.Name, ast.Attribute)):
                    yield (item.id if isinstance(item, ast.Name) else item.attr), node.value


def from_the_list(value: ast.AST) -> bool:
    return any(isinstance(item, ast.Name) and item.id == "plan_limits" for item in ast.walk(value))


def python_faults(path: str, text: str):
    for node in ast.walk(ast.parse(text)):
        for name, value in given_names(node):
            listed = name in NAMES
            if (listed or (LIMIT_NAME.fullmatch(name) and name not in OUTSIDE_THE_LIST)) and not from_the_list(value):
                yield f"{path}: {name} must take its value from the list" if listed else f"{path}: new limit {name}"
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and LIMIT_SETTING.fullmatch(node.value) and node.value not in OUTSIDE_THE_LIST):
            yield f"{path}: new limit setting {node.value}"


def page_faults(pages: dict[str, str]):
    for path, pattern, key, times in PAGE_COPIES:
        numbers = re.findall(pattern, pages[path])
        listed = plan_limits.limit(key).value
        if len(numbers) != times:
            yield f"{path}: {key} stands there {len(numbers)} times as /{pattern}/, not {times}"
        if any(int(number) != listed for number in numbers):
            yield f"{path}: {key} is {numbers}, the list says {listed}"
    for name in PAGE_NAME.findall(pages[APP_JS]):
        # MAX_REFERENCE_IMAGES is the one listed name the page shares; its number is checked above.
        if LIMIT_NAME.fullmatch(name) or (name in NAMES and name != "MAX_REFERENCE_IMAGES"):
            yield f"{APP_JS}: new limit {name}"


def limits_outside_the_list(files: dict[str, str]) -> list[str]:
    """Every place that holds a plan's limit, or a new limit or limit setting, of its own."""
    found = [fault for path, text in files.items() if path.endswith(".py") and path != LIST_FILE
             for fault in python_faults(path, text)]
    return found + list(page_faults({path: re.sub(r"(?m)^\s*//.*$", "", files[path]) for path in (APP_JS, INDEX)}))


class TheListTest(unittest.TestCase):
    def test_every_value_is_as_today(self):
        self.assertEqual({limit.key: (limit.value, limit.least, limit.most, limit.kept) for limit in plan_limits.LIMITS},
                         TODAY)
        self.assertEqual(len(plan_limits.LIMITS), len(TODAY), "a key stands on the list twice")
        for name, (module, today) in NAMES.items():
            with self.subTest(name=name):
                self.assertEqual(getattr(module, name), today)
        self.assertEqual(draft_input_budget.DRAFT_INPUT_RESERVE_TOKENS, 200_000)

    def test_a_number_outside_the_range_is_refused(self):
        for limit in plan_limits.LIMITS:
            if not limit.kept:
                continue
            for bad in (limit.least - 1, limit.most + 1, None, True, "8", 1.5):
                with self.subTest(key=limit.key, bad=bad), self.assertRaises(ValueError):
                    dataclasses.replace(limit, value=bad)
            for good in (limit.least, limit.most):
                self.assertEqual(dataclasses.replace(limit, value=good).value, good)

    def test_a_maximum_nothing_keeps_to_cannot_be_given_a_number(self):
        for limit in plan_limits.LIMITS:
            if limit.kept:
                continue
            with self.subTest(key=limit.key):
                with self.assertRaisesRegex(ValueError, "nothing in the app keeps to it"):
                    dataclasses.replace(limit, value=50)
                self.assertEqual(dataclasses.replace(limit, value=50, kept=True).value, 50)

    def test_what_a_limit_counts_for_comes_from_a_closed_set(self):
        with self.assertRaises(ValueError):
            dataclasses.replace(plan_limits.limit("saved_quotes"), per="person")

    def test_a_lower_number_waits_until_the_app_keeps_to_it(self):
        # The app reads these at their safe maximum, so a lower number on the list would only look kept to.
        for limit in plan_limits.LIMITS:
            if limit.kept and limit.key != "quote_templates":
                with self.subTest(key=limit.key):
                    self.assertEqual(limit.value, limit.most)

    def test_the_list_needs_nothing_of_the_app(self):
        imported = set()
        for node in ast.walk(ast.parse((ROOT / LIST_FILE).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add("." if node.level else node.module.split(".")[0])
        self.assertLessEqual(imported, sys.stdlib_module_names)


class ThePageTest(unittest.TestCase):
    def test_the_page_is_what_the_list_makes_and_a_changed_one_fails(self):
        page = build_plan_limits_page.PAGE_PATH.read_text(encoding="utf-8")
        self.assertEqual(page, build_plan_limits_page.render())
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "plan-limits.md"
            with mock.patch.object(build_plan_limits_page, "PAGE_PATH", target), contextlib.redirect_stderr(
                    io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(build_plan_limits_page.main(["--check"]), 1)
                target.write_text(page.replace("**Today:** 10 ", "**Today:** 11 "), encoding="utf-8")
                self.assertEqual(build_plan_limits_page.main(["--check"]), 1)
                self.assertEqual(build_plan_limits_page.main([]), 0)
                self.assertEqual(build_plan_limits_page.main(["--check"]), 0)
            self.assertIn("build_plan_limits_page.py", err.getvalue())
            self.assertEqual(target.read_bytes(), page.encode("utf-8"))

    def test_every_entry_is_on_the_page_and_an_unkept_one_says_so(self):
        page = build_plan_limits_page.render()
        kept, rest = page.split("\n## No maximum yet\n")
        unkept, switches = rest.split("\n## On or off\n")
        for limit in plan_limits.LIMITS:
            with self.subTest(key=limit.key):
                part = kept if limit.kept else unkept
                self.assertIn(f"### {limit.name}\n", part)
                self.assertIn(f"`{limit.key}`", part)
        self.assertEqual(unkept.count("no maximum, and nothing in the app keeps to one yet"),
                         sum(not limit.kept for limit in plan_limits.LIMITS))
        for switch in plan_limits.SWITCHES:
            self.assertIn(f"### {switch.name}\n", switches)
            self.assertIn(f"`{switch.key}`", switches)

    def test_each_safety_limit_is_read_from_the_code_that_owns_it(self):
        larger = {"glb": dataclasses.replace(model_intake.STAFF_DESIGN_FORMATS["glb"], max_bytes=200 * MIB)}
        changes = [
            (server, "MAX_IMAGE_BYTES", 49 * MIB, "Picture: 49 MiB"),
            (server, "MAX_PDF_BYTES", 47 * MIB, "PDF: 47 MiB"),
            (server, "MAX_PDF_BYTES", 47 * MIB,
             "Sent through the Quotation API: picture 12 MiB, PDF 47 MiB, 3D file 64 MiB"),
            (model_intake, "STAFF_DESIGN_FORMATS", larger, "3D file: 200 MiB, and one on a quote"),
            (server, "MAX_PRICING_REFERENCE_BYTES", 11 * MIB, "Pricing reference file: 11 MiB"),
            (server, "MAX_QUOTE_LOGO_BYTES", 13 * MIB, "Logo on a quote: 13 MiB"),
            (server, "MAX_PROFILE_LOGO_BYTES", 3 * MIB, "Logo of a company profile: 3 MiB"),
            (server, "AUTHORITATIVE_BASIS_MAX_TEXT_BYTES", 2 * MIB, "Text of a Quote Basis: 2 MiB"),
            (quote_template, "MAX_BLOCKS", 31, "Blocks in a quote template: 31"),
            (quote_template, "MAX_TABLE_COLUMNS", 9, "Columns in a template's item table: 9"),
            (server, "MAX_PRICING_REFERENCE_VISUALS", 81, "Pictures in a pricing reference: 81, and 3 for one item"),
            (server, "MAX_PRICING_REFERENCE_VISUALS_PER_ITEM", 4,
             "Pictures in a pricing reference: 80, and 4 for one item"),
            (draft_input_budget, "MAX_DRAFT_BATCH_CALLS", 19, "Times one analysis may send to the AI: 19"),
            (quote_api_composition, "MAX_RUNNING_LIMIT", 9,
             "Quotation API jobs running at once on the server: 1 to 9, by a server setting"),
            (internal_password_auth, "INTERNAL_SESSION_IDLE_SECONDS", 4 * 86400,
             "With a staff password: signed out after 4 days without use"),
            (server, "SESSION_COOKIE_MAX_AGE_SECONDS", 9 * 3600, "Through the Swooshz Platform: 9 hours at most"),
            (internal_password_auth, "MAX_INTERNAL_IDENTITIES", 101, "People with a staff password: 101"),
        ]
        changes += [(server, "POST_RATE_LIMITS", {**server.POST_RATE_LIMITS, path: number}, line) for path, number, line in (
            ("/login", 77, "Sign-in tries: 77"),
            ("/api/jobs", 77, "Analyses, chat messages and Excel runs together: 77"),
            ("/api/quote-sessions", 77, "Quote saves: 77, counted for each person"),
            ("/api/settings/pricing-references/import-preview", 77, "Pricing reference imports: 77"),
            ("/api/settings/quote-templates/preview", 77, "Quote template previews: 77"),
            ("/api/log", 999, "Everything else: its own number, from 6 to 999"),
        )]
        before = build_plan_limits_page.render()
        for owner, name, other, line in changes:
            with self.subTest(line=line), mock.patch.object(owner, name, other):
                self.assertNotIn(f"- {line}\n", before)
                self.assertIn(f"- {line}\n", build_plan_limits_page.render())

    def test_a_size_that_is_no_whole_mib_is_not_rounded(self):
        with mock.patch.object(server, "MAX_QUOTE_LOGO_BYTES", 12 * MIB + 1), self.assertRaises(ValueError):
            build_plan_limits_page.render()


class TheGuardTest(unittest.TestCase):
    def planted(self, *changes: tuple[str, str, str]) -> list[str]:
        """What the guard finds in the real files with each (file, old, new) put in. Only the page and the changed files
        are read, and the changes go in together: reading server.py once takes seconds."""
        files = app_files()
        files = {path: files[path] for path in {APP_JS, INDEX, *(path for path, _old, _new in changes)}}
        for path, old, new in changes:
            self.assertIn(old, files[path])
            files[path] = files[path].replace(old, new, 1)
        return sorted(limits_outside_the_list(files))

    def test_the_app_keeps_no_plan_limit_of_its_own(self):
        self.assertEqual(limits_outside_the_list(app_files()), [])

    def test_a_listed_limit_written_as_a_number_again_is_found(self):
        for name, (_module, today) in NAMES.items():
            for line in (f"{name} = {today!r}", f"{name}: int = OTHER", f"class Kept:\n    {name} = {today!r}"):
                with self.subTest(line=line):
                    self.assertEqual(list(python_faults("a.py", line)), [
                        f"a.py: {name} must take its value from the list",
                        *(["a.py: new limit setting SQAG_QUOTE_TEMPLATE_LIMIT"] if "SQAG_" in line else [])])
            line = f"{name} = plan_limits.limit('quote_templates').most"
            self.assertEqual(list(python_faults("a.py", line)), [])

    def test_a_page_number_that_differs_is_found(self):
        self.assertEqual(self.planted(
            (APP_JS, "MAX_REFERENCE_IMAGES = 8;", "MAX_REFERENCE_IMAGES = 9;"),
            (APP_JS, "MAX_REFERENCE_TOTAL_MIB = 128;", "MAX_REFERENCE_TOTAL_MIB = 64;"),
            (APP_JS, "MAX_REFERENCE_PDF_PAGES = 96;", "MAX_REFERENCE_PDF_PAGES = 95;"),
            (APP_JS, "data.limit : 10", "data.limit : 12"),
            (APP_JS, "PDFs up to 96 pages", "PDFs up to 90 pages"),
            (APP_JS, "up to 128 MiB in total", "up to 100 MiB in total"),
            (INDEX, "Up to 8 references", "Up to 6 references"),
            (INDEX, "96 pages", "91 pages"),
            (INDEX, "128 MiB in total", "101 MiB in total"),
        ), sorted((
            f"{APP_JS}: files_per_quote is ['9'], the list says 8",
            f"{APP_JS}: upload_mib_per_quote is ['64'], the list says 128",
            f"{APP_JS}: pdf_pages_per_quote is ['95'], the list says 96",
            f"{APP_JS}: quote_templates is ['10', '12'], the list says 10",
            f"{APP_JS}: pdf_pages_per_quote is ['90', '96'], the list says 96",
            f"{APP_JS}: upload_mib_per_quote is ['100'], the list says 128",
            f"{INDEX}: files_per_quote is ['6'], the list says 8",
            f"{INDEX}: pdf_pages_per_quote is ['91'], the list says 96",
            f"{INDEX}: upload_mib_per_quote is ['101'], the list says 128",
        )))

    def test_a_further_copy_on_the_page_is_found(self):
        first = "const MAX_REFERENCE_IMAGES = 8;"
        found = self.planted((APP_JS, first, "\n".join((
            first, "const MAX_PRICING_REFERENCE_ROWS = 500;", "const SAVED_QUOTE_LIMIT = 50;",
            'const TIPS = ["Up to 500 rows", "Up to 8 reference files", "10 saved templates"];'))))
        self.assertEqual([fault.split(" as /")[0] for fault in found], [
            f"{APP_JS}: files_per_quote stands there 1 times",
            f"{APP_JS}: new limit MAX_PRICING_REFERENCE_ROWS",
            f"{APP_JS}: new limit SAVED_QUOTE_LIMIT",
            f"{APP_JS}: price_list_rows stands there 1 times",
            f"{APP_JS}: quote_templates stands there 1 times",
        ])

    def test_a_new_limit_setting_or_a_new_constant_named_as_a_limit_is_found(self):
        first = "MAX_REQUEST_BYTES = "
        self.assertEqual(
            self.planted(("webapp/server.py", first, "\n".join((
                "PROFILES = read_dotenv_value('SQAG_PROFILE_LIMIT')", "PROFILES_PER_WORKSPACE = 5", first)))),
            ["webapp/server.py: new limit PROFILES_PER_WORKSPACE",
             "webapp/server.py: new limit setting SQAG_PROFILE_LIMIT"])
        for setting in ("SQAG_MAX_SAVED_QUOTES", "SQAG_STORAGE_QUOTA_MIB"):
            with self.subTest(setting=setting):
                self.assertEqual(list(python_faults("a.py", f"read('{setting}')")), [f"a.py: new limit setting {setting}"])
        for name in ("SAVED_QUOTE_LIMIT", "AI_USES_PER_MONTH"):
            for line in (f"{name}: int = 5", f"{name}, OTHER = 5, 6"):
                with self.subTest(line=line):
                    self.assertEqual(list(python_faults("a.py", line)), [f"a.py: new limit {name}"])

    def test_every_reason_to_stand_outside_the_list_is_still_needed(self):
        text = "\n".join(text for path, text in app_files().items() if path.endswith(".py") and path != LIST_FILE)
        for name in OUTSIDE_THE_LIST:
            with self.subTest(name=name):
                self.assertRegex(text, rf"\b{name}\b")


if __name__ == "__main__":
    unittest.main()
