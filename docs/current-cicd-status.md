# Current CI/CD Status

Last updated: 2026-12-30

Last CI check-up: 2026-12-13 (`secure-ci-cd` `ci-checkup.cjs`; see CI Check-up)

Sources of truth: `.github/workflows/ci.yml`, `.github/workflows/plain-text.yml`,
the three personal-data workflows (`personal-data-guard.yml`,
`personal-data-push.yml` and `personal-data-sweep.yml`),
`dependency-auto-merge.yml`, `blender-helper-updates.yml`, and the two Toolkit
Programme Sweep workflows (`toolkit-programme-sweep-gate.yml` and
`toolkit-programme-sweep.yml`).

Every workflow stays in the plain YAML that Toolkit's governance reader
follows: no flow mappings, anchors, aliases, tags or merge keys, and flow
lists only of plain or quoted values on one line. A value the reader cannot
follow leaves Toolkit's branch protection, auto-merge and security rows
unconfirmed. `tests/test_workflow_yaml_subset.py` (run with the Python
tests) fails on flow mappings, anchors, aliases, tags, merge keys, flow
lists that span lines or whose items start with `[`, `{`, `&`, `*` or `!`,
plain values holding `: ` or ending in `:`, characters other than printable
ASCII (a lone carriage return included; one leading byte order mark is
allowed), double-quoted values with a backslash, single-quoted values with a
doubled quote, quoted values left open on their line, repeated keys, and
keys given a block scalar where the reader reads the value (such as a job
`name`). It is stricter than the reader on `{}`: the reader follows
`permissions: {}`, the test does not allow it. It is looser elsewhere, so a
value it passes can still be one the reader refuses: it does not apply the
quote rules to the items of a flow list (it passes `["a\\b"]`, `['it''s']`
and `["open]`), and it passes `[a: b]`, `[?x]` and a block scalar as a list
item (`- |` under `needs`).

The cloud programme sweep runs on pushes to `main`, by dispatch, and once a
night on its own schedule (cron `23 19 * * *` UTC, 03:23 SGT) as the drift
audit, a full pass (`refresh --full`) that rereads every task. The hourly
gate also starts it on `main` after eligible repository activity or CI.
When no sweep is running, most activity waits an hour after the latest sweep
run. Closing an issue can start a sweep immediately unless one is already queued
or the GitHub App rate limit still applies.
The hourly check measures activity from the last run that did work, so a later run that
finished green while waiting for the sweep lease cannot hide pending changes.
A pause at the GitHub App rate limit still holds retries until the limit resets.
The gate can read check annotations with the built-in token. Hourly and
manual gate runs flag three consecutive held sweeps, sweeps skipped for the
same reason, or hourly gates skipped because governance is off.
The sweep checks the selected ref and programme binding before minting
separate GitHub App tokens for the quote repository and its private evidence
store. Both use the existing App variable and secret. An off-main run or
invalid binding leaves both token steps skipped.

The sweep reads large state documents by Git blob ID when GitHub truncates
them in the bulk response, within the sweep's request budget. After writing
nested state, it verifies the saved blob IDs against the bytes it wrote.
After taking its lease, the cloud sweep checks the private evidence store for
queued controller orders before refreshing the board. Orders must name the
current programme parent, holder and holder epoch, specify allowed operations,
and still be within their expiry time. A rehearsal makes no programme writes.
The worker checks expiry before starting each operation. If the deadline
passes during an operation, the worker keeps that operation and its receipt,
stops before the next operation and files the order as stopped. Retries skip
operations already recorded as complete. The worker removes a pending file
only after it saves and reads back the result. If removal is interrupted, a
later pass preserves the verified result for that queued file and retries
only removal, even after expiry. The workflow summary reports counts.
Order details and receipts stay in the private store.

Footer cleanup requires both App tokens and the refresh signal from the same
commit. The worker withholds the signal when it waits for the lease, hits the
App rate limit, cannot verify state read-back, encounters a hold with no saved
state, or finds a board rendered by a newer Toolkit. A clean run with no
changes or a partial run with a verified save can still emit the signal.

The programme board lists unblocked assigned or active work first in
Waiting on and In progress. If an owner test is still owed on an earlier
pull request, the board lists it after that gate.

Both managed workflows check out Toolkit `main` unless the `TOOLKIT_REF`
repository variable names another ref. When an unfinished task
records no pull request or branch and exactly one open pull request from a
branch of this repository claims it, the sweep records that pull request, its
branch and head, and moves the task from planned to active. Several claimants,
a fork, bot or generated branch, or a finished task stay report-only as
`PR_UNTRACKED`. For an unfinished task,
the sweep can follow a single newer open pull request that explicitly claims
the task after its tracked pull request is closed or merged. If the tracked
pull request closed unmerged and there is no eligible open replacement, the
sweep can follow the newest eligible merged one. Ambiguous open claims leave
the tracked pull request in place. Finished tasks can replace a closed unmerged
pull request only with a newer merged claimant. Retired tasks keep their
tracked pull request.

After an approved merge, verify the first eligible App-backed sweep on
`main` using the [programme sweep checks](testing-plan.md#programme-sweep-and-gate).
Read back an actual graph advance from the saved state and match its revision and
hash to the published board. To verify replacement, record an eligible claimant
at the time of the sweep and confirm the saved child follows it. Verify the
installed worker with a run at the Toolkit revision under check. A queued or held
run stays pending until the save and redraw are verified.

Python discovery includes `tests.test_quote_api_auth` and
`tests.test_quote_api_tenancy` for the disabled admission boundary.
`tests.test_quote_api_hardening` adds normalised v1 log canaries, registry ID
and failure-code guards, duplicate staff cookies, a fixed verifier vector,
disabled Platform launch mode, role allow-list and missing Origin/Referer checks.
These run through existing discovery with synthetic data and loopback HTTP.
The switches
`SQAG_QUOTE_API_SERVICE_ENABLED` and
`SQAG_QUOTE_API_STAFF_TRANSPORT_ENABLED` default off; only exact `true` enables
their independent admission paths. No CI settings or secrets enable them. Tests
use synthetic data, a recording AI gateway and loopback HTTP only. Startup composes the
registry and quote service only with the service switch on
(`tests.test_quote_api_composition`); valid admission returns 503, never accepted work. No job, trigger, required check, secret requirement
or deployment behaviour changes. Migration 012 is source only: two registry tables,
column-only runtime grants and a bounded lookup routine. Full Python discovery
includes its synthetic SQLite controls; the existing disposable PostgreSQL 17
job includes migration, ACL and two-worker/CAS integration controls. Real PG
tests skip on an offline host and must run without required skips in CI. No
startup apply, seeded key, default tenant, live apply or flag enablement is supplied. Independent security review and installed-host
qualification are still required before later enablement.

The disposable PostgreSQL 17 privilege-contract suite also qualifies current
startup, uncached health and request checks with only migrations 001-011 applied,
then repeats after explicit 012 application and with the old forensic inventory.
Dedicated admission-function body, dependency and EXECUTE drift must fail.
No additional job, service, secret or startup migration is introduced.

Full Python discovery includes `tests.test_libreoffice_workbook_values`: actual
LibreOffice recalculates a disposable cache-cleared workbook, then each priced
and total amount, and each Included row's Included text, is checked in its own row. A missing converter fails in
CI and explicitly skips locally. Native conversion and browser receipts still
require an equipped host; no workflow, trigger, required check, secret requirement
or deployment behaviour changes accompany this test.

## Active Workflow

- Workflow name: `CI`
- Triggers: pull requests and pushes to `main` only, so each commit gets one run
  of its required check (`Quote Basis click budget`). There is no manual start:
  a manual run could give a pull request's commit a second run whose result hides
  the first. To rerun CI, use "Re-run jobs" on the pull request's own run.
- Permissions: read-only repository contents
- Every checkout binds to the pull request's exact `pull_request.head.sha`, or
  to `github.sha` for pushes to `main`; hosted results therefore identify the
  tested source head instead of relying on a synthetic pull-request merge ref.
- Every action is pinned to the full commit SHA of its release, with the version
  in a comment; Dependabot's GitHub Actions updates move both together.
- No deployment job is configured
- This remediation adds no deployment job
- No production environment mutation is performed by CI
- CI does not require OpenAI, DeepSeek, Gemini, internal password login, deployment, or production secrets

## Plain-Text Check

- Workflow: `.github/workflows/plain-text.yml`; runs on pull requests and pushes to `main` only, so each commit gets one run of this required check.
- Uses read-only repository contents, pinned checkout and Node actions, no persisted checkout credentials, and a ten-minute timeout.
- Checks the exact pull-request head or pushed commit with Node 22 and no additional dependencies or secrets.
- Runs `.github/scripts/plain-text-check.cjs` using `.github/plain-text.json` with the default reference rules and no custom banned terms.
- Existing documentation references are recorded once in `.github/plain-text-baseline.json`; new references fail and the baseline can only shrink.
- Rewrite failures in plain English, then run `node .github/scripts/plain-text-check.cjs`; use `--prune-baseline` after removing old references.
- The existing application workflow and its security gates are unchanged. No deployment job is added. Its `plain-text` check is required by the rulesets (see Required Checks).

## Personal Data Checks

All three run `.github/scripts/personal-data-guard.cjs` (a Toolkit copy) with Node 22, pinned checkout and Node actions, full history, no persisted checkout credentials and a read-only token. They look for an email address, a phone number or a WhatsApp number link, and their output names the place and the kind only, never the value.

- `Personal data guard` (`.github/workflows/personal-data-guard.yml`, job `personal-data`): runs on pull requests (opened, edited, reopened, synchronize) and on pushes to `main`. Checks every commit's file content, file names, commit and tag messages and branch name, and the pull request title and body (also for real home-folder paths and AI attribution); editing the title or body runs it again. A newer run for the same pull request cancels the older one. Fifteen-minute timeout. Required by the rulesets.
- `Personal data push scan` (`.github/workflows/personal-data-push.yml`, job `personal-data-push`): runs on pushes to every branch except `main` and on every tag, checking only the commits the push added. An early warning under its own job name, so it never counts as the required `personal-data` check. Fifteen-minute timeout. Not required.
- `Personal data sweep` (`.github/workflows/personal-data-sweep.yml`, job `sweep`): started by hand only (`workflow_dispatch`). A report-only look at every tracked file, commit message, pull request title and body, and issue, pull request and review comment; its token reads contents, issues and pull requests and it changes or posts nothing. Sixty-minute timeout. Not required.

## Dependency Auto-Merge

- Workflow: `.github/workflows/dependency-auto-merge.yml` (a Toolkit copy; change the Toolkit template, not this file).
- Current setting (since 2026-12-04): `.github/toolkit-programme.json` sets `dependency_updates` to `{"auto_merge": "patch-minor", "github_actions": "owner"}` with no held packages, and the repository allows auto-merge. So pip and npm patch and minor updates merge on their own once the required checks pass (the botocore update on 2026-12-07 and the grouped pip update on 2026-12-13 merged this way). GitHub Actions updates wait for the owner, and so do Docker updates: both images are pinned by digest, so the update carries no version number and the workflow cannot tell that it is a patch or minor one.
- Triggers: pull requests (opened, reopened, synchronize, edited). Both jobs run only on pull requests Dependabot opened, and never check out the pull request's code; they use only the built-in token, with contents and pull-request write rights for these jobs alone.
- `Dependency auto-merge`: when Dependabot itself pushed, turns on GitHub auto-merge (merge commit, pinned to the head it checked) for a patch or minor update only when the pull request targets the default branch, the programme binding there sets `dependency_updates.auto_merge` to `patch-minor`, an active ruleset requires a status check, every commit is Dependabot's and signed, and the package is not held. Otherwise it leaves one comment naming why and keeps the pull request for the owner. Major updates, minor updates from a 0.x version, any update from a 0.0.x version, updates whose maintainers changed and GitHub Actions updates (unless the binding sets `github_actions` to `auto-merge`) always wait for the owner; a patch update from a 0.x version (for example 0.4.1 to 0.4.2) can auto-merge. GitHub then merges only after every required check passes. Five-minute timeout.
- `Dependency auto-merge off after a change by someone else`: when anyone but Dependabot pushes to or re-runs the pull request, or its base branch changes, turns auto-merge off again, confirms it is off (or fails) and comments once. Five-minute timeout.
- Not a required check.

## Blender Helper Updates

- Workflow: `.github/workflows/blender-helper-updates.yml`, job `check` (`Blender helper updates`); script `scripts/check_blender_helper_updates.py` (standard library only), tests `tests/test_check_blender_helper_updates.py` (run with the Python tests).
- Triggers: once a week (cron `17 1 * * 1`, Mondays 01:17 UTC, 09:17 SGT) and by hand (`workflow_dispatch`; tick `report_only` to print the result without touching the tracking issue, for example to try a change from its branch). Never on pull requests, so it runs no pull request code.
- What it does: reads `blender_helper/dist.lock`, then Blender's release tags for the pinned series on projects.blender.org (Blender's own source host) and extensions.blender.org's add-on list for the pinned Blender on linux-x64. When there is a newer Blender patch in that series, a newer `.3ds` add-on, the add-on on the extensions site's block list (the site then leaves it out of the add-on list), or a pinned version no longer listed (pulled), it opens one tracking issue ("Blender helper: pinned Blender or .3ds add-on needs attention"), or updates the open one and comments on it when its text changed, so watchers are notified. Up to date: it writes nothing. A newer Blender series is not reported; moving series is a planned change.
- Why release tags: download.blender.org answers some of GitHub's runners with a browser check (HTTP 403 on every path; 4 of 20 and 5 of 20 runners in two samples on 15 Dec 2026), while projects.blender.org and extensions.blender.org answered every one. Two limits come with reading tags only. A release that Blender builds but never tags is not noticed: the check says "Up to date." It is rare: 1 of the 147 Linux builds from 2.90 to 5.3 has no tag, Blender 3.3.15 (16 Jan 2024), so a check pinned to 3.3.14 would have stayed quiet until 3.3.16 was tagged on 20 Feb 2024. And a build pulled from download.blender.org whose tag stays is not noticed.
- Failure: a listing or the lock it cannot read, or a failed issue step, fails the run (exit 2) with a one-line reason that names the HTTP status when the host refused; only those two hosts are read, over https, with redirects refused and answers capped at 8 MiB; it is never reported as up to date. A failed scheduled run is shown in the Actions tab and GitHub's usual failed-workflow notice.
- Permissions: nothing at workflow level (written as `permissions:` with `contents: none`, which leaves every permission at none; `{}` is outside the YAML Toolkit reads); the one job gets read-only contents and issue write, nothing else. Pinned checkout and Python actions, no persisted checkout credentials, the built-in token only (`GH_TOKEN` for the GitHub CLI), ten-minute timeout, one run at a time.
- Not a required check. The update itself follows `docs/blender-helper.md` (Pinned outside files).

## Active Jobs

- `Secret scan`: checks the repository with Gitleaks before validation work proceeds.
- `Dependency audit`: installs Node dependencies with `npm ci` and runs `npm audit --audit-level=high`.
- `Quotation API spec` (added 27 Nov 2026 for the Quotation API): Python only, no
  packages installed, waits for no other job. Runs
  `python scripts/build_api_spec.py --check` (fails when the committed
  `docs/quotation-api-v1.openapi.json` differs from the one generated from the
  feature catalogue and its code owners), `python scripts/check_api_compat.py`
  (fails on a change that breaks callers of `docs/api/quotation-api-v1-baseline.json`)
  and the `tests/api_spec/` tests. Validate app does not discover `tests/api_spec/`
  (no `__init__.py`); `tests.test_api_catalogue`, which it does run, fails if this
  job stops running any of them. `Validate app` waits for it, so a failure stops a merge.
- `Blender helper (1/2)` and `Blender helper (2/2)` (job `blender-helper`, added 2 Dec 2026 for the
  3D-file helper, `docs/blender-helper.md`; two legs since 30 Dec 2026, as one took up to 548 s of the
  600 s it should stay within and new Blender tests were due): on
  `ubuntu-24.04`, waits for no other job, 45-minute timeout, no secrets.
  The legs run one after the other (`max-parallel: 1`), also when the first fails, so the job
  holds one runner at a time as it did before the split. Each leg
  restores `.tmp/blender-dist` from the Actions cache (key: the hash of
  `blender_helper/dist.lock`), then `python scripts/fetch_blender_helper_dist.py`
  downloads anything missing and checks every pinned file by SHA-256 (a stale or
  altered cache fails or is replaced). When download.blender.org refuses the
  runner (about 1 in 4 get HTTP 403 on every path), the script asks the mirrors it
  names for the same pinned file; a wrong hash, a file the address says does not
  exist, or every address refusing still fails the job. Builds `blender_helper/Dockerfile` with that
  folder as its `dist` build context; the build checks the hashes again. Runs
  `tests.test_blender_helper_service` in the image's own Python (the Python the
  service runs on; `Validate app` runs the same tests on 3.12) in leg 1 only, then its share of
  `tests.test_blender_helper_container` with `SQAG_BLENDER_HELPER_REQUIRED=1`, so a
  missing image fails instead of skipping. `SQAG_BLENDER_HELPER_LEG` gives the share: leg 1 runs the
  tests named in `FIRST_LEG` in that file, leg 2 all others. `tests/test_ci_coverage_matrix.py` pins the
  job's header and both test steps and proves that every container test is in exactly one leg. The container tests start Docker
  containers and an internal network on the runner only, and need outbound internet
  for one positive-control network probe. Render time and memory of `booth.blend`,
  the one file whose full-size pictures are checked, are written to the
  summary of leg 1; every other format is the same booth with small pictures, read,
  measured, exported and pictured by the same script. `hostile.blend`, whose
  scripts must never run, is also converted exactly as in service. `Validate app` waits for both
  legs, so a failure in either stops a merge. The job needs servers outside
  GitHub: Docker Hub for the base image, Debian's package servers, download.blender.org or its
  mirrors when the cache is empty, and the address of the one network probe. A fault of theirs
  therefore stops a merge too, as one of the servers the work jobs, the click budget test and
  `Dependency audit` need (npm's among them) already did. The way out is to run the failed job
  again ("Re-run failed jobs" on the run), which also runs `Validate app` again. A leg that hangs
  runs until its 45-minute limit and the second leg starts only then, so two hanging legs can hold
  `Validate app` for 90 minutes, and any wait for a runner on top, before it fails. In the green
  runs of 30 Dec 2026 that were read, the second leg always ended before `Validate app` started,
  so it held nothing: 5 min 11 s before in run 52726022336, but only 33 seconds in run 52714731323,
  where it had waited 26 minutes for a runner. On a busy day, or when the Python legs get faster,
  it can end last and hold the check a little.
- `Nixpacks Python-only contract`: runs `python scripts/validate_nixpacks_python_contract.py`
  and `python -m unittest tests.test_nixpacks_python_contract`. It requires
  the locked Python-only provider/archive/start contract and exact
  `[phases.setup].nixPkgs = ["...", "libreoffice", "fontconfig", "carlito",
  "liberation_ttf"]`; missing entries, wrong order, malformed arrays, duplicate,
  misplaced, alternate or Apt-substituted converter/font bindings fail closed.
  `Validate app` waits for it, so a failure stops a merge. Its four work jobs still start when it failed.
- `Release UAT checklist controls`: runs `python scripts/check_uat_checklist_controls.py`
  (Python only, no dependencies, no other job needed first). It reads every
  button, link, input, select, text area, editable area and focusable element in
  `webapp/static/index.html` and in `webapp/static/app.js` (HTML templates,
  `qtNode(...)` calls and `document.createElement(...)`), and fails when one has
  no line naming it by its most specific name in the Controls column of
  `docs/internal-uat.md`, when a line names an id, data attribute or class the
  app no longer has or a name the check cannot read, or when
  `docs/internal-uat-controls-allowlist.json` is out of date. A data attribute
  with a fixed value is named with it, a listing covers only the same name, so
  a new value of a listed attribute fails, and a control with several most
  specific names needs every one listed. A listed data attribute that is no
  control's name fails unless the allow-list gives a reason. Controls it cannot name (made with
  `document.createElement`, with attributes joined from a string variable, named
  only by the form they sit in, or with no id, data attribute or own class) are
  listed there by kind with their exact count and a reason, so a new one fails.
  It does not catch a new control whose names a line already lists for another
  control (a second button with the same fixed value, or the same data attribute
  with a computed value), a listed id, class or link path that names a screen or
  panel and is later taken by a new control, a control that replaces another of
  the same counted kind, or a helper called again with new arguments. Messages and the testing plan are
  not read. `Validate app` waits for it, so a failure stops a merge. Its unit tests
  (`tests.test_uat_checklist_controls`, synthetic pages only) run in
  `Validate app`'s unit step; the repository itself is checked only here.
- Before the readiness check, `Validate app` provisions the hosted Ubuntu
  runtime with `libreoffice-calc`, `fontconfig`, `fonts-liberation`, and
  `fonts-crosextra-carlito` using the runner's package manager.
- Runner apt sources: the `ubuntu-24.04` runner image ships a
  `packages.microsoft.com` apt source that no CI job installs from. On 14 Dec
  2026 it answered 403 on at least nine CI runs, and `apt-get update` then failed the job
  before any test ran. So each job that installs system packages
  (the four `Validate app` work jobs and the click budget test) first runs `sudo "$(command -v python)"
  scripts/ci_drop_apt_source.py --host packages.microsoft.com`. It deletes each
  file in `/etc/apt/sources.list.d` whose every active entry fetches from that
  host, refuses (deleting nothing) when the host is in `sources.list` or shares
  a file with another host, or when a file it would delete, or any file naming
  the host, holds a line or stanza it cannot read (it reads only `deb`/`deb-src`
  lines with a URI and suite, and deb822 stanzas with URIs, taking `Enabled:` as
  apt does: `0`, `no`, `false`, `without`, `off` or `disable` turn a stanza off,
  and any word apt does not know is refused). It fails if any entry still uses
  the host afterwards. Ubuntu's own sources stay, so a real install failure still
  fails the job. `tests/test_ci_apt_sources.py` runs the
  script on runner-shaped apt folders and fails when any workflow job (every
  `.yml` and `.yaml` file in `.github/workflows`) runs apt-get, `apt`,
  `add-apt-repository` (or `apt-add-repository`),
  `scripts/ci_apt_packages.py` or a Playwright
  system-dependency, Chrome or Edge install without that exact step earlier in
  the job. It reads only `run:` steps: a `uses:` action
  that installs apt packages is invisible to it and needs the drop step before
  it by review (no job uses one today).
- Slow package servers: the LibreOffice step (four `Validate app` work jobs) and the
  Playwright step (those four and the click budget test) install their Ubuntu
  packages with `scripts/ci_apt_packages.py`, which does the first of these that works:
  1. Installs the packages saved by an earlier run, asking no server, when they were
     fetched in the same ISO week on the same runner image for the same package names.
  2. Fetches them: `apt-get update` and the download each run directly under their own
     `timeout` (LibreOffice 50 and 120 seconds, Playwright 30 and 60, and a kill 10
     seconds later). One more try asks the runner's next package server first
     (`archive.ubuntu.com`, after the cloud mirror near the runner) and keeps what was downloaded.
  3. Installs older saved packages, at most 14 days old, with a warning on the run.
     That job then saves nothing, so old packages are never kept as this week's. A later
     step of the same job can still use its own older set.

  With no saved packages, two slow servers fail the LibreOffice step after at most
  380 seconds, and the Playwright step within its 5-minute limit. A failed install
  fails the step at once and is never tried again.
- What is checked, and when: Ubuntu's signature is checked when packages are downloaded.
  apt checks it on the package lists, and each file must match its SHA-256 there. When saved
  packages are installed, the signature is not checked again: each file must match the
  list saved beside it, which shows that it is whole, and apt, given no package server,
  must find the set complete for this machine. This is safe because only runs on main
  can save what other runs read. A missing, damaged, unreadable or
  incomplete set, one for other package names, or one over 14 days old is named in the
  log and fetched afresh. The log gives the date of the packages it installs, so they
  are at most a week behind Ubuntu's own, or 14 days with the warning.
- Where they are saved: `~/.cache/ci-system-packages`, by `actions/cache`, under the job
  kind (`validate` or `click-budget`), the runner image version, the ISO week and the
  hash of `package-lock.json`. GitHub saves only after a job that passed. A pull request reads
  its own caches and main's, never another pull request's, and main reads only its own.
  To drop saved packages, delete the `system-packages-` caches on the repository's
  Actions > Caches page; the next run fetches them again.
- Playwright's package names come from the installed Playwright itself (its
  `install-deps --dry-run`), and `npx playwright install chromium` then downloads the
  browser build that version pins. The browser comes from `cdn.playwright.dev`, which was not the
  slow part in any failed run, so it is not saved.
- Times on 23 Dec 2026 (UTC), over the jobs of two runs. With saved packages: 1 to 3 seconds to restore
  them, 13 to 34 (middle 19) for LibreOffice and 11 to 17 for Playwright with its browser.
  Fetched from a normal server: 24 to 43 and 14 to 22 seconds. When the first server was slow
  in a real job, LibreOffice took 150 seconds: the 120-second limit, then 9 seconds
  from the second server. Before this, the LibreOffice step took about 15 to 45 seconds
  (middle 24). That day twelve runs failed on a slow server, five of them on main: LibreOffice
  after 360 seconds or Playwright at its 5 minutes. The slowest passes were 329 and 285 seconds.
- `tests/test_ci_apt_sources.py` fails when a step asks a package server without a time
  limit around it, and runs both steps' own commands against a stand-in `apt-get` that
  hangs, fails, ignores the stop signal or sends a damaged file.
- Deployed Nixpacks uses the already-pinned Nixpkgs archive and Nix package
  attributes, rather than the Ubuntu Apt names used by CI:

  | Purpose | CI Ubuntu package | Pinned Nix package |
  |---|---|---|
  | Workbook PDF conversion | `libreoffice-calc` | `libreoffice` |
  | Font discovery | `fontconfig` | `fontconfig` |
  | Calibri-compatible regular/bold faces | `fonts-crosextra-carlito` | `carlito` |
  | Arial-compatible regular/bold faces | `fonts-liberation` | `liberation_ttf` |

  These are equivalent runtime requirements, not interchangeable package-manager
  names. The pinned `carlito` package includes the Calibri fontconfig alias;
  `liberation_ttf` resolves to `liberation_ttf_v2` in that archive. No proprietary
  Microsoft fonts or font binaries are added to the repository.
- Nix package installation alone does not create a default fontconfig file in
  the Nixpacks image. Locked source-controlled setup commands register the
  Nix profile font directory, include the pinned fontconfig package's standard
  substitution rules and Carlito's `30-calibri.conf`, map Arial to Liberation
  Sans and build the cache before the image is published. The rule directory
  must resolve to exactly one packaged path; an ambiguous or missing path fails
  the build. Generic families retain the packaged sans/serif/monospace rules. Missing or altered registration fails the contract validator.
- `Validate app` also proves the hosted LibreOffice executable/version and
  fontconfig resolution for the canonical Arial/Calibri presentation families
  (including the pinned Linux metric-compatible Liberation Sans/Carlito
  providers) before the real rendered-PDF regression runs.
- `Validate app` is split into four work jobs that run side by side, plus a
  final job that keeps the `Validate app` name. The four work jobs start after
  the `Secret scan` and `Dependency audit` gates pass (`!cancelled()` with those
  two results, so they also start when `nixpacks-contract` failed; the final job then fails), each on
  `ubuntu-24.04` with a 25-minute timeout, the same environment, the same
  disposable PostgreSQL 17 database and the same setup (Python 3.12.13, Node 22, the runner apt source drop, the saved system packages, LibreOffice and fonts with the readiness check,
  `npm ci`, the Python requirements, Playwright Chromium, the PostgreSQL 17
  assertion). Each has its own database container, so database tests stay one at
  a time inside a job and never share a database server.
  - The step `Start PostgreSQL 17` (`scripts/start_ci_postgres.py`) starts the
    database: the official PostgreSQL 17 image, by its digest, from the first of
    `public.ecr.aws`, `mirror.gcr.io` and Docker Hub that serves it. The log says
    what each one answered, and each gets at most 90 seconds. When none serves
    it, or the database does not answer, the job fails there and no test runs.
  - Why not the job's `services:` block: it takes one image and fails before any
    step runs, and every public registry sometimes refuses GitHub's runners, which
    share their addresses with other people's jobs. On 24 Dec 2026 Docker Hub
    refused twice, and Amazon's registry 1 of 11 downloads ("Data limit exceeded",
    job 159185111370: its monthly limit without an account is per address).
  - `scripts/ci_postgres/Dockerfile` holds the digest. The weekly Dependabot Docker
    check reads it and opens a pull request when `postgres:17` has a newer image;
    it leaves out other major versions. To move it by hand, put the new digest in
    that line. The step `Assert disposable PostgreSQL service is major version 17`
    still asks the running database for its version.
  - `tests/test_ci_coverage_matrix.py` refuses an image, a `services:` block or a
    docker, podman, buildah, skopeo or nerdctl command in any workflow, also one split
    over lines, and any action or called workflow that is not GitHub's own (`actions/`)
    or Dependabot's (a new owner needs a place in `OTHER_ACTION` there). Three steps
    of `ci.yml` are let through, each only as its whole text, image included, and
    only in its own job: the secret scan (`secret-scan`), and the Blender helper's
    build and its service tests (`blender-helper`). Any change to one of them must
    change its copy in that test too. The guard reads the workflow's text only, so
    it does not see:
    - a container started by a script, test or npm script that a step calls. Today
      `scripts/start_ci_postgres.py` and `tests/test_blender_helper_container.py`
      start one. The same goes for a script a step downloads, or takes from another
      repository, as the programme sweep does with Toolkit's;
    - an action of GitHub's own that starts a container;
    - a tool that starts containers by itself (kind, minikube, nixpacks), or a
      low-level one (ctr, crictl);
    - a program name put together while the step runs, or written with YAML escapes
      (`run: "\x64ocker run x"`);
    - a key in YAML's `? container` form.
    `tests/test_start_ci_postgres.py` tests the database step with a stand-in docker.
  - `Validate app: checks and browser smokes` (`validate-checks`): `pip-audit`,
    JavaScript and Python syntax, the three guards, the runtime privilege
    contract, then five browser smokes. When a step fails (not on cancel),
    its last step uploads `_logs/browser/` as the artifact
    `browser-smoke-diagnostics`, kept 14 days. A failed app smoke
    (`npm run playwright:smoke`, broad or `--recovery-only`) first writes a
    screenshot and the server's last 8,000 characters of output to
    `_logs/browser/playwright-smoke/` (`failure-broad.png` and
    `server-output-broad.log`, or `failure-recovery.png` and
    `server-output-recovery.log`, so both runs' files are kept), and prints every
    quote-session response of HTTP 400 or more (429s counted on their own) and
    the console errors seen before the error. The isolated G3 run prints its own
    server's output in the error when its server does not start or its draft
    and analysis check fails. The terminal run prints its server's output only
    when its server does not start.
  - `Validate app: quote flow browser tests (N/3)` (`validate-flows`): a matrix of
    three legs (`fail-fast: false`). Each runs the runtime privilege contract, then
    its share of the end-to-end quote flow scenarios in database mode
    (`npm run playwright:e2e-quote-flow -- --shard N --of 3`). The minimum internal
    alpha browser smoke and the Quote Templates settings test run in leg 1 only
    (their step condition adds `matrix.shard == 1`), before its scenarios. As one
    job it took 529 to 698 s, over its 600-second budget
    (`.github/ci-checkup.json`) in 8 of 14 green runs. In two legs each was planned
    at 596 s, set-up included, so a third was added on 26 Dec 2026. The two suites did not go
    back to the checks job they left on 18 Dec 2026: with them it would take about
    600 s when the package server is slow. The plan and how to refresh it are in
    `docs/testing-plan.md` (CI layout and time budgets);
    `tests/test_ci_coverage_matrix.py` proves every scenario is in exactly one leg.
    When a step fails (not on cancel), its last step uploads `_logs/browser/` as
    the artifact `browser-flow-diagnostics-N`, kept 14 days (its own name: two
    jobs of one run cannot upload the same one).
  - `Validate app: Python tests (N/14)` (`validate-python`): a matrix of fourteen
    legs (`fail-fast: false`). Each runs `python scripts/ci_test_shard.py --shard
    N --of 14`, which discovers exactly as `python -m unittest discover -s tests`
    does, refuses when the discovered files differ from
    `git ls-files ':(glob)tests/test*.py'` or one fails to load, deals the files
    to legs by the measured times in `tests/test-times.json` (longest first into
    the lightest leg; new files spread by the median time) and runs its own files
    in one process. Each leg uploads a JSON report of every test id it started
    and the seconds per file (artifact `python-test-report-N`, kept 30 days).
  - `Validate app: rehearsal check (N/2)` (`validate-rehearsal`): a matrix of two
    legs (`fail-fast: false`). Each runs the runtime privilege contract, then its
    share of the rehearsal check
    (`npm run playwright:rehearsal-check -- --shard N --of 2`): leg 1 the walk on
    database storage, leg 2 the walks on file storage and on another login's quotes
    side by side, with the live-data, live feature run and 3D file tests. Each walk has its
    own synthetic server. As one job it took 557 to 622 s over 18 green runs of 24
    Dec 2026, against its 600-second budget (`.github/ci-checkup.json`); three walks
    at once in one job would still plan at 621 s. The plan is in
    `scripts/lib/rehearsal-legs.mjs`, and how to refresh it in `docs/testing-plan.md`
    (CI layout and time budgets); `tests/test_ci_coverage_matrix.py` proves every
    walk and test file is in exactly one leg and every leg is planned within budget.
  - `Validate app` (`validate`): a required check on `main` (see Required
    Checks below). It waits for the four work jobs and for the four jobs that are in
    no other required check (`nixpacks-contract`, `quotation-api-spec`, both
    `blender-helper` legs and `uat-checklist-controls`) with
    `if: ${{ always() }}`, so it runs even when one failed or was skipped or the
    run was cancelled (see Waiting checks below). Right after checkout its wait
    step runs `node repo/scripts/run-tests.cjs --verify-jobs validate` with
    `TEST_LEGS: ${{ toJSON(needs) }}`, which fails unless all eight succeeded. It
    then runs `python scripts/check_ci_test_shards.py --of 14`, which fails unless
    every leg reported, all legs ran this commit with the same discovered tests
    and the same plan, each leg ran exactly its planned files, the legs together
    started every discovered test exactly once (tests a class or module set-up
    skipped count once), each file ran only tests whose class it defines (a
    TestCase class one test file imports from another would run again there
    under another module name, with ids that differ only in that name), no test
    failed, every file ran at least one test, each file and leg stayed within
    its time budget, and no file took more than twice its recorded time plus 30 s.
    The summary lists the leg times, the slowest files and every
    skipped test.
  - Time budgets: `tests/test-times.json` holds each file's slowest measured
    seconds over recent runs (Refresh the times in `docs/testing-plan.md`),
    a 900-second test-time budget per leg and a 300-second budget per file,
    raised for a named file only with a recorded reason. A test keeps every leg
    planned at 720 seconds or less, so a slow runner stays inside the budget. A file
    far over its recorded time fails the check, which names that file and the times
    file: a stale time puts a leg near its limit unseen. `.github/ci-checkup.json`
    sets a 20-minute job budget for the CI check-up.
- `ci.yml` has a concurrency group per pull request (each push to `main` gets
  its own). A new push to a pull request (or reopening
  it) cancels the older run of that pull request: GitHub stops its queued and
  running jobs, including the four `Validate app` work jobs and the click budget
  test, and skips their remaining browser steps. The new run starts once that
  cancel completes (about 30 seconds when measured on 13 Dec 2026, 20 before the
  waiting checks below ran on cancel) instead of waiting for the old work to end.
  This works because no Validate app job, click budget job or any of their steps
  uses `always()`, except the job condition of the two waiting checks (the
  coverage guard rejects it there): GitHub never cancels a running job or step whose
  condition is still true, and `always()` always is (a click budget test that
  ran in the same `always()` job as its wait step kept running 1m50s after a
  cancel). The four Validate app work jobs use `!cancelled()` and the click
  budget test the default condition instead; both turn false once the run is
  cancelled. A title or body edit starts no `ci.yml` run.
- Waiting checks: `Validate app` and `Quote Basis click budget` are the only
  jobs with `if: ${{ always() }}`, and they only wait (the click budget's wait
  is its whole job; `Validate app` adds the short exactly-once check). GitHub
  counts a skipped job as passed, and `!cancelled()` would skip them when their
  run is cancelled before they start. With `always()` they start even then, and
  their wait step fails on the cancelled jobs: in a run cancelled before they
  started, and in one cancelled while the click budget test ran, both ended as
  failed on the older commit within about 30 seconds. A cancelled run can no
  longer report either check as passed; the new commit gets its own run and its
  own results. The coverage guard requires exactly `if: ${{ always() }}` on both
  and rejects `always()` in any of their steps.
- `Quote Basis click budget: test` (`quote-basis-click-budget-test`): runs after
  the `Secret scan` and `Dependency audit` gates pass (the default condition, so a
  failed gate skips it and a cancel stops it), on `ubuntu-24.04` with a 20-minute
  timeout and no secrets. It installs the locked Node and Python dependencies,
  drops the runner's Microsoft apt source, restores the saved system packages and installs Playwright Chromium, then runs `npm run playwright:click-budget` against the local synthetic server (probes and count checks
  in `scripts/lib/basis-click-probe.mjs`, shared with Pass A of the live-data test). It
  fails when a Quote Basis tick or X writes the browser copy more than once,
  rewrites unchanged reference files, re-renders or rebuilds the list, saves the
  quote more than once per burst or later than 1.5 s after the click, sends files the server already has, or goes
  over its byte, long-frame or input-to-paint budget. It does the same on that
  quote reopened at the largest real quote's size, where the byte budgets come
  from the quote's own browser copy, and once more after Confirm, with Output rows:
  there the allowance is read from the quote's own lines and Output rows, the job measures
  what the price checks cost, and only the tick that sets Output aside may save the whole quote.
- `Quote Basis click budget` (`quote-basis-click-budget`): a required check
  on `main` (see Required Checks below). It waits for those two gates and the
  test job with `if: ${{ always() }}` and a 5-minute timeout, checks out, and
  runs only its wait step, so a failed or cancelled job can never skip it into
  a pass.
- Both waiting checks run the same wait step, `node repo/scripts/run-tests.cjs
  --verify-jobs <job id>` with `TEST_LEGS: ${{ toJSON(needs) }}`: it exits 1 when
  any job the check waits for failed, was skipped or cancelled, or is missing
  from `needs`, and 2 on unreadable input. Each set in the script equals its
  job's `needs`. This is the one wait command Toolkit's governance check accepts
  as proof, hence the `repo/scripts/` path; the file runs no tests.
  `tests/test_ci_coverage_matrix.py` pins both steps, checks each set against
  its job's `needs` and runs the command on passing, failing, skipped,
  cancelled and missing jobs.

## Validate App Checks

- Pins the `Validate app` runner to `ubuntu-24.04`, which supports the browser
  dependencies of the Playwright version locked in `package-lock.json`. Other jobs retain their existing
  runners; checks, triggers, permissions and dependencies are unchanged.
- Installs Python 3.12.13 (the exact patch, checked by `tests/test_ci_coverage_matrix.py`) and Node 22.
- Installs pinned Python dependencies with `python -m pip install --only-binary=:all: -r requirements.txt`.
- The retired internal Google verifier no longer adds PyJWT or cryptography
  to `requirements.txt`. The local OIDC provider adapter is retired. Platform
  contracts retain their standard-library HTTP and HMAC session helpers; those
  helpers do not require the removed packages. Tests use synthetic dependencies.
- Installs `pip-audit` and runs `python scripts/audit_python_dependencies.py`, which runs `python -m pip_audit -r requirements.txt --strict` against pinned Python dependencies.
  - It skips one finding, up to and including 6 Jan 2027 (UTC): `GHSA-rr9w-vmjp-9cg9` (CVE-2026-137940, medium) in `pillow==13.0.0`, the newest Pillow, which has no fixed version. Any other finding still fails the step.
  - The skip is safe here because the flaw needs a divide or modulo by -1 in Pillow's `ImageMath`, and no Python file in this repository uses that module. `tests/test_audit_python_dependencies.py` fails if a tracked Python file starts to name it.
  - From 7 Jan 2027 the audit runs with no exception, so a Pillow that is still not fixed fails the step again.
  - The pull request that raises Pillow to a fixed version removes the skip, its test file and these notes.
- Installs Playwright Chromium and the system packages it needs.
- Starts an isolated disposable PostgreSQL 17 database for migration-ledger
  integration tests. It has no production connectivity or provider
  credentials. Before the main test suite CI asserts the running PostgreSQL
  major version via `scripts/assert_postgres17.py`; an unexpected major version
  fails the job. This assertion does not prove production Neon, Coolify or
  hosted deployment state.
- Checks JavaScript syntax for `webapp/static/app.js`, `scripts/playwright-smoke.mjs`, and `scripts/playwright-ai-basis-chat-stress.mjs`.
- Checks Python syntax for `webapp/server.py`, quote/pricing scripts, and validation guard scripts.
- Verifies hosted `soffice --version` and expected font readiness before PDF
  fidelity validation; missing converter or unsupported font resolution fails
  the job rather than being treated as a passing skip.
- Runs `python scripts/validate_local_pdf_dependency_usage.py` to keep `pypdfium2` and `Pillow` usage on the local PDF rendering path only. In the app `pypdfium2` is allowed in one function of `webapp/pdf_pages.py`, `answer_pdfs`, which runs as a program of its own that the server can end. Pillow's `ImageCms` is allowed in one function of `webapp/server.py`, `picture_in_srgb`, which reads a picture's colour profile from memory.
- The local PDF dependency guard is separate from hosted workbook conversion: it
  does not prove live PDF success. The hosted readiness step and the real
  workbook-to-PDF/render regression provide the converter/runtime proof; the
  Nixpacks contract job separately verifies the locked `libreoffice` binding.
- Runs `python scripts/validate_dynamic_pricing_reference_rules.py` to keep pricing-reference matching data-driven and block source-code semantic family/synonym packs. It also scans every industry trade know-how pack (`templates/trade-know-how/*.json`): pack schema, and no pricing reference or profile ids, id-shaped tokens, word-to-row mappings, or row, fixture, profile or company names.
- Runs `python scripts/scan_sensitive_fixtures.py --fail-on-review` so review-level sensitive fixture findings fail CI.
- Runtime privilege-contract static validation runs `python scripts/validate_runtime_privilege_contract.py`; the canonical manifest, complete unfiltered protected-role membership evaluation across parent/member/grantor positions, closed runtime-as-member/provider-control schema, exact six-column membership tuple, fourteen-key bounded verification-query set, independent executable-token contracts, exact publication-artifact column authority, the legacy `sqag_quote_artifacts` view read, the Boundary B owner-authority model, complete `r`/`S`/`f`/`n`/`T` default-ACL object-class binding, and repository requirement binding fail closed.
- Disposable PostgreSQL 17 runtime privilege-contract tests exercise the fourteen canonical query keys, exact result shapes, the automatic creator-admin control edge with ADMIN true, INHERIT false, and SET false, creator REVOKE non-removability, absence of inherited/SET/effective runtime authority, the real publication checksum-backfill path and its prescribed legacy `sqag_quote_artifacts` view read, the exact Boundary B owner authority split for database/schema ACL and PUBLIC TEMPORARY operations, complete table/column privilege matrices, complete default-ACL object classes, and database/schema grant-option semantics with disposable service databases and roles only. The hosted exact-head evidence must report zero skips.
- Boundary A remains repository-only. It performs no live database, provider, credential, Coolify, deployment, or activation mutation.
- Green CI does not authorise Boundary B or #160; those scopes require their own exact-head authority and verification.
- Runs the whole `python -m unittest discover -s tests` set without
  validation-scope overrides, split into the fourteen Python test legs and proved
  complete by the `Validate app` job, including fresh and saved
  Modify/restoration browser pricing checks.
- Runs the actual generated-workbook -> LibreOffice -> PDF -> PDFium raster and
  geometry regression, including canonical workbook styles, dimensions, bold
  headers, merges/header placement, logo aspect/no-overlap, print area,
  scaling, margins, page count, and deterministic rendered output.
- Runs `npm run playwright:ai-stress`.
- Runs `npm run playwright:internal-auth`.
- Runs `npm run playwright:quote-templates`: the Settings > Quote Templates editor on a synthetic SQLite
  database server, admin and operator, including a real PDF preview through the job's LibreOffice.
- Runs `npm run playwright:smoke` and `npm run playwright:alpha-smoke`, plus `npm run playwright:smoke -- --recovery-only` in a separate
  process with fresh quote state. The isolated `npm run playwright:smoke -- --terminal-only` step checks live
  needs-review, blocked, failed and interrupted polling without reload. `npm run playwright:rehearsal-check` runs
  `scripts/rehearsal-check.mjs` (seed, verify without AI, reopen, live-readonly and the live-data walk) against a loopback
  synthetic server behind a logging proxy, checks at the server that live-readonly sends no write, and checks
  its argument, base-URL and read-only refusals. It runs every profile twice: once on a file-storage server,
  and once on a database-storage server in live's modes (`SQAG_STORAGE_MODE=database`,
  `SQAG_ARTIFACT_STORAGE_MODE=object`) built by `tests/disposable_database_mode.py`: a uniquely named
  database on the job's disposable PostgreSQL 17 service, migrations through 022 (live has 021 since 29 December 2026; the app needs 022, which its release applies before the deploy), the runtime
  contract's grants, and an in-memory object store. The harness drops the database (and any roles it
  created) when it stops. Under `CI=true` a missing PostgreSQL service fails this run instead of skipping it. All nine browser steps remain gated by the successful
  `runtime_prerequisites` privilege-contract validation in their own job (five
  smokes in the checks job, three in the quote flow job, two of them in its first leg only, the rehearsal check in its own job).
  `npm run playwright:e2e-quote-flow` (`scripts/e2e-quote-flow.mjs`) makes whole quotes in the real app on the same
  database-mode storage, one fresh server and database per scenario, with a canned AI reply, and compares quantities,
  prices and totals on screen with the saved quote, the Excel file and the PDF, and each file's customer, project
  number, payment terms, notes, names, logo, paper, pages and total formulas with what was typed; anything else in a file fails. Under `CI=true` it fails without the
  PostgreSQL service, and a scenario fails if its server does not drop its database and stop cleanly.
- The default app smoke covers reload, saved reopen and generation recovery,
  then runs the isolated mocked-provider pricing/current-XLSX checks. The separate
  recovery step also checks expired jobs do not resume and pricing-reference
  selection commits on Customer Next; those two checks are absent from the
  default broad run. Both app paths drain the existing 60-second write window
  before generation recovery and require resumed final saves to return HTTP 200.
  Any observed HTTP 429 on quote-session endpoints fails the app smoke, since
  throttled saves cannot qualify persisted state. Server limits are unchanged.
  Default and focused G3 runs use installed Playwright Chromium; screenshot mode
  keeps the broad visual run and skips the isolated G3 tail. The native
  alpha smoke exercises saved edits, real workbook/PDF generation and access
  denial. Its workbook checks bind description, quantity and amount to the same
  row, verify totals/formulas, formatting, original uploaded logo and print area,
  and join accepted-job bytes, independently persisted publication metadata,
  the comparison-bound protected URL, owning-server HTTP status and native
  browser download size/SHA256. Currency and tax expectations come from the
  selected reference config; customer/project/company text comes from entered
  fixture inputs. Header and logo anchors must lie within print-area rows and columns and match the selected template geometry,
  and quantity/estimate headers retain their required alignment. Protected
  readbacks also check original render/logo bytes, the Customer checkpoint digest
  and persisted Included authority/zero amount. Exact complete-draft equality
  and saved-profile binding through generation are not claimed; the owner UAT
  carrier separately checks saved-profile selection.
  No live AI provider is used.
- Owner basis UAT uses `tests/owner_uat_mock_harness.py` with a caller-written
  synthetic scenario and network denial. Its lifecycle tests cover normal and
  exceptional shutdown.
- Last CI check-up: 2026-11-25, against e8af155 with job times and required
  checks read from GitHub. It found 13 unpinned action references in `ci.yml`,
  now pinned. Left as they are, each with its reason:
  - One browser script no test reaches (`playwright-dashboard-auth-recovery`): run
    by hand, not a package script, and too large to test or retire in passing.
  - No concurrency group on the plain-text check: the workflow follows Toolkit's
    template, which has none, and it takes seconds.
  - `continue-on-error` on the sweep's two token steps: Toolkit-managed workflow.

## Security And Secrets

- `.env.example` must contain placeholders only.
- Local `.env` files stay ignored and must not be committed.
- CI must stay free of production/customer secrets unless a future deployment design explicitly documents the new boundary and approval path.
- CI never applies migrations against a configured production database. The
  real PostgreSQL migration tests create and remove only disposable databases
  inside the job-scoped service.
- GitHub repository settings (free on a public repository): Dependabot security
  updates, secret scanning with push protection, CodeQL default setup and private
  vulnerability reporting are on.
- Dependabot opens weekly version updates for pip, npm, GitHub Actions, the
  `blender_helper` Docker image and CI's PostgreSQL 17 image. pip, npm and GitHub Actions group patch and
  minor updates; npm, GitHub Actions and Docker wait a short cooldown first
  (three days for npm, seven for GitHub Actions and Docker); pip has no
  cooldown. pip and npm patch and minor updates merge on their own once
  the required checks pass; GitHub Actions, Docker, major, early-version (see Dependency
  Auto-Merge) and held updates wait for the owner's review. Blender and the
  `.3ds` add-on are not Dependabot packages: the weekly `Blender helper updates`
  workflow opens a tracking issue when either has a newer version, the add-on
  is blocked, or a pinned version is no longer listed.

## Deploy Runtime Gate

- The deploy-template verifier permits the optional
  `OPENROUTER_DRAFT_BATCH_REASONING_EFFORT` key to be absent, empty or the reviewed
  placeholder. Runtime capture validates a nonempty value against the existing
  effort set before any send. The four-send page-batch pool retains the 18-send
  ceiling and zero retries; no CI job, trigger or required check changes.

- CI still performs no deployment.
- The internal redeployment flow is a manual, rehearsed operator procedure
  (`docs/internal-uat-coolify-deploy.md`). Its offline checkers
  (`scripts/check_release_settings.py`, `scripts/check_rehearsal_map.py`), the
  bucket clear script and the build script's dry run and fake-docker build are
  covered by the existing `python -m unittest discover -s tests` step. Its
  remote check, `scripts/rehearsal-check.mjs`, is tested by the browser job's
  `npm run playwright:rehearsal-check` step against loopback synthetic servers only (file
  storage and database storage); CI never reaches the rehearsal or live app. No trigger, secret or required
  check changes. The live-data end-to-end test (Pass A on a copy of live before the switch, Pass B
  read-only on live after it, `scripts/copy_live_objects_to_rehearsal.py`, `scripts/live_rollback.py`) is
  part of that manual procedure, run from the laptop, and so are the 3D helper beside each app
  (`scripts/blender_helper_host.sh`, `scripts/set_blender_helper_key.py`) and the two read-only questions to
  live (`scripts/live_read_only_facts.py`); CI runs only its offline and loopback tests
  (`tests/test_live_e2e.mjs` in the same npm step, the Python tests in the unittest step). The feature run on
  live (`scripts/live-feature-run.mjs`) is tested in that npm step too, against local made-up servers only
  (`tests/test_live_feature_run.mjs`, `tests/test_live_feature_run_app.mjs`,
  `tests/test_live_feature_run_stops.mjs`), and so is the 3D case of the rehearsal check
  (`tests/test_rehearsal_design_file.mjs`, with a stand-in helper and AI). In database
  mode the loopback run fails if Pass B changes any `sqag_` table's row count, telemetry included. The
  production-branch guard (`scripts/neon_branch_guard.py`) is tested offline with a fake production
  host; CI never calls Neon.
- All five maintained inference operations require `OPENROUTER_API_KEY` and
  explicit `OPENROUTER_<SUFFIX>_MODEL`,
  `OPENROUTER_<SUFFIX>_REASONING_EFFORT` and
  `OPENROUTER_<SUFFIX>_PROVIDER_ONLY` settings in the deployed process environment,
  and the two draft routes also need `OPENROUTER_DRAFT_INPUT_TOKENS` and
  `OPENROUTER_DRAFT_HIGH_QUALITY_INPUT_TOKENS` (each model's input size, which sets the
  draft's pricing reference size stop).
  The suffixes, timeout and required privacy/routing settings are defined in
  [the gateway contract](ai-gateway.md). Each operation captures one immutable
  configuration for payload validation, transport and telemetry. Missing, blank
  or invalid settings fail before transport; source defaults and local `.env`
  values cannot fill deployed gaps. There is no provider/model fallback or
  silent effort downgrade. Arbitrary configured model labels are redacted from logs,
  telemetry and evidence. Local development retains explicit `.env` support.
  These source checks do not verify installed configuration, account access or
  exact Responses image/PDF/effort/privacy compatibility, and do not change
  process-only liveness or perform configuration mutation or deployment.
- `APP_MODE=deploy` requires an explicit `SQAG_AUTH_MODE` of `platform` or
  `internal_password`, plus `AUTH_REQUIRED=true`; missing, unknown, local, mixed,
  or incomplete configurations fail closed.
- `platform` preserves the Swooshz Platform launch, workspace, entitlement, and
  per-request validation/revocation boundary.
- `internal_password` is a temporary single-instance private-alpha lane with
  separate semicolon-delimited operator/admin alias lists and distinct shared
  passwords for each configured role. Optional server-only continuity bindings
  preserve stable IDs; the role lists grant access, with admin precedence on
  overlap. It retains per-request policy revalidation and server-side revocation.
  See [internal staff password access](internal-password-auth-mode.md) for the
  exact settings and limits. Mixed legacy configuration is rejected. It can
  never satisfy public production readiness.
- The offline internal UAT template check permits an omitted or empty
  `SQAG_INTERNAL_IDENTITY_BINDINGS_JSON` or its approved placeholder, while
  retaining generic secret scans and rejecting raw JSON and other markers.
  Runtime preflight and startup permit omission, empty or `[]`; supplied bindings
  retain strict validation. Synthetic hosted metadata excludes this optional key
  from required names and keeps it secret-manager-only if supplied. These checks
  do not inspect the live host. CI jobs, triggers and required checks are unchanged.
- Platform deploy requests accept only signed sessions containing the consumed Platform
  user, workspace, app, and supported membership-role context. Pre-existing
  OIDC-only cookies are treated as unauthenticated and cannot inherit a tester
  role or reach AI/import routes.
- Deploy preflight and startup require a valid, nonempty
  `SQAG_TRUSTED_PROXY_CIDRS` boundary. SQAG accepts bounded, valid
  `X-Forwarded-For` chains only from a configured direct proxy peer, resolves
  the first untrusted hop from right to left, and otherwise rate-limits by the
  socket peer. Platform-launch and normal mutable routes use the same client
  resolver, so direct spoofing cannot split buckets and distinct proxied
  clients do not share Traefik socket identity.
- Deploy preflight requires `SQAG_PLATFORM_SERVICE_SECRET` to contain at least
  32 characters. `POST /api/platform/launch` requires exactly one
  `X-SQAG-Service-Authorization` value and validates it before launch-token
  consume or any finalization/session side effect.
- Each process retains at most 4,096 ordinary client/normalized-route
  rate-limit buckets. When that map is full, previously unseen identities share
  one fail-closed overflow bucket per normalized configured route; overflow
  cardinality is therefore capped at one per configured rate-limited route.
  Traffic-triggered global pruning runs at most once every 15 seconds under the
  rate-limit lock and removes fully expired ordinary and overflow buckets.
  Active ordinary buckets are not evicted to admit rotating attacker identities.
- Before binding the deploy server, SQAG performs read-only checks for the
  required database schema, object-artifact metadata schema, and configured
  object-storage bucket. It never applies migrations from startup.
- Object-backed profile, pricing-reference, and quote-session deletion removes
  provider objects before deleting owner records. Provider deletion failure
  returns a generic HTTP 503 and preserves the owner plus failed artifact for a
  retry. Before each provider deletion SQAG retains verified prior bytes;
  confirmed deletion is counted only after the exact active metadata row is
  tombstoned and committed. Tombstone execution or commit failure rolls back
  the row and restores the provider object with identity, key, checksum, and
  size verification. Earlier committed artifacts in a multi-artifact deletion
  remain tombstoned, the failing artifact remains active, and retry processes
  only active rows. Owner deletion verifies that no active object metadata
  remains. Superseded profile,
  pricing, and generated-quote objects, including artifact kinds omitted from
  a replacement payload, use the same fail-closed replacement guard. Pricing
  visual and generated-quote export replacements are batch-scoped: all new
  provider objects are staged, every old object that may be removed is backed
  up, and provider changes are compensated if a later provider or database
  step fails. Artifact metadata and the pricing-owner or quote-session payload
  then commit in one database transaction; database/BLOB mode performs its
  omitted-kind deletes, artifact upserts, and owner/session update in that same
  transaction. Quote staging files are removed only after the batch commits.
  CI injects later-step object-store and database failures and requires the
  complete prior owner payload, artifact rows, provider bytes, availability,
  and stale state to survive unchanged. Profile layout replacement uses the
  same prepared provider batch: layout metadata and the profile payload commit
  in one database transaction, while database/BLOB mode writes layout bytes
  and profile payload in one transaction. Metadata-only profile updates retain
  the active layout without contacting object storage. Quote
  reconciliation requires a persisted XLSX, so confirmation-only outcomes
  retain prior bytes as stale instead of deleting them. Object-mode Postgres
  deletes do not query the unsupported database/BLOB artifact tables. CI
  covers these paths with synthetic in-memory objects, SQLite, and a Postgres
  query adapter only.
- Object-backed profile, pricing-reference, and generated-quote saves and
  deletes now acquire one database-backed lifecycle boundary keyed by the
  canonical workspace ID, owner type, and validated owner ID before reading
  snapshots or mutating provider objects. Postgres uses a transaction-scoped,
  non-blocking advisory lock derived from that canonical identity; contention
  fails closed with the generic storage HTTP 503 before provider mutation, and
  commit or rollback releases the lock. The signed 64-bit digest has a
  theoretical collision boundary that can only serialize unrelated owners or
  fail them closed, not merge their workspace-scoped SQL predicates. SQLite
  uses `BEGIN IMMEDIATE`, which intentionally serializes local/test writers
  more broadly. The fresh zero-active assertion and owner delete occur in the
  same transaction as artifact tombstones, so a save cannot commit active
  metadata after deletion has passed a stale check. Per-artifact savepoints
  preserve confirmed partial deletion and retry semantics; savepoint rollback
  keeps provider compensation inside the lifecycle boundary. This design adds
  no schema or external lock service. CI proves the SQL order and deterministic
  SQLite interleavings with synthetic adapters only; live Postgres concurrency
  remains hosted evidence.
- `/api/health` is process-only liveness: it returns HTTP 200 with
  `{"status":"ok"}` and performs no dependency, provider, or warm-up call.
  Deploy startup keeps one forced internal dependency-readiness probe before
  listener construction; readiness is not exposed as a public endpoint.
- After valid Platform launch or finalization admission, one short-lived
  advisory runtime-database warm attempt may run with the runtime role and
  exactly `SELECT 1`; it cannot change auth, readiness, or response status.
- CI exercises these boundaries with synthetic/mocked dependencies only and
  requires no database, object-storage, Platform, OIDC, or deployment secrets.
- Internal-alpha requires a second PDF export path: an explicit PDF request
  regenerates a fresh `quotation.xlsx` from the current reviewed state, converts it
  through the installed workbook-mode `libreoffice`/`soffice` dependency, then
  persists and session-associates the PDF for authorized download. XLSX remains the
  master/default export; CI validates the contract but not live PDF success.

## Required Checks

Three active repository rulesets (read 2026-12-18):

- `protect-main` (default branch): changes arrive through a pull request (merge
  commits only), the branch cannot be deleted, and four status checks from
  GitHub Actions must pass.
- `Toolkit: protected default branch` (default branch): the same pull request
  rule and the same four checks.
- `Toolkit: no force pushes` (every branch): blocks force pushes.

The required checks, on both default-branch rulesets:

- `Quote Basis click budget` (owner approval 2026-11-19).
- `personal-data` (the Personal data guard).
- `plain-text` (the Plain-Text Check).
- `Validate app` (the full app test suite; owner approval 2026-12-14, after it
  was green on `main` six runs in a row).

Both rulesets require branches to be up to date with `main` before merging. No
other check is required by GitHub by name, but `Validate app` or `Quote Basis
click budget` waits for each other job of `ci.yml` and fails when one ends as
failed, cancelled or skipped. This also holds for the Dependabot pip and npm
updates that merge on the required checks alone.
`tests/test_ci_coverage_matrix.py` refuses a job that neither waits for, the
usual ways to hide a failure (such as `continue-on-error` or `|| true`), a
condition it does not know, and a dependency audit step that differs from the
one it declares. It does not see every way: a command in the Nixpacks or API
spec job that ends in a pipe can still hide its failure, so a change to `ci.yml`
needs a reader. Of the checks of other workflows, `personal-data` and
`plain-text` are required, as listed above; the rest are looked at on the exact
pull request head before every merge but are not enforced by the rulesets.

`Validate app` became required on 14 Dec 2026 (owner step 1A on the CI task), on both
default-branch rulesets and in `.github/toolkit-programme.json`'s
`required_checks`.

## CI Check-up

Last run 2026-12-14 on the waiting-check change (`ci-checkup.cjs --base main`, with `.github/ci-checkup.json`: 20-minute job budget, 10-minute unsharded test job limit, 20 concurrent jobs): 0 GAP, 1 CHECK. What stays open:

- CHECK `speed.slots`: one CI run starts 30 jobs (18 until the seventh Python leg on 19 Dec 2026, 19 until the second quote flow leg on 23 Dec 2026, 20 until the tenth Python leg and 23 until the second rehearsal check leg, both on 24 Dec 2026, 24 until the eleventh Python leg on 25 Dec 2026, 25 until the twelfth Python leg and the third quote flow leg on 26 Dec 2026, 27 until the thirteenth Python leg on 28 Dec 2026, 28 until the fourteenth Python leg and the second Blender helper leg, both on 30 Dec 2026), over the 20-job limit, but never all at once: 6 start first, 22 are ready together once the secret scan and the dependency audit pass (one of them is the first Blender helper leg, still going from the first 6; the second starts only when the first has ended, so there are never 23), and the two waiting checks take a runner only at the end. The same push starts up to 7 more: `personal-data`, `personal-data-push`, `plain-text`, the programme sweep gate and 3 code scanning jobs, most of them over before the 22 start. The limit is 20 jobs at once. Of 24 green runs with 27 jobs read on 28 Dec 2026, the three with the least else running had 19 of CI's own jobs going at most, and their last legs started 274 to 284 s after the first: code scanning of the same push and the programme refresh hold a runner each while they run, and then a leg waits until another job ends, the first of them a quote flow leg after about 280 s. In 17 green runs with 28 jobs of 28 and 29 Dec 2026 (UTC), with no other CI run beside them, the last leg started 258 to 330 s after the first (middle 298). The fourteenth Python leg makes one more leg wait like that (not measured on its own yet), the second Blender helper leg none, as it only follows the first, and there is no room for another leg; past 20 a leg waits for a free runner. Two full runs side by side share the 20 runners, and then the last leg started 267 to 997 s after the first (middle 551, 22 runs of the same days, one of them with 29 jobs); the concurrency group cancels an older run of the same pull request before the new one starts.

The findings the 2026-12-13 run still showed (GAP `speed.shards` from `main`'s old single-job runs, CHECK `speed.concurrency` on the Toolkit-managed `plain-text.yml` and `personal-data-guard.yml`, CHECK `hygiene.masked` on `toolkit-programme-sweep.yml`, CHECK `scripts.untested` on three manual operator browser scripts) no longer appear.

## Not Configured

- No deployment workflow is enabled.

## Maintenance Rule

Review the `Validate app` Ubuntu 24.04 pin when the locked Playwright version supports a newer runner and the full rendered gate passes. The `ubuntu-latest` move to Ubuntu 26.04 currently fails browser installation before tests; remove the pin only after that compatibility is verified.

Update this file whenever CI/CD jobs, triggers, required checks, branch protection, deployment behavior, secret requirements, or security gates change.

## Login and inference source contract

CI compiles `webapp/internal_password_auth.py`, `webapp/ai_gateway.py` and
`tests/internal_password_browser_harness.py`. The existing security, unit,
native-output and browser gates remain required. CI makes no real
provider calls and requires no login or OpenRouter secret.

Runtime configuration replaces the maintained Google identity map with
the [role-specific lists and passwords](internal-password-auth-mode.md), with
server-only continuity bindings. Existing workspace, stable user IDs and signing
and recovery secrets must remain unchanged when a separately approved cutover is
performed. Shared-password holders can select any configured alias and its role.

All maintained inference uses `OPENROUTER_API_KEY` and explicit model, reasoning
and downstream provider settings for each operation. See
[the gateway contract](ai-gateway.md). Live route preservation, identity continuity,
privacy/account compatibility, installed agent checks and owner acceptance remain
unqualified by mocked CI. This source change adds no deployment job or authority.
