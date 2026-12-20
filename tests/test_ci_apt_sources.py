"""CI never asks the runner's packages.microsoft.com apt source for anything.

On 14 Dec 2026 that source answered 403 on at least nine CI runs, and `apt-get update` failed
each job before any test ran. `scripts/ci_drop_apt_source.py` deletes that
source's file before a job's first apt-get or `playwright install --with-deps`.
These tests run the real script on apt folders laid out as on the
`ubuntu-24.04` runner image, and check that every workflow job that runs apt
drops the source first, with the exact step.

A package server can also be slow: each step that runs apt has a time limit of
its own, so it fails in minutes, not at its job's limit. The LibreOffice install
tries a second time; its tests run the workflow's own commands on a stand-in
`apt-get`.

The workflow check reads every `.yml` and `.yaml` workflow and sees only `run:`
steps: a step that runs apt-get, apt, add-apt-repository (or apt-add-repository)
or a Playwright system-dependency, Chrome or Edge install. It cannot see inside
a `uses:` action, so an action that installs apt packages needs the drop step
before it by review.
"""

from __future__ import annotations

from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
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
RUNS_APT = re.compile(r'\bapt(?:-get)?\s|\b(?:add-apt|apt-add)-repository\b|'
                      r'playwright install(?:\s+\S+)*\s+(?:--with-deps|chrome|msedge)\b|playwright install-deps\b')


# A time limit on the step itself, or `timeout` (which then kills what ignores it) around its apt-get.
TIME_LIMIT = re.compile(r'^        timeout-minutes: [1-9]$|\bsudo timeout --kill-after=\d+ \d+ ', re.M)


def runs_apt(block):
    """Whether a step block, past its name line, runs apt."""
    return bool(RUNS_APT.search(block.split('\n', 1)[1]))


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
                            self.assertRegex(block, TIME_LIMIT)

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


# What apt-get does in the tests below: it logs its arguments; `update` hangs, or fails, the number of times asked for.
FAKE_APT = """#!/bin/sh
echo "$*" >> "$APT_LOG"
[ "$1" = update ] || exit 0
tries=$(grep -c '^update' "$APT_LOG")
[ "$tries" -gt "$BAD_TRIES" ] && exit 0
[ "$BAD_KIND" = fails ] && exit 100
exec sleep 60
"""
PACKAGES = '--no-install-recommends -y'
NAMES = 'libreoffice-calc fontconfig fonts-liberation fonts-crosextra-carlito'


@unittest.skipIf(os.name == 'nt', "the step's commands need a POSIX shell with coreutils timeout; CI runs them")
class SlowPackageServerTests(unittest.TestCase):
    """The LibreOffice install step's own commands, with its 180-second limit cut to one second."""

    def provision(self, bad_tries, kind='hangs'):
        _, jobs = split_workflow((ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8'))
        block = job_parts(jobs['validate-python'])[1]['Provision hosted LibreOffice and fonts']
        script = textwrap.dedent(block.split('        run: |\n')[1])
        self.assertEqual(script.count('--kill-after=10 180 '), 1)
        script = script.replace('--kill-after=10 180 ', '--kill-after=1 1 ')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name, text in {'apt-get': FAKE_APT, 'sudo': '#!/bin/sh\nexec "$@"\n'}.items():
                (folder / name).write_text(text, encoding='utf-8', newline='\n')
                (folder / name).chmod(0o755)
            log = folder / 'apt.log'
            log.touch()
            started = time.monotonic()
            # GitHub runs a step with `bash -e`.
            result = subprocess.run(
                [shutil.which('bash'), '-e', '-c', script], capture_output=True, text=True, timeout=45,
                env={**os.environ, 'PATH': f'{folder}{os.pathsep}{os.environ["PATH"]}', 'APT_LOG': str(log),
                     'BAD_TRIES': str(bad_tries), 'BAD_KIND': kind})
            return result, log.read_text(encoding='utf-8').splitlines(), time.monotonic() - started

    def test_a_good_server_is_asked_once_and_the_install_needs_no_server(self):
        result, calls, _ = self.provision(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ['update', f'install {PACKAGES} --download-only {NAMES}',
                                 f'install {PACKAGES} --no-download {NAMES}'])
        self.assertNotIn('Trying once more', result.stdout)

    def test_a_server_that_hangs_or_fails_once_is_asked_once_more(self):
        for kind in ('hangs', 'fails'):
            with self.subTest(kind=kind):
                result, calls, _ = self.provision(1, kind)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([call.split()[0] for call in calls], ['update', 'update', 'install', 'install'])
                self.assertIn('Trying once more', result.stdout)

    def test_a_server_that_keeps_hanging_or_failing_fails_the_step_and_installs_nothing(self):
        for kind in ('hangs', 'fails'):
            with self.subTest(kind=kind):
                result, calls, seconds = self.provision(9, kind)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, ['update', 'update'])
                self.assertLess(seconds, 30)


if __name__ == '__main__':
    unittest.main()
