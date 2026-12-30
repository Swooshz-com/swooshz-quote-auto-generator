"""Every workflow stays in the plain YAML that Toolkit's governance reader can follow.

Toolkit confirms branch protection, auto-merge and security settings by reading every workflow
under .github/workflows with a reader that follows only plain YAML. A value it cannot follow
makes the whole file unreadable to it, and the governance setup then shows those settings as
out of date or not read (#605).

This check rejects: a flow mapping (`{}` or `{a: b}`), an anchor, alias, tag or merge key, a
flow list that does not close on its line or has an item starting with `[`, `{`, `&`, `*` or
`!`, a plain value holding `: ` or ending in `:`, any character other than printable ASCII (on
every line, comments and block text included, so a lone carriage return too), a double-quoted
value with a backslash, a single-quoted one with a doubled quote, a quoted value left open on
its line, a key repeated in one mapping, and a key's block scalar (`|` or `>`) where the reader
reads the value, such as a job `name` or `needs` or a trigger filter, rather than `run`, `if`,
`shell` or `continue-on-error`. As in the reader, one leading byte order mark is dropped first.

It is not the reader. It is stricter on an empty mapping: it rejects every `{}`, while the
reader follows one where it reads a mapping or nothing, such as `permissions: {}`. It is looser
elsewhere, so passing here does not prove a value is readable. The quote rules above cover a
whole value, not the items of a flow list, so it passes `["a\\b"]`, `['it''s']` and `["open]`;
it also passes `[a: b]`, `[?x]` and a block scalar as a list item (`- |` under `needs`), and the
reader refuses all of these.

Plain flow lists such as `[main]` or `[opened, synchronize]` and an empty `[]` stay allowed,
and text inside a block scalar (`run: |`) is never read as YAML. Write `permissions: {}` as
`permissions:` with `contents: none` on the next line: once one permission is named, GitHub
sets every unnamed one to none, so the effect is the same.
"""

from __future__ import annotations

from pathlib import Path
import re
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / '.github/workflows'
# `key:` or `key: value`, the key plain or quoted; a key starting with a YAML indicator is no key.
KEY_LINE = re.compile(r'''^(?P<key>"[^"]*"|'[^']*'|[^\s"'{}\[\]#&*!|>?%@`,-][^:#]*?|-[^\s:#][^:#]*?)\s*:(?:\s+(?P<value>.*))?$''')
BLOCK_SCALAR = re.compile(r'^[|>][+-]?[0-9]?$')
NESTED = ('[', '{', '&', '*', '!')
NOT_PRINTABLE_ASCII = re.compile(r'[^\x20-\x7e]')
# The keys whose block scalar the reader reads as text; anywhere else it reads, it refuses one.
BLOCK_KEYS = ('run', 'if', 'shell', 'continue-on-error')
READ_JOB_FIELDS = ('name', 'needs', 'strategy', 'if', 'steps', 'uses', 'continue-on-error', 'defaults', 'env')
READ_STEP_FIELDS = ('run', 'env', 'if', 'continue-on-error', 'shell', 'working-directory', 'uses')


def reads_value(path):
    """Whether the reader reads the value at `path` (keys from the root, None for a list item)."""
    top = path[0]
    if top in ('on', 'defaults', 'env'):
        return True
    if top != 'jobs':
        return False
    if len(path) <= 2:
        return True
    if path[2] not in READ_JOB_FIELDS:
        return False
    if path[2] != 'steps' or len(path) < 5:
        return True
    return path[4] in READ_STEP_FIELDS


def unquote(key):
    return key[1:-1] if len(key) >= 2 and key[0] == key[-1] and key[0] in ('"', "'") else key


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
    if value.startswith('"'):
        if not re.fullmatch(r'"[^"\\]*"', value):
            return 'a double-quoted value that does not close on its line or uses escapes'
        return None
    if value.startswith("'"):
        if not re.fullmatch(r"'[^']*'", value):
            return 'a single-quoted value that does not close on its line or doubles a quote'
        return None
    if value.startswith('['):
        if not value.endswith(']'):
            return 'a flow list that does not close on its line'
        items = [item.strip() for item in value[1:-1].split(',')]
        if any(item.startswith(NESTED) for item in items):
            return 'a flow list holding a nested list, mapping, anchor, alias or tag'
        return None
    if ': ' in value or value.endswith(':'):
        return 'a plain value holding ": "'
    return None


def flow_style_problems(text):
    """[(line number, reason)] for every value the reader cannot follow."""
    problems = []
    block = None  # the key column that opened a block scalar; deeper lines are its text
    # Open mappings, shallowest first: [column, keys seen, the mapping's path, its last key's path].
    mappings = []
    for number, line in enumerate(text.replace('\r\n', '\n').split('\n'), start=1):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(' '))
        # Every line, comments and block text included: some YAML parsers split lines elsewhere.
        if NOT_PRINTABLE_ASCII.search(line):
            problems.append((number, 'a character other than printable ASCII'))
            continue
        if block is not None:
            if not stripped or indent > block:
                continue
            block = None
        if not stripped or stripped.startswith('#'):
            continue
        body = strip_comment(line[indent:])
        column = indent
        item = body.startswith('- ')
        if item:
            body = body[2:].lstrip(' ')
            column = indent + 2
        # Mappings deeper than this line end here; a list item also ends the item mapping before it.
        while mappings and (mappings[-1][0] > column or (item and mappings[-1][0] == column)):
            mappings.pop()
        match = KEY_LINE.match(body)
        path = None
        if match:
            if match.group('key') == '<<':
                problems.append((number, 'a merge key'))
                continue
            key = unquote(match.group('key'))
            value = (match.group('value') or '').strip()
            parent = mappings[-1][3] if mappings else []
            if mappings and mappings[-1][0] == column:
                if key in mappings[-1][1]:
                    problems.append((number, 'a repeated key'))
                    continue
                mappings[-1][1].add(key)
                path = mappings[-1][2] + [key]
            else:
                own = parent + [None] if item else parent
                path = own + [key]
                mappings.append([column, {key}, own, path])
            mappings[-1][3] = path
        else:
            value = body
        if BLOCK_SCALAR.match(value):
            if path and path[-1] not in BLOCK_KEYS and reads_value(path):
                problems.append((number, 'a block scalar where the reader reads the value'))
            block = column
            continue
        problem = value_problem(value)
        if problem:
            problems.append((number, problem))
    return problems


def workflow_problems(folder):
    """{file name: its problems} for every workflow in `folder`, each read as the reader does.

    The bytes are decoded as they are, less one leading byte order mark: reading in text mode
    would turn a lone carriage return into a line break and hide it.
    """
    return {path.name: flow_style_problems(path.read_bytes().decode('utf-8-sig'))
            for path in sorted(folder.iterdir())
            if path.is_file() and path.suffix in ('.yml', '.yaml')}


class WorkflowYamlSubsetTest(unittest.TestCase):
    def test_every_workflow_is_plain_yaml(self):
        found = workflow_problems(WORKFLOWS)
        self.assertTrue(found, 'no workflows found')
        self.assertEqual({name: problems for name, problems in found.items() if problems}, {})

    def test_reads_line_ends_and_byte_order_marks_as_the_reader_does(self):
        not_ascii = 'a character other than printable ASCII'
        cases = {
            'lone-cr.yml': (b'name: x\non: push\rjobs:\n', [(2, not_ascii)]),
            'lone-cr-in-comment.yml': (b'# note\rname: x\n', [(1, not_ascii)]),
            'crlf.yml': (b'name: x\r\non: push\r\n', []),
            'bom.yml': (b'\xef\xbb\xbfname: x\non: push\n', []),
            'two-boms.yaml': (b'\xef\xbb\xbf\xef\xbb\xbfname: x\n', [(1, not_ascii)]),
            'late-bom.yaml': (b'name: x\n\xef\xbb\xbfon: push\n', [(2, not_ascii)]),
        }
        with tempfile.TemporaryDirectory() as folder:
            for name, (content, _) in cases.items():
                (Path(folder) / name).write_bytes(content)
            found = workflow_problems(Path(folder))
        self.assertEqual(found, {name: problems for name, (_, problems) in cases.items()})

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
            'name: a: b\n': 'a plain value holding ": "',
            'steps:\n  - run: echo done:\n': 'a plain value holding ": "',
            'name: caf\u00e9\n': 'a character other than printable ASCII',
            'jobs:\n  a:\n    steps:\n      - run: |\n          echo \u2028\n': 'a character other than printable ASCII',
            'name: ok\t\n': 'a character other than printable ASCII',
            'name: "a\\"b"\n': 'a double-quoted value that does not close on its line or uses escapes',
            'name: "a\\nb"\n': 'a double-quoted value that does not close on its line or uses escapes',
            'name: "open\n': 'a double-quoted value that does not close on its line or uses escapes',
            "name: 'it''s'\n": 'a single-quoted value that does not close on its line or doubles a quote',
            'jobs:\n  a:\n    if: x\n    if: y\n': 'a repeated key',
            'env:\n  A: x\n  "A": y\n': 'a repeated key',
            'steps:\n  - name: a\n    run: x\n    name: b\n': 'a repeated key',
            'jobs:\n  a:\n    name: |\n      Build\n': 'a block scalar where the reader reads the value',
            'jobs:\n  a:\n    needs: >-\n      b\n': 'a block scalar where the reader reads the value',
            'on:\n  push:\n    branches: |\n      main\n': 'a block scalar where the reader reads the value',
            # `env` comes after the job's first key, so its values' path must follow `env`, not `runs-on`.
            'jobs:\n  a:\n    runs-on: x\n    env:\n      A: |\n        b\n': 'a block scalar where the reader reads the value',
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
            'name: "a: b"\nurl: https://example.test/x\nif: ${{ a == \'b\' }}\npath: \'C:\\x\'\n',
            'jobs:\n  a:\n    steps:\n      - name: |\n          Long step name\n        with:\n          body: >\n            a: b\n',
            # `with` comes after `uses`, which the reader reads; it never reads what `with` holds.
            'jobs:\n  a:\n    steps:\n      - uses: x\n        with:\n          script: |\n            a: b\n',
            'jobs:\n  a:\n    if: >-\n      always()\n    continue-on-error: |\n      true\n',
            'jobs:\n  a:\n    steps:\n      - name: x\n      - name: y\n  b:\n    steps:\n      - name: x\n',
            'steps:\n- name: a\n- name: b\n',
            'on:\n  push:\n    branches: [main]\n  pull_request:\n    branches: [main]\n',
        ]
        for text in allowed:
            with self.subTest(text=text):
                self.assertEqual(flow_style_problems(text), [])

    def test_block_text_ends_at_the_key_indent(self):
        text = 'jobs:\n  a:\n    steps:\n      - run: |\n          echo {}\n      - with: {a: b}\n'
        self.assertEqual(flow_style_problems(text), [(6, 'a flow mapping')])


if __name__ == '__main__':
    unittest.main()
