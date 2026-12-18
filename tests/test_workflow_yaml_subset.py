"""Every workflow stays in the plain YAML that Toolkit's governance reader can follow.

Toolkit confirms branch protection, auto-merge and security settings by reading every workflow
under .github/workflows with a reader that follows only plain YAML. A value it cannot follow
makes the whole file unreadable to it, and the governance setup then shows those settings as
out of date or not read: `permissions: {}` in blender-helper-updates.yml did that (#605).

This check rejects some of the values that reader refuses: a flow mapping (`{}` or `{a: b}`),
an anchor, alias, tag or merge key, and a flow list that does not close on its line or nests
a list, mapping, anchor, alias or tag. The reader refuses more than this (for example
`[a: b]` or `[?x]`), so passing here does not prove a value is readable. Plain flow lists such as `[main]` or
`[opened, synchronize]` and an empty `[]` are inside the subset and stay allowed, and text
inside a block scalar (`run: |`) is never read as YAML. Write `permissions: {}` as
`permissions:` with `contents: none` on the next line: once one permission is named, GitHub
sets every unnamed one to none, so the effect is the same.
"""

from __future__ import annotations

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / '.github/workflows'
# `key:` or `key: value`, the key plain or quoted; a key starting with a YAML indicator is no key.
KEY_LINE = re.compile(r'''^(?P<key>"[^"]*"|'[^']*'|[^\s"'{}\[\]#&*!|>?%@`,-][^:#]*?|-[^\s:#][^:#]*?)\s*:(?:\s+(?P<value>.*))?$''')
BLOCK_SCALAR = re.compile(r'^[|>][+-]?[0-9]?$')
NESTED = ('[', '{', '&', '*', '!')


def strip_comment(text):
    """The text before a ` #` comment that sits outside quotes."""
    quote = None
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = None
        elif char in ('"', "'"):
            quote = char
        elif char == '#' and (index == 0 or text[index - 1] == ' '):
            return text[:index].rstrip()
    return text.rstrip()


def value_problem(value):
    """Why a value is outside the subset, or None."""
    if not value:
        return None
    if value.startswith('{'):
        return 'a flow mapping'
    if value.startswith('&'):
        return 'an anchor'
    if value.startswith('*'):
        return 'an alias'
    if value.startswith('!'):
        return 'a tag'
    if value.startswith('['):
        if not value.endswith(']'):
            return 'a flow list that does not close on its line'
        items = [item.strip() for item in value[1:-1].split(',')]
        if any(item.startswith(NESTED) for item in items):
            return 'a flow list holding a nested list, mapping, anchor, alias or tag'
    return None


def flow_style_problems(text):
    """[(line number, reason)] for every value the reader cannot follow."""
    problems = []
    block = None  # the key column that opened a block scalar; deeper lines are its text
    for number, line in enumerate(text.replace('\r\n', '\n').split('\n'), start=1):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(' '))
        if block is not None:
            if not stripped or indent > block:
                continue
            block = None
        if not stripped or stripped.startswith('#'):
            continue
        body = strip_comment(line[indent:])
        column = indent
        if body.startswith('- '):
            body = body[2:].lstrip(' ')
            column = indent + 2
        match = KEY_LINE.match(body)
        if match:
            if match.group('key') == '<<':
                problems.append((number, 'a merge key'))
                continue
            value = (match.group('value') or '').strip()
        else:
            value = body
        if BLOCK_SCALAR.match(value):
            block = column
            continue
        problem = value_problem(value)
        if problem:
            problems.append((number, problem))
    return problems


def workflow_files():
    return sorted(path for path in WORKFLOWS.iterdir()
                  if path.is_file() and path.suffix in ('.yml', '.yaml'))


class WorkflowYamlSubsetTest(unittest.TestCase):
    def test_every_workflow_is_plain_yaml(self):
        files = workflow_files()
        self.assertTrue(files, 'no workflows found')
        found = {path.name: flow_style_problems(path.read_text(encoding='utf-8')) for path in files}
        self.assertEqual({name: problems for name, problems in found.items() if problems}, {})

    def test_rejects_values_outside_the_subset(self):
        cases = {
            'permissions: {}\n': 'a flow mapping',
            'jobs:\n  a:\n    env: {A: b}\n': 'a flow mapping',
            'steps:\n  - {name: x}\n': 'a flow mapping',
            'env: &shared\n  A: b\n': 'an anchor',
            'env: *shared\n': 'an alias',
            'env:\n  <<: *shared\n': 'a merge key',
            'name: !!str x\n': 'a tag',
            'branches: [main, [dev]]\n': 'a flow list holding a nested list, mapping, anchor, alias or tag',
            'branches: [main, {a: b}]\n': 'a flow list holding a nested list, mapping, anchor, alias or tag',
            'branches: [main,\n  dev]\n': 'a flow list that does not close on its line',
            'permissions: {}  # none\n': 'a flow mapping',
        }
        for text, reason in cases.items():
            with self.subTest(text=text):
                self.assertEqual([problem for _, problem in flow_style_problems(text)], [reason])

    def test_keeps_plain_values_and_block_text(self):
        allowed = [
            'permissions:\n  contents: none\n',
            'on:\n  push:\n    branches: [main]\n    tags: [\'**\']\n',
            'types: [opened, synchronize]\nempty: []\n',
            'jobs:\n  a:\n    steps:\n      - run: |\n          x = {"a": {1, 2}}\n          y = [[1], {}]\n      - name: b\n',
            'jobs:\n  a:\n    steps:\n      - run: >-\n\n          echo {}\n',
            'name: "{not a mapping}"\nif: ${{ github.event_name == \'push\' }}\n',
            '# permissions: {}\nname: x # {}\n',
        ]
        for text in allowed:
            with self.subTest(text=text):
                self.assertEqual(flow_style_problems(text), [])

    def test_block_text_ends_at_the_key_indent(self):
        text = 'jobs:\n  a:\n    steps:\n      - run: |\n          echo {}\n      - with: {a: b}\n'
        self.assertEqual(flow_style_problems(text), [(6, 'a flow mapping')])


if __name__ == '__main__':
    unittest.main()
