"""Read-only coverage declarations and command selection, using only stdlib.

`Validate app` is split into four work jobs (checks and browser smokes, quote
flow browser tests in legs, Python tests in legs, rehearsal check in legs) and one gate job that
keeps the `Validate app` name. This contract pins that layout: the workflow header and the five jobs must
equal `tests/fixtures/ci-validate-jobs.yml` (action pins may move to a new full
commit SHA of the same action), every test step must match the coverage tables
in `docs/testing-plan.md`, and the structural rules below hold, so a narrowed,
skipped or suppressed test step cannot pass review unnoticed. Every other job of the
workflow must be one a waiting check waits for, with no failure suppressed and no
condition but the two declared here, so each CI job can stop a merge.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
import unittest.mock


ROOT = Path(__file__).resolve().parents[1]
PINNED = ROOT / 'tests/fixtures/ci-validate-jobs.yml'
PREREQUISITES = "${{ !cancelled() && steps.runtime_prerequisites.outcome == 'success' }}"
# A browser suite that is not split runs in the first leg of the quote flow job only.
FIRST_LEG = "${{ !cancelled() && steps.runtime_prerequisites.outcome == 'success' && matrix.shard == 1 }}"
STEP_CONDITIONS = {'prerequisites': PREREQUISITES, 'prerequisites, leg 1 only': FIRST_LEG}
JOB_CONDITION = (
    "${{ !cancelled() && needs.secret-scan.result == 'success' "
    "&& needs.dependency-audit.result == 'success' }}"
)
WORK_JOBS = ('validate-checks', 'validate-flows', 'validate-python', 'validate-rehearsal')
GATE_JOB = 'validate'
FAMILY = WORK_JOBS + (GATE_JOB,)
# Required checks (or ones about to be) that wait for other jobs. GitHub counts a skipped
# job as passed, so each must never be skipped: not when a job it waits for failed, and not
# when its run is cancelled before it starts (!cancelled() is then false). always() runs it in
# both cases, and its wait step then fails on the failed or cancelled jobs. It only waits:
# no step of a waiting check may use always(), so a cancel still stops its running steps.
CLICK_BUDGET = 'quote-basis-click-budget'
WAITERS = (CLICK_BUDGET, GATE_JOB)
# The click budget check only waits, so a cancel never leaves its test running (an always()
# job is not cancelled): its test job runs the click budget under the default condition.
CLICK_BUDGET_TEST = 'quote-basis-click-budget-test'
CLICK_BUDGET_NEEDS = ['secret-scan', 'dependency-audit', CLICK_BUDGET_TEST]
CLICK_BUDGET_RUN = '      - name: Run Quote Basis click budget\n        run: npm run playwright:click-budget\n'
WAITER_CONDITION = '${{ always() }}'
WAIT_STEP = 'Require every job this check waits for to pass'
# Each waiting check's wait step is the one command Toolkit's governance check confirms:
# repo/scripts/run-tests.cjs --verify-jobs <set>, fed the needs results; the set is the job id.
WAIT_COMMAND = ROOT / 'repo/scripts/run-tests.cjs'
# A failed browser smoke leaves its failure screenshot, the server's output and any other
# browser evidence under _logs/browser/; each browser job uploads them last, only on failure,
# under its own artifact name (two jobs of one run cannot upload the same name).
def diagnostics_step(step, artifact):
    return (f'      - name: {step}\n'
            '        if: ${{ !cancelled() && failure() }}\n'
            '        uses: actions/upload-artifact@<pinned>\n'
            '        with:\n'
            f'          name: {artifact}\n'
            '          path: _logs/browser/\n'
            '          if-no-files-found: warn\n'
            '          retention-days: 14\n')


DIAGNOSTICS_STEP = diagnostics_step('Upload browser smoke diagnostics', 'browser-smoke-diagnostics')
DIAGNOSTICS = {'validate-checks': DIAGNOSTICS_STEP,
               'validate-flows': diagnostics_step('Upload browser test diagnostics', 'browser-flow-diagnostics-${{ matrix.shard }}')}


def wait_command_step(job_set):
    return (f'      - name: {WAIT_STEP}\n'
            '        env:\n'
            '          TEST_LEGS: ${{ toJSON(needs) }}\n'
            f'        run: node repo/scripts/run-tests.cjs --verify-jobs {job_set}\n')
LEG_COMMAND = ('python scripts/ci_test_shard.py --shard ${{{{ matrix.shard }}}} --of {legs} '
               '--report _logs/ci-shards/shard-${{{{ matrix.shard }}}}.json')
GATE_COMMAND = 'python scripts/check_ci_test_shards.py --of {legs} --reports _logs/ci-shards'
# The pinned copy runs the Python tests in this many legs; the mutations below start from it.
LEGS = 14
MATRIX = 'shard: [' + ', '.join(str(number) for number in range(1, LEGS + 1)) + ']'
SHORT_MATRIX = 'shard: [' + ', '.join(str(number) for number in range(1, LEGS)) + ']'
LONG_MATRIX = 'shard: [' + ', '.join(str(number) for number in range(1, LEGS + 2)) + ']'
GAPPED_MATRIX = 'shard: [' + ', '.join(str(number) for number in range(1, LEGS + 1) if number != LEGS - 1) + ']'
# The quote flow job deals the scenarios of one script to its legs (planLegs in scripts/lib/scenario-legs.mjs).
FLOW_SCRIPT = ROOT / 'scripts/e2e-quote-flow.mjs'
FLOW_COMMAND = 'npm run playwright:e2e-quote-flow -- --shard ${{{{ matrix.shard }}}} --of {legs}'
FLOW_LEGS = 3
# The rehearsal job shares its walks and test files out by hand (scripts/lib/rehearsal-legs.mjs).
REHEARSAL_SCRIPT = ROOT / 'scripts/rehearsal-check-tests.mjs'
REHEARSAL_COMMAND = 'npm run playwright:rehearsal-check -- --shard ${{{{ matrix.shard }}}} --of {legs}'
REHEARSAL_LEGS = 2
# Everything a browser leg does besides its suites: about 100 s, and 200 s when the package server is slow.
SETUP_SECONDS = 200
# Every browser step waits for this step to pass, so it must run in every leg, with no condition of its own.
PRIVILEGE_STEP = ('      - name: Validate runtime privilege contract\n'
                  '        id: runtime_prerequisites\n'
                  '        run: python scripts/validate_runtime_privilege_contract.py\n')
# Every work job starts its database this way, with no condition: a job never goes on without it.
DATABASE_STEP = ('      - name: Start PostgreSQL 17\n'
                 '        run: python scripts/start_ci_postgres.py\n')
# The only docker commands ci.yml has, each as its whole step in its own job: the secret scan, and the
# Blender helper image CI builds and tests. A step that differs in any line is not one of these.
SECRET_SCAN_STEP = """      - name: Run Gitleaks
        run: |
          docker run --rm \\
            -v "$PWD:/repo" \\
            -w /repo \\
            ghcr.io/gitleaks/gitleaks:latest \\
            git --verbose --redact .
"""
HELPER_BUILD_STEP = """      - name: Build helper image
        run: docker build --build-context dist=.tmp/blender-dist -t sqag-blender-helper:ci blender_helper
"""
HELPER_TEST_STEP = """      - name: Run helper service tests in the image's own Python
        if: ${{ matrix.shard == 1 }}
        run: >-
          docker run --rm -v "$PWD:/repo:ro" -w /repo --entrypoint /usr/local/bin/sqag-python
          sqag-blender-helper:ci -m unittest tests.test_blender_helper_service
"""
# The Blender helper job runs its container tests in two legs, one after the other; which tests a leg runs is in the
# test file itself (FIRST_LEG and load_tests in tests/test_blender_helper_container.py).
HELPER_JOB = 'blender-helper'
HELPER_HEADER = """  blender-helper:
    name: "Blender helper (${{ matrix.shard }}/2)"
    runs-on: ubuntu-24.04
    strategy:
      fail-fast: false
      # One leg after the other: the job holds one runner at a time, as before the split, so no other check waits longer.
      max-parallel: 1
      matrix:
        shard: [1, 2]
    timeout-minutes: 45
"""
HELPER_CONTAINER_STEP = """      - name: Run Blender helper container tests
        env:
          SQAG_BLENDER_HELPER_IMAGE: sqag-blender-helper:ci
          SQAG_BLENDER_HELPER_REQUIRED: "1"
          SQAG_BLENDER_HELPER_LEG: ${{ matrix.shard }}
        run: python -m unittest -v tests.test_blender_helper_container
"""
# The jobs below have their conditions from no other rule here (HELPER_JOB: the service tests run in leg 1 only, and a
# summary of a leg that failed is still written). A job that is not named may have none: a skipped step passes unseen.
OTHER_CONDITIONS = {HELPER_JOB: ['${{ matrix.shard == 1 }}', 'always()']}
# An `if` key in any form YAML takes: as a list item, quoted, or inside braces.
CONDITION = re.compile(r"""(?<![\w-])["']?if["']?\s*:\s*(.*)$""", re.M)
# The dependency audit's whole step: another level, a condition or a suppressed failure is another step.
AUDIT_JOB = 'dependency-audit'
AUDIT_STEP = """      - name: Audit Node dependencies
        run: npm audit --audit-level=high
"""
DOCKER_STEPS = {'secret-scan': (SECRET_SCAN_STEP,), 'blender-helper': (HELPER_BUILD_STEP, HELPER_TEST_STEP)}
# A quoted key needs no space after its colon ({"container":"node:22"}).
CONTAINER_KEY = re.compile(r"""(?<![\w-])["']?(?:image|container|services)(?:["']\s*:|\s*:(?=\s|$))""")
CONTAINER_COMMAND = re.compile(r'\b(?:docker|podman|buildah|skopeo|nerdctl)\b', re.I)
# An action, or a called workflow, of anyone but GitHub (actions/) or Dependabot may start a container unseen.
OTHER_ACTION = re.compile(r"""(?<![\w-])["']?uses["']?\s*:(?!\s*["']?(?:actions|dependabot)/)""")
COMMON_STEPS = (
    'Check out repository', 'Set up Python', 'Start PostgreSQL 17', 'Set up Node.js', "Drop the runner's Microsoft apt source",
    'Name the system package cache', 'Restore fetched system packages', 'Provision hosted LibreOffice and fonts',
    'Verify hosted LibreOffice and font readiness', 'Install Node dependencies',
    'Install Playwright Chromium', 'Assert disposable PostgreSQL service is major version 17',
)
PIN = re.compile(r'^(\s+(?:- )?uses: [\w.-]+/[\w./-]+)@[0-9a-f]{40} # v\d+(?:\.\d+)*$')
FORBIDDEN = re.compile(
    r'continue-on-error|\|\|\s*(?:true|echo|:)|set \+e|\bexit 0\b|^\s*if: false\s*$|^\s*shell:|'
    r'^\s*defaults:|working-directory:|^\s*(?:include|exclude):', re.M)
# GitHub never cancels a running job or step whose condition is still true on cancel, and
# always() is always true: a new push would leave the older run's work running (and, with
# the concurrency group, make the new run wait for it). Function names are case-insensitive.
ALWAYS = re.compile(r'\balways\s*\(', re.I)
TEST_STEP = re.compile(r'\b(?:npm run playwright:|python -m unittest\b|python scripts/(?:ci_test_shard|check_ci_test_shards)\.py\b)')


def table(document, name, columns, key=1):
    """Read the deliberately small Markdown table format, not arbitrary YAML."""
    start, end = f"<!-- coverage-{name}:start -->", f"<!-- coverage-{name}:end -->"
    if document.count(start) != 1 or document.count(end) != 1:
        raise ValueError(f"Missing or duplicate coverage table: {name}")
    body = document.split(start)[1].split(end)[0].strip().splitlines()
    cells = [tuple(cell.strip().strip('`') for cell in line.strip('|').split('|'))
             for line in body]
    if len(cells) < 2 or cells[0] != columns or cells[1] != ('---',) * len(columns):
        raise ValueError(f"Invalid coverage table header: {name}")
    rows = cells[2:]
    if any(len(row) != len(columns) or not all(row) for row in rows):
        raise ValueError(f"Incomplete coverage row: {name}")
    if len({row[:key] for row in rows}) != len(rows):
        raise ValueError(f"Duplicate coverage row: {name}")
    return rows


def split_workflow(workflow):
    """Header text and {job id: job text}; refuses keys a line-based reader could miss."""
    if workflow.count('\njobs:\n') != 1:
        raise ValueError('Expected one top-level jobs key')
    header, body = workflow.split('\njobs:\n')
    if re.search(r'^(?:defaults|env):', header, re.M):
        raise ValueError('Unexpected workflow-wide defaults or environment')
    for line in body.splitlines():
        if re.match(r'^ {0,2}\S', line) and not re.match(r'^  [A-Za-z_][\w-]*:$', line):
            raise ValueError(f'Unsupported top-level jobs line: {line.strip()[:60]}')
    parts = re.split(r'^  ([A-Za-z_][\w-]*):$\n', body, flags=re.M)
    if parts[0].strip():
        raise ValueError('Unsupported text before the first job')
    names = parts[1::2]
    if len(names) != len(set(names)):
        raise ValueError('Duplicate job id')
    return header + '\n', {name: f'  {name}:\n' + text.rstrip() + '\n'
                           for name, text in zip(names, parts[2::2])}


def unpinned(text):
    """Replace each full-SHA action pin with a marker; refuse any other `uses:` form."""
    lines = []
    for line in text.splitlines():
        if re.match(r'^\s+(?:- )?uses:', line):
            match = PIN.match(line)
            if not match:
                raise ValueError(f'Action not pinned to a full commit SHA: {line.strip()[:80]}')
            line = match.group(1) + '@<pinned>'
        lines.append(line)
    return '\n'.join(lines) + '\n'


def check_containers(workflow, known=DOCKER_STEPS):
    """No workflow names a container image, runs docker or a program like it, or uses another owner's action,
    besides the whole steps known for a job.

    The test database's image comes from scripts/start_ci_postgres.py: a job's own image line takes
    one registry, and the job fails before any step when that registry refuses it. This stops a command
    added by habit or mistake. It reads the workflow's text only: docs/current-cicd-status.md lists what it does
    not see, such as a container that a called script starts.
    """
    rest = []
    for part in re.split(r'^(?=  [\w-]+:$)', workflow, flags=re.M):
        allowed = known.get(part.split(':')[0].strip(), ())
        rest += [step for step in re.split(r'^(?=      - )', part, flags=re.M) if step.rstrip() + '\n' not in allowed]
    lines = [line for line in ''.join(rest).splitlines() if not line.lstrip().startswith('#')]
    # The shell drops quotes and backslashes, and joins a line that ends in a backslash with the next one.
    joined = re.sub(r'\\\n\s*', '', '\n'.join(lines)).splitlines()
    for line in lines + joined:
        texts = (line, re.sub(r"""["'\\]""", '', line))
        if CONTAINER_KEY.search(line) or any(CONTAINER_COMMAND.search(text) for text in texts):
            raise ValueError(f'A workflow may not name a container image or run docker or a program like it: {line.strip()[:80]}')
        if OTHER_ACTION.search(line):
            raise ValueError(f'A workflow may use only actions of GitHub (actions/) and Dependabot: {line.strip()[:80]}')


def job_parts(job):
    if job.count('    steps:\n') != 1:
        raise ValueError('Expected one steps list per job')
    header, steps = job.split('    steps:\n')
    chunks = re.split(r'^      - name: ', steps, flags=re.M)
    if chunks[0].strip():
        raise ValueError('Unsupported step structure')
    blocks = {}
    for chunk in chunks[1:]:
        name = chunk.splitlines()[0]
        if name in blocks:
            raise ValueError(f'Duplicate step: {name}')
        blocks[name] = '      - name: ' + chunk.rstrip() + '\n'
    return header, blocks


def needs_of(header):
    match = re.search(r'^    needs:\n((?:      - [\w-]+\n)+)', header, re.M)
    return re.findall(r'- ([\w-]+)', match.group(1)) if match else []


def jobs_no_check_waits_for(jobs):
    """Jobs that can fail with every required check green: no waiting check has them directly in its needs."""
    waited = {need for name in WAITERS for need in needs_of(job_parts(jobs[name])[0])}
    return [name for name in jobs if name not in WAITERS and name not in waited]


def check_wait_command(job, job_set):
    """The job always runs, and right after checkout the declared wait command, fed every
    needs result, fails unless each job it waits for succeeded."""
    header, blocks = job_parts(job)
    if re.findall(r'^    if: (.+)$', header, re.M) != [WAITER_CONDITION]:
        raise ValueError('A waiting required check must run with if: ${{ always() }}, '
                         'or a cancelled run skips it into a pass')
    needs = needs_of(header)
    if not needs or list(blocks)[:2] != ['Check out repository', WAIT_STEP]:
        raise ValueError('A waiting required check must check every job it waits for right after checkout')
    if blocks[WAIT_STEP] != wait_command_step(job_set):
        raise ValueError('The wait check must run only the declared wait command on every needs result')
    return needs


def matrix_legs(job, name):
    """How many legs a split job has: one matrix of shards 1 to N, which its check name repeats."""
    matrix = re.findall(r'^    strategy:\n      fail-fast: false\n      matrix:\n        shard: \[([\d, ]+)\]\n', job, re.M)
    if len(matrix) != 1:
        raise ValueError(f'Expected exactly one matrix with fail-fast off: {name}')
    legs = [int(value) for value in matrix[0].split(',')]
    if len(legs) < 2 or legs != list(range(1, len(legs) + 1)):
        raise ValueError(f'Legs must be numbered 1 to N: {name}')
    # Each leg's check name says how many legs there are, so a stale count cannot mislead.
    if f'    name: "Validate app: {name} (${{{{ matrix.shard }}}}/{len(legs)})"\n' not in job:
        raise ValueError(f'The job name must give the number of legs: {name}')
    return len(legs)


def split_job_mutations(name, command, legs, narrowed):
    """Changes to one split browser job: a leg missing, added or run twice, a stale count, a narrowed suite."""
    title = f'    name: "Validate app: {name} (${{{{ matrix.shard }}}}/{legs})"\n'
    shards = '        shard: [' + ', '.join(str(number) for number in range(1, legs + 1)) + ']\n'
    matrix = title + '    runs-on: ubuntu-24.04\n    strategy:\n      fail-fast: false\n      matrix:\n' + shards
    run = f'        run: {command.format(legs=legs)}\n'
    shard = '--shard ${{ matrix.shard }}'
    return ((matrix, matrix.replace(shards, '        shard: [1]\n')),
            (matrix, matrix.replace(shards, shards.replace(']', f', {legs + 1}]'))),
            (title, title.replace(f'/{legs})', f'/{legs + 1})')),
            (run, run.replace(f'--of {legs}', f'--of {legs + 1}')),
            (run, run.replace(shard, '--shard 1')),
            (run, run.replace(f'{shard} --of {legs}', narrowed)))


def check_scenario_legs(names, legs):
    """The legs together run every scenario (or walk and test file) exactly once, and each leg runs some."""
    dealt = [name for leg in legs for name in leg]
    if not names or not all(legs):
        raise ValueError('A browser leg has nothing to run')
    if sorted(dealt) != sorted(names):
        raise ValueError('Everything a split browser job runs must run in exactly one leg: '
                         f'{sorted(name for name in {*names, *dealt} if dealt.count(name) != names.count(name))}')


def validate_commands(document, workflow, package, pinned=None):
    """Reject unsupported test-step syntax rather than guessing shell meaning."""
    header, jobs = split_workflow(workflow)
    check_containers(workflow)
    for name in FAMILY + WAITERS + (CLICK_BUDGET_TEST,):
        if name not in jobs:
            raise ValueError(f'Missing job: {name}')
    pinned = PINNED.read_text(encoding='utf-8') if pinned is None else pinned
    actual = header + '\njobs:\n' + '\n'.join(jobs[name] for name in FAMILY)
    if unpinned(actual) != unpinned(pinned):
        raise ValueError('Workflow header or Validate app jobs differ from the pinned copy')
    for name, job in jobs.items():
        if FORBIDDEN.search(job):
            raise ValueError(f'Failure suppression or execution override in {name}')
        if name not in FAMILY + WAITERS + (CLICK_BUDGET_TEST,):
            if CONDITION.findall(job) != OTHER_CONDITIONS.get(name, []):
                raise ValueError(f'A condition may skip part of {name}, and a skipped step passes unseen')
            continue
        # A waiting check's own job condition is always() (checked below); nothing else may be.
        checked = ''.join(job_parts(jobs[name])[1].values()) if name in WAITERS else jobs[name]
        if ALWAYS.search(checked):
            raise ValueError(f'always() keeps {name} running after its run is cancelled; use !cancelled()')

    # Every job can stop a merge; Validate app waits for its work jobs last, after the jobs that are
    # no part of it. The work jobs share one start condition, environment, test database and setup.
    unwaited = jobs_no_check_waits_for(jobs)
    if unwaited:
        raise ValueError(f'No required check waits for: {", ".join(unwaited)}')
    if check_wait_command(jobs[GATE_JOB], GATE_JOB)[-len(WORK_JOBS):] != list(WORK_JOBS):
        raise ValueError('Validate app must wait for its four work jobs, last in its needs')
    if check_wait_command(jobs[CLICK_BUDGET], CLICK_BUDGET) != CLICK_BUDGET_NEEDS:
        raise ValueError('Quote Basis click budget must wait for its test job and the two gates')
    if list(job_parts(jobs[CLICK_BUDGET])[1]) != ['Check out repository', WAIT_STEP]:
        raise ValueError('Quote Basis click budget may only check out and wait')
    if job_parts(jobs.get(AUDIT_JOB, ''))[1].get('Audit Node dependencies') != AUDIT_STEP:
        raise ValueError('The dependency audit must run its whole declared step')
    test_header, test_blocks = job_parts(jobs[CLICK_BUDGET_TEST])
    if re.search(r'^    if:', test_header, re.M) or test_blocks.get('Run Quote Basis click budget') != CLICK_BUDGET_RUN:
        raise ValueError('The click budget test job must run the click budget under the default condition')
    shared = None
    common = None
    for name in WORK_JOBS:
        job_header, blocks = job_parts(jobs[name])
        if re.findall(r'^    if: (.+)$', job_header, re.M) != [JOB_CONDITION]:
            raise ValueError(f'Validate job condition changed: {name}')
        if re.search(r'^\s+(?:defaults|continue-on-error|SQAG_VALIDATION_SCOPE):', job_header, re.M):
            raise ValueError('Unexpected job-wide execution or scope override')
        timeout = re.findall(r'^    timeout-minutes: (\d+)$', job_header, re.M)
        if len(timeout) != 1 or not 1 <= int(timeout[0]) <= 25:
            raise ValueError(f'Each Validate app work job needs a timeout of at most 25 minutes: {name}')
        environment = job_header[job_header.index('    env:\n'):] if '    env:\n' in job_header else ''
        if 'SQAG_TEST_POSTGRES_HOST' not in environment or blocks.get('Start PostgreSQL 17') != DATABASE_STEP:
            raise ValueError(f'Missing test database environment or start step: {name}')
        if shared is None:
            shared = environment
        elif environment != shared:
            raise ValueError(f'Validate app work jobs must share one environment: {name}')
        if list(blocks)[:10] != list(COMMON_STEPS[:10]) or not set(COMMON_STEPS) <= set(blocks):
            raise ValueError(f'Validate app work job setup differs: {name}')
        texts = [blocks[step] for step in COMMON_STEPS]
        if common is None:
            common = texts
        elif texts != common:
            raise ValueError(f'Validate app work job setup differs: {name}')
        if '          python -m pip install --only-binary=:all: -r requirements.txt\n' not in blocks.get(
                'Install Python dependencies', ''):
            raise ValueError(f'Missing application dependencies: {name}')

    # Three jobs run in legs 1..N; each leg's command (and the gate's check) agrees with its matrix on N.
    if any('strategy:' in jobs[name] for name in ('validate-checks', GATE_JOB)):
        raise ValueError('Only the quote flow, Python test and rehearsal jobs may have a matrix')
    legs = matrix_legs(jobs['validate-python'], 'Python tests')
    flow_command = FLOW_COMMAND.format(legs=matrix_legs(jobs['validate-flows'], 'quote flow browser tests'))
    rehearsal_command = REHEARSAL_COMMAND.format(legs=matrix_legs(jobs['validate-rehearsal'], 'rehearsal check'))

    declarations = table(document, 'ci', ('Job', 'Step', 'Command', 'Scope', 'Condition'), key=2)
    required = {('validate-python', 'Run Python tests', LEG_COMMAND.format(legs=legs)),
                (GATE_JOB, 'Check every discovered Python test ran exactly once', GATE_COMMAND.format(legs=legs)),
                ('validate-rehearsal', 'Run redeploy rehearsal check against a local synthetic server', rehearsal_command),
                ('validate-flows', 'Run end-to-end quote flow in database mode', flow_command)}
    if not required <= {row[:3] for row in declarations}:
        raise ValueError('Missing complete Python leg, exactly-once check, rehearsal leg or quote flow leg')
    if {row[0] for row in declarations} - set(FAMILY):
        raise ValueError('A declared test step names a job outside Validate app')
    # In the quote flow job only the split command runs in every leg; any other suite would run once per leg.
    if any((row[4] == 'prerequisites, leg 1 only') != (row[0] == 'validate-flows' and row[2] != flow_command)
           for row in declarations):
        raise ValueError('A suite that is not split must run in leg 1 of the quote flow job only')
    commands = []
    prerequisite = '        id: runtime_prerequisites\n'
    for name in FAMILY:
        _, blocks = job_parts(jobs[name])
        rows = [row for row in declarations if row[0] == name]
        selected = {step for step, block in blocks.items() if TEST_STEP.search(block)}
        if selected != {row[1] for row in rows}:
            raise ValueError(f'CI test step inventory differs from the coverage matrix: {name}')
        order = list(blocks)
        for _, step, command, scope, condition in rows:
            expected = f'      - name: {step}\n'
            if condition in STEP_CONDITIONS:
                owners = [other for other, block in blocks.items() if prerequisite in block]
                if len(owners) != 1 or order.index(owners[0]) > order.index(step):
                    raise ValueError('Browser prerequisite must run once, before the browser suite')
                if blocks[owners[0]] != PRIVILEGE_STEP:
                    raise ValueError('The step every browser step waits for must check the privileges, with no condition')
                expected += f'        if: {STEP_CONDITIONS[condition]}\n'
            elif condition != 'none':
                raise ValueError('Unknown step condition')
            if scope != 'none':
                expected += f'        env:\n          SQAG_VALIDATION_SCOPE: {scope}\n'
            expected += f'        run: {command}\n'
            if blocks.get(step) != expected:
                raise ValueError(f'CI command/scope/condition differs: {step}')
            commands.append(command)
    if len([command for command in commands if 'playwright:rehearsal-check' in command]) != 1:
        raise ValueError('The rehearsal check must run exactly once')
    for name, step in DIAGNOSTICS.items():
        if unpinned(list(job_parts(jobs[name])[1].values())[-1]) != step:
            raise ValueError(f'{name} must end by uploading its browser diagnostics on failure')

    suites = table(document, 'browser', (
        'Suite', 'Package script', 'Script definition', 'CI command', 'Reason or limit'))
    required_suites = {'app-full', 'app-recovery', 'app-terminal', 'alpha-full', 'pricing-startup'}
    if not required_suites <= {row[0] for row in suites}:
        raise ValueError('Missing critical browser lifecycle declaration')
    scripts = {key: value for key, value in package['scripts'].items()
               if key.startswith('playwright:')}
    if set(scripts) != {row[1] for row in suites}:
        raise ValueError('Undeclared or removed package browser script')
    direct = set()
    for suite, script, definition, command, reason in suites:
        if scripts[script] != definition:
            raise ValueError(f'Package script definition differs: {suite}')
        if command != 'absent':
            if command not in commands or not command.startswith(f'npm run {script}'):
                raise ValueError(f'Browser CI selection differs: {suite}')
            direct.add(command)
        if len(reason) < 20:
            raise ValueError(f'Missing meaningful scope/omission reason: {suite}')
    if direct != {command for command in commands if command.startswith('npm run playwright:')}:
        raise ValueError('Browser commands missing from suite inventory')


def scope_skips(sources):
    """Inspect scope exclusions without importing application or test modules."""
    found = []
    references = 0
    for path, source in sources.items():
        if 'SQAG_VALIDATION_SCOPE' not in source:
            continue
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and node.args and
                    isinstance(node.args[0], ast.Constant) and
                    node.args[0].value == 'SQAG_VALIDATION_SCOPE' and
                    ast.unparse(node.func) in {'os.environ.get', 'os.getenv'}):
                references += 1
            elif (isinstance(node, ast.Subscript) and ast.unparse(node.value) == 'os.environ' and
                  isinstance(node.slice, ast.Constant) and
                  node.slice.value == 'SQAG_VALIDATION_SCOPE'):
                references += 1
        for cls in (node for node in tree.body if isinstance(node, ast.ClassDef)):
            for method in (node for node in cls.body if isinstance(node, ast.FunctionDef)):
                for decorator in method.decorator_list:
                    if 'SQAG_VALIDATION_SCOPE' not in ast.unparse(decorator):
                        continue
                    if (not isinstance(decorator, ast.Call) or
                            ast.unparse(decorator.func) != 'unittest.skipIf' or
                            len(decorator.args) != 2 or decorator.keywords):
                        raise ValueError('Unsupported scope skip declaration')
                    predicate, reason = decorator.args
                    if not isinstance(reason, ast.Constant) or not isinstance(reason.value, str):
                        raise ValueError('Scope skip reason must be literal text')
                    found.append((f'{path}::{cls.name}.{method.name}',
                                  ast.unparse(predicate), reason.value))
    if references != len(found):
        raise ValueError('Unexplained validation scope reference outside declared skips')
    return sorted(found)


class CoverageMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.document = (ROOT / 'docs/testing-plan.md').read_text(encoding='utf-8')
        cls.workflow = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')
        cls.package = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))

    def assertRejected(self, workflow=None, document=None, package=None):
        with self.assertRaises(ValueError):
            validate_commands(document or self.document, workflow or self.workflow, package or self.package)

    def job(self, name, workflow=None):
        return split_workflow(workflow or self.workflow)[1][name]

    def with_job(self, name, old, new, count=1):
        job = self.job(name)
        self.assertEqual(job.count(old), count, old)
        return self.workflow.replace(job, job.replace(old, new))

    def test_declared_commands_match_workflow_and_package(self):
        validate_commands(self.document, self.workflow, self.package)

    def test_workflow_triggers_stay_narrow_and_read_only(self):
        self.assertIn('pull_request:', self.workflow)
        self.assertIn('branches:\n      - main', self.workflow)
        # A manual run would give a commit a second run of the required checks in ci.yml.
        self.assertNotIn('workflow_dispatch:', self.workflow)
        self.assertIn('permissions:\n  contents: read', self.workflow)

    def test_validate_app_jobs_use_one_exact_python_patch(self):
        for name in FAMILY:
            with self.subTest(job=name):
                self.assertEqual(re.findall(r'python-version: "([^"]+)"', self.job(name)), ['3.12.13'])

    def test_scope_skips_match_declared_predicates_and_reasons(self):
        declared = sorted(table(self.document, 'skips', ('Test', 'Predicate', 'Reason')))
        sources = {path.relative_to(ROOT).as_posix(): path.read_text(encoding='utf-8')
                   for path in (ROOT / 'tests').rglob('*.py')}
        self.assertEqual(scope_skips(sources), declared)

    def test_workflow_mutations_cannot_silently_narrow_or_suppress_coverage(self):
        leg = LEG_COMMAND.format(legs=LEGS)
        gate = GATE_COMMAND.format(legs=LEGS)
        mutations = (
            # Each case the guard blocked before the split, on its new step.
            (leg, 'python -m unittest tests.test_generate_quote'),
            (leg, leg + ' -k fresh'),
            ('run: npm run playwright:smoke\n', 'run: npm run playwright:smoke -- --pricing-startup\n'),
            ('run: npm run playwright:alpha-smoke\n', 'run: npm run playwright:alpha-smoke -- --pricing-startup\n'),
            ('--recovery-only', '--pricing-startup'),
            ('npm run playwright:ai-stress', 'npm run playwright:ai-stress || true'),
            ('      - name: Run Python tests\n', '      - name: Run Python tests\n        env:\n          SQAG_VALIDATION_SCOPE: narrowed\n'),
            ('--terminal-only', '--pricing-startup'),
            ('id: runtime_prerequisites', 'id: renamed_prerequisites'),
            (f'if: {PREREQUISITES}', 'if: false'),
            (f'if: {JOB_CONDITION}', 'if: false'),
            ('      - name: Run Python tests', '      - name: Run Python tests\n        continue-on-error: true'),
            ('      - name: Run app smoke test', '      - name: Run app smoke test\n        shell: custom'),
            # The split: legs, the matrix and the gate.
            (MATRIX, SHORT_MATRIX),
            (MATRIX, LONG_MATRIX),
            (f'--of {LEGS} --report', f'--of {LEGS + 1} --report'),
            ('--shard ${{ matrix.shard }}', '--shard 1'),
            ('fail-fast: false', 'fail-fast: true'),
            (f'        {MATRIX}\n', f'        {MATRIX}\n        include:\n          - shard: 1\n'),
            (gate, gate.replace(f'--of {LEGS}', f'--of {LEGS - 1}')),
            (gate, gate + ' || true'),
            ('--verify-jobs validate\n', '--verify-jobs quote-basis-click-budget\n'),
            ('      - validate-rehearsal\n    if', '    if'),
            ('    if: ${{ always() }}\n    timeout-minutes: 10\n', '    timeout-minutes: 10\n'),
            ('    if: ${{ always() }}\n    timeout-minutes: 10\n', '    if: ${{ !cancelled() }}\n    timeout-minutes: 10\n'),
            ('      - name: Run Python tests\n        run:', '      - name: Run Python tests\n        run: set +e;'),
            ('          if-no-files-found: error\n', '          if-no-files-found: ignore\n'),
            ('permissions:\n  contents: read\n', 'permissions:\n  contents: read\ndefaults:\n  run:\n    shell: bash {0}\n'),
            ("  cancel-in-progress: ${{ startsWith(github.event_name, 'pull_request') && github.event.action != 'edited' }}\n",
             '  cancel-in-progress: true\n'),
            *split_job_mutations('quote flow browser tests', FLOW_COMMAND, FLOW_LEGS, '--only full-flow'),
            *split_job_mutations('rehearsal check', REHEARSAL_COMMAND, REHEARSAL_LEGS, '--list'),
            # A suite of the quote flow job that is not split, run in every leg or in none.
            (f'if: {FIRST_LEG}', f'if: {PREREQUISITES}'),
            (f'if: {FIRST_LEG}', f'if: {FIRST_LEG.replace("== 1", f"== {FLOW_LEGS + 1}")}'),
            # Issue 462: each waiting check runs and fails when a job it waits for failed.
            ('          TEST_LEGS: ${{ toJSON(needs) }}\n', ''),
            ('--verify-jobs validate\n', '--verify-jobs validate || true\n'),
            ('--verify-jobs quote-basis-click-budget\n', '--verify-jobs quote-basis-click-budget || true\n'),
        )
        for old, new in mutations:
            with self.subTest(change=new[:120]):
                self.assertIn(old, self.workflow)
                self.assertRejected(self.workflow.replace(old, new))

    def test_invariants_hold_even_when_the_pinned_copy_is_updated_to_match(self):
        """A pinned-copy refresh is reviewable, but these rules cannot be waved through with it."""
        leg = LEG_COMMAND.format(legs=LEGS)
        mutations = (
            ('npm run playwright:ai-stress', 'npm run playwright:ai-stress || true'),
            ('      - name: Run Python tests\n', '      - name: Run Python tests\n        continue-on-error: true\n'),
            ('      - name: Run app smoke test\n', '      - name: Run app smoke test\n        shell: custom\n'),
            (f'if: {JOB_CONDITION}', 'if: false'),
            (MATRIX, GAPPED_MATRIX),
            # A leg's check name that gives a different number of legs from the matrix.
            (f'Python tests (${{{{ matrix.shard }}}}/{LEGS})', f'Python tests (${{{{ matrix.shard }}}}/{LEGS - 1})'),
            (f'--of {LEGS} --report', f'--of {LEGS + 1} --report'),
            ('fail-fast: false', 'fail-fast: true'),
            (f'        {MATRIX}\n', f'        {MATRIX}\n        include:\n          - shard: 1\n'),
            (f'--of {LEGS} --reports', f'--of {LEGS - 1} --reports'),
            ('--verify-jobs validate\n', '--verify-jobs quote-basis-click-budget\n'),
            ('      - validate-rehearsal\n    if', '    if'),
            # A cancelled run would skip Validate app, and GitHub counts a skipped job as passed.
            ('    if: ${{ always() }}\n    timeout-minutes: 10\n', '    if: ${{ !cancelled() }}\n    timeout-minutes: 10\n'),
            ('    if: ${{ always() }}\n    timeout-minutes: 10\n', '    timeout-minutes: 10\n'),
            ('          TEST_LEGS: ${{ toJSON(needs) }}\n', ''),
            ('      SQAG_TEST_POSTGRES_HOST: 127.0.0.1\n', ''),
            ('    timeout-minutes: 25\n', '    timeout-minutes: 360\n'),
            ('      - name: Run Python tests\n        run:', '      - name: Run Python tests\n        run: set +e;'),
            ('permissions:\n  contents: read\n', 'permissions:\n  contents: read\ndefaults:\n  run:\n    shell: bash {0}\n'),
            (leg, leg + ' || true'),
            # A job or step that keeps running after its run is cancelled.
            ('${{ !cancelled() && needs.', '${{ always() && needs.'),
            ('${{ !cancelled() && steps.', '${{ always() && steps.'),
            ('${{ !cancelled() && needs.', '${{ Always () && needs.'),
            (f'if: {PREREQUISITES}\n        run: npm run playwright:rehearsal-check',
             'if: always()\n        run: npm run playwright:rehearsal-check'),
            ('        if: ${{ !cancelled() }}\n', '        if: ${{ always() }}\n'),
            # A Validate app step that keeps running after its run is cancelled.
            ('      - name: Download Python test reports\n',
             '      - name: Download Python test reports\n        if: ${{ always() }}\n'),
            # A failed browser smoke that uploads nothing to diagnose.
            ('\n' + DIAGNOSTICS_STEP.replace('<pinned>', 'cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2'), ''),
            ('          name: browser-smoke-diagnostics\n          path: _logs/browser/\n',
             '          name: browser-smoke-diagnostics\n          path: _logs/browser/playwright-smoke/\n'),
            ('        if: ${{ !cancelled() && failure() }}\n', '        if: ${{ failure() }}\n'),
            *split_job_mutations('quote flow browser tests', FLOW_COMMAND, FLOW_LEGS, '--only full-flow'),
            *split_job_mutations('rehearsal check', REHEARSAL_COMMAND, REHEARSAL_LEGS, '--list'),
            # A suite of the quote flow job that is not split, run in every leg or in none.
            (f'if: {FIRST_LEG}', f'if: {PREREQUISITES}'),
            (f'if: {FIRST_LEG}', f'if: {FIRST_LEG.replace("== 1", f"== {FLOW_LEGS + 1}")}'),
            # The browser steps run only after the privilege step passed: a condition on it, or another command under
            # its id, would leave a leg with nothing to run and a green result.
            (PRIVILEGE_STEP, PRIVILEGE_STEP.replace('        run:', '        if: matrix.shard == 1\n        run:')),
            (PRIVILEGE_STEP, PRIVILEGE_STEP.replace('        run:', '        if: ${{ !cancelled() }}\n        run:')),
            (PRIVILEGE_STEP, PRIVILEGE_STEP.replace('scripts/validate_runtime_privilege_contract.py', '--version')),
            # A job that goes on without its test database, or takes it from one registry again.
            ('\n' + DATABASE_STEP, ''),
            (DATABASE_STEP, DATABASE_STEP.replace('        run:', '        if: matrix.shard == 1\n        run:')),
            (DATABASE_STEP, DATABASE_STEP.replace('        run:', '        continue-on-error: true\n        run:')),
            (DATABASE_STEP, DATABASE_STEP.replace('.py\n', '.py || true\n')),
            ('      SQAG_TEST_POSTGRES_DB: postgres\n    steps:\n',
             '      SQAG_TEST_POSTGRES_DB: postgres\n    services:\n      postgres:\n        image: postgres:17\n    steps:\n'),
            # The quote flow job's own upload: missing, under the checks job's name, or under one name for all three legs.
            ('\n' + DIAGNOSTICS['validate-flows'].replace('<pinned>', 'cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2'), ''),
            ('          name: browser-flow-diagnostics-${{ matrix.shard }}\n', '          name: browser-smoke-diagnostics\n'),
            ('          name: browser-flow-diagnostics-${{ matrix.shard }}\n', '          name: browser-flow-diagnostics\n'),
        )
        for old, new in mutations:
            with self.subTest(change=new[:120]):
                self.assertIn(old, self.workflow)
                changed = self.workflow.replace(old, new)
                with self.assertRaises(ValueError):
                    header, jobs = split_workflow(changed)
                    pinned = header + '\njobs:\n' + '\n'.join(jobs[name] for name in FAMILY)
                    validate_commands(self.document, changed, self.package, pinned=pinned)

    def test_every_job_is_waited_for_by_a_required_check(self):
        """Blender helper failed and Validate app passed (run 51981760525, 26 Dec 2026): nothing waited for four jobs."""
        self.assertEqual(jobs_no_check_waits_for(split_workflow(self.workflow)[1]), [])

    def test_no_job_can_fail_or_skip_unseen_even_when_the_pinned_copy_is_updated_to_match(self):
        audit = '        run: npm audit --audit-level=high\n'
        checklist = '        run: python scripts/check_uat_checklist_controls.py\n'
        nixpacks = '    name: Nixpacks Python-only contract\n'
        scan = '    name: Secret scan\n'
        summary = '        if: always()\n'
        suppressed, skipped, unwaited, declared = (
            'Failure suppression', 'may skip part of', 'No required check waits for', 'whole declared step')
        changes = [
            (AUDIT_JOB, audit, audit.replace('\n', ' || true\n'), suppressed),
            (AUDIT_JOB, audit, audit.replace('high', 'critical'), declared),
            (AUDIT_JOB, audit, audit.replace('\n', ' --omit=dev\n'), declared),
            (AUDIT_JOB, AUDIT_STEP, '', declared),
            (AUDIT_JOB, audit, '        continue-on-error: true\n' + audit, suppressed),
            ('secret-scan', scan, scan + '    continue-on-error: true\n', suppressed),
            ('secret-scan', scan, scan + "    if: github.event_name == 'push'\n", skipped),
            ('uat-checklist-controls', checklist, '        if: ${{ false }}\n' + checklist, skipped),
            ('uat-checklist-controls', checklist, '        "if": ${{ false }}\n' + checklist, skipped),
            ('uat-checklist-controls', checklist, checklist + '\n      - if: false\n        name: Another check\n        run: python --version\n', skipped),
            ('nixpacks-contract', nixpacks, nixpacks + '    if: ${{ false }}\n', skipped),
            (HELPER_JOB, summary, '', skipped),
            (HELPER_JOB, summary, "        if: ${{ matrix.shard == 1 && github.event_name == 'push' }}\n", skipped),
            (HELPER_JOB, '    timeout-minutes: 45\n', '    if: ${{ always() }}\n    timeout-minutes: 45\n', skipped),
            ('uat-checklist-controls', '  uat-checklist-controls:\n',
             '  new-check:\n    runs-on: ubuntu-latest\n    steps:\n      - name: Check\n        run: python --version\n\n'
             '  uat-checklist-controls:\n', f'{unwaited}: new-check$'),
        ]
        needs = needs_of(job_parts(self.job(GATE_JOB))[0])
        changes += [(GATE_JOB, f'      - {name}\n', '', f'{unwaited}: {name}$') for name in needs]
        for name, old, new, reason in changes:
            with self.subTest(job=name, change=new.strip()[:120] or f'without {old.strip()[:80]}'):
                changed = self.with_job(name, old, new)
                header, jobs = split_workflow(changed)
                pinned = header + '\njobs:\n' + '\n'.join(jobs[job] for job in FAMILY)
                with self.assertRaisesRegex(ValueError, reason):
                    validate_commands(self.document, changed, self.package, pinned=pinned)

    def test_no_workflow_names_a_container_image_or_runs_docker_itself(self):
        """Docker Hub, then Amazon's registry, refused the test database's image before any test ran (24 Dec 2026)."""
        for path in sorted((ROOT / '.github/workflows').glob('*.y*ml')):
            with self.subTest(workflow=path.name):
                check_containers(path.read_text(encoding='utf-8'), DOCKER_STEPS if path.name == 'ci.yml' else {})
        for line in ('        # image: postgres:17', '      - name: Build helper image'):
            with self.subTest(accepted=line):
                check_containers(line + '\n')
        for line in ('        image: postgres:17', '        image: public.ecr.aws/docker/library/postgres:17', '        image:',
                     f'        image: ghcr.io/owner/tool@sha256:{"0" * 64}', '        "image": postgres:17', '        image : postgres:17',
                     '    services:', '    container:', '    container: node:22', '      postgres: {image: ghcr.io/owner/tool:1}',
                     '        uses: docker://alpine:3', '        run: docker pull postgres:17', '          docker compose up',
                     '        run: python scripts/start_ci_postgres.py || docker run postgres:17',
                     '        run: podman run postgres:17', '          sudo podman pull alpine', '        run: Docker run alpine',
                     '        run: sudo buildah from alpine', '        run: skopeo copy oci:x dir:y', '        run: nerdctl run alpine',
                     '    {"container":"node:22"}', '    {"services":{"db":{}}}',
                     '          dock\\\n          er run alpine', '          pod\\\n            man run alpine',
                     '          sudo \\\n          docker \\\n          run alpine', '          doc"k"er run alpine',
                     '''        run: python -c 'import os; os.system(f"docker run alpine")' '''):
            with self.subTest(refused=line), self.assertRaisesRegex(ValueError, 'container image or run docker'):
                check_containers(line + '\n')

    def test_no_workflow_uses_another_owners_action(self):
        """Such an action, or a called workflow, can start a container that no line of the workflow names (PR 721 G2 L2)."""
        sha = '0' * 40
        for line in (f'        uses: actions/checkout@{sha} # v7.0.1', f'      - uses: "dependabot/fetch-metadata@{sha}"',
                     '  permission-statuses: read'):
            with self.subTest(accepted=line):
                check_containers(line + '\n')
        for line in (f'        uses: someone/setup-database@{sha} # v1.0.0', f'      - {{"uses":"someone/setup-database@{sha}"}}',
                     f'        uses: github/codeql-action/init@{sha}', f'        uses: actions-like/checkout@{sha}',
                     f'    uses: someone/flows/.github/workflows/tests.yml@{sha}', '        uses: ./.github/actions/database',
                     '        uses:'):
            with self.subTest(refused=line), self.assertRaisesRegex(ValueError, 'only actions of GitHub'):
                check_containers(line + '\n')

    def test_each_docker_exception_is_its_whole_command_in_its_own_job(self):
        """A step was known by its first line, so `docker run --rm \\` could go on to name any image (PR 711 G2 L1)."""
        image = 'ghcr.io/gitleaks/gitleaks:latest'
        gate = "      - name: Install Node dependencies\n"
        changes = (
            ('secret-scan', image, 'docker.io/library/alpine:latest'),
            ('secret-scan', image, 'ghcr.io/gitleaks/gitleaks:v1'),
            ('secret-scan', 'docker run --rm', 'podman run --rm'),
            ('secret-scan', 'git --verbose --redact .', 'git --verbose --redact . \\\n            && docker run alpine'),
            ('secret-scan', 'git --verbose --redact .', 'git --verbose --redact .\n          curl https://example.com/tool'),
            ('secret-scan', '-w /repo', '-w /repo --privileged'),
            ('blender-helper', 'sqag-blender-helper:ci -m unittest', 'docker.io/library/python:3 -m unittest'),
            ('blender-helper', 'sqag-python\n', 'sqag-python --network host\n'),
            ('blender-helper', '-t sqag-blender-helper:ci blender_helper', '-t sqag-blender-helper:ci blender_helper && docker push x'),
            # A known command in another job, and a new command that starts like a known one.
            ('dependency-audit', gate, SECRET_SCAN_STEP + '\n' + gate),
            ('dependency-audit', gate, HELPER_BUILD_STEP + '\n' + gate),
            ('secret-scan', '      - name: Run Gitleaks\n', '      - name: Another scan\n        run: |\n          docker run --rm \\\n'
             '            alpine\n\n      - name: Run Gitleaks\n'),
        )
        for name, old, new in changes:
            with self.subTest(job=name, change=new), self.assertRaisesRegex(ValueError, 'container image or run docker'):
                check_containers(self.with_job(name, old, new))
        with self.subTest(change='a known step in another workflow'), self.assertRaisesRegex(ValueError, 'container image or run docker'):
            check_containers('jobs:\n  secret-scan:\n    steps:\n' + SECRET_SCAN_STEP, {})
        # Each exception is a step ci.yml has today: one that goes leaves this list too.
        for name, steps in DOCKER_STEPS.items():
            blocks = job_parts(self.job(name))[1].values()
            self.assertEqual([step for step in steps if step not in blocks], [], name)

    def test_blender_helper_job_runs_in_two_legs_with_the_service_tests_in_the_first(self):
        """Compared whole, so a leg, its number or a test step cannot change unnoticed."""
        header, blocks = job_parts(self.job(HELPER_JOB))
        self.assertEqual(header, HELPER_HEADER)
        self.assertEqual(blocks['Run Blender helper container tests'], HELPER_CONTAINER_STEP)
        self.assertEqual(blocks["Run helper service tests in the image's own Python"], HELPER_TEST_STEP)

    def test_blender_helper_legs_hold_every_container_test_once(self):
        sys.path.insert(0, str(ROOT))
        self.addCleanup(sys.path.remove, str(ROOT))
        from tests import test_blender_helper_container as container

        def loaded(leg):
            """What unittest loads for this leg, and what it could not load, which fails the run."""
            environment = {key: value for key, value in os.environ.items() if key != container.LEG}
            with unittest.mock.patch.dict(os.environ, environment | ({} if leg is None else {container.LEG: leg}), clear=True):
                loader = unittest.TestLoader()
                suite = loader.loadTestsFromName('tests.test_blender_helper_container')
            return sorted(test.id().rpartition('.')[2] for test in container.tests_in(suite)), loader.errors

        source = (ROOT / 'tests/test_blender_helper_container.py').read_text(encoding='utf-8')
        written = sorted(re.findall(r'^    def (test_\w+)\(', source, re.M))
        self.assertEqual(loaded(None), (written, []))
        (first, errors), (second, more_errors) = loaded('1'), loaded('2')
        self.assertEqual((sorted(first + second), errors + more_errors), (written, []))
        self.assertEqual(set(first), container.FIRST_LEG)
        self.assertTrue(second)
        for leg in ('', '0', '3', '01', ' 1', '1/2', 'one'):
            with self.subTest(unknown=leg):
                names, errors = loaded(leg)
                self.assertFalse(set(names) & set(written))
                self.assertIn('must be 1 or 2', errors[0])
        with self.subTest('a named test that is gone'), \
                unittest.mock.patch.object(container, 'FIRST_LEG', container.FIRST_LEG | {'test_gone'}):
            for leg in (None, '1', '2'):
                self.assertIn('test_gone', loaded(leg)[1][0])

    def test_no_validate_app_job_or_step_keeps_running_when_cancelled(self):
        """A new push cancels the older run: no Validate app job or step may use always()."""
        _, jobs = split_workflow(self.workflow)
        for name in WORK_JOBS:
            conditions = re.findall(r'^\s+if: (.+)$', jobs[name], re.M)
            with self.subTest(job=name):
                self.assertTrue(conditions)
                self.assertFalse([c for c in conditions if ALWAYS.search(c)])
                self.assertTrue(all(c.startswith('${{ !cancelled()') for c in conditions), conditions)
                self.assertEqual(re.findall(r'^    if: (.+)$', job_parts(jobs[name])[0], re.M), [JOB_CONDITION])
        # A waiting check only waits: its job always runs, and none of its steps does.
        for name in WAITERS:
            header, blocks = job_parts(jobs[name])
            with self.subTest(job=name):
                self.assertEqual(re.findall(r'^    if: (.+)$', header, re.M), [WAITER_CONDITION])
                self.assertFalse([block for block in blocks.values() if ALWAYS.search(block)])
        # The artifact upload step is outside the coverage table, so this rule alone stops it,
        # even with the pinned copy refreshed to match.
        changed = self.workflow.replace('        if: ${{ !cancelled() }}\n', '        if: ${{ always() }}\n')
        self.assertNotEqual(changed, self.workflow)
        header, changed_jobs = split_workflow(changed)
        pinned = header + '\njobs:\n' + '\n'.join(changed_jobs[name] for name in FAMILY)
        with self.assertRaisesRegex(ValueError, r'always\(\) keeps validate-python running'):
            validate_commands(self.document, changed, self.package, pinned=pinned)

    def test_waiting_checks_cannot_be_skipped_into_a_pass(self):
        self.assertEqual(check_wait_command(self.job(CLICK_BUDGET), CLICK_BUDGET), CLICK_BUDGET_NEEDS)
        self.assertEqual(check_wait_command(self.job(GATE_JOB), GATE_JOB)[-len(WORK_JOBS):], list(WORK_JOBS))
        header = f'    if: {WAITER_CONDITION}\n'
        for name in WAITERS:
            command = f'run: node repo/scripts/run-tests.cjs --verify-jobs {name}\n'
            other = CLICK_BUDGET if name == GATE_JOB else GATE_JOB
            for old, new in ((header, ''),
                             (header, '    if: ${{ !cancelled() }}\n'),
                             (header, '    if: always()\n'),
                             (header, "    if: ${{ always() && github.event_name == 'push' }}\n"),
                             (header, "    if: needs.secret-scan.result == 'success'\n"),
                             ('          TEST_LEGS: ${{ toJSON(needs) }}\n', ''),
                             ('          TEST_LEGS: ${{ toJSON(needs) }}\n', '          TEST_LEGS: "{}"\n'),
                             (command, command.replace('\n', ' || true\n')),
                             (command, command.replace(name, other)),
                             ('        ' + command, '        continue-on-error: true\n        ' + command),
                             ('        ' + command, '        if: false\n        ' + command),
                             ('      - name: Require every job this check waits for to pass\n',
                              '      - name: Report the jobs this check waits for\n')):
                with self.subTest(job=name, change=new.strip()):
                    self.assertRejected(self.with_job(name, old, new))
        # The click budget check only waits, for its test job too; the test runs unsuppressed.
        for name, old, new in (
                (CLICK_BUDGET, '      - quote-basis-click-budget-test\n', ''),
                (CLICK_BUDGET, '        run: node repo/scripts/run-tests.cjs --verify-jobs quote-basis-click-budget\n',
                 '        run: node repo/scripts/run-tests.cjs --verify-jobs quote-basis-click-budget\n\n'
                 '      - name: Run Quote Basis click budget\n        run: npm run playwright:click-budget\n'),
                (CLICK_BUDGET_TEST, '    timeout-minutes: 20\n', '    if: ${{ !cancelled() }}\n    timeout-minutes: 20\n'),
                (CLICK_BUDGET_TEST, '    timeout-minutes: 20\n', '    if: ${{ always() }}\n    timeout-minutes: 20\n'),
                (CLICK_BUDGET_TEST, '    timeout-minutes: 20\n', '    continue-on-error: true\n    timeout-minutes: 20\n'),
                (CLICK_BUDGET_TEST, 'run: npm run playwright:click-budget\n', 'run: npm run playwright:click-budget || true\n'),
                (CLICK_BUDGET_TEST, 'run: npm run playwright:click-budget\n', 'run: node --version\n'),
                (CLICK_BUDGET_TEST, '      - name: Run Quote Basis click budget\n',
                 '      - name: Run Quote Basis click budget\n        if: ${{ always() }}\n')):
            with self.subTest(job=name, change=new.strip()[:80]):
                self.assertRejected(self.with_job(name, old, new))

    def test_a_suite_that_is_not_split_cannot_be_declared_for_every_quote_flow_leg(self):
        document = self.document.replace('| prerequisites, leg 1 only |', '| prerequisites |')
        self.assertNotEqual(document, self.document)
        changed = self.workflow.replace(f'if: {FIRST_LEG}', f'if: {PREREQUISITES}')
        self.assertNotEqual(changed, self.workflow)
        header, jobs = split_workflow(changed)
        pinned = header + '\njobs:\n' + '\n'.join(jobs[name] for name in FAMILY)
        with self.assertRaisesRegex(ValueError, 'leg 1 of the quote flow job only'):
            validate_commands(document, changed, self.package, pinned=pinned)

    def flow(self, *args, script=FLOW_SCRIPT):
        """Run a split job's script as CI does, but with no test database: a run that would start a scenario stops at once."""
        env = {key: value for key, value in os.environ.items() if key != 'SQAG_TEST_POSTGRES_HOST'}
        return subprocess.run(['node', str(script), *args], cwd=ROOT, env={**env, 'CI': 'true'},
                              capture_output=True, text=True, timeout=60)

    def listed(self, *args, script=FLOW_SCRIPT):
        result = self.flow('--list', *args, script=script)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        return json.loads(result.stdout)

    def test_quote_flow_legs_run_every_scenario_once_within_the_job_budget(self):
        source = FLOW_SCRIPT.read_text(encoding='utf-8')
        names = re.findall(r'^  "([\w-]+)": \{$', source.split('\nconst scenarios = {\n')[1].split('\n};\n')[0], re.M)
        self.assertEqual(sorted(self.listed()['scenarios']), sorted(names))
        count = matrix_legs(self.job('validate-flows'), 'quote flow browser tests')
        legs = [self.listed('--shard', str(leg), '--of', str(count)) for leg in range(1, count + 1)]
        check_scenario_legs(names, [leg['scenarios'] for leg in legs])
        for broken in ([names[1:]], [names, names[:1]], [names, []], [names[:-1], ['unknown']]):
            with self.subTest(legs=broken), self.assertRaises(ValueError):
                check_scenario_legs(names, broken)
        # Leg 1 also runs the suites that are not split: each is counted by name with its measured seconds, once.
        others = legs[0]['otherSuites']
        declared = [row[2] for row in table(self.document, 'ci', ('Job', 'Step', 'Command', 'Scope', 'Condition'), key=2)
                    if row[4] == 'prerequisites, leg 1 only']
        self.assertEqual(sorted(f'npm run {name}' for name in others), sorted(declared))
        self.assertTrue(all(seconds > 0 for seconds in others.values()), others)
        self.assertFalse([leg for leg in legs[1:] if 'otherSuites' in leg])
        whole = self.listed('--shard', '1', '--of', '1')
        self.assertEqual(sum(leg['seconds'] for leg in legs), whole['seconds'])
        scenario_seconds = re.findall(r'^    seconds: (\d+),', source, re.M)
        self.assertEqual(len(scenario_seconds), len(names))
        self.assertEqual(whole['seconds'], sum(map(int, scenario_seconds)) + sum(others.values()))
        budget = json.loads((ROOT / '.github/ci-checkup.json').read_text(encoding='utf-8'))['budgets']['unsharded_test_job_seconds']
        for leg in legs:
            self.assertLessEqual(leg['seconds'] + SETUP_SECONDS, budget,
                                 'A quote flow leg nears its time budget: add a leg or make a scenario faster')

    def test_rehearsal_legs_run_every_walk_and_file_once_within_the_job_budget(self):
        """As one job it took 557 to 622 s against its 600 s budget (18 green runs of 24 Dec 2026)."""
        count = matrix_legs(self.job('validate-rehearsal'), 'rehearsal check')
        whole = self.listed(script=REHEARSAL_SCRIPT)
        legs = [self.listed('--shard', str(leg), '--of', str(count), script=REHEARSAL_SCRIPT) for leg in range(1, count + 1)]
        check_scenario_legs(whole['walks'] + whole['files'], [leg['walks'] + leg['files'] for leg in legs])
        # A test file nobody lists would silently never run.
        found = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / 'tests').rglob('test_*.mjs'))
        self.assertEqual(sorted([whole['walk_file'], *whole['files']]), found)
        budget = json.loads((ROOT / '.github/ci-checkup.json').read_text(encoding='utf-8'))['budgets']['unsharded_test_job_seconds']
        for leg in legs:
            with self.subTest(leg=leg):
                self.assertGreater(leg['seconds'], 0)
                self.assertLessEqual(leg['seconds'] + SETUP_SECONDS, budget,
                                     'A rehearsal check leg nears its time budget: move a walk, add a leg or make a walk faster')

    def test_rehearsal_check_refuses_a_selection_it_does_not_know(self):
        for args in (('--shrad', '1'), ('database',), ('--shard', '1'), ('--of', '2'), ('--shard', '0', '--of', '2'),
                     ('--shard', '3', '--of', '2'), ('--shard', '1', '--of', '3'), ('--shard', '1', '--of', '1')):
            with self.subTest(args=args):
                self.assertNotEqual(self.flow('--list', *args, script=REHEARSAL_SCRIPT).returncode, 0)
        module = json.dumps((ROOT / 'scripts/lib/rehearsal-legs.mjs').as_uri())
        for chosen, expected in (('undefined', '["file","database","view-only"]'), ('"database"', '["database"]'),
                                 ('"file,view-only"', '["file","view-only"]'), ('""', None), ('"databse"', None), ('"file,"', None)):
            code = f'import {{ chosenWalks }} from {module}; console.log(JSON.stringify(chosenWalks({chosen})));'
            result = subprocess.run(['node', '--input-type=module', '-e', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
            with self.subTest(chosen=chosen):
                self.assertEqual(result.stdout.strip() if result.returncode == 0 else None, expected, result.stderr)
        # The test file itself must fail on a wrong name: node passes a file whose describe throws.
        walk_file = self.listed(script=REHEARSAL_SCRIPT)['walk_file']
        result = subprocess.run(['node', '--test', walk_file], cwd=ROOT, env={**os.environ, 'SQAG_REHEARSAL_WALKS': 'databse'},
                                capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('names no such walk', result.stdout + result.stderr)

    def test_quote_flow_script_refuses_a_selection_it_does_not_know(self):
        for args in (('--shrad', '1'), ('full-flow',), ('--only',), ('--only', 'no-such-scenario'), ('--shard', '1'), ('--of', '2'),
                     ('--shard', '0', '--of', '2'), ('--shard', '3', '--of', '2'), ('--shard', '1', '--of', '99'),
                     ('--shard', '1', '--of', '2', '--only', 'full-flow')):
            with self.subTest(args=args):
                result = self.flow('--list', *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn('SQAG_TEST_POSTGRES_HOST', result.stderr)

    def test_quote_flow_legs_are_evened_out_by_whole_scenarios(self):
        """Longest first alone gives 7 and 5 s where 6 and 6 is possible: a leg then passes its limit with room in the other."""
        module = json.dumps((ROOT / 'scripts/lib/scenario-legs.mjs').as_uri())
        for seconds, of, first, expected in (({'a': 3, 'b': 3, 'c': 2, 'd': 2, 'e': 2}, 2, 0, [6, 6]), ({'a': 5, 'b': 1}, 2, 0, [5, 1]),
                                             ({'a': 3, 'b': 3, 'c': 2, 'd': 2}, 2, 2, [6, 6]), ({'a': 4, 'b': 4, 'c': 4}, 3, 1, [5, 4, 4])):
            code = f'import {{ planLegs }} from {module}; console.log(JSON.stringify(planLegs({json.dumps(seconds)}, {of}, {first})));'
            result = subprocess.run(['node', '--input-type=module', '-e', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            legs = json.loads(result.stdout)
            with self.subTest(seconds=seconds, of=of, first=first):
                self.assertEqual([leg['seconds'] for leg in legs], expected)
                self.assertEqual(sorted(name for leg in legs for name in leg['scenarios']), sorted(seconds))
                self.assertEqual([sum(seconds[name] for name in leg['scenarios']) for leg in legs], [expected[0] - first, *expected[1:]])

    def test_a_scenario_without_its_measured_seconds_is_refused(self):
        module = json.dumps((ROOT / 'scripts/lib/scenario-legs.mjs').as_uri())
        for seconds, accepted in (('{ a: 3, b: 2, c: 1 }', True), ('{ a: 3, b: undefined, c: 1 }', False),
                                  ('{ a: 3, b: 0, c: 1 }', False), ('{ a: 3, b: "2", c: 1 }', False)):
            code = f'import {{ planLegs }} from {module}; planLegs({seconds}, 2);'
            result = subprocess.run(['node', '--input-type=module', '-e', code], cwd=ROOT, capture_output=True, text=True, timeout=60)
            with self.subTest(seconds=seconds):
                self.assertEqual(result.returncode == 0, accepted, result.stderr)
                self.assertTrue(accepted or 'b needs its measured seconds' in result.stderr, result.stderr)

    def wait(self, legs, job_set=CLICK_BUDGET):
        """Run the declared wait command as the step does; legs is the TEST_LEGS text or None."""
        env = {key: value for key, value in os.environ.items() if key != 'TEST_LEGS'}
        if legs is not None:
            env['TEST_LEGS'] = legs
        args = ['node', str(WAIT_COMMAND)] + (['--verify-jobs', job_set] if job_set else [])
        return subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True, timeout=60).returncode

    def test_wait_command_fails_unless_every_job_a_check_waits_for_succeeded(self):
        for name in WAITERS:
            needs = check_wait_command(self.job(name), name)
            passed = {job: {'result': 'success', 'outputs': {}} for job in needs}
            with self.subTest(job=name):
                self.assertEqual(self.wait(json.dumps(passed), name), 0)
                # An extra job that passed is fine; one that did not is not.
                self.assertEqual(self.wait(json.dumps({**passed, 'extra': {'result': 'success', 'outputs': {}}}), name), 0)
                self.assertEqual(self.wait(json.dumps({**passed, 'extra': {'result': 'failure', 'outputs': {}}}), name), 1)
            for job in needs:
                for result in ('failure', 'cancelled', 'skipped'):
                    with self.subTest(job=name, need=job, result=result):
                        self.assertEqual(self.wait(json.dumps({**passed, job: {'result': result, 'outputs': {}}}), name), 1)
                # A job dropped from needs is missing from TEST_LEGS, and the set still names it.
                with self.subTest(job=name, need=job, result='missing'):
                    self.assertEqual(self.wait(json.dumps({k: v for k, v in passed.items() if k != job}), name), 1)

    def test_each_wait_command_set_equals_its_jobs_needs(self):
        script = f'process.stdout.write(JSON.stringify(require({json.dumps(str(WAIT_COMMAND))}).JOB_SETS))'
        result = subprocess.run(['node', '-e', script], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        sets = json.loads(result.stdout)
        self.assertEqual(sorted(sets), sorted(WAITERS))
        for name in WAITERS:
            with self.subTest(job=name):
                self.assertEqual(sets[name], needs_of(job_parts(self.job(name))[0]))

    def test_wait_command_refuses_unreadable_input_and_unknown_sets(self):
        passed = json.dumps({'secret-scan': {'result': 'success', 'outputs': {}}})
        for legs, job_set in ((None, CLICK_BUDGET), ('', CLICK_BUDGET), ('not json', CLICK_BUDGET),
                              ('[]', CLICK_BUDGET), ('null', CLICK_BUDGET), ('{"secret-scan": {}}', CLICK_BUDGET),
                              ('{"secret-scan": "success"}', CLICK_BUDGET), (passed, 'other-set'), (passed, '')):
            with self.subTest(legs=legs, job_set=job_set):
                self.assertEqual(self.wait(legs, job_set), 2)

    def test_work_jobs_keep_one_environment_service_and_setup(self):
        changes = (
            ('validate-python', '      SQAG_TEST_POSTGRES_HOST: 127.0.0.1\n', ''),
            ('validate-rehearsal', DATABASE_STEP, DATABASE_STEP.replace('start_ci_postgres.py', 'assert_postgres17.py')),
            ('validate-python', '    timeout-minutes: 25\n', '    timeout-minutes: 360\n'),
            ('validate-python', '    timeout-minutes: 25\n', ''),
            ('validate-checks', 'libreoffice-calc', 'libreoffice-writer'),
            ('validate-flows', "-${{ hashFiles('package-lock.json') }}", ''),
            ('validate-rehearsal', '        run: python scripts/assert_postgres17.py\n', '        run: python --version\n'),
        )
        for name, old, new in changes:
            with self.subTest(job=name, change=old.strip()):
                self.assertRejected(self.with_job(name, old, new))

    def test_valid_multiline_job_overrides_reject_at_header_guard(self):
        for name in WORK_JOBS:
            for override in ('    defaults:\n      run:\n        shell: bash\n',
                             '    continue-on-error: true\n',
                             '    env:\n      SQAG_VALIDATION_SCOPE: narrowed\n'):
                with self.subTest(job=name, override=override):
                    self.assertRejected(self.with_job(name, '    steps:\n', override + '    steps:\n'))

    def test_keys_outside_a_line_reader_are_rejected(self):
        cases = (
            self.workflow + '  "validate":\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo\n',
            self.workflow + '  validate:\n    runs-on: ubuntu-latest\n    steps:\n      - name: x\n        run: echo\n',
            self.workflow.replace('\njobs:\n', '\nenv:\n  SQAG_VALIDATION_SCOPE: narrowed\n\njobs:\n'),
            self.workflow.replace('      - name: Run app smoke test\n', '#      - name: Run app smoke test\n'),
        )
        for changed in cases:
            with self.subTest(change=changed[-80:]):
                self.assertNotEqual(changed, self.workflow)
                self.assertRejected(changed)

    def test_action_pins_may_move_to_a_new_full_sha_of_the_same_action_only(self):
        pins = re.findall(r'(uses: ([\w.-]+/[\w./-]+)@([0-9a-f]{40}) # (v[\d.]+))', self.workflow)
        family = '\n'.join(split_workflow(self.workflow)[1][name] for name in FAMILY)
        self.assertTrue(any(pin[0] in family for pin in pins))
        for line, action, sha, version in {pin for pin in pins if pin[0] in family}:
            with self.subTest(action=action):
                moved = self.workflow.replace(line, f'uses: {action}@{"f" * 40} # v99.1.0')
                validate_commands(self.document, moved, self.package)
                self.assertRejected(self.workflow.replace(line, f'uses: {action}@v99'))
                self.assertRejected(self.workflow.replace(line, f'uses: someone-else/fork@{sha} # {version}'))

    def test_missing_ci_step_is_detected(self):
        changed = re.sub(r'      - name: Run minimum internal alpha browser smoke\n.*?(?=\n      - name: |\n\n  \w)', '',
                         self.workflow, flags=re.S)
        self.assertNotEqual(changed, self.workflow)
        self.assertRejected(changed)

    def test_undocumented_and_retargeted_browser_scripts_are_detected(self):
        for key, definition in (('playwright:new', 'node scripts/new.mjs'),
                                ('playwright:smoke', 'node scripts/playwright-smoke.mjs --pricing-startup')):
            package = json.loads(json.dumps(self.package))
            package['scripts'][key] = definition
            with self.subTest(script=key):
                self.assertRejected(package=package)

    def test_missing_full_lifecycle_row_or_omission_reason_is_detected(self):
        changes = (
            re.sub(r'^\| app-full .*\n', '', self.document, flags=re.M),
            re.sub(r'^(\| alpha-full .*\|) [^|]+ \|$', r'\1 \|', self.document, flags=re.M),
            re.sub(r'^\| validate-python \| Run Python tests .*\n', '', self.document, flags=re.M),
            self.document.replace('| validate-checks | Run app smoke test |', '| validate-rehearsal | Run app smoke test |'),
        )
        for changed in changes:
            self.assertNotEqual(changed, self.document)
            self.assertRejected(document=changed)

    def test_scope_skip_addition_reason_change_and_unexplained_scope_are_detected(self):
        original = (
            'class ExampleTest:\n'
            "    @unittest.skipIf(os.environ.get('SQAG_VALIDATION_SCOPE') == 'narrowed', 'Reviewed reason')\n"
            '    def test_example(self): pass\n'
        )
        expected = [('tests/example.py::ExampleTest.test_example',
                     "os.environ.get('SQAG_VALIDATION_SCOPE') == 'narrowed'", 'Reviewed reason')]
        self.assertEqual(scope_skips({'tests/example.py': original}), expected)
        changed = original.replace('Reviewed reason', 'Unreviewed omission')
        self.assertNotEqual(scope_skips({'tests/example.py': changed}), expected)
        doubled = {'tests/example.py': original, 'tests/extra.py': original}
        self.assertEqual(len(scope_skips(doubled)), len(expected) + 1)
        with self.assertRaises(ValueError):
            scope_skips({'tests/extra.py': "scope = os.environ.get('SQAG_VALIDATION_SCOPE')\n"})


if __name__ == '__main__':
    unittest.main()
