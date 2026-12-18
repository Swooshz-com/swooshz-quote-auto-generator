"""A function or constant of the app that nothing names any more must go with its last caller.

Failure this prevents: a function whose last caller was removed stays in `webapp/` for months, is read and
maintained, and looks like a live feature (#575 found 27 of them).

It is a word count over the tracked files, so a mention in a test, a script, a page or a doc counts as a use.
"""
import ast
import re
import subprocess
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORD = re.compile(r"[A-Za-z_]\w*", re.ASCII)
MODULE = re.compile(r"webapp/[^/]+\.py")
# Names kept although nothing else names them, each with its reason.
KEPT = {
    "QUANTITY_RULES": "the quantity rules of #334, whose rule-based sizes are not built yet",
}


def repository_files() -> dict[str, str]:
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, check=True,
    ).stdout.decode("utf-8").split("\0")
    files = {}
    for name in listed:
        path = ROOT / name
        # This file is left out: naming a kept name here is not a use of it.
        if name and path.is_file() and path != Path(__file__).resolve():
            content = path.read_bytes()
            if b"\0" not in content:
                files[name] = content.decode("utf-8", errors="replace")
    return files


def defined_names(node: ast.stmt) -> list[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
    return [item.id for target in targets for item in ast.walk(target) if isinstance(item, ast.Name)]


def names_used_nowhere(files: dict[str, str]) -> set[str]:
    """Top-level names of `webapp/*.py` that appear only inside their own definitions."""
    mentions = Counter(word for text in files.values() for word in WORD.findall(text))
    own = Counter()
    for name, text in files.items():
        if MODULE.fullmatch(name):
            lines = text.split("\n")
            for node in ast.parse(text).body:
                words = Counter(WORD.findall("\n".join(lines[node.lineno - 1:node.end_lineno])))
                own.update({defined: words[defined] for defined in set(defined_names(node))})
    return {name for name, count in own.items() if mentions[name] == count}


class UnusedModuleNamesTest(unittest.TestCase):
    def test_every_top_level_name_of_the_app_is_named_somewhere_else(self):
        files = repository_files()
        self.assertIn("webapp/server.py", files)
        unused = names_used_nowhere(files)
        self.assertEqual(
            sorted(unused - KEPT.keys()), [],
            "Nothing else in the repository names these. Remove them, or add them to KEPT with the reason.",
        )
        self.assertEqual(sorted(KEPT.keys() - unused), [], "These are used now, or gone: take them out of KEPT.")

    def test_only_a_mention_outside_its_own_definition_counts_as_a_use(self):
        files = {
            "webapp/one.py": (
                "LEFT_OVER = 1\nUSED_HERE = 2\nBY_PAGE: int = 3\n"
                "def recursive(value):\n    return recursive(value - 1)\n"
                "def called():\n    return USED_HERE\n"
                "def by_text():\n    pass\n"
                "class Forgotten:\n    pass\n"
            ),
            "webapp/two.py": "from webapp.one import called\nRESULT = called()\nprint(RESULT, LEFT_OVER_TOO)\n",
            "webapp/static/app.js": "const label = BY_PAGE;\n",
            "scripts/run.py": "getattr(module, 'by_text')\nNOT_AN_APP_MODULE = 1\n",
        }
        self.assertEqual(names_used_nowhere(files), {"LEFT_OVER", "recursive", "Forgotten"})


if __name__ == "__main__":
    unittest.main()
