"""CI never asks the runner's packages.microsoft.com apt source for anything.

On 14 Dec 2026 that source answered 403 on at least nine CI runs, and `apt-get update` failed
each job before any test ran. `scripts/ci_drop_apt_source.py` deletes that
source's file before a job's first apt-get or `playwright install --with-deps`.
These tests run the real script on apt folders laid out as on the
`ubuntu-24.04` runner image, and check that every workflow job that runs apt
drops the source first, with the exact step.

A package server can also be slow: every apt-get that asks one has a time limit of
its own. The LibreOffice and Playwright steps install through
`scripts/ci_apt_packages.py`, which uses the packages saved by an earlier run, or
asks a second server. Their tests run the workflow's own commands on a stand-in
`apt-get`, `sudo` and `npx`.

The workflow check reads every `.yml` and `.yaml` workflow and sees only `run:`
steps: a step that runs apt-get, apt, add-apt-repository (or apt-add-repository),
`scripts/ci_apt_packages.py` or a Playwright system-dependency, Chrome or Edge install. It cannot see inside
a `uses:` action, so an action that installs apt packages needs the drop step
before it by review.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

from tests.test_ci_coverage_matrix import job_parts, split_workflow


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/ci_drop_apt_source.py'
HOST = 'packages.microsoft.com'
DROP_STEP = ("      - name: Drop the runner's Microsoft apt source\n"
             f'        run: sudo "$(command -v python)" scripts/ci_drop_apt_source.py --host {HOST}\n')
# A step that makes apt fetch package lists: apt-get or apt itself, add-apt-repository
# or its other name apt-add-repository (which runs apt-get update unless told not to), or
# Playwright's system-dependency, Chrome or Edge install, which run apt-get update and install.
RUNS_APT = re.compile(r'\bapt(?:-get)?\s|\bci_apt_packages\.py\b|\b(?:add-apt|apt-add)-repository\b|'
                      r'playwright install(?:\s+\S+)*\s+(?:--with-deps|chrome|msedge)\b|playwright install-deps\b')


# How one command may start when it cannot wait long for a package server:
# - apt with `timeout`, which then kills what ignores it, directly before it (around a shell it stops the
#   shell and can leave apt-get running);
# - an install with --no-download in the same command, before any quote, comment or next command;
# - the install script, which puts the limits it is given directly around each apt-get.
WAITS_NOT_LONG = re.compile(r'''\bsudo timeout --kill-after=\d+ [1-9]\d* apt(?:-get)? |'''
                            r'''\bapt-get install (?=[^\n;|&()`#"']*--no-download(?:\s|$))|'''
                            r'''\bci_apt_packages\.py --set \w+ --update-seconds [1-9]\d* --download-seconds [1-9]\d*\b''')


def runs_apt(block):
    """Whether a step block, past its name line, runs apt."""
    return bool(RUNS_APT.search(block.split('\n', 1)[1]))


def has_time_limits(block):
    """Whether the step has a limit, or everything in it that asks a package server has its own."""
    if re.search(r'^        timeout-minutes: [1-9]$', block, re.M):
        return True
    # Each one stands only for its own command, so any other apt in the step is still found.
    return not RUNS_APT.search(WAITS_NOT_LONG.sub('', block.split('\n', 1)[1]))


def workflow_texts(folder):
    """{file name: text} for every workflow GitHub runs from the folder (.yml and .yaml)."""
    return {path.name: path.read_text(encoding='utf-8')
            for path in sorted(folder.iterdir()) if path.is_file() and path.suffix in ('.yml', '.yaml')}

# The runner image's apt files as read on a real ubuntu-24.04 runner on 14 Dec 2026
# (comments left out): the main list only points at ubuntu.sources, Ubuntu comes from
# the runner's mirror list, and packages-microsoft-prod adds its own one-line file.
MAIN_LIST = '# Ubuntu sources have moved to /etc/apt/sources.list.d/ubuntu.sources\n'
UBUNTU_SOURCES = (
    'Types: deb\n'
    'URIs: mirror+file:/etc/apt/apt-mirrors.txt\n'
    'Suites: noble noble-updates noble-backports\n'
    'Components: main universe restricted multiverse\n'
    'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n'
    '\n'
    'Types: deb\n'
    'URIs: mirror+file:/etc/apt/apt-mirrors.txt\n'
    'Suites: noble-security\n'
    'Components: main universe restricted multiverse\n'
    'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n'
)
MICROSOFT_LIST = ('deb [arch=amd64,arm64,armhf signed-by=/usr/share/keyrings/microsoft-prod.gpg] '
                  'https://packages.microsoft.com/ubuntu/24.04/prod noble main\n')
MICROSOFT_SOURCES = (
    'Types: deb\n'
    'URIs: https://packages.microsoft.com/ubuntu/24.04/prod\n'
    'Suites: noble\n'
    'Components: main\n'
    'Architectures: amd64 arm64 armhf\n'
    'Signed-By: /usr/share/keyrings/microsoft-prod.gpg\n'
)


class DropAptSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.apt = Path(self.tmp.name)
        (self.apt / 'sources.list.d').mkdir()
        self.write('sources.list', MAIN_LIST)
        self.write('sources.list.d/ubuntu.sources', UBUNTU_SOURCES)

    def write(self, name, text):
        path = self.apt / name
        path.write_text(text, encoding='utf-8', newline='\n')
        return path

    def snapshot(self):
        return {path.relative_to(self.apt).as_posix(): path.read_bytes()
                for path in sorted(self.apt.rglob('*')) if path.is_file()}

    def run_script(self, host=HOST):
        return subprocess.run([sys.executable, str(SCRIPT), '--host', host, '--apt-dir', str(self.apt)],
                              capture_output=True, text=True, timeout=60)

    def assertDropped(self, name):
        before = self.snapshot()
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Dropped apt source', result.stdout)
        self.assertIn(Path(name).name, result.stdout)
        expected = {key: value for key, value in before.items() if key != name}
        self.assertEqual(self.snapshot(), expected)

    def test_runner_layout_drops_only_the_microsoft_file(self):
        self.write('sources.list.d/microsoft-prod.list', MICROSOFT_LIST)
        self.assertDropped('sources.list.d/microsoft-prod.list')
        # A second run finds nothing to drop and still passes.
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'No apt source in {self.apt} uses {HOST}', result.stdout)

    def test_deb822_microsoft_file_is_dropped(self):
        self.write('sources.list.d/microsoft-prod.sources', MICROSOFT_SOURCES)
        self.assertDropped('sources.list.d/microsoft-prod.sources')

    def test_host_name_case_and_several_microsoft_files(self):
        self.write('sources.list.d/microsoft-prod.list', MICROSOFT_LIST.replace(HOST, 'Packages.Microsoft.COM'))
        self.write('sources.list.d/microsoft-edge.list',
                   'deb [arch=amd64] https://packages.microsoft.com/repos/edge stable main\n'
                   '# deb-src https://packages.microsoft.com/repos/edge stable main\n')
        before = self.snapshot()
        result = self.run_script(host='PACKAGES.microsoft.com')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(before) - set(self.snapshot()),
                         {'sources.list.d/microsoft-prod.list', 'sources.list.d/microsoft-edge.list'})

    def test_sources_apt_does_not_fetch_from_the_host_are_kept(self):
        self.write('sources.list.d/commented.list', '# ' + MICROSOFT_LIST)
        self.write('sources.list.d/disabled.sources', 'Enabled: no\n' + MICROSOFT_SOURCES)
        self.write('sources.list.d/lookalike.list',
                   'deb https://packages.microsoft.com.example.test/ubuntu noble main\n'
                   'deb https://mirror.example.test/packages.microsoft.com/ubuntu noble main\n')
        # apt reads only .list and .sources files in sources.list.d.
        self.write('sources.list.d/microsoft-prod.list.save', MICROSOFT_LIST)
        before = self.snapshot()
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('No apt source', result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_enabled_stanza_next_to_a_disabled_one_is_still_dropped(self):
        self.write('sources.list.d/microsoft-prod.sources',
                   'Enabled: no\n' + MICROSOFT_SOURCES + '\n' + MICROSOFT_SOURCES)
        self.assertDropped('sources.list.d/microsoft-prod.sources')

    def test_refuses_and_deletes_nothing_when_no_whole_file_can_go(self):
        cases = {
            'sources.list.d/mixed.list': 'deb http://archive.ubuntu.com/ubuntu noble main\n' + MICROSOFT_LIST,
            'sources.list.d/mixed.sources': UBUNTU_SOURCES + '\n' + MICROSOFT_SOURCES,
            'sources.list': MAIN_LIST + MICROSOFT_LIST,
        }
        for name, text in cases.items():
            with self.subTest(file=name):
                self.setUp()
                self.write('sources.list.d/microsoft-prod.list', MICROSOFT_LIST)
                self.write(name, text)
                before = self.snapshot()
                result = self.run_script()
                self.assertEqual(result.returncode, 2)
                self.assertIn('Refused, nothing deleted', result.stderr)
                self.assertIn(Path(name).name, result.stderr)
                self.assertEqual(self.snapshot(), before)

    def test_refuses_a_host_that_is_not_a_bare_name(self):
        self.write('sources.list.d/microsoft-prod.list', MICROSOFT_LIST)
        before = self.snapshot()
        for host in ('https://packages.microsoft.com', 'packages.microsoft.com/ubuntu', ' ', 'host:443'):
            with self.subTest(host=host):
                self.assertEqual(self.run_script(host=host).returncode, 2)
        self.assertEqual(self.snapshot(), before)


    def test_refuses_and_deletes_nothing_beside_an_entry_it_cannot_read(self):
        unreadable = {
            'unclosed options': ('sources.list.d/microsoft-prod.list',
                                 'deb [arch=amd64 https://mirror.example.test/ubuntu noble main\n' + MICROSOFT_LIST),
            'not a deb line': ('sources.list.d/microsoft-prod.list', 'debx https://mirror.example.test/ubuntu noble\n' + MICROSOFT_LIST),
            'no suite': ('sources.list.d/microsoft-prod.list', 'deb https://mirror.example.test/ubuntu\n' + MICROSOFT_LIST),
            'no URI scheme': ('sources.list.d/microsoft-prod.list', 'deb mirror.example.test/ubuntu noble main\n' + MICROSOFT_LIST),
            'host only in an unreadable line': ('sources.list.d/microsoft-prod.list', MICROSOFT_LIST.replace('] ', ' ')),
            'deb822 line without a key': ('sources.list.d/microsoft-prod.sources', MICROSOFT_SOURCES + 'stray text\n'),
            'deb822 enabled word apt does not read': ('sources.list.d/microsoft-prod.sources',
                                                      'Enabled: maybe\n' + MICROSOFT_SOURCES),
            'deb822 stanza without URIs': ('sources.list.d/microsoft-prod.sources',
                                           MICROSOFT_SOURCES + '\nTypes: deb\nSuites: noble\n'),
            # Two stanzas run together (no blank line between them) repeat their keys.
            'deb822 key repeated in one stanza': ('sources.list.d/mixed.sources', MICROSOFT_SOURCES + UBUNTU_SOURCES),
        }
        for label, (name, text) in unreadable.items():
            with self.subTest(case=label):
                self.setUp()
                self.write(name, text)
                before = self.snapshot()
                result = self.run_script()
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn('Refused, nothing deleted', result.stderr)
                self.assertIn('cannot read', result.stderr)
                self.assertIn(Path(name).name, result.stderr)
                self.assertEqual(self.snapshot(), before)

    def test_an_unreadable_file_that_never_names_the_host_is_left_alone(self):
        self.write('sources.list.d/other.list', 'deb [arch=amd64 https://mirror.example.test/ubuntu noble main\n')
        self.write('sources.list.d/microsoft-prod.list', MICROSOFT_LIST)
        self.assertDropped('sources.list.d/microsoft-prod.list')

    def test_enabled_is_read_with_apts_own_words(self):
        # apt-pkg/contrib/strutl.cc StringToBool: 0, no, false, without, off and disable turn a stanza off.
        for word in ('no', 'No', 'false', 'FALSE', 'without', 'off', 'disable', '0'):
            with self.subTest(enabled=word):
                self.setUp()
                self.write('sources.list.d/microsoft-prod.sources', f'Enabled: {word}\n' + MICROSOFT_SOURCES)
                before = self.snapshot()
                result = self.run_script()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('No apt source', result.stdout)
                self.assertEqual(self.snapshot(), before)
        for word in ('yes', 'True', 'with', 'on', 'enable', '1', ''):
            with self.subTest(enabled=word):
                self.setUp()
                self.write('sources.list.d/microsoft-prod.sources', f'Enabled: {word}\n' + MICROSOFT_SOURCES)
                self.assertDropped('sources.list.d/microsoft-prod.sources')


def apt_steps_without_drop(workflow):
    """(job, step) for each step that runs apt with no drop step earlier in its job."""
    _, jobs = split_workflow(workflow)
    missing = []
    for name, job in jobs.items():
        _, blocks = job_parts(job)
        dropped = False
        for step, block in blocks.items():
            if block == DROP_STEP:
                dropped = True
            elif runs_apt(block) and not dropped:
                missing.append((name, step))
    return missing


class WorkflowAptStepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflows = workflow_texts(ROOT / '.github/workflows')
        cls.ci = cls.workflows['ci.yml']

    def test_every_job_that_runs_apt_drops_the_microsoft_source_first(self):
        for name, workflow in self.workflows.items():
            with self.subTest(workflow=name):
                self.assertEqual(apt_steps_without_drop(workflow), [])
        # The five jobs that install system packages today, each with the step once.
        _, jobs = split_workflow(self.ci)
        users = sorted(name for name, job in jobs.items() if any(map(runs_apt, job_parts(job)[1].values())))
        self.assertEqual(users, ['quote-basis-click-budget-test', 'validate-checks', 'validate-flows',
                                 'validate-python', 'validate-rehearsal'])
        for name in users:
            with self.subTest(job=name):
                self.assertEqual(jobs[name].count(DROP_STEP), 1)

    def test_every_step_that_runs_apt_has_its_own_time_limit(self):
        for name, workflow in self.workflows.items():
            for job_name, job in split_workflow(workflow)[1].items():
                for step, block in job_parts(job)[1].items():
                    if runs_apt(block):
                        with self.subTest(workflow=name, job=job_name, step=step):
                            self.assertTrue(has_time_limits(block))

    def test_one_limited_apt_command_does_not_cover_another(self):
        limited = 'sudo timeout --kill-after=10 60 apt-get '
        # Asks no server, but says nothing about the commands beside it.
        offline = 'sudo apt-get install -y --no-download jq'
        for commands, accepted in ((offline, True), (f'{limited}update && {offline}', True),
                                   *((f'sudo apt-get update{mark}{offline}', False)
                                     for mark in (' && ', ' || ', '; ', ' | ', ' & ', '\n          ')),
                                   (f'sudo apt-get update && sudo apt-get install -y --download-only jq && {offline}', False),
                                   (f'{offline} && npx playwright install --with-deps chromium', False),
                                   (f'npx playwright install \\\n          --with-deps chromium && {offline}', False),
                                   ('sudo apt-get install -y jq  # not --no-download', False),
                                   ('sudo sh -c "apt-get install -y jq" --no-download', False),
                                   ('sudo timeout --kill-after=10 0 apt-get update', False),
                                   (f'{limited}update', True), (f'{limited}update && {limited}install -y jq', True),
                                   (f'{limited}update\n          sudo apt-get install -y --no-download jq', True),
                                   (f'{limited}update && sudo apt-get install -y jq', False),
                                   ('sudo timeout --kill-after=10 60 sh -c "apt-get update"', False),
                                   (f'{limited}update\n          npx playwright install-deps', False),
                                   ('python scripts/ci_apt_packages.py --set playwright jq', False)):
            with self.subTest(commands=commands):
                block = f'      - name: Install tools\n        run: |\n          {commands}\n'
                self.assertEqual(has_time_limits(block), accepted)

    def test_every_job_restores_saved_packages_before_it_installs_any(self):
        _, jobs = split_workflow(self.ci)
        texts = {}
        for name in ('quote-basis-click-budget-test', 'validate-checks', 'validate-flows', 'validate-python', 'validate-rehearsal'):
            blocks = job_parts(jobs[name])[1]
            order = list(blocks)
            first = next(step for step, block in blocks.items() if runs_apt(block))
            with self.subTest(job=name):
                self.assertEqual(order[order.index(first) - 2:order.index(first)],
                                 ['Name the system package cache', 'Restore fetched system packages'])
            texts[name] = blocks['Name the system package cache'] + blocks['Restore fetched system packages']
        # The jobs with LibreOffice share one cache. The click budget job installs less, so it has its own.
        click_budget = texts.pop('quote-basis-click-budget-test')
        self.assertEqual({text.replace('-validate-', '-click-budget-') for text in texts.values()}, {click_budget})
        self.assertEqual(len(set(texts.values())), 1)

    def test_a_missing_moved_or_changed_drop_step_is_caught(self):
        _, jobs = split_workflow(self.ci)
        for name in ('quote-basis-click-budget-test', 'validate-checks', 'validate-flows', 'validate-python', 'validate-rehearsal'):
            job = jobs[name]
            first_apt = next(block for block in job_parts(job)[1].values() if runs_apt(block))
            changes = {
                'removed': job.replace(DROP_STEP + '\n', ''),
                'moved after apt': job.replace(DROP_STEP + '\n', '').replace(first_apt, first_apt + '\n' + DROP_STEP),
                'other host': job.replace(f'--host {HOST}', '--host example.test'),
                'failure ignored': job.replace(f'--host {HOST}\n', f'--host {HOST} || true\n'),
            }
            for label, changed in changes.items():
                with self.subTest(job=name, change=label):
                    self.assertNotEqual(changed, job)
                    self.assertIn((name, re.match(r'      - name: (.+)\n', first_apt).group(1)),
                                  apt_steps_without_drop(self.ci.replace(job, changed)))

    def test_a_new_job_or_step_that_runs_apt_needs_the_drop_step(self):
        for command in ('sudo apt-get update', 'sudo apt install -y jq', 'npx playwright install --with-deps chromium',
                        'npx playwright install chromium firefox --with-deps', 'npx playwright install-deps',
                        'sudo add-apt-repository -y ppa:example/tools', 'sudo add-apt-repository universe',
                        'sudo apt-add-repository -y ppa:example/tools', 'npx playwright install chrome',
                        'npx playwright install --force chrome-beta', 'npx playwright install msedge'):
            new_job = ('  new-job:\n    runs-on: ubuntu-24.04\n    steps:\n'
                       f'      - name: Install tools\n        run: {command}\n')
            with self.subTest(command=command):
                self.assertEqual(apt_steps_without_drop(self.ci + new_job), [('new-job', 'Install tools')])
                with_drop = new_job.replace('    steps:\n', '    steps:\n' + DROP_STEP + '\n')
                self.assertEqual(apt_steps_without_drop(self.ci + with_drop), [])

    def test_a_step_that_runs_no_apt_needs_no_drop_step(self):
        for command in ('npx playwright install chromium', 'npx playwright install --force chromium firefox', 'npm ci'):
            with self.subTest(command=command):
                self.assertFalse(runs_apt(f'      - name: Install tools\n        run: {command}\n'))

    def test_yaml_workflows_are_read_too(self):
        # GitHub runs workflows named .yml and .yaml alike, and no other file in the folder.
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            job = '  new-job:\n    runs-on: ubuntu-24.04\n    steps:\n      - name: Install tools\n        run: sudo apt-get update\n'
            for name in ('a.yml', 'b.yaml', 'c.yml.disabled', 'notes.md'):
                (folder / name).write_text('name: X\n\njobs:\n' + job, encoding='utf-8', newline='\n')
            found = {name: apt_steps_without_drop(text) for name, text in workflow_texts(folder).items()}
            self.assertEqual(found, {'a.yml': [('new-job', 'Install tools')], 'b.yaml': [('new-job', 'Install tools')]})


# The stand-in programs below share one folder, STAND_IN. `plan.json` there says how the package server
# behaves and `log.json` keeps, line by line, what was run.
# apt-get: a server is asked by `update` and by an install that may download. A bad one hangs, fails or
# ignores the stop signal. An install given package files uses only those, and fails when one is missing.
FAKE_APT = r"""
import hashlib, json, os, pathlib, signal, sys, time
home = pathlib.Path(os.environ['STAND_IN'])
plan, words = json.loads((home / 'plan.json').read_text()), sys.argv[1:]
server = (home / 'mirrors').read_text().split()[0]
names = [word for word in words[1:] if word[0] != '-' and '::' not in word and not word.endswith('.deb')]
paths = [pathlib.Path(word) for word in words if word.endswith('.deb')]
offline = 'Dir::Etc::SourceList=/dev/null' in words
def log(**entry):
    with (home / 'log.json').open('a') as file:
        file.write(json.dumps(entry) + '\n')
def content(name):
    return f'{name} {plan["version"]}'.encode()
if '--print-uris' in words:
    print('Reading package lists...')
    kind = 'SHA256' if 'Acquire::ForceHash=SHA256' in words else 'MD5Sum'  # As the real apt does.
    for name in names:
        digest = (hashlib.sha256 if kind == 'SHA256' else hashlib.md5)(content(name)).hexdigest()
        print(f"'mirror+file:/x/{name}.deb' {name}_1%3a2_all.deb 9 {kind}:{digest}")
    sys.exit()
if '--simulate' in words:
    sys.exit(100 if plan['incomplete'] or len(paths) != len(names) else 0)
if words[0] == 'install' and '--download-only' not in words and plan['install_fails']:
    log(ran='failed install')
    sys.exit(100)
if offline or '--no-download' in words:
    paths = paths or [home / 'archives' / f'{name}_1%3a2_all.deb' for name in names]
    log(ran='install', installed=[path.read_text() for path in paths])
    sys.exit()
step = 'update' if words[0] == 'update' else 'download'
log(ran=step, server=server, process=os.getpid())
if plan['bad'] in ('every server', server) and plan['bad_at'] == step:
    if plan['kind'] == 'fails':
        sys.exit(100)
    if plan['kind'] == 'ignores the stop signal':
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    os.close(1), os.close(2)
    time.sleep(60)
if step == 'download':
    for name in names:
        (home / 'archives' / f'{name}_1%3a2_all.deb').write_bytes(b'damaged' if plan['damaged'] else content(name))
    if '--download-only' not in words:
        log(ran='install', installed=[content(name).decode() for name in names])
"""
# sudo: runs the command, with every time limit cut to two seconds and noted.
FAKE_SUDO = r"""
import json, os, pathlib, sys
words = sys.argv[1:]
if words[0] == 'timeout':
    with (pathlib.Path(os.environ['STAND_IN']) / 'limits').open('a') as file:
        file.write(' '.join(words[1:3] + words[3:5]) + '\n')
    words[1:3] = ['--kill-after=1', '2']
os.execvp(words[0], words)
"""
# npx: Playwright, as the locked version runs apt-get.
FAKE_NPX = r"""#!/bin/sh
packages="fonts-unifont libdbus-1-3"
echo "$*" >> "$STAND_IN/npx"
case "$*" in
  *install-deps*--dry-run*) [ -e "$STAND_IN/changed" ] || apt-get install -s --no-install-recommends $packages ;;
  *--with-deps*) sh -c "apt-get update&& apt-get install -y --no-install-recommends $packages" ;;
esac
"""
FIRST, SECOND = 'http://first.example.test/ubuntu/', 'https://second.example.test/ubuntu/'
STEPS = {'libreoffice': ('Provision hosted LibreOffice and fonts',
                         ['libreoffice-calc', 'fontconfig', 'fonts-liberation', 'fonts-crosextra-carlito']),
         'playwright': ('Install Playwright Chromium', ['fonts-unifont', 'libdbus-1-3'])}


class SlowPackageServer:
    """An install step's own commands from ci.yml, with their time limits cut to two seconds."""

    package_set = None

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        for name in ('bin', 'archives'):
            (self.home / name).mkdir()
        for name, text in {'apt-get': f'#!{sys.executable}{FAKE_APT}', 'sudo': f'#!{sys.executable}{FAKE_SUDO}',
                           'npx': FAKE_NPX, 'python': f'#!/bin/sh\nexec "{sys.executable}" "$@"\n'}.items():
            (self.home / 'bin' / name).write_text(text, encoding='utf-8', newline='\n')
            (self.home / 'bin' / name).chmod(0o755)
        self.jobs = split_workflow((ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8'))[1]

    def run_step(self, *, image='image-1', same_job=False, **plan):
        """Run the step on a fresh machine with only the saved packages, or later in the same job; (exit code, output, log)."""
        if not same_job:
            for path in (self.home / '.cache').glob('*'):
                if path != self.saved.parent:
                    shutil.rmtree(path)
        block = job_parts(self.jobs['validate-python'])[1][STEPS[self.package_set][0]]
        command = block.split('        run: ', 1)[1]
        style, _, body = command.partition('\n')
        script = textwrap.dedent(body) if style in ('|', '>-') else command
        script = ' '.join(script.split('\n')) if style == '>-' else script
        script = script.replace('scripts/ci_apt_packages.py', 'scripts/ci_apt_packages.py '
                                f'--mirrors "{self.home}/mirrors" --archives "{self.home}/archives"')
        shutil.rmtree(self.home / 'archives')
        (self.home / 'archives').mkdir()
        for name in ('log.json', 'limits', 'npx'):
            (self.home / name).unlink(missing_ok=True)
        (self.home / 'limits').touch()
        (self.home / 'mirrors').write_text(f'{FIRST}\tpriority:1\n{SECOND}\tpriority:2\n', encoding='utf-8')
        defaults = {'version': 'new', 'bad': None, 'bad_at': 'download', 'kind': 'hangs', 'incomplete': False,
                    'install_fails': False, 'damaged': False}
        self.assertLessEqual(set(plan), set(defaults))
        (self.home / 'plan.json').write_text(json.dumps({**defaults, **plan}), encoding='utf-8')
        try:
            # GitHub runs a step with `bash -e`.
            result = subprocess.run(
                [shutil.which('bash'), '-e', '-c', script], cwd=ROOT, capture_output=True, text=True, timeout=25,
                env={**os.environ, 'PATH': f'{self.home / "bin"}{os.pathsep}{os.environ["PATH"]}',
                     'HOME': str(self.home), 'STAND_IN': str(self.home), 'ImageVersion': image})
            code, output = result.returncode, result.stdout + result.stderr
        except subprocess.TimeoutExpired:
            code, output = 'stopped by its step limit', ''
        log = self.home / 'log.json'
        return code, output, [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def asked(self, log):
        """Each question to a package server: (what, which server)."""
        return [(entry['ran'], entry['server']) for entry in log if 'server' in entry]

    def assertInstalled(self, result, version='new'):
        code, output, log = result
        self.assertEqual(code, 0, output)
        self.assertEqual([entry['installed'] for entry in log if entry['ran'] == 'install'],
                         [[f'{name} {version}' for name in STEPS[self.package_set][1]]], output)
        if self.package_set == 'playwright':
            self.assertRegex((self.home / 'npx').read_text(), r'\nplaywright install chromium\n$|--with-deps chromium\n$')

    def assertFailedWithNothingInstalled(self, result):
        code, output, log = result
        self.assertNotEqual(code, 0, output)
        self.assertNotIn('install', [entry['ran'] for entry in log])

    @property
    def saved(self):
        return self.home / '.cache/ci-system-packages' / self.package_set

    def save(self, days_ago=0):
        """Packages an earlier good run fetched and saved, in an older version than the server has now."""
        self.assertInstalled(self.run_step(version='old'), 'old')
        if not days_ago:
            return
        path = self.saved / 'set.json'
        self.assertTrue(path.exists(), 'the step saved no packages')
        data = json.loads(path.read_text(encoding='utf-8'))
        data['fetched'] = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
        path.write_text(json.dumps(data), encoding='utf-8')

    def test_a_good_server_is_asked_once_and_the_install_needs_no_server(self):
        result = self.run_step()
        self.assertInstalled(result)
        self.assertEqual(self.asked(result[2]), [('update', FIRST), ('download', FIRST)])
        # Each apt-get that asks a server is stopped by a limit of its own.
        limits = (self.home / 'limits').read_text().splitlines()
        self.assertEqual([re.sub(r' \d+ ', ' N ', line) for line in limits],
                         ['--kill-after=10 N apt-get update', '--kill-after=10 N apt-get install'])

    def test_packages_saved_this_week_install_with_every_server_down(self):
        self.save()
        for bad_at in ('update', 'download'):
            result = self.run_step(bad='every server', bad_at=bad_at)
            self.assertInstalled(result, 'old')
            self.assertEqual(self.asked(result[2]), [])
            self.assertIn('No package server is asked', result[1])

    def test_a_slow_first_server_is_followed_by_the_second(self):
        for bad_at, kind in (('update', 'hangs'), ('download', 'hangs'), ('download', 'fails')):
            shutil.rmtree(self.home / '.cache', ignore_errors=True)
            result = self.run_step(bad=FIRST, bad_at=bad_at, kind=kind)
            self.assertInstalled(result)
            self.assertEqual(self.asked(result[2])[-2:], [('update', SECOND), ('download', SECOND)])
            # The slow server stays in the list, last.
            self.assertEqual((self.home / 'mirrors').read_text().split()[::2], [SECOND, FIRST])

    def test_servers_that_stay_bad_fail_the_step_after_two_tries(self):
        for kind in ('hangs', 'fails'):
            result = self.run_step(bad='every server', kind=kind)
            self.assertFailedWithNothingInstalled(result)
            self.assertEqual(self.asked(result[2]), [('update', FIRST), ('download', FIRST),
                                                     ('update', SECOND), ('download', SECOND)])

    def test_older_saved_packages_are_a_last_resort_with_a_warning(self):
        for days_ago, image in ((8, 'image-1'), (0, 'image-2')):
            self.save(days_ago)
            shutil.copytree(self.saved, self.home / 'on GitHub')
            result = self.run_step(image=image, bad='every server', kind='fails')
            self.assertInstalled(result, 'old')
            self.assertEqual(len(self.asked(result[2])), 4)
            self.assertIn('::warning::', result[1])
            # The next job gets them again, and a server that answers replaces them.
            self.assertFalse(self.saved.exists())
            self.saved.parent.mkdir()
            (self.home / 'on GitHub').rename(self.saved)
            result = self.run_step(image=image)
            self.assertInstalled(result)
            self.assertNotIn('::warning::', result[1])
            self.assertEqual(self.asked(self.run_step(image=image)[2]), [])
            shutil.rmtree(self.saved)

    def test_after_older_packages_nothing_is_saved_and_the_other_step_still_has_its_own(self):
        this, other = self.package_set, next(name for name in STEPS if name != self.package_set)
        for bad, version in (('every server', 'old'), (None, 'new')):
            for self.package_set in (this, other):
                self.save(days_ago=8)
            self.package_set = this
            self.assertInstalled(self.run_step(bad='every server', kind='fails'), 'old')
            # GitHub would save this folder as this week's packages, and every later job would fetch again.
            self.assertFalse(self.saved.parent.exists())
            self.package_set = other
            self.assertInstalled(self.run_step(same_job=True, bad=bad, kind='fails'), version)
            self.assertFalse(self.saved.parent.exists())
            self.package_set = this

    def test_a_saved_set_that_is_not_whole_and_checked_is_fetched_afresh(self):
        def damage(folder):
            path = next(folder.glob('*.deb'))
            path.write_bytes(path.read_bytes()[::-1])  # The same size, so only its hash tells.

        def rename(folder):
            data = json.loads((folder / 'set.json').read_text(encoding='utf-8'))
            (folder / 'set.json').write_text(json.dumps({**data, 'names': data['names'][1:]}), encoding='utf-8')

        faults = {'is damaged': damage, 'is missing': lambda folder: next(folder.glob('*.deb')).unlink(),
                  'cannot be read': lambda folder: (folder / 'set.json').write_text('{"names":', encoding='utf-8'),
                  'other package names': rename, 'over 14 days ago': 15, 'not complete': None}
        for reason, fault in faults.items():
            for bad in (None, 'every server'):
                with self.subTest(fault=reason, bad=bad):
                    self.save(fault if isinstance(fault, int) else 0)
                    if callable(fault):
                        self.assertTrue(self.saved.exists(), 'the step saved no packages')
                        fault(self.saved)
                    result = self.run_step(bad=bad, kind='fails', incomplete=fault is None)
                    self.assertIn(reason, result[1])
                    if bad:
                        self.assertFailedWithNothingInstalled(result)
                    else:
                        self.assertInstalled(result)
                    shutil.rmtree(self.saved, ignore_errors=True)

    def test_a_download_that_does_not_match_the_signed_lists_is_never_installed(self):
        self.assertFailedWithNothingInstalled(self.run_step(damaged=True))
        self.assertFalse(self.saved.exists())

    def test_a_failed_install_fails_the_step_and_is_not_tried_again(self):
        for saved in (False, True):
            if saved:
                self.save()
            code, output, log = self.run_step(install_fails=True)
            self.assertNotEqual(code, 0, output)
            self.assertEqual([entry['ran'] for entry in log if 'server' not in entry], ['failed install'])
            self.assertEqual(len(self.asked(log)), 0 if saved else 2)
            shutil.rmtree(self.home / '.cache', ignore_errors=True)

    def test_an_apt_get_that_ignores_the_first_stop_is_killed(self):
        result = self.run_step(bad='every server', bad_at='update', kind='ignores the stop signal')
        self.assertFailedWithNothingInstalled(result)
        for entry in result[2]:
            with self.assertRaises(ProcessLookupError):
                os.kill(entry['process'], 0)


NEEDS_POSIX = unittest.skipIf(os.name == 'nt', "the steps' commands need a POSIX shell with coreutils timeout; CI runs them")


@NEEDS_POSIX
class SlowServerLibreOfficeStepTests(SlowPackageServer, unittest.TestCase):
    package_set = 'libreoffice'


@NEEDS_POSIX
class SlowServerPlaywrightStepTests(SlowPackageServer, unittest.TestCase):
    package_set = 'playwright'

    def test_playwright_naming_its_packages_another_way_fails_the_step(self):
        (self.home / 'changed').touch()
        result = self.run_step()
        self.assertFailedWithNothingInstalled(result)
        self.assertIn('Update playwright_packages', result[1])


if __name__ == '__main__':
    unittest.main()
