# Testing Plan

## Purpose

Every code change must test the features it can affect. A small edit can use focused checks, but the checks must cover the real affected surfaces instead of only proving a demo fixture still works.

## User-owned company profiles

Saved profile access is enforced by `webapp/profile_access.py` and the database
storage adapter. New HTTP saves and imports create personal copies with opaque
IDs; explicit updates and deletes carry the listed revision. An import whose name
matches a profile the user may update asks to overwrite it first, then sends an
explicit update. Members can read
shared profiles and export or copy them. Personal profiles are visible only to
their owner, including when the other user is an administrator. Administrators
manage their own personal profiles and shared profiles; they cannot list, load,
export, update, delete or change access to another user's personal profile.
Only administrators can mutate shared profiles or change ownership of profiles
they can manage. Pricing Reference stays global within the workspace and its
management remains administrator-only. Quote access is unchanged; published
quotes with verified run evidence use it without granting live private-profile
access. Without verified run evidence, file delivery first checks quote access,
then reads only the quote's saved profile using its recorded owner's identity.
Profile and layout hashes must match the saved publication proof. This internal
read returns no profile data and grants no profile endpoint access. Missing
owners, mismatched profile IDs and changed, invalid or deleted profiles deny
delivery; client values cannot override the saved owner or profile.
When a generation record is over 1 MiB (a large company logo, a large quote logo
or many long rows), the manifest keeps only a size and hash receipt for the
profile and layout rules, and the saved copy goes in its own
`publication_authority` evidence row of the same run (bounded at 4 MiB, written
in the publication's own transaction, only for a completed database publication).
The proof uses that row only when exactly one exists, it names the same run, job
and workspace, and its parts match the manifest's hashes and receipts; otherwise
the live check above decides. Support verification, legal holds and retention
treat it as any other evidence row of the run.
File authority compares qualified profile identities. Bare saved IDs use their
recorded source, defaulting to company profiles when none is recorded. A different
source or ID denies delivery before a profile read. Direct internal calls must also prove
quote admission and reject otherwise valid authority with different saved hashes.
Unmapped legacy rows retain workspace reads and administrator writes pending an
explicit ID-to-owner mapping. Invalid metadata is unavailable, including to admins.
Internal-password sessions require database storage for saved company profiles.
With local JSON storage, saved profile lists are empty and save, delete and export
are refused; templates, pricing references and quote sessions retain local behaviour.
Saved default/layout readers also omit local company profiles in this mode.

Run the focused offline suites before the existing profile, auth and publication
suites. Set `SQAG_DISABLE_DOTENV=1`, `PYTHONDONTWRITEBYTECODE=1` and direct all
temporary files to the approved scratch directory. No provider or live DB is used.

```powershell
python -m unittest tests.test_profile_permissions tests.test_profile_access_storage tests.test_profile_access_backfill tests.test_profile_publication_continuity tests.test_profile_ui_permissions
python -m unittest tests.test_profile_roundtrip tests.test_profile_layout_safety tests.test_startup_profile_recovery tests.test_internal_password_auth tests.test_internal_password_auth_webapp tests.test_internal_password_identity_continuity tests.test_quote_publication_projection tests.test_publication_storage_adapters tests.test_publication_proof_reasons tests.test_publication_owner_subjects tests.test_postgres_metadata_storage tests.test_runtime_privilege_contract tests.test_quote_flow_reliability tests.test_pricing_spatial_context tests.test_basis_review_regressions tests.test_pricing_import_telemetry
python scripts/validate_dynamic_pricing_reference_rules.py
python scripts/scan_sensitive_fixtures.py --fail-on-review
node .github/scripts/plain-text-check.cjs
node --check webapp/static/app.js
git diff --check
```

The new suites cover role/state decisions, filtered lists and assets, same-label
copies, exports/imports, denied effects, stale writes, shared mutation, metadata
hash exclusion, run-evidence linkage, dry-run purity and reversible offline maps.
The JS harness checks existing control states and invisible request fields only.
The profile suites also check local internal-login boot over HTTP and refusal
without saved-profile reads or writes, plus member share/unshare/transfer denial
over HTTP and both database artifact adapters, with unchanged persisted access.
Admin cross-user personal-profile denials cover list, load, export, update,
delete and access changes, with missing-equivalent read responses, no artifact
effects, all-false record capabilities and positive own/shared/legacy controls.
Publication tests cover owner and admin reopen/download through verified run
evidence while live profile readers are blocked, plus tampered evidence refusal.
Without run evidence, the quote-only tests cover owner/admin XLSX and PDF
downloads with SQLite BLOB and in-memory object artifacts, exact owner reads,
profile endpoint and response isolation, unauthorised members, missing or wrong
owners, mismatched IDs, changed profile versions, invalid/deleted profiles and
client override attempts. Mutation checks must detect caller-identity reads and
profile payloads leaked into admin responses.
Backup/restore cleanup reads each synthetic profile's current revision from the
public company-profile list before deletion. Run
`python -m unittest tests.test_live_db_object_backup_restore_verifier` for SQLite
BLOB/in-memory object cleanup, changed revisions, lookup failure and stale-read
refusal. Lifecycle fault tests must supply the public revision to reach their
intended remote-delete/rollback boundary. PostgreSQL fakes include the profile
payload pre-read; real PostgreSQL privilege/backup coverage still requires CI's
disposable PostgreSQL service.
Qualify full saved-quote reopen/download after delete, transfer and unsharing on
the final installed candidate. Verify changed pricing authority, evidence tampering,
wrong quote owner/workspace and stale commercial revisions still deny delivery.
Synthetic unit tests alone do not qualify that full historical journey, real
PostgreSQL/object storage, installed/browser behaviour or owner acceptance.

The offline mapper accepts an inventory with `workspace_id` and `profiles`, and a
manifest with the same workspace plus `assignments` containing `profile_id` and
`access` objects. Access contains `version: 1`, `owner_user_id` and `visibility`
(`user` or `shared`). Unresolved, malformed or deleted targets block mapping.
`python scripts/backfill_profile_access.py --inventory inventory.json --manifest mapping.json`
lists IDs and visibility reductions without writing. Add `--apply --output mapped.json
--receipt rollback.json` to create separate offline files. Use `--inventory mapped.json
--rollback rollback.json --apply --output restored.json` to restore access only;
intervening changes block restoration. Treat inventories and rollback receipts as
private operational material. The script cannot read or write a database; any live
inventory, mapping, cutover or rollback requires separate exact owner approval.

## Programme sweep and gate

Use the Toolkit revision both managed workflows check out (`main`, or the ref in
the `TOOLKIT_REF` repository variable). Keep the Toolkit
repository as the disposable Git checkout's origin. Install the lockfile
dependencies with `npm ci --ignore-scripts --no-audit --no-fund`. Run each named
`repo/tests/<suite>.test.cjs` with `node --test` from that checkout. On Windows,
set `USERPROFILE` to an empty temporary directory for the test process only so
the generator fixture uses its synthetic Git history.

- **Order authority**. Run programme-holder-order and programme-order-queue
  under repo/tests. Verify that an eligible order runs inside the cloud lease
  and that expired, stale or forbidden operations are refused. Rehearse with
  a `.dry-run.json` queue file and check for a receipt in the synthetic store
  and zero programme writes from the order. Advance the clock during an
  eligible order to verify the first write and receipt survive, the next
  operation is blocked, and a later pass leaves the completed work alone.
  Check retry after a transient failure and
  keep the pending file until the result can be read back. Interrupt pending
  file removal after that read-back and retry after expiry. Check that a
  completed order keeps one result and a partly applied order keeps its
  recorded operations, with only the pending file removed on retry.
- **Dispatch and state**. Run toolkit-programme-sweep-workflow,
  toolkit-cloud-workflows, programme-sweep-lease, programme-sweep-store,
  programme-graph-state and toolkit-programme-redraw-hold under repo/tests.
  Check main-only activity and CI dispatch, the issue-close path, a verified
  save and graph redraw, and suppression of the refresh signal on an unsaved
  hold, failed state read-back or a board rendered by a newer Toolkit. Exercise
  the checked-out worker's parent, child and sweep-history validators offline. For
  a compatibility check against private snapshots, keep all data in the
  local evidence store and report only document and result counts.
- **Replacement pull requests**. Run programme-graph-state and the focused
  toolkit-programme-custody checks. Exercise closed unmerged to newer merged
  and unfinished merged to newer open replacements. Verify that bare mentions,
  older pull requests, multiple eligible open pull requests and retired tasks
  leave the tracked pull request in place. Verify that a finished task moves
  only from closed unmerged to newer merged, and that incomplete discovery or
  a changed replacement state leaves the decision for another pass. Confirm
  that review and gate acceptance depend on evidence at the replacement head.
- **Board order**. Run programme-parent-layout and toolkit-programme-state.
  Check Waiting on and In progress with an unblocked assigned or active
  builder and pending owner UAT on an earlier merged pull request. The
  builder comes first and the owed test follows. A submitted, interrupted,
  retired or blocked gate leaves the test current, and a pending owner
  decision takes precedence.
- **Evidence store recovery**. Run toolkit-store, toolkit-store-recovery and
  toolkit-store-recovery-checks against disposable local Git repositories.
  Check that failed pushes preserve commits for retry, a timed-out push is
  read back before resending, and a conflict keeps both copies. Verify that
  retries recheck pending commits and refuse disallowed paths or content.
- **Repository checks**. Run the Toolkit cloud workflow generator with
  --check and the plain-text installer with --workflow --check against this
  checkout, then run the local plain-text and Nixpacks contract checks.

The offline suites use a synthetic GitHub transport. After an approved merge,
the controller records the current graph revision and hash, then observes a
real App-backed sweep on `main`. Record the run and attempt, repository commit,
Toolkit revision, both App token step outcomes, and the footer cleanup counts or
skip reason. Independently read the landed private store commit. For the replacement
case, record the eligible claiming pull request and its head and state at the
time of the sweep. Confirm that the saved child and published board follow that
pull request. If no eligible claimant exists, replacement verification stays
pending. Verify that the saved graph revision advances and that the published
board shows the same graph revision and hash. Use a run at the Toolkit
revision under check. Record a queued run or a held run without a verified save
as pending, even if the workflow is green. A hold with a partial save still requires
the graph and board read-back. Confirm the order above on a
real task with a builder at work and an earlier owner test still owed. If no
such task exists during the sweep, keep the board-order check pending until a
qualifying run.

## Required Impact Pass

Before finishing a change:

- Identify the affected user-facing features, APIs, scripts, data files, generated outputs, and security boundaries.
- Run or add tests for every affected feature path.
- Prefer targeted tests first, then broaden when shared behavior, prompts, parsing, pricing, persistence, export, auth, or CI behavior changes.
- If an affected feature cannot be tested locally, document the reason and the manual or CI check that must cover it.
- Do not replace a missing general test with a demo-only fixture check.

## Baseline Checks

Use the smallest relevant subset for the change, then broaden as risk increases:

```powershell
git diff --check
node --check webapp\static\app.js
python -m py_compile webapp\server.py webapp\postgres_migrations.py scripts\migrate_sqag_storage.py scripts\preflight_sqag_migrations.py scripts\generate_quote.py scripts\start_generate_quote.py scripts\live_ai_basis_chat_smoke.py
python scripts\validate_local_pdf_dependency_usage.py
python -m unittest tests.test_internal_password_auth tests.test_internal_password_auth_webapp
python -m unittest discover -s tests
npm run playwright:ai-stress
npm run playwright:smoke
```

After a change to Python code or backend behaviour, restart the local webapp
server and check `http://127.0.0.1:8765/api/health` before browser testing or
reporting it ready. For their main run, `playwright:ai-stress` and
`playwright:smoke` use a server already answering on their port (8765 by default)
and start their own only when none does.

`tests/test_unused_module_names.py` fails when a top-level function, class or
constant in `webapp/*.py` is named nowhere else in the repository. Remove it with
its last caller, or list it in that test's `KEPT` with the reason.

## Button sizing and placement checks

- Run `python -m unittest tests.test_button_standard tests.test_quote_flow_reliability`
  for the shared button CSS contract and PDF/Excel ready-dialog order and actions,
  including repeated Excel/PDF/Excel switches with separating whitespace nodes.
- In a synthetic local browser session, check Quote Basis row check/X/Re controls,
  Company Profile Load/Save New/More Actions, and PDF ready Close/Open PDF at
  1280 px and 390 px. Capture each group before and after; check 32 px review
  squares, 40 px standard controls, 8 px gaps, 14 px standard text, 16 px padding,
  and 96 px minimum standard widths. Profile action SVGs retain their 15 px width;
  the desktop action column is 168 px and mobile Load/Save New use 4 px inline
  padding to keep icons and text inside their buttons. At 640 px and below all
  targets are 44 px high and review controls are 44 px wide. Check 640 px and
  641 px boundaries.
- Button standard follow-ups: Quote Basis section check/X match the row buttons (size,
  8 px gap, same columns) at every width; the PDF ready buttons sit flush right
  from 500 px to 880 px too; below 380 px the profile actions stack in one
  column and review actions use the full row width, wrapping at 320 px.
- Use keyboard Tab to verify visible 2 px green focus outlines with 2 px offset,
  no clipped rings or horizontal overflow, and Close before Open PDF in DOM and
  Tab order. Verify PDF open/close, Excel order restoration, row include/exclude
  and revision, and profile load/save/menu actions. Other buttons and menu items
  retain their existing styles. Browser geometry complements the text contract.

## Coverage Matrix and CI Scope

The tables below describe coverage selection, not passing test receipts. The
read-only contract `python -m unittest tests.test_ci_coverage_matrix` compares
them with `package.json`, `.github/workflows/ci.yml` and scope-based unittest
skips. It runs through the existing unittest discovery command. No workflow or
branch-protection setting is changed by this contract.

| Feature | Test or suite | Execution and remaining limit |
| --- | --- | --- |
| First Customer entry, selected reference, currency and tax | `tests.test_webapp.WebappServerTest.test_static_next_to_customer_initializes_untouched_commercial_defaults`; `tests.test_webapp.WebappServerTest.test_static_authority_profile_race_discards_late_request_completely`; pricing-startup browser mode | Python discovery and full app smoke; focused visible-only startup mode is manual. State assertions alone do not prove visible labels. |
| Save, reload, Modify, interrupted duplicate and restored pricing authority | Full app smoke; full alpha smoke; saved Modify/restoration Python test | CI selects the maintained full app and alpha commands plus an isolated recovery command. Discovery includes the saved Modify/restoration test; browser selection is not a passing runtime receipt. |
| Upload, basis review and generated XLSX | `tests.test_generate_quote`; `tests.test_quote_flow_reliability`; app smoke | Python discovery and full app smoke use synthetic inputs. No paid inference or customer files. |
| Durable publication, protected XLSX/PDF and rollback, and that a finished quote's files stay as issued when its pricing reference or company profile changes or goes | `tests.test_quote_publication_projection`; `tests.test_publication_owner_subjects`; `tests.test_publication_storage_adapters`; `tests.test_object_pdf_completion`; `tests.test_postgres_metadata_storage` | Python discovery; publication tests use local databases and synthetic object/query adapters. Disposable PostgreSQL migration coverage does not qualify the full publication journey or live Neon/R2. |
| Database work per request (load speed) | `tests.test_request_work` (connection and schema-check rules as tables); `tests.test_request_work_budget` (each route's counts); `tests.test_stored_quote_reads` (the list's counts from 2 to 500 quotes, the bytes and files read ahead, the same answer after every stored change, and that a delete forgets a quote after its rows are gone); `tests.test_one_price_list_per_step` (a price check, a pick, a start and a run each read the pricing reference once, and once more for a row to price later, with the same refusals and the same Excel, which row gets a price from which line, and what each answers when the reference changes while it is at work); `tests.test_pictures_by_name` (an analysis, an Excel or a PDF takes a picture saved on the quote by name, or is refused before it starts; a Re needs none); `tests.test_content_facts` (what may be kept between requests) | Discovery; SQLite always, the disposable PostgreSQL 17 service in CI. Connections, schema checks and object reads are exact on both engines, statements and transaction ends exact on SQLite and, for the routes that only read, on PostgreSQL. Up to 50 quotes on PostgreSQL, where the time to fingerprint 50 large texts is printed. Modelled and wall times are printed, never asserted; live latency is not measured here. |
| PostgreSQL migration and runtime privileges | `tests.test_postgres_migration_ledger`; `tests.test_runtime_privilege_contract` | Discovery with the disposable PostgreSQL 17 service; missing local service is a dependency skip, not hosted readiness. |
| Quotation API startup readiness and composition | `tests.test_quote_api_startup_readiness`; `tests.test_quote_api_composition`; `tests.test_admission_schema_compatibility`; `tests.test_postgres_migration_ledger`; `tests.test_runtime_privilege_contract`; `tests.test_quote_api_auth` | Discovery checks flag-off and staff-only compatibility, pre-listener refusal, support-safe diagnostics, exact proof shape, PostgreSQL roles, ordered migration rollback and retry, and missing or drifted schema. The disposable PostgreSQL 17 service runs the real database controls. |
| Workbook layout and actual rendered PDF | `tests.test_generate_quote` native LibreOffice cases | Discovery after CI converter/font readiness checks. Local renderer skips leave fidelity unverified; XLSX remains the default master. |
| Quote Templates editor (Settings) and the pricing reference's template tag | `tests.test_quote_template_editor_model` (the page's editor model against the Python reader: a problem shows exactly when the reader refuses); `tests.test_quote_template_editor_endpoints` (preview files from the real child process: no converter, a converter that fails, a crash and a timeout; every error reference found in the server log, the tag route's included; 6-a-minute preview limit, admin list layouts and usage counted by pricing reference, `/api/profiles` with no templates and before migration 013, the retired profile template operation and own-layout choice refused); `tests.test_pricing_reference_quote_template` (the tag: kept across row saves in both artifact modes and a save racing a tag write, a tag write changing nothing else, delete, staff answers and exports without it, hostile values, the resolution table); `tests.test_quote_template_generation` (a tagged pack's workbook member for member, a profile pinned to another template changing nothing, a deleted tagged template's note, a former own-layout profile exporting with the workspace default); `tests.test_quote_template_permissions`; `tests.test_webapp.WebappServerTest.test_static_quote_templates_settings_contract`; quote-templates browser suite | Discovery and the direct browser command on a synthetic SQLite database server. The PDF preview is checked only where LibreOffice is installed (required in CI). Screenshots are compared with the approved mockup by hand. |
| Staff release notes (What's new) source and read route | `tests.test_whats_new` (the reader's rules and refusals, hostile characters, the checker on the repository's own `webapp/whats_new.json`, the signed-in route in every auth mode, a broken file's support reference in the server log, the rate limit, nothing under `/static/`); `tests.test_request_work_budget` (the route opens no database connection) | Discovery; synthetic entries only. |
| What's new in the top bar (the bell and its panel) | `tests.test_whats_new_browser` (`scripts/playwright-whats-new.mjs`: B1 to B16 below and the real route); `tests.test_webapp.WebappServerTest.test_static_whats_new_panel_contract` (textContent only, the seen key, the bell's place); `scripts/check_uat_checklist_controls.py` (SI-09) | Discovery runs the browser suite on the internal password harness with a route stub (synthetic text), so the top bar matches live. Screenshots at 1440, 1280, 1024, 880, 520 and 375 px are kept in the run folder and compared with the approved design (INT-SQAG-202612300001) by hand. |
| Staff access, CSRF and protected routes | `tests.test_internal_password_auth`; `tests.test_internal_password_auth_webapp`; internal-auth browser suite | Discovery and direct synthetic browser command; no real credentials or identity-provider calls. |
| AI request routing, privacy and errors | `tests.test_openrouter_gateway`; `tests.test_gateway_operation_lifecycle`; ai-stress browser suite | Discovery and mocked browser transport; request shape does not establish live provider eligibility. |
| Installed source/image/asset identity | Operator comparison against the accepted candidate | Not established by event-head CI. Installation checks require their own read-only evidence; no deployment is performed here. |
| Coverage selection and omissions | `tests.test_ci_coverage_matrix`; `tests.test_ci_test_shard` | Discovery rejects command drift, a changed `Validate app` job or workflow header (against the pinned copy), the usual ways to hide a failure in any CI job (such as `continue-on-error`; not every way: a side job's command that ends in a pipe passes unseen), a job no required check waits for, a job or step condition it does not know, a dependency audit step that differs from the declared one, a broken Python test matrix, a required check that a failed job can skip into a pass, undocumented package browser scripts and unexplained scope-based skips. The shard tests prove the leg split covers every tracked file once and that the exactly-once check fails each blocked case. It does not execute browser journeys or enforce GitHub required checks. |
| Runner apt sources | `tests.test_ci_apt_sources` | Discovery runs `scripts/ci_drop_apt_source.py` on synthetic apt folders laid out as on the `ubuntu-24.04` runner (one-line and deb822 files, commented and disabled entries with apt's own `Enabled:` words, lookalike hosts; mixed files, the main list and a file holding a line or stanza the script cannot read refused with nothing deleted) and fails when a `.yml` or `.yaml` workflow job runs apt-get, `apt`, `add-apt-repository` (or `apt-add-repository`), `scripts/ci_apt_packages.py` or a Playwright system-dependency, Chrome or Edge install without the exact drop step before it. Everything that asks a package server also needs a time limit directly around it, and each job restores the saved packages first. The LibreOffice and Playwright install steps' own commands run on stand-in `apt-get`, `sudo` and `npx` programs: a server that answers, hangs, fails, ignores the stop signal or sends a damaged file; packages saved this week, last week, too long ago, for another runner image or package list, damaged, missing or incomplete; nothing saved after older packages were used; a failed install (POSIX only, so CI). It does not run the real apt and cannot see inside a `uses:` action; the real runner run with that source answering 403 is recorded on the CI task. |

### Declared CI test commands

These are the exact test steps of the `Validate app` jobs, by job id.
`Validate app` runs as four work jobs side by side (`validate-checks`: checks
and five browser smokes; `validate-flows`: the end-to-end quote flow in three legs,
the first with the alpha smoke and the Quote Templates test; `validate-python`: the Python tests in fourteen
legs; `validate-rehearsal`: the rehearsal check in two legs) and the final `validate` job,
which keeps the `Validate app` name, fails unless all four and the four small jobs
beside them (Nixpacks contract, Quotation API spec, Blender helper, release UAT
checklist) succeeded, and proves the
legs ran every discovered Python test exactly once (see CI layout and time
budgets below). `prerequisites` means
`${{ !cancelled() && steps.runtime_prerequisites.outcome == 'success' }}`, and
`prerequisites, leg 1 only` adds `&& matrix.shard == 1`, so a suite that is not
split runs once; `none` means no step-level condition or scope override. No `Validate app` work job or
step may use `always()`: GitHub never cancels a running job or step whose
condition stays true, so a new push could not cancel the older run's work. The
only jobs with `always()` as their condition are the two waiting checks, `validate` and
`quote-basis-click-budget`, which only wait: GitHub counts a skipped job as
passed, and `!cancelled()` would skip them in a run cancelled before they start,
so they must run and fail there. The only step with it is the Blender helper's
last one, which writes a leg's measurements to the summary, also when the leg failed.
Both waiting checks wait with
`node repo/scripts/run-tests.cjs --verify-jobs <job id>` right after checkout,
and each set in that script equals its job's `needs`. Command,
condition and scope changes require review of this table, including any intentional narrowing. Extra shell
wrappers or failure suppression in these steps are rejected by the contract,
which also compares the workflow header and the five jobs with the pinned copy
`tests/fixtures/ci-validate-jobs.yml` (an action may move only to a new full
commit SHA of the same action, so Dependabot updates still pass).

<!-- coverage-ci:start -->
| Job | Step | Command | Scope | Condition |
| --- | --- | --- | --- | --- |
| validate-python | Run Python tests | `python scripts/ci_test_shard.py --shard ${{ matrix.shard }} --of 14 --report _logs/ci-shards/shard-${{ matrix.shard }}.json` | none | none |
| validate | Check every discovered Python test ran exactly once | `python scripts/check_ci_test_shards.py --of 14 --reports _logs/ci-shards` | none | none |
| validate-checks | Run AI basis chat stress smoke | `npm run playwright:ai-stress` | none | prerequisites |
| validate-checks | Run synthetic internal password auth smoke | `npm run playwright:internal-auth` | none | prerequisites |
| validate-checks | Run app smoke test | `npm run playwright:smoke` | none | prerequisites |
| validate-checks | Run isolated app recovery smoke | `npm run playwright:smoke -- --recovery-only` | none | prerequisites |
| validate-checks | Run isolated live generation terminal smoke | `npm run playwright:smoke -- --terminal-only` | none | prerequisites |
| validate-flows | Run minimum internal alpha browser smoke | `npm run playwright:alpha-smoke` | none | prerequisites, leg 1 only |
| validate-flows | Run Quote Templates settings browser test | `npm run playwright:quote-templates` | none | prerequisites, leg 1 only |
| validate-flows | Run end-to-end quote flow in database mode | `npm run playwright:e2e-quote-flow -- --shard ${{ matrix.shard }} --of 3` | none | prerequisites |
| validate-rehearsal | Run redeploy rehearsal check against a local synthetic server | `npm run playwright:rehearsal-check -- --shard ${{ matrix.shard }} --of 2` | none | prerequisites |
<!-- coverage-ci:end -->

### CI layout and time budgets

- `scripts/ci_test_shard.py --shard N --of 14` discovers exactly as
  `python -m unittest discover -s tests` does (same loader, start folder,
  pattern and import path), refuses when the discovered files differ from
  `git ls-files ':(glob)tests/test*.py'` or one fails to load, deals the files to
  the legs by `tests/test-times.json` (measured on CI, longest first into the
  lightest leg; unmeasured files spread by the median time) and runs its own
  files one after another in one process, each file as its own suite run so
  class and module set-ups behave as in one discovery run. Its report lists every
  test id started, the tests a class or module set-up skipped, and seconds per
  file.
- `scripts/check_ci_test_shards.py --of 14` (in the `Validate app` job) fails
  unless every leg reported, all legs ran this commit with the same discovered
  tests and plan, each leg ran exactly its planned files, the legs together
  covered every discovered test exactly once, each file ran only tests whose
  class it defines (a TestCase class imported into another test file runs again
  there under the import's module name, so its ids differ and plain id counting
  misses it), no test failed, every file ran at least one test, every file
  and leg stayed within budget, and no file took more than twice its recorded
  time plus 30 s (see Refresh the times).
- Budgets: 900 seconds of test time per leg and 300 seconds per file, with a
  larger budget for a named file only with its reason in `tests/test-times.json`.
  Every leg is planned at 720 seconds or less, because a slow runner takes up to
  1.3 times as long (`tests.test_ci_test_shard`): over that, add a leg;
  each `Validate app` work job has a 25-minute timeout.
- Refresh the times: take two late runs of `main` whose legs all passed (a run with
  a leg over its budget is never green), download their `python-test-report-N`
  artifacts, and give each file the higher of its two `seconds` in
  `tests/test-times.json`, with the two runs in `source`. Leave a time that is
  within 10 s of the recorded one: it hardly changes a leg, and each line left alone
  is one that cannot clash with an open branch. Look which open branches add a file
  beside a line you change (`git merge-tree`), and change that line once the branch
  is in.
  Never copy one run's numbers: the same file took 350 s in one run
  and 600 s in the next (`tests/test_runtime_privilege_contract.py`, before it got
  faster), and a plan made from a fast run puts a leg near its budget in a slow
  one. A file that was split or made faster takes its times only from runs since
  then. A leg's planned
  seconds are then what it takes when all its files are slow together.
- Record one file's time: a file that takes more than twice its recorded time plus
  30 s fails the `Validate app` check, which names the file and
  `tests/test-times.json`. Give it its new time there: its own line, in name order,
  and no note. `source` names runs only; where a single time comes from belongs in
  the pull request. So git joins branches that each record a time
  (`tests.test_ci_test_shard`), but for two new files with no recorded file between
  their names: keep both lines. A new test file counts as recorded at 0 s in that
  check and is planned at the median time, so one of up to 30 s runs without being
  measured and a slower one needs its time from its first CI run.
- The end-to-end quote flow runs in three legs: `scripts/e2e-quote-flow.mjs --shard N
  --of 3` deals the scenarios by each one's `seconds` (longest first into the
  lightest leg, then evened out by whole scenarios, `scripts/lib/scenario-legs.mjs`), counting the two other suites
  of leg 1 by name with their measured seconds (`otherSuites` in the script: 21 s,
  the slowest of 24 green runs, and 95 s, planned above the 76 s of those runs for the step it gained). `--list` prints a leg's scenarios and
  starts nothing.
  `tests.test_ci_coverage_matrix` fails when a scenario is in no leg or in two,
  and when a leg's planned seconds plus 200 s of set-up pass the 600-second
  limit in `.github/ci-checkup.json`: then add a leg (the matrix, the job name and
  `--of`, in the workflow and its pinned copy).
- The same test fails when `otherSuites` does not name exactly the suites the table
  above runs in leg 1 only, so a third suite needs its seconds first. A suite that
  gets slower counts only once its new time is written there: read it from the
  step's time in about ten recent green runs.
- The rehearsal check runs in two legs: `scripts/rehearsal-check-tests.mjs
  --shard N --of 2` runs that leg's walks and test files, which
  `scripts/lib/rehearsal-legs.mjs` lists with their measured seconds (`--list`
  prints a leg and starts nothing; with no leg it runs everything). A leg's parts
  run side by side, so its planned seconds are its longest place, not a sum:
  walks take `WALKS_AT_ONCE` places, each test file its own. The same test fails
  when a walk or file is in no leg or in two, when a `tests/test_*.mjs` file is not
  listed, and when a leg's planned seconds plus 200 s of set-up pass the 600-second
  limit: then move a walk or add a leg. Refresh the seconds from the logs of about
  ten recent green runs: each part's slowest `duration_ms`, a test file's being the
  sum of its tests'. Use only runs since a walk last changed leg, because a walk
  is slower beside another one.
- Every browser step waits for the step that checks the runtime privileges. The
  contract refuses a condition on that step, or another command in it, also when
  the pinned copy is changed to match: a skipped step would leave a leg with
  nothing to run and a green result.
- Every work job starts its test database with `scripts/start_ci_postgres.py`, which
  tries several registries. The contract refuses a condition on that step, and an
  image, a `services:` block, a docker command (or a program like it) in any workflow,
  besides the secret scan and the Blender helper's two steps, each matched whole in its
  own job (`DOCKER_STEPS` in the test), and an action that is neither GitHub's own nor
  Dependabot's. It does not see a container that a called script starts, or
  a program name written with YAML escapes (`"\x64ocker run x"`)
  (`docs/current-cicd-status.md` has the whole list). After a change to the script run
  `python -m unittest tests.test_start_ci_postgres` (a stand-in docker: the order,
  the digest, the next registry and the final failure).
  `docs/current-cicd-status.md` says how the digest moves on.
- Refresh a scenario's `seconds` from the `"seconds"` lines its runs print in the
  job log: write the slowest of about ten recent green runs. A new scenario
  is refused without one; start with the time of its first CI run.
- Tests that read the local test server wait up to `LOCAL_READ_LIMIT_SECONDS`
  (`tests/test_webapp.py`), because a CI runner can stall a request that saves
  something for several seconds. `LocalRunnerServer` times every request it gets
  (`tests/local_answer_times.py`): when an answer takes over 3 s it prints every
  thread's stack, then the request and its wait, to the leg's log. Read it to tell
  a stalled runner from a slow app.
- Locally, `python scripts/ci_test_shard.py --shard 1 --of 1` runs the whole
  suite as one leg with the same report.

### Browser suite inventory

Every `playwright:` package script is declared, including setup and manual tools.
An `absent` command is deliberately outside direct CI selection and needs a
reason. Indirect rendered checks reached through Python are not counted as a
direct full-suite run. The maintained full suites and isolated recovery mode are
selected by CI. Selection alone does not establish a passing browser receipt.
Do not remove old failing fixtures or narrow their assertions to pass.

<!-- coverage-browser:start -->
| Suite | Package script | Script definition | CI command | Reason or limit |
| --- | --- | --- | --- | --- |
| browser-install | playwright:install | `playwright install chromium` | absent | Setup tool; CI installs Chromium with dependencies through npx. |
| app-full | playwright:smoke | `node scripts/playwright-smoke.mjs` | `npm run playwright:smoke` | Broad lifecycle plus isolated G3 pricing/current XLSX. Expired-job and Customer Next commit checks run in the separate recovery step. |
| app-recovery | playwright:smoke | `node scripts/playwright-smoke.mjs` | `npm run playwright:smoke -- --recovery-only` | Separate process/server/state for interrupted saves, terminal and expired jobs, and pricing-reference commit on Customer Next; avoids broad-run stale-draft contamination. |
| app-terminal | playwright:smoke | `node scripts/playwright-smoke.mjs` | `npm run playwright:smoke -- --terminal-only` | Fresh quote per case; live needs-review, blocked, failed and interrupted polling without reload, separate from broad/recovery state. |
| pricing-startup | playwright:smoke | `node scripts/playwright-smoke.mjs` | absent | Manual focused command: npm run playwright:smoke -- --pricing-startup. Visible first-entry check, not a full lifecycle. |
| customer-summary | playwright:customer-summary | `node scripts/playwright-customer-summary.mjs` | absent | Synthetic Customer summary matrix: first-entry visible reference, currency, tax, repeated entry, reload recovery, pending selection, another reference applied, also after the quote's own changed currency, and the same one chosen again after it changed (their currency, at rate 1, and tax come with them; what staff typed stays and they are asked to check it), a reopened draft whose reference has a new tax (taken, or a typed one asked about once), and held profile responses. Each case waits for the page's last save before its server is asked what it was sent, so a save in flight as the window closes is no failure in any Chrome and a request the check does not know still is; manual command, not yet wired into CI; wiring is tracked separately. |
| ai-stress | playwright:ai-stress | `node scripts/playwright-ai-basis-chat-stress.mjs` | `npm run playwright:ai-stress` | Mocked basis chat and interruption checks; no live provider readiness. |
| internal-auth | playwright:internal-auth | `node scripts/playwright-internal-password-auth.mjs` | `npm run playwright:internal-auth` | Synthetic local staff admission and denial. |
| screenshots | playwright:screenshot | `node scripts/playwright-smoke.mjs --screenshots` | absent | Manual broad-run visual tool using Playwright Chromium; skips the isolated G3 tail. Default full-smoke CI still runs G3. |
| alpha-full | playwright:alpha-smoke | `node scripts/playwright-alpha-smoke.mjs` | `npm run playwright:alpha-smoke` | Native saved edits, reopen, workbook/PDF and protected download checks; renderer dependencies required. |
| quote-templates | playwright:quote-templates | `node scripts/playwright-quote-templates.mjs` | `npm run playwright:quote-templates` | Settings > Quote Templates on a synthetic SQLite database server: admin creates a copy, moves a block past the edge of the visible page and the page follows it (arrow keys and drag), sees the page area's own scroll bars, sees the area end where the menu beside it ends (1366 x 768 and 1920 x 1080, at 30% and 100%) and a clicked low block stay under the pointer, moves the quote date and the project title apart, drags a block below the top section up the order, reads a block on the last row of the top section with the block below it selected (its label and the grey sentence step aside at every zoom), moves a block, adds a table column beside the quantity on a new page column and renames it, sees a page problem, previews Excel and PDF (PDF must render in CI), scrolls only the page area by the wheel and by its own scroll bars, moves Totals a column left with nothing marked to fix and reads the moved title and the date back from the preview Excel where the editor shows them, reads what the print would cut or print too small beside the buttons (free text at the top, a large total, the quote date), saves, sets the default, edits it again, tags a pricing reference in Manage by mouse and by keyboard (saved, deleted-template, failed-save and no-013 states), saves a pricing reference with a template open in the editor and after Settings closed with one open and deletes at the 10-template limit. Quote Company has no template control. Every way out of the editor with unsaved changes only asks; save and delete conflicts between two admins keep the draft and delete nothing unseen, and a draft refused at the limit saves once a place is free; a support code shown on the page is in the server log. An operator gets Settings greyed out and a 403 on the template list, the tag route and preview. Screenshots at 1440/1024/880/375 px go to `_tmp/quote-templates-shots` (`QT_SCREENSHOT_DIR`). |
| e2e-quote-flow | playwright:e2e-quote-flow | `node scripts/e2e-quote-flow.mjs` | `npm run playwright:e2e-quote-flow -- --shard ${{ matrix.shard }} --of 3` | Whole quotes from upload to the Dashboard with a canned AI reply, in live's storage modes in CI (SQLite locally, which the run says). Hand-written quantities, prices, tax and totals are compared with Output, the saved quote and both files as the customer reads them (`scripts/read_quote_files.py`): each line's position, quantity, unit, words and amount as separate fields, the section headings, the rows each Excel total's formula covers, the customer, project number, payment terms, page count, A4 paper (not where Excel prints the PDF), and the exclusions, notes, names and logo in their places. Anything else in a file, an internal cost say, fails. Scenarios: the full flow; mixed priced, Included, priced-later and excluded lines; typed prices through Re and Re-Analyse, with Confirm refused until every line is decided again; a duplicate, its source reopened with the same saved prices and both files, and a changed pricing reference (a copy of the finished quote, a new quote in the browser left open, and a refused copy after a change of currency); a pricing reference whose tax changed (New Quote in a browser left open, a change during Customer and one before the analysis, copies, none of them made while the pricing references cannot be read, and a typed tax that stays with a message to check it, also after a refresh), with the tax line and total read from the Excel; a pricing reference now in another currency and chosen again (SGD to USD with a company profile loaded, USD to EUR without one, EUR to USD on a quote with lines at Output in a page that still holds the old reference, which reads the references again first), with the currency read from the Excel; a pricing reference whose cost changes before the first Confirm and again on a finished quote, then is deleted while the quote is open (the message's own steps end on the new prices; a refresh opens the quote with no old price, and another reference can be chosen); a finished quote whose reference changed, and one whose reference was deleted, opened, refreshed, signed in to again and left with nothing changed (the server's whole quote stays as it was, with its total and files; what staff do change is saved; Download Excel names Confirm for the missing price; typed prices and Included are still there when a deleted reference is added again under the same name); a tax, currency or rate changed on Upload, or by choosing a changed reference again, that Output shows at once in its cards, headings and Excel, with nothing saved by opening Output; a finished quote whose reference has another tax now, which says so when it is opened or refreshed and keeps its totals (not for a typed tax or a quote opened for reading), and opens with the references the page has when their read fails or gets no answer in 8 seconds; a quote of three printed pages; a quote saved before half a cent rounded up, which keeps its amounts on screen and in both files until a price is typed again; an older quote over the PDF page limit that still saves; two 10 MB photos with a booth size from Known details applied; a large logo, then another quote template and a reopen; a company profile with a logo of 1 MB, saved again under its name in other letters and changed by another browser, while the quote made with it keeps its company and logo in both browsers and both files; one quote open in two browsers, where the one behind gets no file until it reopens; and Re-Analyse interrupted by a refresh, an ended session and Logout, on a quote with no payment terms or notes. Add one as data, its `seconds` and small steps in that script; run one with `--only <scenario>`, all of them with no argument. The PDF needs LibreOffice or Excel. |
| rehearsal-check | playwright:rehearsal-check | `node scripts/rehearsal-check-tests.mjs` | `npm run playwright:rehearsal-check -- --shard ${{ matrix.shard }} --of 2` | `scripts/rehearsal-check.mjs` seed (twice on the database server: it saves and selects a synthetic company profile, reuses it on a rerun, and waits up to 120 s for the pricing-reference save), verify (no AI), reopen, live-readonly and the live-data walk (live-readonly with `--manifest`: the `--targets-only` listing first runs with every quote readback answered HTTP 503 by the proxy, as on a fresh copy of live before the bucket copy, and must write the copy ids from the quote list and keep them, then a second run lists the candidates; Pass A with `--download-files --live-quotes --click-budget` reopens the seeded quotes, an Excel-only one included, downloads and hashes their files, checks blocks, booth box and quantity boxes and runs the Quote Basis click probe with its saves answered in the browser, while the harness serves the same rows under a copy service's own session secret (`/__harness/session-secret`, loopback test harness only), so Quote Basis opens locked as on the copy of live and the probe must record the lock (only `recoveryScope` differs) and press Next in Customer before it measures, with the saves of that press counted alone; every walked quote records its lock too; last, a quote whose show name was changed and saved without Next must fail the probe on the copy (`customer.project.show_name` also differs, `copy_only` false) with no write sent, the next quote is still probed, with an app.js that serialises each browser copy twice (put in by the proxy), and must fail every click that changed it, and both failed steps keep their full facts (lock, sizes, budgets, samples, every failure); Pass B with `--expect-files` downloads nothing, compares the recorded hashes with Pass A's and names each picked quote it could not compare, and each other quote of Pass A that is gone, with the reason; a later Pass B, after the pricing reference was saved again, one picked quote saved and one deleted, compares the first by its record, names the other two and must fail on its last step alone; a Pass A and B on quotes withdrawn before the copy must pass by their records, and that Pass A must not walk the quote that verify made after the copy's first list; the Pass A result names each walked quote saved on the copy since that list, and `tests/test_live_e2e.mjs` checks that Pass B refuses such a result before the walk; with database storage, a quote that is still stored but unreadable must fail the last step, picked or not, and `scripts/live_rollback.py` must not keep that result) against a loopback synthetic server behind a logging proxy, once with file storage and once with database storage in live's modes (`tests/disposable_database_mode.py`, which must leave no test database or role behind). With file storage the seed's first two saves behind Next are answered after 33 s and 17 s and must not fail it, and a seed whose save gets HTTP 503 must end at once and say so. The proxy names another client after each sign-in that succeeded, so no walk meets the app's 10 sign-ins a minute on a fast computer; one test signs in 12 times in a minute through it, and shows that forms asked for without signing in are still refused and that a sign-in page without its form is named at once with its status and heading. Live-readonly and the walk must send no write the server sees; in database mode Pass B must leave every `sqag_` table's row count unchanged, telemetry included, while Pass A's downloads add telemetry rows (which proves the count sees them). `tests/test_live_e2e.mjs` covers the quote manifest, the copy ids listing (ids written before any quote is opened and kept when a readback fails, never written over once a quote was made on the copy, the copy script's 50-quote cap, at most 30 candidates), the paid-AI cap and its OK flag, the production-branch guard flag (`--db-guard`, which takes `set-service`'s record for the service under test and requires `neon_api: checked`), Excel-only quotes, the Pass A and Pass B file comparison (a quote with one file compared by its record alone says so, and a Pass A result of other scripts is refused before the walk), a second Pass A on the same copy (it walks no quote made there, a quote live lost is still named, and a missing list or one of another copy stops it before the walk), the click probe's save stub, its byte budgets and click checks, the Quote Basis lock facts (a field only one checkpoint has is a difference even when its value is undefined; a malformed reference digest is named), the browser write guard, the answer a stopped step names for a refused save, and the page checks. `tests/test_live_feature_run.mjs` covers the write guard of the feature run on live (`scripts/live-feature-run.mjs`): every write route of `webapp/server.py` has a rule, what may leave in each state of the run, only the run's own items, only under the sign-in that made them, the OK and its recorded comment, one AI ledger for all runs of one OK, the item list, an answer lost on the way (any 5xx), an answer that does not say in the app's own words that an item is gone (any other 404, or a 200 without the item: the item stays on the list and the next clean-up deletes it, and a step that checks a delete fails), a 200 to a delete that is not the app's own, such as a sign-in page (a read then decides; an item still there is named in what is printed, and the next clean-up deletes it once), an item the app refused to make, clean-up (also of an item that appears late), the sign-ins taken out of the environment first, the result lines, nothing unguarded within a step's reach, and a browser with no network of its own (175 ways a page sends as it goes away reach the app 0 times, and do reach it without the guard). Steps that compare the page, the server and the files (a quote's header and totals, each row's quantity and amount in the Excel and its amount in the PDF (in the workspace's own default template only the words, the totals and the amounts, all in one column, as an admin may lay that one out without a quantity or with a narrow description), the PDF's link, a deleted quote's Excel, a copy's payment terms, Re, another template) are run there on made-up pages, with one planted fault for each thing they check; what an AI's words decide must read NOT RUN and leave the line as it was. What live's own settings decide must read NOT RUN with the reason too: a full list of quote templates, and, in a file that the workspace's own template lays out, its fonts, words such as "cost", a typed text or payment term it does not show and a row broken over lines, each after the step's other checks; a missing row, amount or total, a price list's remark, a live formula or a lost save there stays a fault, also where that template itself holds the word or figure that is lost (a row of the PDF needs a line of its own, with the start of its words and its amount). `tests/test_live_feature_run_app.mjs` and `tests/test_live_feature_run_stops.mjs` run it against the app itself with file-backed database storage. The first has a whole run (its made-up analysis has the booth's size, lines of the price list, one that needs a typed price, and lines to be priced later; a second quote for each sign-in, in another currency and with no AI, has an unanswered question, a line with no size, two notes and typed prices), with each line that reads PASS and PART named, and staff's default template is one without a quantity and with a narrow description; the second has a run stopped half way and cleaned up twice, one started straight and stopped by Ctrl+C that takes its items away itself, one stopped while it signs in, and what the screen says to clean up with before anything is made, and a run with a save over the request limit whose box does not count, one refused because another person saved first whose box fails the run, one that is answered 502 after the app saved it, two whose AI ledger can no longer be read (one of them on a full list of quote templates), which take their items away and are no pass, and extra steps that go for a staff quote, one through the page and one past the guard; each time every item staff had before must be the same, byte for byte, and no sign-in or customer name may be in what the run writes. `tests/test_rehearsal_design_file.mjs` runs profile `design-file` of the rehearsal check on the app with a stand-in for the 3D helper, and the AI provider (`tests/design_file_harness.py`; made-up files, nothing paid): with the helper stopped a `.blend` must be refused in the app's own words, on the page too, with nothing asked of the AI, and a picture analysed; with it on the `.blend` must be read with the sign that says so, get its size and be booked; an app that takes no 3D files must read "3D upload not switched on: not tested" with exit code 3, never a pass; a helper that was not stopped must fail the check; the case of every release, with the helper on, must ask the operator nothing and the helper and the AI once each; and one started straight and stopped by Ctrl+C must write its result, say that the helper may still be off and book the analysis it did not wait for. The time a 3D file gets, the words and the made-up booth's size must be those of the app and of the helper's build, and with a moved clock a 3D analysis is waited for as long as the app waits and a picture's fails after 4 minutes. It also runs the first steps of the live feature run there: the `.blend` must go on a quote of each sign-in, get its size in the admin's one analysis and be taken away again; with the helper stopped the step must fail and say so, unpaid; and when the release's settings name no helper, nothing may be sent and UP-02 must read `PART` with "3D upload not switched on: not tested". On Windows the feature run's PDF is made by Excel, whose fonts are not live's, so the lines that need the PDF (XP-02, XP-06, RU-02 to RU-04, DB-15) may fail there only. `tests/test_neon_branch_guard.py`, `tests/test_rehearsal_database_url.py`, `tests/test_copy_live_objects_to_rehearsal.py`, `tests/test_live_rollback.py` and `tests/test_rehearsal_map.py` cover the guard (a fake production host is refused, and so are its per-compute hosts and an endpoint named in `options` or `sslsni`; a project-scoped Neon key, refused a project listing, confirms the project by the map's `neon_project_id`, through a fake Neon), the guarded writes of a rehearsal service's database URL and the guarded migration steps (a URL that failed the guard, is not on the guarded endpoint, or that Neon's API did not confirm reaches no Coolify call and runs no step), the guarded rights on a schema-only branch's database (live, another branch and a branch with data are refused, and only live's own rights pass), the copy script (which refuses the same unconfirmed result and copies every id of the listing's ids file; its real query runs read-only on the Validate job's disposable PostgreSQL against rows the app's own writer builds, and must take exactly the listed quotes' uploaded files, published quote files and named profile layouts), the rollback (it keeps the candidate only for a Pass B result of live's host taken after the switch; a stop at its very first step counts as begun; the record of a run that began, a finished one too, is never written over, also when another start wrote it after this one's first look) and the map's `production_guard`. The real runs target the rehearsal, the copy of live (Pass A) and live (Pass B) from the laptop. |
| owner-uat | playwright:owner-uat-basis | `node scripts/playwright-owner-uat-basis-repair.mjs --lines=24 --latency-ms=800` | absent | Operator tool; bounded rendered variants also run indirectly in focused Python tests. |
| click-budget | playwright:click-budget | `node scripts/playwright-basis-click-budget.mjs` | absent | Runs in its own CI job, Quote Basis click budget: test, which the required Quote Basis click budget check waits for, not in Validate app; counts the work each Quote Basis tick or X causes on a real-sized quote, then on the same quote reopened at the largest real quote's size. A click on a line whose Output row was deleted may save the whole quote once; beside it, one on any other line may not. |
<!-- coverage-browser:end -->

### Intentional scope skips and receipts

No validation-scope exclusions are declared. This empty table is checked against
all test sources for scope-based decorators.
The exact predicate and reason are checked without importing or running the
affected tests. Host/dependency skips (Node, Playwright, PostgreSQL, renderer,
fonts, WebP, symlink and filesystem support) are separate runtime limits; they
must appear in the run receipt and cannot silently become scope exclusions.

<!-- coverage-skips:start -->
| Test | Predicate | Reason |
| --- | --- | --- |
<!-- coverage-skips:end -->

For each candidate qualification, retain the exact command and candidate identity,
test count, failures/errors, skip count and named skip reasons. Report zero
unexpected skips only after comparing the actual runner output with the scope
table and available dependencies. Required PostgreSQL/native-rendering checks
need zero skips on their provisioned CI host. This static contract is not a
runtime skip-receipt collector. Full recovery, installed identity, live provider
eligibility and hosted storage remain unverified until their own evidence exists.
When workflow selection changes, update this matrix and
`docs/current-cicd-status.md` together. Required-check/ruleset changes belong to
the owner-approved CI lane.

## Feature Coverage Guide

- Disabled quote admission: Run
  `python -m unittest tests.test_api_catalogue tests.test_quote_api_contract tests.test_quote_api_auth tests.test_quote_api_tenancy tests.test_quote_api_hardening`.
  `tests.test_api_catalogue` checks the feature catalogue, the one place the API
  operations are listed: the permission bit each operation has held in stored keys
  since migration 012 (a swap or removal fails), routes that match the earlier
  hand-written table on valid and hostile paths, entry checks (staff-only and
  confirm-first unless an entry says otherwise), handlers that resolve, and body
  shapes that agree with the OpenAPI spec.
  These exercise exact HTTP methods/routes, separate default-off flags, raw
  singleton token grammar, fixed dummy comparisons, scope, rotation/revocation
  and inclusive expiry, shared admission throttling before registry/hash,
  internal/service closure, real staff login/session/CSRF and no accepted work.
  Hardening regressions cover normalised double/triple-slash and absolute-form
  v1 access-log canaries through pure projection and actual loopback HTTP,
  registry record ID cross-checks, closed registry-exception codes, duplicate
  staff Cookie headers, a fixed domain-separated verifier vector, disabled
  Platform launch mode, the internal role allow-list and missing Origin/Referer.
  Each boundary must fail its focused test when its guard is removed in memory;
  the log canary tests must also fail against the original raw-target check.
  Synthetic context-required consumers cover tenant/workspace/exact-owner/caller
  and staff/service separation across request/job states and resource kinds.
  They do not implement or qualify repositories, durable work, resource expiry,
  database rotation, shared quotas or artifact delivery. Mutation controls must
  fail when flag, scope, ownership, CSRF, internal-route or readiness guards are
  removed, or the dummy comparison is skipped. Keep internal-password auth,
  webapp and identity-continuity, runtime privilege and profile permission packs,
  plus the protected webapp/Platform regression preview. Existing full discovery
  includes the admission, tenancy and hardening modules; there is no new CI job,
  secret or deployment action.
  Browser/native and installed-host qualification remain separate; no visible UI
  or browser transport changes are made by this admission slice.

- Quotation API contract proposal: Run
  `python -m unittest tests.test_quote_api_contract`. The standard-library-only
  module reads the contract document and the generated spec, takes operations,
  states, the forbidden field list and the schema checker (`webapp/api_schema.py`)
  from their code owners, and uses in-file fake gateway, clock and storage objects. It checks example schemas, recursive closed fields,
  forged authority/query rejection, estimate wording, decimal money, unresolved
  nulls and labelled subtotals, optional admin-set tax, safe error shapes,
  idempotency replay/conflict/expiry, owner isolation, confirmation, closed state
  transitions, endpoint agreement, JSON/XLSX/PDF contracts and sandbox limits.
  Exact service request fields, required confirmation revisions, per-operation
  authentication, staff-session/CSRF reservations and authenticated staff-row
  pricing on the shared endpoint are pinned against the actual schemas. Direct
  boundary tests cover money/rates, units, notes and polling independently of
  arithmetic. Migration wording, priced revision visibility and response evolution
  are checked too. Run `python -m unittest tests.test_sensitive_fixture_scan` for
  the path/category-specific documentation exceptions and secret-marker controls.
  It proves no real HTTP admission, authentication,
  durable queue/recovery, media limits, artifact privacy/fidelity or retention
  execution. Those require later implementation tests and independent review.
  Existing discovery includes this module. Browser and owner UAT are not required.

- What a plan could change: Run `python -m unittest tests.test_plan_limits` after a
  change to `webapp/plan_limits.py`, to a limit it lists or to a safety limit shown in
  `docs/plan-limits.md`, and `python scripts/build_plan_limits_page.py` to write the
  page again. It holds today's values written out once, refuses a number outside its
  range or on an entry nothing keeps to, and finds a listed limit written as a plain
  number in `webapp/*.py`, a page number in `app.js` or `index.html` that differs from
  the list or is a further copy, a new `SQAG_` setting with LIMIT, MAX or QUOTA in its
  name, and a new constant named `*_LIMIT` or `*_PER_` a minute, day, workspace, quote
  and so on. It cannot see a plan limit under another name, such as `MAX_PROFILES`.

- Generated Quotation API spec: Run `python scripts/build_api_spec.py --check`,
  `python scripts/check_api_compat.py` and
  `python -m unittest tests.api_spec.test_api_spec_generation tests.api_spec.test_api_compat`.
  These run only in the fast `Quotation API spec` CI job: `tests/api_spec/` has no
  `__init__.py`, so Validate app's discovery skips it, and
  `tests.test_api_catalogue` checks the job still runs every module there. They
  check the committed spec is exactly the generated one, a stale file fails the
  check, a server limit change reaches `x-limits` and its schema bounds with no
  other edit, error codes, states and new entries come from their owners, every
  example matches its schema, and one fixture per blocked change kind fails the
  compatibility check while each allowed kind passes (the create body's one-of
  rule is compared as sets of alternatives: a tightened rule fails, an added or
  reordered branch passes, and a response rule cannot loosen). After changing the catalogue
  or an owning constant, run `python scripts/build_api_spec.py` and commit the spec.

- Quotation API caller shapes (default-deny): Run
  `python -m unittest tests.test_api_projection`. The basis and estimate lines in
  the spec are built from the features' own field definitions (`DRAFT_SYNTHESIS`
  basis lines and line items) by `webapp/api_projection.py`. It checks that a new
  unmarked feature field reaches the staff view only (the generated spec does not
  change and the projected caller object leaves it out), that a field marked for
  the service caller appears as an optional field and passes the compatibility
  check, that AI confidence, pricing keywords, forbidden names and names with an
  internal word in them (in any case, separator or plural form, run together or
  with a capital inside the word) cannot be marked or
  published by rename, that projected
  outputs of a synthetic draft hold only published keys, no internal values and
  match the spec, that estimate wording and `price to be discussed` stay exact, and
  that the create input takes exactly the design kinds the model intake reads, a
  kind added to the intake reaching the spec as an additive change and a kind
  listed without a reader being refused plainly. Existing
  discovery includes this module. Browser and owner UAT are not required.

- Quote application service (requests, durable jobs, receipts; migration 014): Run
  `python -m unittest tests.test_quote_service tests.test_generate_quote_blank_tax`.
  The same cases run on the SQLite fixture and, with the disposable PostgreSQL 17
  service configured (`SQAG_TEST_POSTGRES_*`), on PostgreSQL connected as
  `sqag_runtime` with only migration 014's grants. They walk the closure matrix
  (every command by request state, for the owner of each caller policy, another
  owner, another tenant, a read-only key and a suspended workspace) against a
  table written out from the G0 plan; replay (same body returns the first
  receipt with no second job or paid call, changed body conflicts, expired key
  answers RESULT_EXPIRED, revoked authority refused before replay); racing
  creates with one key (service and staff; on PostgreSQL a staff twin that
  commits between the receipt read and insert is replayed after the
  unique-key retry), racing drafts and racing runners; the store refusing every
  request move its caller policy's table forbids; staff working in an active
  non-sandbox workspace while service callers need a sandbox one; paid-step
  recovery (a drafter that raised or a worker that died after the paid mark ends
  RECOVERY_REQUIRED and is never called again, even on its last claim, unless it
  is a service job with no spend attempt: see "Quotation API service spend"); unpaid
  reruns capped at three claims, each after its wait; late workers after a reclaim or after expiry;
  the expiry sweep, which takes stored inputs of any shape (text that is not JSON is logged by request
  id) and keeps only a known media type, size, SHA-256 and version id of each design; and the tenant's
  captured tax reaching the exporter, blank
  as None. The generator test checks every render path drops the tax rows for
  an explicit `"tax": {"blank": true}` and keeps them otherwise. Nothing in the
  app calls the service yet, so browser and owner UAT are not required.

- Shared feature cores (normalize pricing, quote job guards with the draft, the
  generator run split from publication): Run
  `python -m unittest tests.test_staff_paths_unchanged tests.test_request_work_budget`.
  The first drives the normalize route, draft, basis chat, generate and
  generate PDF jobs over HTTP on the SQLite publication fixture with synthetic
  inputs (refusals one and two at a time, a fake provider, a stale draft
  version, a generator crash) and compares every status and body, byte for
  byte, and the hash of every forensic evidence record with
  `tests/fixtures/staff-paths-golden.json`, recorded on the base before the
  cores were shared. Ids come from one counter, wall time is frozen, and the
  app revision and the layout workbook's zip container are pinned to
  host-independent values and the pricing catalogue file keeps Linux line
  ends, so nothing is masked and Windows and Linux give the same bytes. It
  also calls each core directly and checks it gives what its route gives, that
  no staff path writes a quote service row, and that a storage error and a
  missing profile layout inside the render reach the generate job's answer
  and forensic run as before. Re-record only for an intended staff response
  change, with the reason in the PR:
  `python -m tests.test_staff_paths_unchanged --record`. The browser suites
  cover the staff screens; owner UAT is not required.

- Quote service feature steps (`webapp/quote_steps.py`): Run
  `python -m unittest tests.test_quote_steps tests.test_request_work_budget`.
  A synthetic request walks create, draft (fake provider), confirm, price and
  export to completed through the real `QuoteService` and `QuoteJobRunner`
  with the real staff cores, on the SQLite publication fixture and, with the
  disposable PostgreSQL 17 service, as `sqag_runtime`; a straight-through
  request with blank tax reaches the generator as `"tax": {"blank": true}`.
  It checks the priced rows equal the normalize route's for the same basis,
  the generator gets the brief the staff render core builds, no staff quote
  session, publication or generation run is written, and each row of the step
  outcome table: unusable design files, pricing reference and quote detail
  refusals before any spend mark or provider call, each draft refusal's code,
  provider failures through the real gateway and transport with only the HTTPS
  opener faked (a timeout, 5xx or 429 and no or a malformed credential end
  `RECOVERY_REQUIRED` and never send twice; an unusable reply ends
  `ANALYSIS_FAILED`; no connection open at the send), the same for a
  synthetic 13-page render PDF's batch and synthesis sends (no connection
  open at any batch send), worker deaths never
  calling twice, export pricing refusals, export reruns after a generator
  crash or storage error, and unmapped results raising. The real
  generator case pins that an analysis with no measured unit gives no catalogue
  price, so the export asks for confirmation. The budget rows "service draft step", "service
  price step" and "service export step" count each step's database work, with
  no connection open during the paid analysis or while the generator runs.
  The SQLite export budget includes one statement and one transaction end
  to read the selected company pricing reference's current template tag.
  Nothing in the app calls the
  steps yet, so browser and owner UAT are not required.

- Pricing-reference startup and first Customer entry: Run
  `python -m unittest tests.test_webapp.WebappServerTest.test_static_next_to_customer_initializes_untouched_commercial_defaults tests.test_webapp.WebappServerTest.test_static_authority_profile_race_discards_late_request_completely`
  and `node scripts/playwright-smoke.mjs --pricing-startup`. The bounded browser
  mode uses isolated synthetic local data and checks the existing selected name,
  source badge, reference currency and tax before Settings is opened. Retain
  non-default currency/tax, repeated entry, saved/recovered/pending ownership,
  first-load rendering and stale-response negative controls. No live provider
  or hosted service is used.

- Synthetic hosted-validation verifier: Run
  `python -m unittest tests.test_internal_alpha_hosted_validation_verifier`.
  Keep each fixture in a unique short `iav-` temporary directory under the
  existing owned test root, so nested verifier run directories do not exhaust
  Windows path capacity. Retain the metadata-only output assertions, blocked
  readiness checks and registered cleanup. Configuration metadata must include
  the current server auth variable names and classify staff aliases, identity
  bindings, the login password and the signing secret as host-secret-manager-only;
  no values are emitted. These checks use synthetic local
  services and do not establish live hosted readiness.

- Optional internal identity bindings: Run the template cases in
  `tests.test_webapp.WebappServerTest`,
  `tests.test_internal_alpha_hosted_validation_verifier` and
  `tests.test_internal_password_auth_webapp.OptionalIdentityBindingsDeployTest`.
  The template matrix accepts omission, empty and the approved marker, rejecting
  other markers, raw JSON and secret canaries without echoing values. Retain
  generic scans even when the binding is absent. Runtime tests mock dependencies
  and exercise preflight and the actual startup auth guard for absent, empty and
  `[]` bindings; malformed, duplicate and oversized values still block. Supplied
  legacy IDs remain unchanged and Platform mixed configuration still fails.
  Metadata omits the binding from required names but retains both secret-only
  vocabularies, with the legacy fixture and a separate no-binding scenario.
  A mutation that requires the key again must fail the omission regression.
  Also run password policy, HTTP, identity-continuity, publication-owner and
  production-readiness suites. These offline checks qualify file and synthetic
  runtime behaviour, not host settings or installed readiness.

- PDF references for quote analysis: run the focused draft request and gateway
  tests, then run the internal-password browser harness to check file admission.
  The app accepts up to 48 MiB per PDF, 128 MiB for the one 3D file, 128 MiB across reference files and 96 PDF
  pages per quote. PDFs over 96 pages together are refused when they are added
  (the browser reads the count from the file) and again by the quote save and the
  analysis. A PDF the browser cannot count in 2 seconds is left to the server, and
  one the save cannot count in 5 seconds is left to the analysis. The server reads
  PDFs in a program of its own that it can end
  ([who may take what, and what happens to each kind of PDF](ARCHITECTURE.md#reading-uploaded-pdfs)):
  an analysis stops, before any AI call, when one PDF takes over 10 seconds to count, one page
  over 60 seconds to draw, its PDFs over 180 seconds in all, or a page more memory than allowed. After a change to
  `webapp/pdf_pages.py` or its limits run `python -m unittest tests.test_pdf_reference_limits`,
  and measure on the rehearsal copy: the time of an ordinary count, a dense plan (300,000
  strokes on one page are drawn, a million refused), a page
  of 12 photos of 12 megapixels (drawn whole), a progressive JPEG of 112 megapixels (refused, or drawn whole), and other staff's pages while one crafted PDF is analysed. A quote that already held more pages still saves and duplicates; only
  adding a PDF to it is refused. Draft save and
  analysis carry base64 JSON, so test both requests through the deployed ingress
  with a synthetic PDF over 16 MiB before rollout. Check that a multi-batch analysis includes every source page, a failed
  batch returns a support reference without a draft, and usage distinguishes
  measured tokens and OpenRouter-reported cost from sends with unavailable
  usage or cost. Keep this check separate
  from customer documents and the live AI provider.

- Quote basis, `Re`, AI parsing, or basis UI state: follow `docs/ai-basis-chat-test-playbook.md`, run the mocked tests, and run `npm run playwright:ai-stress` when practical.
- `Re` message route (one AI route, three outcomes): run `python -m unittest tests.test_ai_basis_chat_stress tests.test_ai_response_contracts tests.test_openrouter_gateway` and `npm run playwright:ai-stress`. `ReviseLineRouteTest` sends each case through `create_job` with a mocked provider: the owner and agent UAT phrasings ("change to 30", "quantity should be 30", "Change the wording to: ...", Re to another catalogue item, the AI logo line), the G0 walk rows, the answer and clarification outcomes, and every reply rule that refuses (with one log entry naming the rule and one reference). Requests refused before spend (empty, over 1,000 characters, a stale or forged selector) make no AI call and no spend claim. Requests without a selected line are refused the same way (Re has one route and one model). A new reply rule or outcome gets a row in its table.
- `Re` reply to the AI's question (Re slice R3): run `python -m unittest tests.test_revise_continuation`. `ReviseContinuationTest` runs the closure matrix through `create_job` with a mocked provider and an injected clock: a two-turn reply with the first pair in the prompt, a chain of three replies and the fourth refused, and each refused continuation (other row, changed row, expired, restarted process, a parent with no question, a non-Re parent, forged or malformed ids, another quote, another user or workspace, signed out) with no AI call and no spend claim. It also covers numbers only operator turns may state, a retry with the same job id, a failed reply leaving the question open, hostile earlier turns kept as data, a payload-supplied conversation dropped, and the expiry sweep. `ReviseContinuationBrowserTest` runs `tests/revise_continuation_browser_harness.cjs` on the real app.js Re functions: the reply goes with the latest question only, every drop point (clear, other line edited, other quote, output rebuilt, refusal), saved state in the new and old shape, and invalid saved notices. A reload while a reply runs keeps the question: the saved Re operation holds the asked job (`continuesJobId`), so a reply that then fails, before or after the server took it, or is empty, unreadable or no longer on the server, leaves the question open as without a reload, while the refusal text or an answer ends it and the reply is never sent twice; an operation saved without the key still loads with no question, and a malformed key is refused. `tests.test_revise_apply_browser` also reloads the page in real Chromium while a reply to a question is held and failed, then checks the next message still goes with the question.
- `Re` Apply reaching the quote: run `python -m unittest tests.test_revise_apply_browser` and the Apply test in `tests.test_webapp` (`-k line_revise_preserves`). Apply changes the selected line and its one quote row together (`applyRevisedRow`): with two rows it refuses as stale and writes nothing; with none, Output builds the row from the line as before. The row keeps only a price it already held, checked against the row before the change (`revisedQuoteRowForApply`): a typed price and Included stay through a wording change, also when a catalogue line becomes another item; a catalogue price stays for the same item; a new unit, another item and a price to be discussed ask again at Confirm, which gives a listed item its own price; a unit alias (m2, pcs) is no change. A changed size drops Est. Include and Exclude go through the line's own tick (`commitBasisTagPlan`). A line ticked back in keeps its tick through Re, as through a typed size: saved as excluded until Confirm, which restores the price only while the tick still matches. The preview shows each size before the wording, and says what its price will be (`revisedLinePriceText`). The browser test walks Apply, Confirm, save, reopen, a second Confirm and Excel on own, hand-priced, catalogue, renamed, Included, price to be discussed, excluded and standard rows with siblings compared, then runs the price rule's table on the page's functions and the server's own check. A new price kind or change gets a row in that table.
- What a line changed in `Re` prints, and its item: run `python -m unittest tests.test_revised_line tests.test_revised_line_on_the_quote tests.test_re_prints_browser tests.test_revise_apply_browser tests.test_known_details`. A line changed in Re prints its own words (`own_words` on the line; `printed_words` on the server, `outputCatalogDescription` on the page), and its item is decided by those words alone (`webapp/revised_line.py`): a listed item is the line's only where its name stands in the line whole, in order and unbroken (a colour or a size behind it is fine), and the rest of the line holds no word that denies, removes, replaces or leaves a choice, whatever it belongs to, and nothing that carries the name on (another size, code or colour right beside it, a word right behind it, a part of the name said again); else staff are asked. So it is the same item, the one other that fits, or none with at most five offers; where an analysis of the same words would leave the item open, so does Re. Where staff give the line another unit, in Re or by their yes in Output, `own_unit` says so and Confirm measures the size in it (`measured_unit_of`) for as long as the line has that unit. Re reads the price list before its answer is paid for. `tests/fixtures/revised-lines.json` holds the wordings with the item each should be; a change of the rule is measured there. The browser test walks the preview's sentences, Output, Excel, PDF, a second Confirm, an X and its tick, another browser and a copy; the question Output asks when typed words are another listed item (`OutputItemQuestion`, the same rule through `/api/line-items/listed-item`); a quote in another currency than its price list; and, for every road to a price, that Confirm gives what the preview said, also where Re finds an item for a line that had none, or with another unit, and that a typed price on a line to which Re only added words outlives a Re-Analyse.
- PDF batch measurement retention: run `python -m unittest tests.test_basis_quantity_retention`.
  The offline transport probe covers single-call and observation/synthesis paths with
  explicit object quantities and units, lossy observations, and unmeasured descriptive
  rows. Prompt checks require object/location associations, separate dimensions,
  coherent linked measurements and no invented defaults. Compact notes keep quantities
  and units with their object/location within a per-page budget derived from the batch
  response limit, reserving 20% for JSON overhead and escaping. Check full and partial
  batches and a changed limit. Synthesis permits floor area derived from stated booth
  dimensions and services genuinely priced per lot in the catalogue. Fake responses establish
  request and normalisation behaviour, not live model takeoff accuracy.
- Default booth-dimension reminders: run `python -m unittest tests.test_basis_dimension_contract`. Preserve structured row IDs, measurements, catalogue authority, notes, order and confidence through full Analyse, finalisation and review. Repeated reminder insertion must be stable; distinct physical rows sharing a catalogue item remain separate, and unmeasured rows must not display an invented `1 lot`.
- Known details box: run `python -m unittest tests.test_known_details tests.test_known_details_browser`. Code never reads the booth size out of the box: the AI returns it as `project.staff_booth_size` (W x D or area, stated clear, unclear or none) in the existing draft reply, and the server offers it only when stated is clear, the size is in range and its numbers are written in the text (`93 sqm`, `93m²`, `8000 x 9000 mm`, `1,200 x 900 cm`; 930 or 193 never match 93). Mocked replies cover every G2 reproduction (a booth area plus another item's size in one phrase, brackets, ` / `, dashes, bullets, full-width marks), a size not in the text and an unclear reply (the AI's drawing size is kept with one Confirm note asking staff to state the booth size on its own), an out-of-range size note (only for numbers staff typed; an invented size is unclear), and the strict schema (bad enum, extra key, negative number refused; older replies without the field still pass). The offer is a proposal with Apply and Discard (owner decision INT-SQAG-202611190008): nothing applies before Apply; the proposal carries the same reply re-normalised and completed with the size applied (Unmatched pricing offers kept with a quote session), and Apply merges its differences into the current basis line by line: resized full-floor sqm lines (a line as large as the AI's booth, its unit any square-metre form, is the floor where its price list section, or with no item or one the draft refused the section staff see it in, is named for floors, or where its words give the booth's own width and depth and both sides are over 4 m; it is not where its words work out that area from another size, as `Two 6 m runs, each 3 m high` does 36 sqm; a line left as drafted and each line resized are named with their section under Analysis Findings; a size card an earlier build made without this check is dropped, `tests.test_saved_size_card`; `tests.test_staff_lines_reach_excel` follows Apply to the Excel and holds an API quote to its drawn sizes; Est. kept if predicted, partial area lines as sized; a width x depth of the AI's booth in a resized line's own words becomes the applied size, also in a name in square brackets (`[ Raft 8m x 9m ] - open cell`), while a catalogue name, the line's own or any other in the pricing reference, keeps its words, and an area inside the item's own name (`felt sheet up to 100 sqm`) keeps its number; where the booth goes past a size in that name, up or down, the line loses its item and price, the item is offered first among its possible matches and a finding names the line, unless staff typed a price (owner decision INT-SQAG-202612250013, `booth_passes_an_area_in`; `booth_sizes_in` reads each size of the name by itself, and leaves out a height between the two sides: `8mW x 4mH x 9mD` is 72 sqm; one in front may be the letter of a hall, so both readings count: `H.4m x 8m x 9m` gives 72 and 32 sqm, `Hall H 6m x 6m` 36 and `H 4m x 8m wall` 32; the same goes for a height behind a number that may be a count: `2 x 8m x 4mH x 9m` gives 16 and 72) (an area unit right after it, as in `8m x 9m2` or `8 x 9 m2`, goes with it, the short form `8mx9m` is read too, a stated area of the old size is rewritten in sqm, never m2, and an area-only size is written once where the line states it twice side by side: with only spaces or `=` between the two, or another mark but never `+` or `&` when the second one ends its phrase, either of them alone in its own brackets or not, so `8m x 9m, 72 sqm` reads `96 sqm`; anywhere else the size is written in place, even if the line then states it twice (`Raised platform 96 sqm + ramp, 96 sqm`, `Carpet flooring 96 sqm for 96 sqm`), so no word or joining mark is lost and no other count moves to the front, where the server reads the line's; a written size stays its own number and never reads as a catalogue name, so writing it never blocks a draft: it gets a space after a sign or digits it would join (`- 96 sqm carpet`, not `-96 sqm carpet`, which is refused), no copy is left out right after one, and where a written `[96 sqm] - grey` would newly open the line it is `(96 sqm) - grey`, while a drafted `[8m x 9m] - grey` keeps its square brackets with the new size in them; a number, unit or bracket pair is read and written whole (`1,200 sqm` is never 200 sqm, `(8m W x 9m D)` and `8m x 9m (W x D)` go as one, as do a size with a name on each side, `(8mW x 9mD)`, `(width 8m x depth 9m)`, `(W: 8m x D: 9m)` and `(8m [W] x 9m [D])`, while a side word that belongs to the next word stays, as in `8m x 9m wide plank`, unless a joiner or the row's own catalogue name follows it (`8m x 9m deep x 100mm high`, `8m x 9m deep x2 layers`, `8m x 9m deep needle punch carpet`), and a W, D or L that stands apart from its number stays with the words it belongs to, a word in front of it (`Zone W 8m x 9m platform`) or a word after it (`8m x 9m L shaped`), unless both sides have a name, and so does one that a mark ties to its word on either side of the size (`R&D 8m x 9m`, `Food & D 8m x 9m`, `Booth #D 8m x 9m`, `Hall-D 8m x 9m` with a dash of any length, `8m x 9m w/2 layers`, `8m W x 9m D/ramp`) or that stands in a pair of lone letters (`R & D`, `L and R`, `Halls A to D`, `Halls A - D` with a dash of any length, `Zones A or D`, not `Carpet for W 8m x 9m`), while a mark that joins it to no word, such as a closing quote, a full-width bracket, `...` or a `/` before a number, leaves a named size whole (`"8m W x 9m D", grey`, `8m W x 9m D/100mm high`); it goes with the size where it opens or ends its phrase (`W 8m x 9m platform`, `8m x 9m D, oak`), after a number, a code or a size word (`Hall A1 W 8m x 9m`), and before a joiner, another measure, another lone letter or the row's own catalogue name, while finding a size never depends on this (`8000 x 9000mmD` is a size); where a word or number stays between a written area and the row's own name, the area keeps brackets, so no drafted word is hidden (`(96 sqm) w/ 5mm, grey loop`), unless what stands there is only the new size said again (`8m x 9m, 72 sqm needle punch carpet` reads `96 sqm needle punch carpet`); `height 4m 2 open sides` states no area), and a size that opened the line leaves no loose joiner in front: `8m x 9m / 72 sqm carpet` reads `96 sqm carpet`, `8m x 9m + ramp` reads `(96 sqm) + ramp`, and `8m x 9m of grey carpet` or `8m x 9m A-frame wall` keeps no size in front, while a hyphenated word that starts like a joiner is a word (`96 sqm In-fill floor board`); a drafted `72m2` reads `72sqm` before Apply too, except where the pricing reference writes it that way; a matched line keeps a mark that says something after its catalogue name (`+`, `&`, an opening bracket or quote, a number's sign as in `~5mm` or `<5mm`) and drops one that only parts the name from its words (`/`, a dash, a bullet, an arrow), and a size in front of the name costs no words: `(96 sqm) synthetic carpet tile, grey` shows `(96 sqm), grey` after the name, the name taking its own closing marks (`woven runner (grey)`), but only where the line, read again with those words, keeps the match the name alone makes (`on raised platform` beside a needle punch carpet would refuse it, so that line shows its whole text where that keeps the match, else the name only), and where the words after a name refuse the match anyway, the name stays in them (`Needle punch carpet on raised platform`, not `On raised platform`); a line whose item the draft refused gets no price at any booth size, on Apply or on Re-Analyse, also where the new area completes the item's name (`Full floor 8m x 9m synthetic carpet tile on raised deck` with an item named `sqm synthetic carpet tile`): it takes the new size and keeps its words, section, order, Est. mark and price-later offer, and the made Excel bills it only at a price staff type; a refused line is counted in the unit the reply measured it in, not in the refused item's (72 sqm of deck is not 72 m of truss); a refused line the reply gives no row is listed once; a refused line that reads like another line at the new size gets the likely-duplicate note; a line with no id is given one the reply does not use, so once refused it gets no price and is listed once; a line whose row alone is refused keeps its item, price and words; a line the draft matched keeps its item, price and place at another booth size, on Apply and on Re-Analyse, also where the area unit after the old size began the item's name (`8m x 9m sqm synthetic vinyl floor finish`), unless the item's name states the old size or the new size speaks for another listed item (`choir riser 8m x 9m` where the reference lists `choir riser 8m x 12m` too): staff are asked for that one; a line whose item's own name gives an area the booth passes (`up to 72 sqm`, `up to 8m x 9m`, `50 - 90 sqm` or `up to 775 sqft` when 72 sqm becomes 96, `package 3 - 72 sqm` or `36 - 72 sqm` when it becomes 54) loses that price and its tick, whatever unit the item is sold by, whoever chose it before Apply and whoever gave the quantity, is named in a finding and offers the item again first (owner decision INT-SQAG-202612250013): the words round the area are not read, a width x depth counts as its area, and a height or a thickness in the name takes no price off; a line the reply gives no row gets its own row with the line's unit, item and price, also beside another line of the same item and quantity and in a reply with no rows at all; a refused line whose words are only a size keeps its item's name in front of it; a finding too long to save ends with how many more lines there are; an item named only on the line or only on its row counts for both, so the words after its name stay; random made-up lines check that nothing but the size changes; a bracket that opens right after a matched catalogue name keeps its other half; booth profile lines follow the same rule and state every area in sqm; every square-metre form the readers know, `sqm`, `sq m`, `sq metres`, `sqmetres`, `m2`, `m²`, `m^2` and `square metres`, is one shared pattern), a row follows its basis line, a basis line without a quantity follows its resized row unless its own text states another count, when both stay as drafted, and the note counts the basis lines the finished draft resized, including one the draft built from a row the reply gave no basis line (with none, it says no full-floor line was resized to match; where the AI gave no booth size it compares with the 36 sqm default the draft used, and says so); on the page the note counts only lines Apply changed, so a line staff had edited is reported as keeping their change; the Node check runs the page's own Apply and section canonicalisers, also on a draft whose floor line has no quantity), the resize note in and the default-size note out, new pricing seal, with staff quantity edits, typed prices and the standard service rows kept, and with ticks kept on every line whose quantity and item Apply leaves as they were: a ticked line whose quantity it changes goes back to open for one more tick (owner decision INT-SQAG-202612250014), and Reset Draft after Apply goes back to the applied draft (`tests.test_saved_size_card` follows ticks, Re, X and tick back, a price left for later, items named for another size, a copy and the Excel); a later analysis keeps an applied size and never re-offers an applied or discarded size, only a changed one. The size-field label reader keeps its W x D, area and range cases, and reads `72 m 2 booth` as 72 sqm only where the field gives no other size. An applied staff size counts only while the box still states it and beats analysis, size text and the 6m x 6m default. Predicted quantities use an applied staff size before the AI's own size, and an AI reply cannot pose as Known details. Area-only AI replies, both prompts' `staff_confirmed_facts` (data, not instructions; the booth's own size is not a confirmed fact), the 2,000-character limit, and save/restore in object and database mode (no migration) are covered. The rendered check `node scripts/playwright-known-details.mjs` types the box, checks the draft request, that the proposal shows and survives reopen, Apply after a tick and after a quantity edit with the standard service rows present (Detected booth, resized carpet, note, no default-size note, edits and standard rows kept), the card's Current label, Re-Analyse without a repeat offer, a changed size offered again, Discard, and Discard surviving reopen and Re-Analyse, checking the re-sent Known details text and the resize note exactly; `--screenshots-only --label=before|after` captures the Reference uploads panel at 390 px and 1280 px. Real model behaviour still needs the live-copy analyses before redeploy.
- Design model intake (core): run `python -m unittest tests.test_model_intake` and `python scripts/validate_dynamic_pricing_reference_rules.py`. `webapp/model_intake.py` reads a design package (zip with `spec.json` and/or `scene.json`, render pictures, `booth.glb`) or a bare `.glb` into `DesignEvidence` with the standard library only; every test file is built by the test (no customer files, no network). Covered: booth size and parts from node names (`comp__<index>__<type>`), `extras` and world bounds with translation, rotation, scale and matrices; which way is up (the design tool exports +Z up, glTF's own convention is +Y): taken from the scene record's `units.up`, else from the parts list: exactly one way up must fit the booth size, the parts both describe must then agree (footprints compared either way round), and the other way up must disagree on a stated size (a margin: widths alone, or a part whose depth equals its height, prove nothing), otherwise the model's sizes are not used; a bare `.glb` gives unconfirmed sizes that are left out of the AI's facts and not compared; a model part of another type, or one that measures differently, fills nothing; a model in the wrong unit (over 10 km) is dropped from a package with a note; any subset of a package; unknown part types and scene versions carried as text or noted, never matched in code (a test fails if a design-tool part type or a price word is a string in the module); the model filling sizes the parts list leaves out and a note where they disagree; type sniffing from the first bytes with `.blend`, `.fbx`, `.3ds` and `.obj` refused as not supported when no converter is given. Hostile inputs refused in plain words that never echo file content, within a stated bound: any upload within the caps is read or refused in under 2 s and 128 MiB traced (tests build the review's worst package and each cap: container-, scalar-, string- and key-heavy JSON, root lists, nodes and primitives at their caps); `spec.json` and `scene.json` are capped at 2 MiB and 20,000 containers, the `.glb` JSON at 4 MiB and 300,000, a part's height steps at 64, scene roots at the node count (unique), and each mesh is measured once however many nodes draw it: bad header, length and chunk lies, too many chunks, oversized model or JSON, deep nesting, duplicate keys, NaN, integers too big for a float, transforms or sizes that overflow or pass 10 km, node cycles and shared children, paths outside the package (`..`, absolute, backslash, drive), symbolic links, encrypted members, a compressed member that inflates past its bound, too many members (the end record's member count and directory size, both checked before the directory is parsed; a ZIP64 locator is refused), duplicate names or picture names, mismatched render hashes, non-metre units, two models or parts lists, a picture that is not one; outside files named by a model are ignored and never fetched. The draft path, with a fake AI through the real transport: the model's pictures follow the staff's within the picture limit, `project.design_model_facts` and its rule reach the prompt only when the server attached the evidence (a client-sent value is ignored and the prompt is unchanged without it), and `design_model_checks` lists a booth size, line quantity or estimated mark that disagrees with the model, an unknown part id and parts left out. The AI links lines with the optional `model_part_ids` basis-line field; the server drops it from the saved rows.
- The 3D file of a staff quote (the server's part): run `python -m unittest tests.test_staff_design_files tests.test_model_readings tests.test_pictures_by_name tests.test_staff_paths_unchanged`. Covered, through the real routes and in local, database and object storage: every kind saved, opened, copied and deleted with the same bytes, and never sent back to the browser; the file named by its key when a picture or the logo changes and on the first save of a copy, and gone when the list leaves it out; a key the quote does not hold, another person's private quote, and stored bytes that differ from their record each refused with nothing saved; a file of another type, a second 3D file, one that is too large or cannot be decoded, and files too many or too large together, refused in a small and a large save; a file only the browser's label calls 3D refused, and a PDF or picture under another label kept as what it is; every refused save answered so that the page shows its sentence (the page's own function is run with node); a long name keeps its ending; an Excel, a PDF and a Re that note the file by size and checksum with none of its bytes in the job; the direct analysis and Excel routes refusing a file they would leave out; a file named by its key read as what the quote recorded, whatever the page calls it (a PDF saved without a type). The analysis of such a quote, from the start to the job's answer with a stand-in for the helper's network and for the AI: every kind read, the model's pictures after the ones staff added and within the limits, `design_model` by line id (also in the draft that Known details offers), a booth the file measures never said to be missing (the file's own 6 x 6 m, another size, no unit, pictures alone), nothing that names the file and nothing of the page's own record of it in the AI request, the converter's sign on the job only while it works, no database connection open meanwhile, no contents in a waiting job; each refusal of the helper, "not set up" and a package without pictures ending the job before any AI call, with its own words for a `.glb` alone; a `.glb` that is +Z up; one conversion for a second analysis, a copy and two at once, a fourth file told busy before its bytes are read, and what was kept gone after a delete, Reset Draft or another file; one log event per reading; the start of the app with half of the two settings.
- The 3D file on the page: run `python -m unittest tests.test_upload_counts tests.test_design_measurements tests.test_design_upload_browser`. Covered, in a browser on the real app with a stand-in for the 3D helper and the AI (made-up files, nothing paid): each kind taken by picker and by drop, shown with "3D" and its size; another type, a second 3D file, one over 128 MiB and too much in total each refused in one sentence, at 1440 and 375 px; the banner that says the file is read, then the usual wait, also after a refresh (an analysis with a 3D file is asked for again up to 65 minutes after its start, any other up to 30: `tests.test_webapp` and the recovery smoke); a helper that cannot be reached; the marks and findings on Quote Basis after the analysis, after typed sizes, an X, a refresh, on the reopened quote and a copy, and after Reset Draft; and the file staying with its quote through a new logo, a save, a refresh, a reopen, an Excel and a copy, sent once only: also where the copy is made by the browser that added the file, before and after a refresh, and by Save as a new quote, which sends the contents only once a save by key failed; that button leaves out a file the other quote lost (taken out, or the quote deleted) and says so; a booth of 6 x 6 m, the app's own default, reads as the file's, or is named beside another size the file measures, and nothing says that no size was found; what the file measures stays after Apply of a Known details size, is not sent to the AI, and leaves with an analysis that only asks a question. The wording rules (several sides, estimates, counts, near sizes, the booth either way round, more than ten parts, the file's notes) are unit tests. Not covered: what the real helper and AI make of a real booth (UAT line AN-08).
- Design conversion step (`.blend`, `.fbx`, `.3ds` and `.obj` through the Blender helper; the staff analysis job uses it): run `python -m unittest tests.test_design_converter tests.test_model_intake`. Covered: `read_design` with a converter gives the same evidence as a `.glb` (booth size, parts, four views, source kind), sizes unconfirmed with a note when the file states no unit, the converter's known note codes in plain words and any other dropped; no converter refuses in plain words, a file over the 128 MiB cap is refused before it is sent; each helper refusal and each transport failure (refused connection, timeout, dropped connection, bad JSON) maps to one plain message with a content-free cause; the helper's answer is checked again (kind, strict base64, glTF and JPEG signatures, sizes, exactly the four view names, units and note codes, and an overall size that agrees with the `.glb` within 1 cm or 1%) and anything else is a converter failure, except that a size that disagrees tells staff to send a `.glb` export, not to try again; the key never appears in a repr or error; both settings or neither, a half-set, short-key or non-http setting stops start-up; a stray character in the base64 and a picture one byte over its limit are each refused, and a picture of exactly the limit is taken; the signing client's one deadline for the whole call (header bytes sent slowly, a late byte then silence, and headers with no body each end in a timeout) and its answer-length cap; an answer that ends early or closes the connection (`Connection: close`, HTTP/1.0) is a plain refusal; an answer with too many parts (lists, objects and items each on their own), or nested too deeply, is refused unparsed with its memory bounded, and a full answer still goes through the client; `DESIGN_FORMATS` (the Quotation API's input) unchanged, and a `.glb` whose name ends `.obj` is refused as a name mismatch, as `.blend`, `.fbx` and `.3ds` names already were. On Linux the real helper service runs in-process with a fake Blender writing a real booth `.glb`, called over HTTP with the real signing client (a wrong key is a converter failure; with one file running and two waiting all three convert within the converter's deadline, at times scaled by 1/100, and a fourth is told the converter is busy; the deadline is checked against the helper's own limits; the same file sent twice in one second converts twice), and the `.obj` sniffing rule is checked against the helper's own.
- Blender helper, sizes as the pictures show them (commands: next line). Container tests: parts whose modifiers, steps, nodes, copies, curve, surface or metaball differ between working in the file and rendering it are measured, exported and pictured as they render; parts that were being edited when the file was saved are measured; two linked texts that a curve or a lattice makes different keep a mesh each; a thing that does not show itself keeps its shape and name beside another on the same face, or the file is noted `parts_missing`, as it is for copies in a collection that Geometry Nodes places whole and for a key frame on one of the settings; a material that moves the surface (also with all its nodes in one group), an object on still particles of which some show while working and nodes that ask for a camera look otherwise in the pictures than they are measured, and are noted; what no camera sees is neither measured nor exported, and a crowd of it costs no other copy; things set to Shadow Catcher and in a collection set to Indirect Only are left out of sizes, parts, `.glb` and pictures, as the file's own scene rendered with Cycles leaves them out (a control without the two settings shows them), and noted where the file renders with EEVEE; so is a file that renders with EEVEE where something hidden from the camera places a copy, and one that renders with Workbench where a thing is hidden from it; what stands in a collection set to Holdout, also one set to Indirect Only as well, is measured, exported and noted, and the pictures show the hole, also in a file that renders with Workbench and for a copy in one that renders with EEVEE whose placer is set to Holdout, though the own render of both shows no hole; so is what has a Holdout in its material, on a panel of the scene's own, also with all nodes of the material in one group, and, in a node group, on a crate that Geometry Nodes makes and gives the material, and the app's words for the note come with both, while a Holdout node that is muted or linked to nothing gives neither a note nor a hole; a crowd whose copies each stand on a hidden one is cut before a placed counter. Unit tests: each of those settings, key frames and drivers on them, an empty that a modifier gives a shape, things of which nothing renders and what only places those, what Cycles, EEVEE and Workbench each show or cut out of a thing, of a copy and of what places it, a Holdout in a material (also in node groups, a loop of them included, and not one that is not in use), particles, copies cut to the limit (also those that hidden copies place, and a copy listed right after one that was cut), and made-up lists of placed things.
- Blender helper (3D files to pictures, measurements and a `.glb`): run `python -m unittest tests.test_fetch_blender_helper_dist` (the pinned download: a refusing home address moves on to the mirrors, a wrong hash or missing file fails at once), `python -m unittest tests.test_blender_helper_service` (on Linux; leg 1 of the `Blender helper` CI job also runs it in the image's own Python) and, with Docker and a built image, `SQAG_BLENDER_HELPER_IMAGE=<image> SQAG_BLENDER_HELPER_REQUIRED=1 python -m unittest tests.test_blender_helper_container` (without the image the container tests are skipped with that reason; the CI job makes a missing image a failure). The CI job runs the container tests in two legs, `Blender helper (1/2)` and `(2/2)`: `SQAG_BLENDER_HELPER_LEG=1` runs those named in `FIRST_LEG` in that file, `2` all others, any other value fails, and without it all run. A new test lands in leg 2; when a leg passes about 560 s of its 600, move a test (`tests.test_ci_coverage_matrix` checks that each is in exactly one leg). Unit tests use a fake Blender: signatures (client and service agree; replay, expiry, wrong key, a missing, malformed or swapped nonce; a body that ends after the 120 s window and a replay in the window's last second are refused, and a body sent a byte at a time is cut when the window closes and gives back its place), header checks before the body is read (each kind, timestamps, lengths, the 128 MiB cap), one conversion at a time with two waiting (a busy helper refuses before asking for the body, a file told to go on keeps its place and gives it back when its caller leaves, files sent together never convert at the same time, and each caller gets its own file's answer), a used signature refused again for its whole window even when stamped ahead and forgotten after it, type checks from first bytes for every kind pair, facts rebuilt and bounded, each Blender failure mapped to its plain refusal, the time limit killing the whole process group, Blender's environment holding no key, its file-size, open-file and core limits, scripts-off command flags, HTTP replies and content-free log lines that name the failed check (exit code, signal or error class, never content), the signing key kept out of the settings' text, facts over the 1 MiB cap trimmed (properties first, then objects, noted `objects_truncated`), the Dockerfile naming its one base image literally by digest, the stray-process sweep, and what `convert.py` makes of made-up lists of drawn things (a loop of parents ends; two things on the same corners each keep what they place, and a copy its own children; parts come by name, with lights and cameras left out; a crowd is cut before any placed part, many placed chairs and the scene's own parts never; the limits are the app's own). Container tests use files built by the image's own pinned Blender (`tests/blender_helper/make_fixtures.py`) with the helper run as in service (internal network, read-only disk, no capabilities, CPU, memory and process caps): each of `.blend` (metre and centimetre scenes, plain and compressed), `.fbx`, `.obj`, `.3ds` and `.glb` gives four JPEG views (1600 x 1067 for `booth.blend`, small ones for the others, for time) and a `.glb` that `read_design` reads with the booth size and parts; a `.blend` with a registered text block, a Python driver, a Freestyle style module and a compositor File Output node leaves no canary file (a positive control with auto-run on writes all four); a `.blend` linking a host file, picture and text loads none of them (a control with the host folder mounted loads all three); no connection or DNS from the helper (a control on the default network connects); the service's environment and memory are unreadable to other helper processes; a 1 MiB input cap and a 5 s time limit each refuse plainly with no Blender left running, and a small `.blend` whose subdivided objects need about three times the service's 4 GiB cap is refused as `out_of_memory` with the container's own out-of-memory count rising and the service still answering; empty, corrupt and mislabelled files are refused; a `.blend` with excluded collections (top level and nested), a collection and an object switched off for rendering, and an excluded source collection leaves all of them out of the facts and the `.glb`, while a part hidden only in the viewport, a part beside the nested ones and both instances of the excluded source (with their sizes) are kept; the same file holds parts and a collection switched off inside the placed collection, a placed copy of a switched-off collection, a switched-off copy, and edges and a line without thickness far outside the booth, and none of them reach the facts or the `.glb`, the app's own size check takes the answer, and no switched-off part shows in the pictures (it would glow magenta; a control converter that shows them in the pictures only is noticed); its placed copies also hold parts whose parent is outside the collection, directly in it and in a child collection, and each reaches the `.glb` once per copy; one scene drawn in metres and in centimetres (a turned copy with a child of its own and a copy inside a placed collection, both collections with an offset) gives the same exact sizes, parts and pictures; copies made by Geometry Nodes and by particles, a metaball and a text are in the `.glb` once each at their measured sizes; texts, a curve and a surface inside a placed copy, and texts placed by Geometry Nodes, are counted once and convert with no note, and lines without thickness, hair switched off for rendering, and hair and point objects with nothing in them are neither measured nor noted; an object that places its child on its corners or faces is measured as those copies, with its own shape only when that renders, also when the child places a child of its own; each `placed_<what>.blend` (copies inside copies, on corners, on faces, by Geometry Nodes and by particles, things that do not render, leaning parts, 200 placed chairs) converts with no note and holds each drawn shape once; two things placed on the same corners keep their own names and sizes; objects that share a text or curve share its mesh; a text or curve in a collection that Geometry Nodes places whole is one part; parts keep their order, and lights and cameras are none; a part with a shape key and a colour set on the object is exported as drawn; hair, a point cloud, a volume, particle strands and copies past what the app reads (20,000 nodes or 4 MiB of scene description, with a placed counter listed after them still whole) are each noted `parts_missing`, and one that changes the overall size is refused with the advice to send a `.glb` export; a `.blend` whose facts are several times the 1 MiB cap converts, noted `objects_truncated`, with the booth's own parts keeping their properties; a process started as the helper user is gone after one conversion and the service still answers. Render time and memory of the full-size one go to `_logs/blender-helper/measurements.json` and the CI job summary ([Blender helper](blender-helper.md)).
- Blender helper on a server (its image, network, key and check): run `python -m unittest tests.test_build_internal_image tests.test_blender_helper_host tests.test_set_blender_helper_key tests.test_check_blender_helper` (no Docker; the build and the check against the helper's real service run on Linux only). Covered: `build-helper` takes only the archive, commit and hash it was given and fails on another Blender version, another user, a key in the image or a missing model; `start` refuses an older Docker, an unknown instance, a tag for an image and a key as an argument, and shows neither the key nor an unknown option; `check` and `start` name a network that is not closed, a second network, a guest, a second app and another flag, `start` before it touches the helper, and a helper that went through a restart or an update of Docker is right (the answers of the fake Docker are those of Docker 28 and 29 before and after a real one, which no CI test does); the key script works on the one app it was asked for (each kind refused with the other's uuid), leaves the same new key on both sides after a stop at any step and a second run, and puts the key in no argument, output or record, which says `running` when the run was cut off; the check tells a refusal, a wrong key, a time-out and an app without a helper apart, and prints neither key nor address. Two tests in leg 2 of the container tests do it with real Docker: the helper started by the script has the flags of `HELPER_RUN_FLAGS`, no other container can join its network by itself, a container in the app's place reaches the helper and neither the internet nor a program on the server itself (a control on the default network reaches both), a booth converts through `scripts/check_blender_helper.py`, a stopped helper comes back with its key, and a changed limit is found; and the models made for the release's checks are the six asked for, the heaviest just under 128 MiB. Only a server can show that Coolify keeps the app's fixed address, that its proxy starts with this network there, and the server's own times and memory ([early try](blender-helper.md)).
- Release steps with the 3D helper: run `python -m unittest tests.test_rehearsal_map tests.test_blender_helper_runbook tests.test_release_settings tests.test_live_rollback tests.test_live_read_only_facts tests.test_copy_live_objects_to_rehearsal`. Covered: each test app's compose file names its own helper's network and address and no other, the map names each test helper, its network and its key with the owner's own OK, and the lines the runbook gives live's compose file are those of `deploy/blender-helper/instances.txt`; `check_rehearsal_map.py --live-compose` refuses a live compose file whose network lines would leave live down, and the runbook names the same lines to take out on the way back; its log command shows the newest five files, and its table has every fault `check` can name; a rollback changes the image and its source line and leaves those lines as they are; the two questions to live (what runs now, which quotes hold a 3D file) read only, answer ids, counts and times, say so when they got no answer, and run from stdin without the repository, on CI's PostgreSQL 17 as the app's own role with rows of the real migrations; the file copy takes fifty quotes with the largest 3D file each. Not covered here: the commands on the server itself, which the runbook's own checks prove (`docs/internal-uat-coolify-deploy.md`, steps 3, 7 and 8.2).
- Booth profile and applied booth size: run `python -m unittest tests.test_booth_profile_lines tests.test_applied_size_browser tests.test_known_details_browser`. The booth profile (size, floor area, shape, open sides, height, layout) is shown under Detected booth and is never a quote line, from a draft or Re-Analyse: the AI marks it with `booth_profile`, or the line names nothing but the booth (every word is the booth, a profile property or filler), and so does its row. A small item's own size ("Side stand 600mmW x 400mmD") is not the booth's. A line with a catalogue match, or with any material, object or service word, stays a quote line, also where it opens with the booth's size ("Booth floor area 6m x 6m needle punch carpet"). So does a line in booth words alone with a count above 1 or a size that is not the booth's ("Stand, 1.2m height", 3 nos; "Booth layout drawings", 1 lot): there is one booth. The draft decides this once and marks the line either way; after that a line with no mark is the booth's only when it opens with the booth's size and holds no quantity, as the server's own size reminders do, which never hold back Confirm (`tests.test_basis_confirmation` and `tests.test_quote_outcome` run the page's and the server's reading on the same lines). After a Known details size is applied, no booth profile line states a booth size that contradicts it. Quote lines are left alone: only a sqm row as large as the AI's booth that reads as its floor takes the applied area, and no quote line changes the quantity, unit, match or price the server reads from it, or blocks the draft; a row whose text cannot hold the new area stays as drafted. A W x D booth size in a quote line's words stays as the AI wrote it, except on a full-floor line Known details Apply resizes, whose own words take the applied size while a catalogue name keeps its words. A quantity staff typed themselves stays, also where they typed the old booth's size back, and the note counts the lines resized and the lines staff changed apart.
- What a quote, its page and its files say: run `python -m unittest tests.test_quote_truth tests.test_two_sizes_for_one_line tests.test_quote_truth_browser`. The first holds the page's rules (a profile that lacks a part, the pill of an undecided line, the order of Output, a size staff are asked for) and the words of every script and unit in the files. The second gives the server a reply with two sizes for one line, or a number without a unit: the draft keeps every line, marks this one and names what the AI gave, and a quote-service request is refused as before. The browser test types `3 days` for a line the AI called both `1 lot` and `3 days` and reads it back from the Excel, tries Confirm with a tick alone, and does it again on a page as it was before the update (`SQAG_EARLIER_APP_JS=<file>` serves an earlier `app.js` whole). `tests.test_basis_confirmation` runs the page's and the server's Confirm rule on the same lines.
- Billable row sizes and note lines: run `python -m unittest tests.test_billable_row_size tests.test_quote_outcome tests.test_api_projection` and `python -m unittest tests.test_generate_quote -k every_row_needs`. Every billable Output row has a positive quantity and a unit: an Output row built from a Quote Basis line with no size starts at 1 nos (an editable default, owner answer Q4), the server's booth-size rule falls back to 1 nos with the Est. mark, and generation refuses any row without a size, Included and display-price rows too, by row number in the webapp and by description in the generator. A line the AI marks `note` (an assumption, condition or fact to confirm) keeps its words in the Quote Basis with no size, no `line_items` row and no quantity re-ask, and never reaches Output, also when its words start with a size ("36 sqm floor area assumed") or the AI wrote a row for it without the link (with or without that size in the row's words); a quantity staff give it, with or without a unit, makes it a quote line of that size through Confirm and the final brief, and a catalogue match wins over the mark. Re on a note runs the real job on the line the server returns and takes a size only from the reply's own quantity and unit: the whole size staff asked for, in any unit spelling the row readers know; a reply that only changes words never sizes it, also when the message holds the same numbers (a thickness in mm, a booth's W x D); and where the message does not settle the size (a count in words, another unit, a number that went into the new words, two sizes to multiply) or the reply leaves a part of the asked size out (only the unit, or only the words) the reply is refused with `note_size_unconfirmed` and nothing changes. A unit staff name without a number goes with the note's own size. A time of day the line shows, and a split "into two sentences" that the new words show, are no size, and an hour is never the quantity of any line ("open from 22:00" is no 22 nos). Any other number is a size unless the words name the same place or measure the same thing with it ("level 5", "36 mm thick", "the 36 sqm is provisional"), also worded another way ("halls 5 and 6" as "hall 5 and hall 6", "version 2" as "v2", "make them 2.1m high" as "2.1mH"): one the reply leaves out, writes only in the words ("(10 pcs)") or that merely matches a number already there ("make it 2" on "level 2") is refused, also before a word that is no unit ("5 panels", "5 acrylic words") and as a place ("a 4th panel"). So is a reply that sets the number of a place as the size ("make it 10 for hall 2" as 2) and has the other number nowhere. Words after "; note:", "; extra:", "; exclude:" or "; confirm:" in a reply stay on the line behind a comma. One table of leading sizes (`LEADING_SIZES`, superscript units included) runs through the server's reader and the page's, which must agree; extend it when either reader changes. A row without a size, an Included one too, shows "Needs pricing" in the Output header, never "Ready". Replies without the mark are still admitted. With deferred rows in Output, the Total card reads "Total excl. N lines" (owner answer Q6, shortened so the one-line label fits the card at 375 px). The Node harness `tests/billable_row_size_harness.cjs` runs app.js's own line reading, Output default, note rule, header status and total text.
- Words of a quote line: run `python -m unittest tests.test_line_texts tests.test_saved_colons_browser`. A time ("22:00") or a scale ("1:50") stays as it was written; a colon goes only with words such as "visible in image" that it was left over from. The server's cleaner and the page's read one table, `tests/fixtures/line-texts.json`: add a text there when either changes. A quote saved while a colon before a number became a space ("22 00") reads its prices and receipts as before (`pricing_authority_words` on the server and in the Excel generator, `pricingAuthorityWords` in app.js, which must agree); the browser test saves such a quote, opens it, confirms it again and compares Output and both workbooks. Two or more colons before a number ("Size:: 3 m") are one space too, or the words read otherwise the second time and the line takes no price: add such words to `price_words` in the table. The browser test types a price on such lines, and such words on a priced line.
- Confirmed quantities: run `python -m unittest tests.test_confirmed_quantities tests.test_confirmed_quantities_browser`. The quantity and unit staff set or confirm are what every output bills, whatever size the catalogue name, the line's words or an AI reply starts with. One table, `tests/fixtures/confirmed-quantity-cases.json`: `cases` are walked in the real page (`scripts/playwright-confirmed-quantities.mjs`: typed quantities, Re, X and tick, Output edits and prices, then the quote's rows, Confirm, Output, the saved quote, a reopen, a sort, the workbook, a copy with its workbook, and a second Confirm, which keeps a size typed in Output), and `readings` go through the page's and the server's row readers, which must agree, and into a real workbook. Add a case there for any new way a size is set or read; `outputs` in a case names an output whose answer differs on purpose. Money rounding, the API's own answers and Re-Analyse over typed quantities are not in the table yet.
- Tick and X saves (only the changed lines are sent): run `python -m unittest tests.test_quote_line_decisions tests.test_request_work_budget` and `npm run playwright:click-budget`. Every tick or X posts only the changed lines' tags, custom flags, block marks (`block_x`) and row marks to `POST /api/quote-sessions/line-decisions` with the draft version the page holds. Under the same per-quote lock and version check as a whole save, the server merges them into its saved draft and saves that through the whole-save path, so the commercials, the pricing ledger, stale exports and the saved draft match a whole save of the same page (checked field by field on file and database storage). A stale version is refused 409 `quote_draft_stale` and the page shows "Quote not saved" (`scripts/playwright-reinclusion-decisions.mjs` runs it in two browsers); a line or row the saved draft lacks is answered `unsaved` and the page saves the whole quote instead, as it does for a changed line with no id and for more than 200 lines. The first 8 saves of a minute go at once and the page's own saves after that keep 3.5 s from the last one, so ticking a line a second stays under the route's 30 a minute. Any other shape is refused 400 and changes nothing. The route has the same sign-in, CSRF and rate limit as `/api/quote-sessions`.
- Lines ticked back in after a saved X: run `python -m unittest tests.test_reincluded_lines_browser tests.test_reinclusion_decisions_browser tests.test_pricing_spatial_context tests.test_old_price_words` (the last: which words of a line do not fit its item, and the message that names them; the search has all the time it needs there, except in the checks of what staff read when its second is up). Saving a line as excluded ends its price on the server, so its tick asks for the price again at Confirm. Until then the saved draft holds the line as excluded with the tick on its row (`reincluded_catalog_selection`): the quote always saves, reopening anywhere shows the tick, and no unconfirmed line is saved as included or exported. The mark counts only while its line is ticked on screen (`currentReinclusionRows`, read by every save and Output rebuild): after X, a block X or Re the line stays out everywhere. Only Confirm ends a waiting tick, so Download from the older Output and any Output edit keep it. The tick marks the line's own row in the draft, never an older Output row, and Confirm sends a waiting row at its line's Quote Basis size, so a size changed on one side only (Quote Basis or Output, before X or after the tick) still gets the old price back, and one typed in Output stays through Confirm (`reinclusionRowsAtLineQuantity`). A waiting row deleted in Output keeps its tick but loses its price (`releaseDeletedReinclusionPrice`), and a waiting row whose price was taken away (deleted, or its description retyped in Output) reaches Confirm with no row, so it comes back without a price for Output to ask for, as any line whose row was deleted (`dropUnusableReinclusions`). That stays so through Re's new words or size and a reopen (`revisedQuoteRowForApply` keeps the row without a price and keeps its tick); only a new tick or Reset Output brings the old price back. Confirm saves the draft on screen, then sends the selection; a refused line is named on Quote Basis, keeps its tick and gets no price, and Output asks for one. Cover tick, block tick, a typed quantity, Dashboard, step change, tab close, same and another browser, duplicate, refusal, a failed save on leaving and a newer save elsewhere. A new route to a decision or a rebuild gets a row in the tables of `scripts/playwright-reinclusion-decisions.mjs`.
- Provider measurement provenance: run `python -m unittest tests.test_basis_source_provenance`. Missing raw row IDs may bind only to one existing basis identity with exact full-detail text and coherent explicit raw measurements. Preserve the raw source unit before catalogue projection; ambiguous, missing or conflicting measurements must not offer an unactionable candidate. The rendered carrier `node scripts/playwright-owner-uat-basis-repair.mjs --source-provenance --fresh-analysis --lines=0 --latency-ms=0 --currency=SGD` covers explicit Possible Match admission, distinct physical rows sharing a catalogue, Output, saved reopen and protected XLSX. A saved blank seal/ledger is never upgraded from the current displayed unit; fresh analysis is required to capture newly recoverable provenance. A price row without a unit takes its line's own (never the catalogue's); where neither has one the price stays off and Output says so (`unit_missing`, see `docs/error-codes.md`), walked to the Excel by `tests.test_saved_size_card -k without_a_unit`.
- Standard service rows (Project management fee, Waste disposal) and the red quote exclusions: run `python -m unittest tests.test_standard_service_rows tests.test_standard_service_rows_browser tests.test_quote_exclusions`. They cover rows offered once on new quotes only (drafts saved before them stay as saved), a suggestion that says only the service (no word its standard row lacks, no larger quantity) not listed beside it, any other line that mentions one (an item, other work, who does it) kept with its size and price after an analysis, Reset Draft, Re-Analyse and Apply of a booth size (where every line on screen stays, also one staff gave exactly the service's words) (judged by the line's own words, so priced lines under a section titled "Project Management" keep their price), older drafts reopened through the page restore staying as saved after Reset and Re-Analyse, tick (Included at zero) and X kept through reopen, new wording, unit or section in Output keeping a ticked row Included and Download Excel working (the workbook prints the new wording; a priced row still needs its price again, and the server takes the reworded row as Included), an older draft whose Included row the server refuses (reworded on release 9dfb600, or saved before rows kept a price record) showing "???" with Download Excel naming the row and Included again putting it right, each shape run through the page's restore and the server's own export check so only a row the server refuses is named and files already made still open, a successful Re-Analyse and Reset Draft returning both rows to Confirm (also after the Dashboard and Modify, in the browser), where a price staff typed on one stays with it, for the words, section, quantity and unit it was typed for (so do those typed on an Included one), through any number of Re-Analyses, with or without Apply of a booth size, Reset Draft after either, and the next Confirm, also typed before staff X'd the row, and a row that asks for a price goes on asking, never Included without a word (`TypedServicePriceThroughConfirmTest` runs every such order through the page's own Confirm and the server's answer to the amounts the Excel is made from: Apply leaves these rows and their lines as staff have them, so nothing the page writes counts as a change staff made on Quote Basis, and a quantity staff do change there still wins; `tests.test_applied_size_browser` does it on a quote and its copy to the workbook; the server keeps a typed price only on a line whose own id is one of these rows, `STANDARD_SERVICE_ROW_IDS`; any other line in no pricing reference still needs an accepted proposal), an analysis that fails, loses its connection or only asks questions keeping the decisions, each also when the page is refreshed while it runs, and the exclusions printed in red below the totals and before Terms & Conditions in the XLSX and, where LibreOffice is installed, the PDF.
- Step messages and failures you can see: run `python -m unittest tests.test_error_codes tests.test_refused_requests tests.test_step_messages_browser tests.test_analysis_failure_rule tests.test_exchange_rate_refusal`. What the server refuses reads the same after a refresh, also a save refused before an analysis, Excel or PDF, and a refused Confirm, or a Re-Analyse that ends without a result, leaves a finished quote as it was before the press (`tests.test_refused_requests`). While an analysis runs only the page is at "analyzing": the quote is saved at its own step (`quoteWorkflowStage`), and a quote an earlier build saved as "analyzing" counts as having no saved step. The AI says in `booth_shown` whether any upload pictures a booth: `false` is refused whatever lines came with it, and a reply without the field is used and logged (`draft_booth_shown_left_out`). A 3D model that was read counts as the booth, whatever the AI says. For an upload read in batches the labels of its page notes decide; a missing label counts as not said, and when every page is labelled as no booth and no 3D model was read, the last AI request is not sent (`tests.test_synthesis_contract_repair`). Every failure shows a code from `webapp/error_codes.py`; a new one updates [the inventory](error-codes.md) and says there whether staff read its own words or the general ones (`tests.test_fixable_failures`, which also covers each sentence that says what to do). A changed or deleted pricing reference gives steps: change `quoteCommercialReviewText` only after walking them in a browser with two pricing references and with one, by mouse and by keyboard, and with the only one deleted, because an open page keeps listing it and never lists a new one until it is refreshed (`anotherPricingReferenceListed`). While staff owe that choice the list on Upload starts with "Choose a pricing reference" (`renderPricingReferenceChoices`), so choosing the reference the quote had counts too. The `changed-then-deleted-reference` scenario of the end-to-end quote flow takes the steps on a whole quote, and `changed-reference-left-alone` and `deleted-reference-left-alone` check that what the review removed is never saved by itself (`onlyPricingReviewChangedDraft`). An Excel row that does not fit is refused by name (`tests.test_quote_line_refusals`). Step messages show in one bottom-right popup (`StepMessagePopup` in `app.js`, fed by `renderMessages`): an error stays until its X or Escape, the end of its cause (each message names its source: a new analysis clears the analysis error, a cleared review the review error) or the Dashboard; a closed error with a source stays closed for the same cause, one without a source shows again on the next failure (the Excel refusal is pressed three times), and an open one is not rewritten; a warning fades and never hides an error. Output's own warnings keep their list spacing. A blocked analysis with a support reference shows in the popup; the missing-details blocker keeps its banner. Covered: an analysis with nothing quotable (wrong upload; the server's rules `no_booth_shown` and `no_usable_quote_basis` give `reason_code` `no_quote_basis`) asks for booth renders and says it was still charged; an Excel refused after the quote's company profile was deleted; Next while offline; a save refused for its exchange rate (`reason_code` `exchange_rate_invalid`); a saved Excel that cannot be downloaded from Output or the Dashboard (an older link, no answer) and a View PDF tab of a refused file, which reads the same words in plain text; Customer's Next with a field missing and a view-only quote's Next with no Output yet (`tests.test_view_only_quotes`), greyed but pressable, saying why on every press; Confirm after a first analysis that failed (reached through the real job poll), which says that failure (not its placeholder line) with its reference on every press, as Next's tooltip does; a Re-Analyse that fails on a quote with lines, which says so and keeps the quote as it was; an error's X on the Dashboard, which leaves the selected quote selected; a wrong file added next to a good one at Upload, which names what was left out; and a Dashboard quote that could not be opened or copied, whose message clears when it opens or copies. A reply cut part way says `CONNECTION_LOST` on every call the page makes, one rule for every reader (`replyWasCut` in `app.js`; `tests.test_error_codes`). Every analysis normalisation failure names its rule or error class as `normalization_rule` in the attempt, failure and block records, never model text. Scripts that read page errors read `#stepMessagePopup` (the rehearsal check counts its errors). The step-message smoke keeps every browser at 24 or fewer quote saves a minute (the server allows 30); `QuoteSaveCounter` in `scripts/lib/synthetic-quote-run.mjs` counts them.
- Duplicate Quote: run `python -m unittest tests.test_copy_opens_browser tests.test_duplicate_quote_browser tests.test_duplicate_quote_rows_browser tests.test_copied_quote_state tests.test_view_only_quotes tests.test_quote_flow_reliability tests.test_output_reference_selection`. When the copy is made it opens by itself, from the copy the page holds and without another read (`openCopyOnPage` in `app.js`), as Modify quote opens it; its first save sends its files and its last save, the one with its prices, does not (`tests.test_copy_opens_browser` compares the opened copy, its requests and the saved files). A copy whose last save fails opens with its unsaved work and the "Quote not saved" dialog says so, never with the older saved copy. After a refresh in the middle, a copy that is on the server already gets the prices it still waits for and opens (`openSavedCopy`); if its source is gone, it opens as it was saved and Output asks for the prices. So does a copy whose own first save arrives only while the refreshed page makes it again, and one whose sign-in ended first, once the same person signs in again within 15 minutes (`copyKeptForSignIn`). It never covers other work: a Logout, another person, or another quote whose work the page still holds ends the copy, and one that cannot be finished says why, also when its read fails once after the new sign-in. It keeps its source's line amounts only while it has its source's currency and rate (`copyHasRateOf`; the flow scenario `copy-changed-before-its-prices`), and has no note while its Quote Basis waits for Confirm. Save as a new quote whose last save fails shows the new quote with its prices and names it. Everything to know about a new copy is in one message. A copy lands where its source ended: a confirmed quote's copy opens at Output (at Quote Basis when a line of it is undecided) with the same customer, company, Quote Basis decisions and Output rows (rows deleted in Output stay deleted), its catalogue rows priced in place for the copy through Confirm's selection request without rebuilding Output from the basis (`priceDuplicatedOutput`; `tests.test_output_reference_selection` covers the edited subset), with no Excel or PDF until Generate (staff are told so when the copy is made: the source's files stay with the source, owner answer B3; a copy that could not be priced, whose Download Excel stays off with "Price every row first.", is told to do what Output asks first); a quote at Quote Basis gives a copy at Quote Basis; Modify still opens a finished quote at Output; the source never changes. One rule covers every row and field, with and without Load: a copy holds each row as its source's Output has it, and the server's answer supplies only the row's price (`copiedOutputRow`). So the words, unit, quantity, section, Included and typed price staff changed stay, on catalogue, Custom and standard service rows and on lines left to price later; a row re-worded or given another unit and not priced again keeps its words, its unit and its read-only catalogue reference and asks for a price, as its source does; a row whose quantity was changed keeps that quantity and its price (the price is asked for at its Quote Basis quantity, which is what the catalogue prices). Duplicate sends its rows with `keep_rows_as_sent`, to the line check and to the pricing request, so the server returns one row for each row sent, in the order sent, instead of rebuilding a new quote's rows from Quote Basis. A re-analysed quote awaiting its new Confirm is copied with its new rows and its earlier Output kept apart, at Quote Basis. Opened again, such a quote shows a total that adds up the rows on screen, also after its pricing reference changed and for rows saved by earlier releases: a row with no right to its price shows ??? and adds nothing, a line left to price later stays so, saved cents stay, and nothing is saved (`tests.test_view_only_quotes`, last step). A server answer short of a row is refused in plain words with `Code: STATE_CONFLICT.` and nothing is saved, and the page drops the refused copy (`dropRefusedCopy`), so a reload opens the Dashboard; a copy whose save was sent and not acknowledged stays on the page for recovery, as any quote does. The browser test runs in six parts on servers of their own (`finished`: a finished quote, Generate on the copy, Modify, a failed pricing request, a quote at Quote Basis; `reanalysed`: a re-analysed quote built without Load, as the 17 Dec failure was, before and after its new Confirm, with a typed price and wording on a Custom line, and the refused short answer followed by a reload; `later`: a line left to price later, copied before Confirm, after it and from the copy, then priced in the copy, a catalogue row re-worded and priced by hand, one re-worded and set Included, and one re-worded and not priced yet; `otherCurrency`: a new quote in another currency than its pricing reference, its job title on two lines, with prices typed on two lines and a standard service row (2 at 500), copied, then analysed twice and confirmed again; `rowsLoaded` and `rowsUnloaded`, in `tests.test_duplicate_quote_rows_browser`: a quote made with and without Load, four rounds of edits on one source with a copy after each, so that every kind of row (catalogue, Custom, left to price later, standard service) meets every edit (words, words with a count in them, unit, quantity, price, section, Included, several at once, and none), each copy compared with its source field by field and as Output shows it, its open rows then priced and its Excel downloaded), since one server takes 30 quote saves a minute from one person; `tests.test_webapp -k keeps_each_row_of_a_duplicated_quote` checks the line check's route and `tests.test_pricing_spatial_context -k duplicates_rows` the pricing request. A line left to be priced later stays so in the copy: a server pricing receipt is signed for its own quote and never holds in another, so Duplicate sends the source's receipts as evidence and the server issues the copy its own (`copied_pricing_offers`), only when this user can open the source, the receipt is the one signed for that row of it, and the row passes every check of a new offer; no price is granted (`tests.test_pricing_spatial_context -k copied_quote` for what is refused, `tests.test_view_only_quotes` for an admin's copy). A Duplicate is an exact copy for whoever makes it (INT-SQAG-202611270013): the copied Customer checkpoint names the copy and its maker when the copy shows exactly the Customer details and pricing reference its source acknowledged (`restampCopiedCustomerStepCheckpoint`), so an admin's copy of another staff member's finished quote also opens at Output, priced for the copy, without Next in Customer again. Both browser tests compare each copy's saved state field by field with its source's (own quote at Output and at Quote Basis, admin copy); `scripts/lib/copied-quote-state.mjs` names what a copy may differ in (`tests.test_copied_quote_state` pins it): ids, owner, timestamps, files, the source's prices outside the copy's Output, each row's server receipts (the copy has its own wherever its source has one), the analysis' seal, price numbers left over on an Included row, the numbers of an ended price that only the source's record still holds (Output does not show them and the copy has none), Output's messages after an edit (gone once a quote is reopened), and one status change: a row without its source's catalogue price reads "unmatched" (any other status change is a difference, on rows with or without prices). A copy that is not priced (changed Customer details or pricing reference, a refused or failed request) keeps its source's Output and Reset rows with the catalogue rows asking for a price, and is never rebuilt from the basis; a checkpoint the copy cannot take is dropped, so the copy never names its source. A pricing reference an admin changed since: the copy opens at Customer with its rows, its catalogue rows asking for a price, and takes the new prices at Confirm (`takeChangedPricingReference`). Its tax, which the reference's digest does not hold, is the reference's as it is now, unless staff typed one: that stays and a message asks them to check it (`takePricingReferenceTax`; the `changed-reference-tax` scenario). A reference that changed currency, or is gone, refuses the copy, which leaves nothing behind. The source stays Generated on the Dashboard with its files as issued (`quote_session_issued_publication_proof`; `tests.test_quote_publication_projection -k stay_as_issued`, and the `duplicate-and-changed-reference` scenario of `scripts/e2e-quote-flow.mjs`).
- Confirm pressed again: run `python -m unittest tests.test_confirm_again_browser tests.test_confirm_again_basis_browser tests.test_confirm_again_returned_browser tests.test_confirmed_quantities_browser tests.test_revise_apply_browser tests.test_quote_line_decisions tests.test_tab_recovery_rows`. What staff typed in Output (words, unit, quantity, section, price, Included) stays after another Confirm, on catalogue, Custom, standard service and price-later rows, with and without Load, after a reload and on a duplicate (`HeldOutput` in `app.js`). Confirm sends the rows as Quote Basis has them and puts the typing back on the answer, so the server never reads staff's words as the line's. Where the line itself changed since the last Confirm (its size, unit, words or item, by a typed size, Re, a possible match or the Known details booth size), the basis wins for that field only, and a message above the rows names each line and field replaced. A typed price stays through a new size or new words, and goes with a new unit (Included stays); for a line turned into another item, the price rule of that change holds. A line X'd leaves Output and one ticked in arrives priced; ticked back in after a Confirm without it, its row reads as staff typed it. A row deleted in Output stays out; it comes back when staff X or tick its line, or when the line changed in any way (its words too, when Output does not show them), and then the message names it ("Deleted row"). An Included row that an earlier release saved without its price record stays Included without a price; on a quote made with Load, Output asks for Included or a price again. Reset Draft on Quote Basis takes the lines back and leaves the typing; Reset Draft on Output takes the rows back to the last Confirm and asks the server again for a price that had ended (see "Lines in a copy and prices after Confirm"). Until that Confirm the typing is saved with the quote (`heldOutput`), and what is typed in the older Output a reopened quote shows joins it; a new analysis drops it.
- The older Output of a quote analysed again: run `python -m unittest tests.test_reanalysed_output_browser tests.test_confirm_again_returned_browser tests.test_output_reference_selection`. A reopened quote that was analysed again and not confirmed yet shows its Output of before (`outputIsOlder` in `app.js`). Its rows never become the quote's lines: not through Download Excel (which opens Quote Basis), a price, quantity, words, Included or reference price set there, a deleted row, Duplicate, "Save as a new quote", Reset Draft or a reopen, checked in the saved quote and the Excel after the new Confirm. While a row there has no price, Download Excel names Confirm and never says that a pricing reference changed, because the page cannot tell (`tests.test_refused_requests`). What staff type there is kept for its own line: a price at once, and the rest at Confirm, which names in its message what a changed line replaced. A line priced later that is decided again keeps "Price to be discussed" and its new words.
- Two browsers on one quote (stale saves): run `python -m unittest tests.test_stale_quote_saves_browser tests.test_view_only_quotes tests.test_duplicate_quote_browser tests.test_older_quote_reopen_browser tests.test_pricing_spatial_context` and `python -m unittest tests.test_webapp -k stale_browser_save`. A save the server refuses (409 `quote_draft_stale`: another tab or browser saved the quote first) is never silent and never written over the other save: on every path (an Output price, a step tab, Back to Dashboard, Next, Confirm, Generate, an analysis that finishes after the other browser saved) the page keeps its work and shows the existing "Quote not saved" dialog with a plain conflict message and two choices (`QuoteSaveConflict` in `app.js`): "Save as a new quote" copies the page into a new quote the way Duplicate Quote copies a saved one (`saveDraftAsNewQuote`, shared with Duplicate; its pricing reference's tax is the one of now), opens it and shows its reference, leaving the other quote unchanged; "Reopen" opens the saved quote and drops the changes on the page. A refused save, Next, Confirm, Generate, the analysis, Back to Dashboard and the brand say so every time and stay on the quote; Logout asks in its own window first and says so after Cancel; a step tab, background saves and a restored page say so once per refusal. A reload or a new sign-in (after the session ends) keeps a held quote open and shows the dialog, instead of leaving it for the Dashboard where Modify would load the server copy over it. A held copy left by the earlier build (one shared copy for all tabs) opens on the quote with the dialog, not on the Dashboard (`tests.test_tab_recovery_browser`). A quote reopened from the server and left unchanged is not saved again by a step tab or Back to Dashboard, so its version stays and the other browser's next save goes through without the dialog; the first real change saves it, and a file the page holds that the server lacks is sent with that save (`confirmServerLoadedQuoteSessionDraft`; `ServerLoadedDraftFilesTest` runs the save on unequal file lists). Not covered: an older browser copy saved before copies carried their quote's version, if it is already on the Dashboard, is replaced by New Quote or Modify there without asking. The rendered test runs two browser contexts as one user and checks each path (including Close, more edits, then Back to Dashboard, the brand and Logout asking again, Logout in its own window first, a new sign-in staying on the held quote with the dialog, and Modify of the new quote keeping the work), the saved records (the first quote byte for byte unchanged, the new quote holding the second browser's work, a finished analysis kept at Quote Basis and priced by Confirm) and the dialog at 1440 and 375 px. It also refreshes after Close, and starts an Excel of one quote in two tabs: the later tab gets its file, and the earlier one shows "Excel stopped" with both choices. Last, a quote with a row in Output that has no price yet: with everything saved, a refresh says nothing and shows the newest quote, right after Confirm, after this page's own change and after another browser's or tab's. The second-tab step in `scripts/playwright-pricing-spatial-context.mjs` stops the tick's queued save in the same page call as the click, so a slow runner cannot send it first, and fails with a message saying so if that save had already gone; `StaleRecoveryStepTest` checks both without a browser.
- What each Excel run used (its exact resources): run `python -m unittest tests.test_generation_input_binding tests.test_quote_template_generation tests.test_staff_paths_unchanged`. Every staff Excel or PDF run whose generator started records, in its run record (`input_binding` in the generation manifest), the profile (id, source and the digests of its content, layout and layout rules), the pricing reference (id, source, catalogue digest, currency and the digest of the exact catalogue file handed to the generator), the quote template (id, how it was chosen, save number, built-in or saved, and digest), the quote's commercial-state digest and the draft version the run was admitted on (marked checked when the request named it). The values are read on the server from what the generator was handed, never from digests or snapshots the browser sent, and are ids and digests only (no names, prices or quote text). A published quote's proof names the same template and draft version. The test drives the staff job path on SQLite and file storage with a stubbed generator and checks a tagged template, a run without a draft version, a generator crash, forged browser fields, later admin edits of the pricing reference, template and profile leaving the stored record and proof unchanged, the record surviving compaction, and proofs written before these fields still reading as current. The quote service's export step records the same binding (`service_export_input_binding`): no quote session, so its commercial-state digest and draft version stay empty as for a staff run without one, with the request's basis revision and the digest of the priced rows it rendered in their place (a private export keeps the profile, layout and catalogue file digests and the currency in its attempt row's `render_provenance`; the row already binds the rest); `tests.test_quote_steps` and `tests.test_quote_result_storage` check it. Not covered here: Postgres (the same code path; `tests.test_publication_storage_postgres` runs the publication journey there in CI).
- Long quotes: run `python -m unittest tests.test_long_quotes tests.test_long_quote_browser tests.test_long_quote_kept_browser tests.test_copied_lines_prices_browser tests.test_pricing_spatial_context tests.test_revise_continuation`. No rule counts a quote's rows (owner decision, 23 Dec 2026): every row and price is kept through save, reopen, Duplicate, a line or all lines X'd and ticked back in, Excel and PDF, on file and database storage. The tests use 1,000 rows on the server and 450 catalogue-priced lines in the browser. No list with an entry a row or line is cut on save, on read, in the analysis seal, in the price record (`pricing_ledger`), in a copy's price-later offers or in the digest that marks an older Excel out of date (`QUOTE_DRAFT_PER_ROW_LISTS` in `webapp/server.py`); lists that are not rows, such as Output messages, keep their first 200 entries, and the price record remembers the last 400 rows that left the quote. Only size refuses a quote, before anything is written or made. The Quote Basis limits (`AUTHORITATIVE_BASIS_*`) come first: 20,000 values (about 1,430 catalogue-priced lines), 1 MiB of text and 256 KiB of wording in one section. The price choices lines keep are counted apart, 100,000 values (7 a choice, so about 350 lines of 40 choices) and 4 MiB of text. A Confirm sends the lines, their choices, the Output rows and a booth size card that still waits in one request, so a quote with choices also has one limit for all of it (`confirmBytes` in `app.js`, `AUTHORITATIVE_BASIS_MAX_CONFIRM_BYTES` in `server.py`, 22 MiB as the page and the server estimate it): the biggest quotes the page accepts stay under the 24 MiB request (`test_the_biggest_quotes_the_page_accepts_can_be_confirmed`). A save, Confirm or Excel over them gets 413 with `limit_message` and `reason_code` `quote_too_long`, shown as `NEEDS_INPUT`; the page counts the same way before it sends (`quoteBasisIsTooLong` in `app.js`), and holds, shows and edits a quote of any size, so staff can shorten it. The change that takes a quote over the limit, a finished analysis, a step tab, an applied booth size and a restored page say it in the "Quote not saved" dialog (`QuoteSaveConflict.reportTooLong`); Confirm stays on Quote Basis and says it there; Duplicate says it on the Dashboard and leaves no copy. A quote saves again without a reopen once it is shorter: choosing a line's possible match drops its other choices, and Reset Draft gives an analysis too long to save back without its price choices. The page saves the quote before it asks for an analysis, so a quote too long to save is refused before the AI is asked, in the same dialog, and Re refuses it before it asks; the analysis route itself does not check a quote's size. A quote too long to save that the browser has no room for either says that a refresh loses it (`onlyOnThisPage`). Re can change a line of any quote that can be saved: it holds copies of the quote beside the AI's reply (`BASIS_CHAT_AUTHORITY_MAX_NODES`), and a copy it froze is not walked again. Where the browser has no room for Re's open change, a refresh keeps the quote and lets that change go. Behind them are the 24 MiB request and the 8 MiB generation record (about 1.8 MB at 1,000 rows). An Excel run keeps a short record first, and its rows only when the generator is about to be given them (`record_admitted_request_rows`), so a refused Excel keeps none; its short record (under 4 KB, no customer words) says why: the error code, the draft version, a fingerprint of the rows and the numbers of the refused rows (`forensic_refusal`). A tick or X of more than 200 lines at once saves the whole quote instead of the lines alone. Making the Excel has no time limit (owner decision, 31 Dec 2026): a slow run ends with its file, never with a message to try again, so a slow step is made faster instead. Nothing else on the way ends a run for its length: the page asks until the run is over, and only a restart of the server loses it. A PDF converter keeps its own 120 seconds. Work that grows with the square of the lines is guarded by counts, never by seconds: sheet rows are found by place (`get_or_create_row`, `tests.test_quote_template_render`), Confirm looks at a row's own line first (`outputRowBasisMatchRank`, `tests.test_confirm_rows`) and an analysis asks a line only for the rows that name it (`quote_basis_sections_with_catalog_exact_lines`, `LongAnalysisTest`). The Quotation API keeps its own published 500-line limit.
- Lines in a copy and prices after Confirm: run `python -m unittest tests.test_copied_lines_browser tests.test_copied_lines_prices_browser tests.test_put_back_lines_browser tests.test_put_back_ticked_lines_browser tests.test_put_back_changed_lines_browser tests.test_put_back_rows_browser tests.test_put_back_emptied_output_browser tests.test_deleted_rows_again_browser tests.test_lost_answer_words_browser tests.test_pricing_spatial_context tests.test_confirm_rows tests.test_output_reference_selection`. Confirm on a copy gives what Confirm on its source gives. A line X'd, confirmed out and ticked back in is ticked in a copy made before the next Confirm, and its row is kept without a price, so that Confirm prices it and its Excel holds it. A copy at Quote Basis shows each catalogue line in its source's group (`copied_matches` lists the lines its source held at their catalogue price, also one whose row was deleted in Output, and never names a field after a line's id, which the server's draft clean-up could drop; a line Re gives another size or other details before that Confirm stays in its group; one whose item, unit or price changed reads Review) and has no price until its own Confirm. One Confirm asks for every catalogue price (`refreshLineItemsFromServer`), however many, and a row Reset Draft put back on Output, or one priced before its pricing reference changed, is asked for again; a line whose old price the server refused still asks staff. The server ends a line's price when the line is saved as X'd or turned into another item, or its row is deleted in Output. When Reset Draft on Quote Basis, an X or a tick puts such a line back, its row comes back without that price and is noted in `copied_matches` (`withoutEndedPrices`), so the line keeps its group and the next Confirm asks for its price once. That holds as well for a line whose size or details staff changed while it is the same catalogue item in the same unit (`basisPricingRow`), on a quote and on its copy. A line staff picked a possible match for is asked for as at its first Confirm and reads Review until then; one turned into another item or unit asks staff. A line left to price later keeps that offer, also when the quote is reopened before the Confirm. A line without a row at Confirm, its row deleted in Output, is sent one so that its price is asked for (`HeldOutput.basisRows`): a size typed after the row was deleted gives the row back at the catalogue price, named in Output as replaced. A deleted row whose line nobody touched stays out, also when every row was deleted; with nothing touched, Confirm sends nothing and says so (`HeldOutput.everyRowDeleted`). A deletion counts from when it is made (`HeldOutput.deleted`): also in the older Output of a reopened quote with no row left there, and for a row Reset Draft on Output put back after its line was X'd and ticked. After a copy's own Confirm its lines stay in their groups through a deleted row or Reset Draft, as on its source (`forgetConfirmedCopiedMatches`). A copy keeps, for each line, whether its analysis row was at the catalogue price beside whether its row is now (`analysed` and `match` in `copied_matches`), so a line without an Output row reads as on its source. Reset Draft on Output asks for ended prices itself, in place, and for every catalogue price of a copy not confirmed yet, also while its Quote Basis waits for Confirm, and moves no line to another group, also when the server refuses or never answers (`askEndedOutputPrices`): the page is busy until the answer, nothing is sent when no row lost its price, and without an answer Output says why and to press Reset Draft again. A refusal that saved nothing (400, 401, 404, 413, 429) leaves the quote open and is said in its own words; after a lost answer or a server failure the quote is held, and the dialog says that the server did not answer, not that another tab changed the quote (`settlePricingSelection`, `quoteSaveUnanswered`), also after a refresh and never on another quote. Every later step that finds the quote held (Next on Customer, Confirm, Download Excel, a Reopen that fails, Logout) gives the reason and code of that first dialog (`quoteHeldMessage`, `quoteHeldCode`), also after a save whose answer does not say it was saved. Confirm, Reset Draft and Use reference price on Output share that rule. An Excel that fails after its run saved the quote names the quote's new version, so the next Confirm is not taken for a change in another tab. A row Quote Basis gives that the server never priced asks for a price by its row number, never showing the reference's price as its own. An Excel stopped by Included rows without a price record names each row and what to choose, with and without Load, and each message stays until its row is put right, the next try or a Confirm; the Excel button and the count of open rows do not go by those messages. `scripts/playwright-copied-lines.mjs` runs each with and without Load, the long quote with 130 synthetic items. A line whose words hold tags ("Include: Extra: power socket") is read once: the first tag decides it and the rest are its words, on the card, in its "output lines" count, for Confirm, in Output and on the server (`quoteBasisOutputEntries` takes sections already read). `tests.test_confirm_rows` runs words with one, two and three tags through all of them, and the part `unfinished` of `scripts/playwright-confirm-undecided-lines.mjs` confirms such lines and reads their rows in Output and the Excel.
- A finished quote stays finished until staff change it: run `python -m unittest tests.test_finished_quote_kept tests.test_finished_quote_kept_browser tests.test_change_during_a_run_browser` (`scripts/playwright-finished-quote-kept.mjs`, one part per test). A page that learned of a pricing review, or whose company profile is gone, saves the quote as it stands there; `save_would_only_take_away` (`webapp/server.py`) compares that draft with the stored one, after the version check, and answers with the quote as it is when nothing in it is staff's own. `quote_draft_as_staff_left_it` is that comparison: every key counts except the page's own (`QUOTE_DRAFT_PAGE_FIELDS`) and `pricingMatches` beside Output rows, a missing key equals an empty one, a row that only lost its catalogue price to the review is the same row, the page's links to its files (`QUOTE_DRAFT_FILE_LINKS`) count only in a save that is not in a pricing review and still names the quote's company profile (the page got them from a run during which the list or profile went, and the stored draft has none), and rows are compared by their place in Quote Basis (`quote_rows_by_place`), because release 9dfb600 saved them in the order Sort by showed them in; Confirm asks no price again for a deleted row that stays deleted (`HeldOutput.isSettled`, `tests.test_confirm_rows`). A key added to the draft counts by itself; one left out is a change that could be lost, so add its guard to `test_what_staff_change_is_saved`. The activity record names such a save `quote_session_unchanged`. The browser parts: a refused Excel and PDF, quotes that release 9dfb600 finished itself, one for each Sort by (its stored rows are `tests/fixtures/finished-quotes-9dfb600.json`; never write them again with a later release), a lost save or an ended sign-in at Re-Analyse, an analysis too old to follow, a file still being made as the sign-in ends (Excel and PDF), a deleted company profile, and, in `tests.test_change_during_a_run_browser`, a price list changed or deleted, or a company profile deleted, while an Excel or PDF is made, with a refresh before or after it and Back to Dashboard (for the profile: the refresh after it).
- Line breaks in formatted texts: run `python -m unittest tests.test_formatted_text_lines tests.test_duplicate_quote_browser` (part `terms` of `scripts/playwright-duplicate-quote.mjs`; its PDFs need LibreOffice or Excel). A saved draft keeps the plain line breaks of every formatted text (`RICH_TEXT_DETAIL_KEYS`; `saved_rich_text` in `webapp/server.py`), so payment terms typed or pasted with them keep a number each in the Excel and PDF of a reopened quote and of a copy. The commercial-state digest reads these texts on one line, as every release has, and a proof made since holds where their lines break by itself (`rich_text_digest`): a quote finished before keeps its Excel, and one finished since loses it when only a break changes. `tests/fixtures/finished-quote-b0bbdb2.json` is such an earlier quote, as release b0bbdb2 stored it; never write it again with a later release. Its payment terms and notes, joined on one line then, come back one by one when it is opened, only where the text is exactly its listed terms put together (`draft_with_listed_lines`), and nothing is written to it. A page left open over the update still holds the breaks its last save lost, which is no change of staff's (`PageSaves.joined_its_lines`); once this release has saved the quote (`lines_kept` in its save record, which an earlier release drops), every break put in or taken out is one. A text that has one cell in the Excel is printed whole on one line there (`one_line_runs`).
- Excel, PDF, pictures and Confirm do no work twice: run `python -m unittest tests.test_fast_steps_browser tests.test_current_files_browser tests.test_excel_already_made` (`scripts/playwright-fast-steps.mjs` and `scripts/playwright-current-files.mjs`, one part per test). The browser parts count what a press asks the server for and in which order, never seconds. While an Excel or PDF is made only the page is at "generating" (`WAITING_STAGES`, `quoteWorkflowStage` in `app.js`), so a saved quote is not saved again before the run; the save after the run goes on behind the file (`saveFinishedRun`), and a failed one still says so. A picture the server holds goes to a run by its key (`DraftFileContents.byKey`), and once more with its contents when the server answers `stored_files_missing`; a Re names its pictures by name and type only, because the AI is asked about words only and the server needs no contents (a PDF for which the browser gave no type counts by its name, `reference_file_mime_type` in `webapp/server.py`); one from a page left open over an update still brings them. What is worked out from a pricing reference is kept with the loaded object (`PricingReferenceMemory`): never change a loaded reference, load a new object instead; Settings edits a copy of its own. Download Excel and View PDF on a finished quote first ask the server for the file already made (`askForFileAsMadeNow` in `app.js`): Download Excel gets the file (`only=as-made-now`), View PDF and a "PDF ready" or "Excel ready" window that comes back after a refresh only the answer (`ask=as-made-now`); such a window never opens over staff who type, or have a price box or another box open, by the time the answer comes. Without a yes a run makes the file, and a run whose answer has no file says so, never "Completed" (`sayRunWithoutFile`); a quote opened to be read asks nothing and makes nothing. The PDF and Excel links of the Dashboard and the Output box give the file as recorded, without this question. `quote_files_are_as_made_now` (`webapp/server.py`) says yes only when the publication proof holds and the pricing reference, the company profile, the quote template, the pictures, the booth size and the release of the app are the ones the file was made with; the release mark is a digest of the files in `webapp`, `scripts` and `templates` (`app_release_mark`), so every deploy that changes one of them makes each file anew once.
- Signing in, the Dashboard and opening a quote wait only for what they need: run `python -m unittest tests.test_fast_sign_in_browser tests.test_fast_sign_in_files_browser tests.test_startup_profile_recovery tests.test_pictures_by_name tests.test_tab_recovery_rows tests.test_browser_recovery_scope` (`scripts/playwright-fast-sign-in.mjs`, one part per test). The browser parts hold the server's answers back and read their order, never seconds. The page asks who is signed in, for the profiles and for the quote list at once (`StartupReads` in `app.js`); it uses an early answer once, only when that answer names the person and workspace signed in (`browser_recovery_scope`), is at most five seconds old and nothing that goes on may have changed the list. The clean-up of another sign-in's work still comes before anything is shown. While the list loads the counts show a dash and no empty card. A quote this tab kept is not asked for on the way to the Dashboard when all of it is saved (`keptQuoteIsSettled`); any other is compared with the server's first, as before, and opening it from the Dashboard always reads it from the server. Modify quote asks for the quote without the contents of its reference pictures (`X-SQAG-Pictures: later`), and only when the draft names exactly the files the server lists (`DraftFileContents.picturesMayFollow`). The contents follow (`followPictures`): meanwhile Excel, PDF, Re and an analysis go on, a save without a file change does not wait, and a file change waits for them; an analysis asked for while a chosen PDF waits starts once that PDF is in the quote. Late contents fill in the open quote's own pictures and change nothing else; when they cannot be read, the page says "file unavailable" as before, after asking once more when the connection or the server failed. While they are on their way, or could not be read, every step that uses, counts, copies or saves files knows it: places and PDF pages count after the wait, which ends at the latest with a read's limit; a file added meanwhile is saved by itself once they are here, also after a read that ran into its limit or during an Excel; the same file chosen again fills in one that is missing; and Save as a new quote says how many files could not be copied when the other quote was deleted, in one message with a last save that was refused too, or once the same person is back when the sign-in ended meanwhile (`filesNotCopied`), also in a window that stayed open (`copiedStays`). Duplicate reads the whole quote, so the copy has every file. The message about a rate of 1 nobody typed comes on opening and stays while the pictures come, and a quote left with its rate empty is held at the next sign-in with the reason. The questions of pages that open together wait their turn at the server: none is refused (`PagesOpeningTogetherTest`).
- What a refused press says, and what Sort, the Dashboard and a refresh leave as it is: run `python -m unittest tests.test_refused_press_browser tests.test_quote_line_refusals tests.test_fixable_failures` (`scripts/playwright-refused-press.mjs`, one part per test). Sort by orders the screen only (`outputRowsShown`); the quote keeps its rows in pricing reference order and sends the places it shows them at (`line_item_places`), so a refused row has its number on the screen, also after the sort changes (`renumberOutputValidationMessages`). The Dashboard's Excel link gives the file as issued after the pricing reference changed. A refused price speaks in the step message popup (`sayOpenPriceBox`), an analysis without a company profile is refused before its start window (`startAnalysisBlockReason({ starting: true })`), and a refresh opens the step staff were on unless the quote, changed in another window, no longer goes that far (`keptOrFurthestSidePanel`).
- Which Excel run publishes (latest admitted run wins): run `python -m unittest tests.test_generation_admission`. Every staff Excel or PDF run on a saved quote is admitted under the quote's lock (PostgreSQL advisory lock, SQLite `begin immediate`, file mode the quote's own lock): admission adds one to the quote's admission count in `sqag_quote_generation_admissions` (migration 019; file mode keeps it in the app's memory), makes the run the active one and binds it to the draft version it read, also when the request named no version. Staging and publication check that the run is still the active one before they check the version, so admission order decides and never completion order; any other run ends `superseded_generation` with nothing published and the stopped tab shows the owner's message ("A newer Excel for this quote was started in another tab or session. Reopen the quote to get it.") in the "Excel stopped" dialog with both buttons, Save as a new quote (focused first) and Reopen. The tests turn the G0 invariant model into one case per row (idle, active, staged and published runs; a later admission, a failed active run, a save after admission and a run naming no version) and run each in file storage and SQLite with object and database artifacts, plus a PDF run, a stale admission, the browser message and the direct `/api/generate` route (409, as for a stale draft). A run whose quote was deleted meanwhile ends `quote_gone`, saves nothing and says so. On PostgreSQL 17 (CI, `SQAG_TEST_POSTGRES_*`) the same rows run as the runtime role with object artifacts, and two real-lock cases show each side waits on the advisory quote lock while the other holds it. Below 019 the app's health check fails and quote storage refuses in database mode (owner decision INT-SQAG-202612140023: live has 014 to 021 since 29 December 2026): `tests.test_runtime_privilege_contract` (011-only database) and `tests.test_disposable_database_mode` (the CI database runs on live's head, now 021, or on `APP_MIGRATION_HEAD` while that is newer). Not covered: a quote that was never saved (no revision to bind; the browser always saves before it generates).
- What counts as the app's own complete answer (`ownAnswer` in `webapp/static/app.js`), reading or starting an analysis job, finishing an analysis, or what a page does with saved work it cannot read: run `python -m unittest tests.test_bad_answers_browser tests.test_analysis_recovery_browser tests.test_analysis_results_browser tests.test_analysis_refused_browser tests.test_analysis_kept_browser tests.test_analysis_kept_messages_browser tests.test_unreadable_copy_browser tests.test_line_item_answer tests.test_basis_section_names`. A finished analysis shows whatever its sections, lines, notes and questions are called, also with a word such as cookie, token, secret or password (the `secretWordNames` cases, through a refresh to the Excel; `tests.test_basis_section_names` asks page and server the same). The check for secret-looking names is for the fields of a section or line, where it still refuses them; the keys of `quote_basis` beside its sections are section ids, held to those sections and never kept. A finished result the page cannot show ends as a failed analysis, with the quote as it was and nothing started again (`unusableResultFails`). A changed request adds its bad answers (a proxy page, cut-short JSON, `{}`, a 404 that is not the app's) to the first one, which also covers company profile saves and deletes, and pricing reference saves, deletes and template tags, and what the page does when the server did the save or delete and only its answer was lost (it reads the list and goes by it; the `...AnswerLost` and `...AnswerAndListLost` checks). A save sent again after a lost answer carries the same save key, so the server answers with the profile it already made, and a replacement sent again is no conflict when the stored profile holds exactly what it sent (the `profileStillReplacing` checks; `tests.test_profile_access_storage`, `tests.test_profile_permissions`). `tests.test_analysis_refused_browser` covers an analysis that is refused, fails or cannot start, which keeps the quote on its card with Confirm working, and two failed quotes in one tab, which never show each other's reference. `tests.test_analysis_kept_browser` (with `tests.test_analysis_kept_messages_browser` for Re) covers a job the page keeps: a sign-in or a refresh during an analysis, server errors on a Re message, with the chat open or closed (the `reAtTheLimitWithTheChatClosed` cases), and a session that ends while a Re message is answered or after its reply arrived and before Apply (the `signInKeepsTheReply` cases: the same person finds the reply on its line after signing in, or the question it asks back and can answer it, another person gets none of it). With only clarification questions so far, Next from Customer or Quote Company asks about changed reference files only when a file changed since the questions came, also after a refresh and when Re-Analyse of a finished quote with an added render brought them (the `questionsOnlyNextAsksNothing` cases). A file is compared by its content, never its name: the server keeps a name cut to 180 characters, so the same file can come back under a shorter one (the `longFileName` cases, which also check that a refresh sends no file again). The list of files the questions were asked about is saved only while they are open, never with the next quote (`questionsFileListStaysWithThem`). An analysis kept after its status limit is used only while the files, Known details, booth size, clarification answers, mode and quote basis it was started with are unchanged (`analysisInputSignature` in `app.js`); otherwise the page says so and a new analysis starts (the `keptJob` cases; `KeptAnalysisInputsTest` covers mode and booth size, which staff cannot change on that path). To run one case by hand, pass part of its name: `node scripts/playwright-analysis-recovery.mjs limitReached` (the same for the bad-answers, analysis-results, analysis-refused and analysis-kept scripts).
- Every change on a saved quote reaches the server by itself: run `python -m unittest tests.test_saved_changes_browser tests.test_saved_changes_limits_browser tests.test_saved_changes_pace_browser tests.test_quote_notice_browser` (`scripts/playwright-saved-changes.mjs`, one part per test, two at a time in the first two files; the pace parts run alone, as they are about how fast one person works; `SAVED_CHANGES_REPORT=1` prints each case on a failure). Every function that changes the quote ends in `keepQuoteChange` (`app.js`). Each case makes one change, presses nothing else, closes the tab, opens a new one and Modifies the quote: ticks and X on a line, a block and a standard row, sizes, a possible match, Re, Reset Draft on each step, files, company profiles, Output and the question form. The limits: an opened, view-only or never saved quote and a tick on a ticked line send nothing; nothing is sent while Confirm, Re, an analysis or Excel runs, because a save changes the version they started from; a save refused with 429, a Confirm's too, is sent once more after 20 s with what changed meanwhile; the first 8 saves of a minute go at once, after that the page's own saves keep 3.5 s from the last one and changes made meanwhile go together (`QuoteSavePace`), so one quick person (a tick a second, or a size typed every 1.7 s) stays under the 30 a minute; a second refusal, a server error or a lost connection is said once in "Quote not saved" and goes with the next change or step, never by itself. That message never opens beside another box: while one is open it waits, shows when the last one closes, and is dropped when a save got through meanwhile or staff left the quote. A waiting message that is not about a refused save, as the one about files held back, stays until it is no longer true, and several are shown one after another (`waitingQuoteNotice`; the `boxes` part opens every other box of the page, closes each its own way and fails on a box it does not know). The same holds after a refresh for a change the server never got, refused or still waiting: the restored page then sends the whole quote with its next save, even for a tick on another line. A tick or X still waiting when Confirm is pressed goes with Confirm's own save, once. In a browser script, make a run of changes one after another and wait for the save at the end: waiting for each one costs up to 3.5 s after the first 8 of a minute (a second browser gets its own `address`). A save still waiting as the tab closes goes at that moment. What did not go waits in that browser: Modify quote brings it back and saves it. An amount still open in its box is entered as the page is left; one the quote cannot take is said once.
- Several tabs and refresh (each tab its own copy): run `python -m unittest tests.test_tab_recovery_browser tests.test_earlier_build_tab_browser tests.test_saved_file_list_browser tests.test_saved_file_list_leaving_browser tests.test_saved_file_list_words_browser tests.test_chat_proposal_copy_browser tests.test_tab_recovery_rows tests.test_reinclusion_decisions_browser tests.test_stale_quote_saves_browser tests.test_older_quote_reopen_browser tests.test_startup_profile_recovery` and `python -m unittest tests.test_webapp -k session_state -k modify_dashboard_quote`. Each tab keeps its own browser copy (quote, view, unfinished Dashboard action, sign-in marker and files, keyed by a tab id in sessionStorage; `BrowserTabRecovery` in `app.js`): a refresh restores only that tab's quote and files, a new or duplicated tab opens the Dashboard (a duplicate, the browser's own Duplicate included, is told apart by asking the original tab over a BroadcastChannel, and by the original's browser lock when it is too busy or asleep to answer: `OpenTabLock.isElsewhere`, the `copiedTabs` part of `tests.test_leaving_asks_first_browser`, which also brings back a crashed tab and a closed one; on a sign-in page, which has no `app.js`, by a lock of those pages alone, `OpenTabLock.keepIdOnSignInPage`: a page gives up the tab's id only when the browser says that another page holds what it still waits for, so a slow tab that is no copy keeps its quote), and New Quote in one tab leaves the others' files alone. Text typed in any of the 19 formatted boxes (client name, payment terms, signatory and the rest), and bold, italic or underline set there or on the quote date, is saved to the server soon after with nothing else pressed, as a plain box's is (`formattedBoxTextIsSaved`, which closes the tab and opens the quote again). On refresh the server copy wins: a copy that still matches the version the server acknowledged (opened from the server or saved by this tab, by a step tab, Next on Quote Basis or an Output edit; the stored copy is compared as saved, by a fingerprint that ignores field order, the order of the draft's line items (a tick or X re-sorts them on the page; the server keeps its order) and Output's rendered copy of its rows, before the restore normalises it) is replaced by a newer server copy, and a copy holding a change the server lacks stays open with the existing "Quote not saved" dialog. A Quote Basis tick or X saved on its own keeps the acknowledgement: the page works out the draft the server merged (`lineDecisionServerDraft`, checked against the server's merge in `tests.test_tab_recovery_rows`), so a newer server copy still loads on refresh (`tests.test_reinclusion_decisions_browser`). A finished Quote Basis chat proposal not yet applied or discarded, or a chat still running, is work only the page holds, so a newer server copy asks first; the stored copy marks it beside the acknowledgement, so once the proposal is discarded (also after a refresh, or with the chat left open) a newer server copy loads with no dialog (`tests.test_chat_proposal_copy_browser`). The 24-hour clean-up of idle tabs never removes a held ("Quote not saved") copy or its files, but one whose quote was deleted goes 30 days after its tab was last open; Logout, after asking, and another sign-in still do. A copy left by the earlier build is adopted once by the first new tab; at boot the earlier build's files that no tab's copy names are removed, and one saved under another sign-in removes them all, with what other sign-ins left; this person's copies stay. A tab still open on the earlier build keeps that file store open, so the store is emptied and never deleted (a delete would wait for that tab and hold every later page load, then take what the tab saved meanwhile), and a page waits for it 2 seconds at most (`EarlierSessionFileStore`). The quote's own reference files and header logo are read first, by key, so a large store does not delay them; when the store still answers late, the page takes them from the server's copy of the quote, or from the store once it answers, without a refresh, and a refresh brings them back too. Another sign-in's file found late still removes what other sign-ins left, while this person's tabs keep their quotes (`tests.test_earlier_build_tab_browser`, which holds the store open as the earlier build does, keeps it busy, and fills it until one pass takes over 4 seconds). On any page that names a reference file or the header logo without its content, a save sends no file list, while the server may hold that file, so the server keeps the files it has, and the logo keeps its name and key in the tab's copy (`DraftFileContents`). Which list the server holds is one record (`DraftFileContents`): a list counts as saved only when the server confirmed that exact list (a save sent it, or the quote was opened with it), and any other list is owed, whichever answer came first. A save's answer confirms only the list that save sent, so a file changed meanwhile is still owed, and Confirm or a price saved on its own does not make it count as saved. Before each save that would hold the list back the page asks the server for the quote, and with its files the list goes with that save. Only the app's own whole answer counts: this quote, with the content of every file it lists. Any other 404, an error page, a cut-off or unreadable answer is no answer, and the app's own "Not found" is never read as an empty list. A save waits 8 seconds for the answer, then goes on with no list; "Save as a new quote" waits 60 seconds at most, and 8 seconds for the pricing references. The read itself may take 60 seconds, each read stopped at its limit gives the next one twice as long (up to 8 minutes), so a server slower than that still answers one without a refresh (the next quote starts at 60 seconds again). Any save, Back to Dashboard, Logout or Save as a new quote while a read is over 60 seconds old starts a new one beside it, one at a time, and the first answer counts: with a change every 20 seconds the files are saved about a minute after the server is well again, however long it was away (`stalledRead` in `tests/tab_recovery_rows.cjs`). A save that went through without a list still owed says so once in "Quote not saved", when no read in its first 60 seconds is running and once everything else is saved, ticks included: a refused save or Confirm, a save on its way or an amount still typed in Output holds it back, and a refusal keeps its own reason (`tests.test_saved_file_list_words_browser`); the message closes when the list is saved, and Back to Dashboard and Logout give the same reason (`aFileListHeldBackIsSaidOnce`, `aHeldBackListIsStillSaidAfterAnotherBox`, `wordsChangedBeforeARefreshAreNotCalledAFile`, `aHeldBackListIsSaidOnlyOnceTheRestIsSaved`, `aStalledReadDoesNotHoldANewQuote`). A late answer starts a save of a list still owed, unless the app is busy. A file nobody has the content of (not here, not on the server) is left out of the list, except that the server's own logo stays until a new one with content is saved; a file taken out on another computer keeps its own name and content and is not shown or saved under a newer file's name, also when the newer file has the same name, type and byte size: the server's files are matched by a fingerprint of their own content (`fingerprintedServerFiles`), worked out one file at a time and without walking a file's text one character object at a time, so a quote with large files opens without stopping the page (`largeFilesOpenWithoutStoppingThePage`). Back to Dashboard (also the one a new sign-in makes) first waits for a file still being read (the read alone, never the browser's own file store, which another tab can hold), and only then looks at the sign-in and the quote, so a sign-in that ended meanwhile leads to the sign-in page with all the work kept; it saves once more when the server's files or a file change came while its save was on its way, and while a file or logo added, replaced or removed is still owed stays on the quote with the "Quote not saved" dialog, and a refresh with a newer server copy asks first (`tests.test_saved_file_list_browser`, which checks the content the server holds: its `changes` run after an unchanged reopen, a replaced and a removed file, a replaced logo, two quotes, a refused save and a new sign-in, and its `answers` run after a web proxy's 404, error pages, cut-off and unreadable answers, a lost file beside an added one, a file or logo changed elsewhere, a same-size replacement opened elsewhere, a read that never ends, a late one and reads slower than their limit, and its `leaving` run (`tests.test_saved_file_list_leaving_browser`) while an answer, a save or a file is still on its way: Back to Dashboard after a stall, on a slow line and after a failed second save, a step tab alone, the next quote opened, a file changed during a save, Confirm while a file is owed, a sign-in that ends while a file is read (an opened and a new quote, and a copy), a file store another tab holds, and an answer with no file list; `node scripts/playwright-saved-file-list.mjs answers <case>` runs one case). "Save as a new quote" waits for a file still being read, gives the page back when the sign-in ended and the page cannot go to the sign-in page yet, and gets files that are not loaded from the saved quote, and says the work could not be saved when the server does not answer whole; Duplicate Quote likewise makes no copy from an answer with no file list. Limits: while neither the store nor the server's whole copy of the quote can be read, a file or logo added, replaced or removed beside one still missing is in this tab only, whatever else is saved, and Logout asks before it clears it; and a tab refreshed then with any unsaved change counts a file as owed, so Back to Dashboard may stay on the quote for a text change already saved. Logout removes every tab's copies and files, and a changed sign-in those of everyone else: a tab that refreshes, or a fresh tab, under another sign-in removes them at boot (`verifyBrowserRecoveryScopeIsolation` in `scripts/playwright-smoke.mjs` checks both). That boot check reads no stored file: it answers from a list of the sign-ins with stored files (`SessionFileScopes`), which every file write adds to first; with no list (an earlier build's store, after every file was removed, or when the list could not be written) it reads the files' sign-ins once and writes the list. The rendered test uses two browser contexts and synthetic data (no AI calls) and fails on the build before per-tab copies. Not covered: in a browser without locks, a tab duplicated while its original is frozen past 400 ms keeps the original's id.
- Refreshing, closing and leaving the page: run `python -m unittest tests.test_leaving_the_page_browser tests.test_quote_page_saves` (`scripts/playwright-leaving-the-page.mjs`, one part per test, three at a time). A save still waiting goes as the page is left; what did not go is saved after a refresh, Back, or Modify quote in another tab. `OwnQuoteSaves` (`app.js`) and `PageSaves` (`webapp/server.py`) are the one place that tells this page's own saves from someone else's: each request that can save the quote names the page's saves without an answer in the `X-SQAG-Page-Saves` header, and the server goes on from one of them only when nothing else was written since. The parts cover lost answers, an open box, a closed tab and the one the browser brings back, two tabs, another person saving meanwhile, a deleted quote, a copy kept over a release, a long time offline, a hidden tab, a server from before the header, Confirm, an Excel run and Logout. A refresh of a deleted quote opens the Dashboard when the tab holds no change; with one, a question the AI asked back or an entry the quote could not take, the quote stays and Back to Dashboard asks "Leave and lose this work?" (`QuoteSaveConflict.askToLeave`). A change made on it without a refresh is refused with the words of a deleted quote, without Reopen: the server marks such a refusal `quote_gone` (`quote_gone_mark`), on every storage. A new quote never saved, and a change on a deleted quote, are kept for 30 days after their tab was last open, whether staff were told or not. A page that holds nothing of staff's own is never told that Reopen drops their changes, and Back leaves it without a question (`QuoteSaveConflict.holdsNoChange`): the save before Re-Analyse, when staff changed nothing, does not count as a change. Part `typingOn` types on as "Quote not saved" opens (the box keeps the keyboard, Tab goes to the message, Escape closes only the message), and covers a Re message half typed or never sent, a size put back, a Duplicate made without a closed tab's change and a long link in the message on a phone. In part `reAfterARefusal` "Quote not saved" opens over a half-typed Re message: Reopen and Save as a new quote open Re again on the same line, found by its id, with the words in it and nothing sent, and say the words when that line is gone (`halfTypedReMessage.openAgain`). In part `closedWithAReMessage` a closed tab's half-typed Re message is unsaved work, for Logout, Modify quote, Duplicate and the clean-up of old copies alike (`recoveryReMessage`). In part `noAnswer` the server never answers: a read (opening a quote, Duplicate's first step, the page's own start) ends as a lost connection after 60 seconds (`SERVER_ANSWER_LIMIT_MS`, `fetchAnswer`), while an answer that has begun is read whole however long it takes; Back to Dashboard stops waiting for a save after the same 60 seconds and the save goes on by itself (`quoteIsSavedToLeave`). The saves and price questions of a new copy and of Save as a new quote, and Back's delete of an emptied new quote, end the same way: after the same 60 seconds for a request of up to 60 KiB, and for a larger one, or a save that names a stored 3D file, after five minutes in which nothing more of it went up (`UPLOAD_ANSWER_LIMIT_MS`, `uploadAnswer`; parts `neverAnswered`, `namesItsDesign` and `neverAnsweredElsewhere` of `tests.test_copy_opens_browser`). A caller asks for it with `answerLimit`. Limit: Confirm, Reset Draft, an edit that ends a price, and the Dashboard's deletes wait for as long as the server takes, so without an end when it never answers. A copy whose first save arrives only after the page stopped waiting stands on the Dashboard, and Duplicate pressed again makes a second one, as after a lost connection. A save that meets a price box with no price in it goes once the box is closed (`openBoxHoldsSave`), also after the tab was hidden. Words put back while their save has no answer count as unsaved for Back, Logout and Modify quote (`OwnQuoteSaves.changeIsUnheard`), also while the quote's prices need a review: the page then asks the server first, and sends the quote only when that save had arrived. `tests.test_quote_page_saves` runs on local files, on the database, and on the database with a quote's files in it. It also lands a save just as the server reads the quote for a page: what the page is told of its saves and the quote it gets come from one record (`QuotePublicationReadView.project_saved`). `tests.test_publication_storage_postgres` asks that of PostgreSQL.
- The order of the steps (Upload, Quote Basis, Customer, Quote Company, Output) and what the AI is sent: run `python -m unittest tests.test_step_order_browser tests.test_ai_before_customer tests.test_customer_checkpoint` (`scripts/playwright-step-order.mjs`, one part per test). The browser parts walk a new quote on a computer and a phone with no company profile remembered (the prices beside or below the files, what the start window names, which steps are open, one AI call), and leave a quote at each unfinished step: its Dashboard card, the quote and its copy all go to the first unfinished one. `sameForReaders` checks the card and the opened step of seven quotes, an old page's among them, for their maker and for an admin who reads them. One rule decides: the page works the step out and saves it (`firstUnfinishedStep` in `app.js`), the card shows it (`quote_session_draft_progress` in `webapp/server.py`, which itself reads only whether the quote has files, was analysed and is confirmed), and a reader's page opens at the card's. The server tests read the whole request to a stand-in AI: no client, contact person, quotation title or file name, and a draft needs no company profile while Excel and PDF still do.
- Leaving a quote with work that goes with it: run `python -m unittest tests.test_leaving_asks_first_browser` (`scripts/playwright-leaving-asks-first.mjs`, one part per test, two at a time). A new quote is first saved by Start Analysis on Upload. Before that, Back to Dashboard and the app's name ask "Leave and lose this work?" when it has a file or Known details (`workLostByLeaving` in `app.js`); an empty one goes without a question. A saved quote whose files were all taken out before it was analysed is deleted by them, so they ask then too, as long as anything is typed in it. A pricing reference picked on Upload that Next has not taken is saved nowhere (`untakenPricingReference`): on a saved quote they ask then too, and so does Logout, while a pick alone in a new quote with no file and no Known details is not asked about. Cancel keeps it, and it is still picked after a new sign-in, which stays on the quote (`aPickOnASavedQuoteIsAskedAbout`, `aPickAloneInANewQuoteIsNotAskedAbout`, and `aPickedPricingReferenceIsThereAfterANewSignIn` in `tests.test_signed_out_elsewhere_goes_on_browser`). Limits: a tab that is closed, and a Logout in another window, still drop it without a word. A Re message typed but not sent is asked about in the same window (`askToLeaveQuote`), and its box closes when staff leave. A new quote left in a tab since closed opens again at New Quote, the newest first and each once, with a line that says so and promises an empty one only when no other waits (`newQuoteCopyHasWork`, `sayNewQuoteWasLeft`). The page shows a picture before the browser has it in its store, so one whose window shuts in between is gone: a quote that opens again without a picture it names says so (`filesGoneFromQuote`), one never saved in the same window and in another, and a saved one, also at each Modify quote, once the server said that it lacks the picture too. One whose first save got no answer says so only when the server twice says that it has no such quote (`noteNoQuote`, the `firstSaves` part): with the quote there, or a server that cannot tell, nothing is said and no card has a cross. A quote staff may only read says nothing. A write the browser gave up, as when the computer slept in the middle of it, is tried once more (`keepSessionFiles`); the `lostPictures` part checks both. A check that shuts a browser waits for the picture in the store first (`picturesKept`). It is kept for 30 days after its tab was last open. New Quote takes it only when that tab is surely closed: each page, the sign-in page included, holds a browser lock named for its tab (`webapp/static/tab-open.js`, the first script a page loads), so a tab that is busy, asleep or waiting for a sign-in counts as open, and one seen in the last 5 seconds may be loading again (`BrowserTabRecovery.find`), so New Quote waits until those have passed and looks again (`findForSure`). Otherwise New Quote starts an empty quote and the left one stays for a later press; so it does, without a wait, in a browser without locks and when `tab-open.js` did not load, and Logout then does not say that New Quote opens it. Of two windows that press together one gets it, whole, and the other an empty quote, also one that looked at the closed tab before the first took the quote (`claimClosed`). The `openTabs` part checks each of these. Modify quote uses the same lock; for a tab seen just now, and without locks, it still goes by the answer alone. Beside an open tab that holds changes to the quote, also one that waits on the sign-in page, it opens the last saved version and says so (`otherTabHoldsChangesOf` with `onlyOpen`). Limits: a tab the browser unloaded to save memory, or brought back and has not loaded yet, holds no lock, so its quote opens at New Quote, whole, and that tab then opens the Dashboard; and a tab open since before the lock came is known only by its answer.
- Confirm with undecided lines: run `python -m unittest tests.test_confirm_undecided_lines_browser tests.test_confirm_line_order_browser tests.test_basis_confirmation` and `python -m unittest tests.test_webapp -k resolved_confirm_lines`. While any line is undecided Confirm is refused with "Resolve all review lines before confirming quotation basis.", also on a quote that already has an Excel, a PDF or Output rows (`basisConfirmBlockReason` in `app.js`): Output and the next Excel would leave the line out. The browser check has three parts on servers of their own (`node scripts/playwright-confirm-undecided-lines.mjs reanalysed|older|unfinished`). It finishes a quote, presses Re-Analyse, decides one block and presses Confirm twice, reading the reason on screen after each press; then decides the rest and reads every row back. An older finished quote whose saved lines look undecided opens at Quote Basis, where those lines are, and so does its copy (`openingQuoteSessionSidePanel` in `app.js`; `tests.test_quote_truth` runs every kind of line through it, `tests.test_view_only_quotes` opens one view only). A size that is only asked for does not count. Opening it saves nothing, a refresh keeps the step staff are on, and it still moves between steps, duplicates with its rows, and edits and generates from Output; only its Confirm is refused. The server refuses the same Confirm before it saves anything (`webapp/basis_confirmation.py`), so a page opened before an update cannot drop a line: `tests.test_basis_confirmation` sends every route that can carry a Confirm (quote saves in file and database storage, the price request, the Excel run's save) with undecided lines and compares the stored quote, asks for the files of a quote that is not confirmed and has such a line (refused before a file is made; `tests.test_generation_admission` shows that it does not stop a run under way), and runs the page's and the server's reading of "undecided" on the same quotes, also one saved as plain text with a rare line break such as U+2028 in it (`basis_text_lines` cuts where the page's `splitLines` does). A line's own words can start with a tag ("Include: Extra: power socket"): the opening step reads each line once, as Confirm does (`undecidedLines`), and the browser check opens two such quotes; it also presses Confirm on a page without its own check.
- Logout and unsaved work: run `python -m unittest tests.test_logout_keeps_work_browser tests.test_saved_file_list_logout_browser tests.test_tab_recovery_browser tests.test_stale_quote_saves_browser tests.test_reset_draft_confirm_browser` and, by hand, `node scripts/playwright-dashboard-auth-recovery.mjs`. Logout (`Logout` in `app.js`) first saves an open quote that has something unsent, files still being read included, behind "Saving your quote", as Back to Dashboard does (`quoteIsSavedToLeave`); the wait ends after 20 seconds. With nothing unsaved it asks nothing, sends no save and shows no window. What is still not saved is named in Reset Draft's dialog, "Log out and lose this work?", with the reason: a save the server refused, failed or did not answer, a quote changed elsewhere, a cell still being typed, a new quote not saved yet, a pricing reference picked that Next has not taken, a running analysis, a Re message being answered, not sent or with a reply not applied, unsaved changes in Settings, or such work in another tab of this browser, closed tabs whose copy is still here included; what another open window holds half done and no copy has, such as unsaved prices in Settings, is asked of that window (`BrowserTabRecovery.halfDoneElsewhere`, at most 0.4 s, and a page never answers itself), and a window too busy to answer, or asleep, is known by the mark it keeps among its tab's records for as long as it holds such work (`halfDoneMark`; the `settings` part of `tests.test_leaving_asks_first_browser`); a quote that was deleted is named as deleted. Cancel, Escape or a click beside the dialog keep everything and stay signed in; Log out anyway signs out and clears every tab's copies (an open tab with unsaved work then stores its own again, for the same person's next sign-in), and work that arrived while the dialog was open is saved or asked about first. A fault in looking at the work, such as a quote this page cannot read, counts as not saved. While the workspace has not opened, this tab's own copy is asked about as another tab's is. Logout always ends in the question, signed out, or "You are still signed in. Please try Logout again." within about 20 seconds after the last save: the server gets 10 seconds to sign out (`Logout.ANSWER_LIMIT_MS`), the page asks who is signed in when that did not work (5 seconds; without an answer it says "You may still be signed in."), and clearing the browser's copies never holds it longer than 5 seconds. A sign-in made in another window gives a new token, which Logout takes once and sends again; a sign-in of somebody else is left alone, and the window leaves for it. A saved quote is not called unsaved because an analysis or a Re message runs beside it. When the sign-in had already ended, Cancel goes to the sign-in page with the work kept and Log out anyway clears it. Limits: a copy that cannot be read is cleared without asking, and so is another tab's file that is owed when its words are saved.
- A quote on a phone's Dashboard: run `python -m unittest tests.test_phone_quote_actions_browser` (`scripts/playwright-phone-quote-actions.mjs`, `--only=turned,ticking` for some cases) after a change to the Dashboard's list, its Selected session panel, its keys or `QuoteInList`. Touch phones of 375 x 812 and 360 x 640 tap real saved quotes, and it measures that a tap shows the five actions in view below the quote wherever it stood, with the least movement; that a second tap, Escape and the next quote close it; that a button does only its own work; More details; files that are old, missing or never made; a quote that does not open or is deleted; a double tap; the list read again, searched, filtered and paged; a refresh, which brings the open quote back into view once and leaves the page alone when staff have touched it; the phone's own keyboard, which moves nothing; the phone turned; ticking; the keyboard; 320 to 480 px with a long name; that from 320 to 760 px Search, Sort by, Date range, Status and the From and To of a custom range are as wide as their card, and from 761 px on keep their place in the row (`--only=fields`); and that a computer, also in a narrow or a low window, keeps its panel.
- Release checklist lines no other browser test uses the page for: run `python -m unittest tests.test_checklist_lines_browser` (`scripts/playwright-checklist-lines.mjs`, two parts side by side) after a change to the Dashboard's Sort by, Date range, Status, Show or Range, to Clear selection, the Terms and Privacy links, Export Selected or Download Template, the drop area on Upload, or the messages for an unreadable file or a quantity too long for the Excel. 23 made-up quotes with their own dates are listed by each choice, on a computer and a phone; the exported price list is imported again; a text file named test.png, a damaged PDF and a large quote with such a file are refused by name before the AI is asked; and the Excel is made once the quantity is shortened.
- What can be read and reached on a phone: run `python -m unittest tests.test_phone_screens_browser` (`scripts/playwright-phone-screens.mjs`) after a change to the layout at 640 px and below, to the Re window, to a step's blocked message or to the B, I and U buttons. It measures the real page at 320, 360, 375 and 640 px, and at computer widths what changed there too: Re's Discard, Apply, message box and Send, also at 1366 x 600, and a second press on Send as the answer comes, which applies nothing, also in a window that all of Re just fits; "(unit needed)" beside the confidence mark; all five steps in the bar; the whole logo; a price while it is typed and an amount above 100,000 on Output; Back, Download Excel and View PDF there, on, greyed out and while a file is made; the box a blocked Next names; a refused Next, Download Excel or View PDF pressed twice in one place, which stays on its step, also after an earlier refusal and with a finger low on Next; B, I and U on Quote date and below a one-line box; an admin's quote template editor and price list. A new detail in `missingCustomerFields` or `missingQuoteCompanyFields` whose words hold no name in `BlockedStepMessage.BOXES` needs a line there; the check names it.
- Signing out in another window of the same browser: run `python -m unittest tests.test_signed_out_elsewhere_browser tests.test_signed_out_elsewhere_goes_on_browser`. The sign-out clears this site's browser storage under every open window (`Clear-Site-Data`), which also closes their connection to the file store. `openSessionFileDb` checks that connection at each use and opens it again. A window that stores a copy marks it as its own again (`BrowserTabRecovery.touch`), so the next sign-in in that window finds it and another window's clean-up leaves it. Logout tells the other windows (`BrowserTabRecovery.announceSignOut`), and each asks the server who is signed in (`SignInElsewhere`), again after 3, 6 and 12 seconds and then every 30 until it has left or goes on. So it also leaves when its copy could not be stored at first: staff typed while a slow browser stored it, or there was no room for it until something was freed. A request refused on a page that heard of a sign-out starts the same question again, as the refusal may be older than the same person's new sign-in (`SignInElsewhere.refused`). There is one such question at a time, and one of its own never opens again a message that staff closed. Nor does a later one take what staff are typing in an open Output cell, a size box or a custom currency (`entryIsOpen`): the window stays until that is done, or until nobody has typed, pasted or pressed anything in it for 5 minutes (`SignInElsewhere.LEFT_ALONE_MS`). Such a window left alone takes only the words of a description: of a price, a quantity, a unit, a section, a size or a currency the quote keeps what it had, and after the next sign-in, which a window that could not leave goes on with at once, "Not saved" names what stood in the box, and in each one a window that could not leave closed in turn, except one whose value in the quote staff or Re changed since (another unit or other words for the line do not count for its price); that message waits behind a box staff have open, and still names the others when one is given there; an emptied box is closed as with Escape (part `leftAlone`). The first question, as the window is about to leave, closes the box and keeps what it holds, however long it was open. Signed out, it goes to the Signed out page by itself, keeps an unsaved change for the same person, and opens no sign-in form until staff press Sign in again (a form works for 10 minutes, only the last one a browser opened does, and an address can open ten a minute). With something half typed or half done that is kept nowhere (`entryIsHalfDone`: a Re message in its open box, a profile name, unsaved pricing reference or template edits, a file being read) it is left as it is and asks nothing until that is finished or put away, also when that was started between the question and its answer; then it leaves by itself. What was typed can be sent once the same person is signed in again, and a Re message sent before that goes back into its box; it leaves when another person signs in. When it was refused something meanwhile and says that a sign-in is needed, the same person's sign-in in another window takes that back (`SignInElsewhere.signedIn`): it saves what was changed and sends again, with an open Output cell left open, says each time that an analysis or a Re reply still waits to be read (read without asking the AI again), and Cancel in a Logout question still open stays on the quote. Signed in again as the same person, a window that hears late of the sign-out stays as it is, an open Output cell included. A window that misses the word, or a browser without the channel, goes to the sign-in form at its next request (also when a large save is cut off before its refusal arrives: `postJson` then asks for the session, and sends once more when the same person has signed in again since), after any sign-out still under way in another window (`Logout.settledElsewhere`: the browser's lock for it, and the word each window gives when its Logout starts, fails or is done, `SignOutsElsewhere`, as a window that stayed open over a Logout sees no lock taken after it; a word without an end counts for 30 seconds, and a Logout that failed is no sign-out), and the same person finds the change, a new picture or the running analysis again. A window with nothing unsaved writes nothing back when it is closed or hidden after that (`clearedCopyStaysCleared`). Only the app's own answer to Logout (204 with `X-SQAG-Logout-Location`) signs out: any other good answer, such as a proxy's page, is a failed Logout. When another person signs in, every other window still open under the first person drops the first person's copies and reloads, also when its browser refuses it all storage (`BrowserTabRecovery.announceSignIn`, `leaveForAnotherSignIn`; `Logout.leave` does the same); the clean-up for a change of person (`clearStoredWork`) never takes the copies or files of the person signed in now. Limits: a window that missed the word goes on showing its quote until someone signs in or it sends a request; and a window that stayed open over a Logout no longer shows other windows that it is open until it is refreshed, also when it takes its lock (`tab-open.js`) again.
- A quote in its own currency, and the booth size card after reopening: run `python -m unittest tests.test_own_currency_rate tests.test_exchange_rate_browser tests.test_reset_draft_confirm_browser tests.test_saved_size_card tests.test_reopened_quote_money tests.test_exchange_rate_refusal tests.test_known_details_browser` and `npm run playwright:e2e-quote-flow -- --only commercials-on-output` (and `opened-after-tax-change`). In the currency its prices are in (the quote's own price record first, else the chosen pricing reference; never guessed when neither is there) a quote's exchange rate is 1 on the page, on the server and in its files. A rate belongs to two currencies, the prices' and the quote's (`syncQuoteExchangeRateField` and `collectQuoteExchangeRate` in `app.js`): when either changes, also with a pricing reference that is only picked, the box is empty until staff type one, and the rate typed for the two before is kept in the tab and comes back with them. The quote counts and saves the rate of its own two, never that of a picked reference, and never a 1 nobody typed: without a rate the save is refused and the saved quote stays as it was (part `picked` of `scripts/playwright-exchange-rate.mjs`, up to the Excel). A quote that is opened, or refreshed, has its rate from the currency in its own price record, so a pricing reference that went to another currency since gets none of it; without a record the rate counts for the two currencies the quote has then. Reset Draft on Upload puts in a 1 only where the prices are in the quote's currency, or there are none yet (part `changed`). A quote saved at a rate of 1 that nobody typed says so when it is opened, and Confirm asks about it; a press made at least a second after the question shows goes on, however late a slow page gets to it, and `rateOfOneMeant` in the saved quote keeps that answer, as it keeps a 1 staff typed (part `old` of `scripts/playwright-exchange-rate.mjs` starts from a quote as version 9dfb600 saved it, `tests/fixtures/quote-saved-at-rate-1.json`). A custom currency without its three letters is not used, and Next says why in the message window. A picked pricing reference stays picked until Next over Back, Settings and a refresh, with the rate typed for it; Dashboard and Reset Draft on Upload drop it, and one deleted meanwhile is said, also after a new sign-in, which then stays on the quote. So it is when the quote was saved on another computer before the refresh or the new sign-in: the newer quote is on the page, with the pick and its rate over it (`pickPricingReferenceAgain`), unless the newer version has taken the same one; Next asks before it takes the pick, and without the pick the newer rate shows (part `pickedOverNewer`). A rate typed for the pick is no change of the quote and saves nothing (part `pickedRate`). A rate staff emptied is still empty after a refresh. Reset Draft and Load on Quote Company leave the currency, rate and tax, which are Customer's; a new quote starts with the reference's. The tax box says the tax that counts. Another currency is refused while a price is typed in the quote's own, with a message at every choice that names the lines (not an X'd one) and goes with the next Re-Analyse, and the quote and its files stay as they are. A quote saved with another rate opens at 1, says so and saves nothing by itself; its older files stay as they are, a typed price keeps its amount, and once the reference changes currency Confirm names that price as it was typed. A price typed in the quote's own currency stays at Duplicate, Re-Analyse and Confirm, also from a page opened before an update: the request names the quote's currency, else the server reads it from the quote in the request; one typed in another currency never counts. The "Booth size update" card and its answer are saved with the quote, so another browser and a duplicate have them; in a duplicate, the copy sends the card with its lines and gets price-later receipts of its own for the card's quantities, so a line can still be left for later after Apply there. A damaged card is no card.
- Reset Draft and the exchange rate: run `python -m unittest tests.test_reset_draft_confirm_browser tests.test_exchange_rate_refusal`. Reset Draft on every step asks first in one dialog (`ResetDraftConfirm` in `app.js`): "Reset this step? Your changes on this step will be lost.", and on Upload also what it clears there and that the later steps are kept. Cancel, Escape or a click beside the dialog change nothing; Reset Draft in the dialog clears the step; on Upload that is the files, Known details and the booth size taken from them, and currency, exchange rate and tax go back to the pricing reference's, also after a refresh. An exchange rate of 0, below 0, blank or text keeps Upload's button off with the field's message, and every quote route (`/api/jobs`, `/api/draft`, `/api/generate`, `/api/line-items/normalize`, `/api/quote-sessions`) refuses a rate it names but cannot use with a 400 before any work (`quote_exchange_rate_refusal` in `server.py`); a request that names no rate keeps 1. A browser script that presses Reset Draft also presses Reset Draft in the dialog.
- Deleting several quotes when some deletes fail: run `python -m unittest tests.test_bulk_delete_browser` (or `node scripts/playwright-bulk-delete.mjs`, `--only=held,lostReply` for some cases). Only the server's own "deleted" reply counts: a 404 also answers for a held quote and for one the user may not delete, and a lost or cut-off reply says nothing. Each confirmed quote leaves the list and the selection at once (the page's open quote is cleared with it), the rest are still tried, and the list is read again. A quote still in it is reported as not deleted and stays in the dialog, so Delete selected tries only those again. The list is not capped, but it leaves out quotes this user cannot see and rows it cannot read, so a quote missing from it is reported as "could not be confirmed as deleted", never as deleted, and the message names it as its card did when the dialog opened (customer, project and Ref; the first five, long names shortened, so a phone shows all of it). When the list cannot be read (an error, no reply or a cut-off reply), only the confirmed deletes are claimed. The rendered test uses database storage with a real deletion hold and a changed owner; it also ends the session part way. The case `selectAll` ticks every quote with Select all visible: the panel names every one with its whole name, Delete selected stands under the list on a wide screen and a phone, and the question says how many quotes go. Each case waits for the page's own opening list read before it counts reads, so a late one is never taken for a read the delete made.
- The browser checks' test server (`scripts/lib/synthetic-quote-run.mjs`, used by the end-to-end quote flow and the other quote browser checks): run `python -m unittest tests.test_synthetic_quote_run_server`. A server not ready in time is stopped and fails the start; one that exits before it is ready, or cannot start, fails it at once with the reason; one a signal killed never keeps the run waiting to close; one that stops while the browser waits closes the browser, so that step fails at once and the run cannot pass. A run that fails prints why the app refused what its pages asked (route, status, reason and code), first and last, so a cut message still holds it. Stand-in servers, no app.
- The local run record (file storage only): run `python -m unittest tests.test_forensics_pr140_regressions`. Two first starts at once on a new `forensics.sqlite3` are both recorded, and the file stays usable.
- The end-to-end quote check's reading of the customer's Excel and PDF (`scripts/read_quote_files.py` and `checkFile` in `scripts/lib/quote-flow-steps.mjs`): run `python -m unittest tests.test_customer_file_check`. The reader lists every part, element, attribute and fixed word the app writes in a workbook, and reports whatever else a file holds: a formula outside the three totals, another sheet, a page header or footer, an input message, a picture's description, a number format, a comment, a defined name, a property or an attached file; in a PDF, a property, bookmark, note, link or attached file. When the app's own workbook changes, change that list in the same pull request. The test plants one fault at a time in a right file, and passes right files whose words, project number and payment term run over more than one line, one a word too long for its line. It also prints a quote whose template has the logo in its first row: page 2's logo must leave no mark on page 1 (the PDF cases need LibreOffice and always run in CI).
- Quotes made by another staff member: run `python -m unittest tests.test_view_only_quotes`. An admin opens one view only: every step with content reads, files download, one note says so, and nothing is written, generated or sent to the AI; the server refuses every save of it and never makes a copy under a new id. Staff see no more than before; own quotes, and the Customer lock after a changed recovery scope, are unchanged. Leaving view only gives every control back: an own quote and a New Quote opened right after one, in the same page, edit and save a Customer field and match a page that never viewed one. The release walk (`tests/test_rehearsal_check.mjs`, Pass A) records such a quote as view only and click-probes only quotes the login can edit.
- The keyboard and overlaps on the screens: run `python -m unittest tests.test_screen_standards_browser` (or `node scripts/playwright-screen-standards.mjs --only=keys,windows` for some cases). While any window of the page is open, Delete, Enter, Space, Ctrl+Space and the arrows do nothing on the Dashboard behind it, whatever has the focus, and they work again once it closes. With one window over another, for every two windows the page has, Escape closes the one in front and never the one it covers: with Settings over Re, Settings closes and Re keeps the typed message. Tab and Shift+Tab go round the open window, reach a message shown over it, and go on from the place where staff clicked plain text. The teal outline shows when Tab reaches a quote card, a quantity, a possible match, Duplicate Quote, Delete session or Delete selected, and never for the mouse. Letters typed on under "Quote not saved" still go into their box, and Enter there sends no Re message. While Duplicate Quote makes a copy, and right after the copy opened by itself, no key acts on the Dashboard's quotes and the focus is on nothing that is gone. In a browser check, wait until the page is no longer busy (`!appIsBusy()`) before a key or `fill("")`, which presses Delete: a step shows a moment before the window over it closes, and the key is lost until then (`nextStep` in `scripts/lib/synthetic-quote-run.mjs` waits). No words run under Del or break inside a word at 881, 1024, 1280, 1440, 1920 and 375 px.
- The note about a deleted quote template: run `python -m unittest tests.test_deleted_template_note_browser tests.test_quote_flow_reliability`. Staff read it with the Excel, with the PDF, and when the page was refreshed while the file was made.
- Pricing import rows without a price and rows left out: run `python -m unittest tests.test_pricing_import_rows`. A row with a description but no usable cost or markup stays in Review Rows to complete, no price is made up for it and Save stays off; a row that is left out is named with its reason, in staff words.
- What an admin does in Settings > Pricing Reference: run `python -m unittest tests.test_price_list_settings_browser tests.test_price_lists_keep_what_admins_give` (or `node scripts/playwright-price-list-settings.mjs importWhileManageLoads` for one browser check by name). An import never lands under a list that is still loading and never takes its name; every edit, Remove and Undo acts on the row it is in, also while a section name is typed, and the typing stays in the box the admin goes on to right after Review Rows or Add Row; a remark stays under Remarks on Save Changes and on every import (CSV, the app's workbook, an export, a section-numbered workbook, a sheet or Markdown the AI reads), and is not in the quote's Excel file.
- Pricing reference import, catalog matching, currency/tax metadata, or template parsing: add/update parser and normalization tests, then run the relevant `tests.test_webapp` and `tests.test_generate_quote` cases.
- Two admins with the same pricing reference, company profile or quote template open: run `python -m unittest tests.test_shared_settings_browser tests.test_pricing_reference_storage tests.test_pricing_reference_quote_template tests.test_quote_template_storage` and `node --test tests/test_live_feature_run.mjs`. A pricing reference save or delete names the version the editor opened (`save_revision`, beside `pricing_reference` in the detail and save answers, never inside it) and is refused with 409 when that is not the newest; one that names no version is refused too, except the delete of a damaged reference, which nobody can open. After a refusal the page loads the newest version, puts back what was typed (`mergePricingReferenceRows`; `takeNewestCompanyProfile` for Quote Company) and names what both changed. The names of the rows both changed, and of a removed row that is still in the list, stay on screen and follow the rows until the save or until another pricing reference is opened. A blank company profile field is the same whatever markup it holds, so a letter typed and deleted again is no change. While the admin edits a named row, the box gives it once, as the open Review table has it; a second refusal keeps the costs the first one named while they differ; after a save whose settings list could not be read the box says only that. A company profile holds its opened version while Quote Company was filled from it or saved as it, an import included, and a refreshed tab keeps it with the fields, so its save merges too. A profile saved over by name, an import and a quote opened again from the Dashboard (which keeps the version alone, `openedCompanyProfile`) merge nothing: there the overwrite question adds that the profile was changed after the quote took it (`CompanyProfileVersions`). It never says so of this page's own saves, also of one whose answer was lost; an import whose answer was lost never reached Quote Company, so there the next save asks or merges. Overwrite is refused when the profile changed while the question was open: staff read so, and the next press asks again. A quote saved before this kept no version, so there only a change made after the page first listed the profile is noticed. A script that saves over or deletes a saved pricing reference reads its `save_revision` first.
- A size typed on a line left to price later: run `python -m unittest tests.test_typed_size_stays_later tests.test_quote_truth_browser` and `tests.test_pricing_spatial_context -k price_later`. The first types sizes on Quote Basis, in Output, in both, in a copy and as the answer to a size the AI left open, in the page's own code against the app's server, and reads the Excel: each says "Price to be discussed" at the size typed. An X and then a tick on the "Unmatched" block puts back every line it took out, also after a Confirm or a reopening between them. It also opens a quote an earlier release left at "???", and holds what still asks for a price: other words, another section, a unit the price list has the item in, and a typed price that ended with its unit, which goes on asking after a Confirm, a sort, a reopening and in a copy, until staff decide. `tests.test_confirm_again_browser` holds that after a refresh too. A line that a new analysis gave other words is left for later by its own tick, whatever staff type in the older Output (`tests.test_reanalysed_output_browser` too). The browser test does it in the real page. The `price_later` tests hold the server to the table in `docs/ARCHITECTURE.md`, with every part of the request but the signed receipts changed.
- The order of the rows in Output: run `python -m unittest tests.test_quote_truth tests.test_prices_kept_browser`. The page and the server order the rows by the same rule: an item of the pricing reference stands where the reference has it, any other row after the listed ones of its section, and a section the reference does not have after them all. A row given another section in Output, also one of the reference, moves at once to the rows of that section, after the listed ones, and staff stay on it. With no row of that section in the quote it stands where the reference has the section, or after all rows. No other row moves for it, and with its old section again it is back in its place. Both sides know such a row by the rows of the last Confirm, which the quote keeps (`originalOutputRows`); a request without them keeps the plain order. The Excel and the PDF have the same order, with that heading once; the Excel also in the quote opened again, in its copy and after the next Confirm.
- Prices staff decided when a pricing reference changes: run `python -m unittest tests.test_changed_reference_prices tests.test_typed_prices_after_analysis tests.test_typed_prices_browser tests.test_typed_prices_long_browser tests.test_prices_kept_browser` (the first of the three browser files runs its parts two at a time), `tests.test_pricing_spatial_context -k price_later -k proven_receipt` and `tests.test_webapp -k owned_quote_currency`. A typed price, Included and "Price to be discussed" stay when the reference's prices or tax change. When its currency changes, the first Confirm of the opened quote stays on Quote Basis and names the typed prices that no longer count, with their old amounts (the first 20, then how many more; taller than the screen, as on a phone, the message scrolls inside itself, its X stays in reach, and Tab and the arrow keys reach its words: `tests.test_typed_prices_long_browser`), unless staff priced the line since; the next goes on, those lines read "???", and nothing but staff prices them: not a later Confirm, a refresh, a copy, Re-Analyse, or an X and a tick. They count again when the currency comes back. Re-Analyse keeps a typed price and Included on a line that it writes as in the last analysis (section, words, unit and item), whatever staff changed on their own row in Output and also after Reset Draft. A line that Re gave other words on Quote Basis is another line, so its price is not kept. Analysis Findings names each price given for words or a section of staff's own that the analysis replaced, each one not kept and each one whose line is gone. Every Re-Analyse writes these notes anew, so each is true for the quote as the last one left it, also with no Confirm in between; the AI is not sent them. Use reference price after an analysis kept the typed price is the later choice: Reset Draft on Quote Basis goes back to the analysis with the list price on that line and no note about the price it ended, also when it was chosen in the older Output of a quote opened again before its Confirm and in a copy made before that Confirm (the browser part `chosen`, to the workbook), when Re gave the line another unit since, and when its row was deleted in Output, where the next Confirm asks for the list price. Output's own Reset Draft and a price typed after it undo that choice. The note about the typed price goes as the list price is chosen. A line still at Confirm is refused with what to do first (tick it), and nothing is sent. A booth size applied after an analysis keeps a typed price for its Reset Draft (`tests.test_prices_kept_browser`, to the workbook). Where Reset Draft puts a typed price back on a line that had none of staff's as it was pressed (the list price was in its place, or its row was deleted or its item or unit changed since), Analysis Findings says so. An item picked for a line after a price was typed for it brings its own price at that Confirm, also after a change of currency and after Re-Analyse; Output names each line whose typed price went so, and every other typed price stays (`pickedItem` in the page harness, and the browser part `picked`, to the workbook, which also checks that Quote Basis shows a line priced later at a typed size as Output does, and that its block's X and tick keep it). When the reference loses a line's item, what staff give its row first, a price or Included, stays at every Confirm after it (the browser part `lost`); a later change of currency ends it by name as it does any typed price. A quote that waits for its new prices has no amount on the Dashboard. The server keeps a line to price later on the receipt its analysis was given, checked against the reference as it is now (`project_deferred_pricing`); forged, moved or changed ones are refused.
- Pictures of a saved pricing reference: run `python -m unittest tests.test_pricing_reference_storage tests.test_webapp -k pictures -k visual`. Every save of a reference keeps the pictures its rows still name, whatever else changed; a new picture never takes the place of one that stays; only a picture taken off its row, or another reference's, goes. A tax change alone then leaves the catalogue the same, so its quotes ask for no review (`opened-after-tax-change` in the end-to-end quote check).
- Pricing save recovery and integrity: run `tests.test_pricing_reference_storage`
  on Windows and Linux with disposable data. It covers process exits during
  create and edit, publication and cleanup, concurrent readers, corrupt
  records, legacy digests, and generator input. Its HTTP cases check that a
  damaged local pack or database row stays out of the profile and settings
  lists while its detail and export return 503 with a support reference. Run the rendered exact-order
  and HTTP failure cases in `tests.test_webapp`. SQLite covers metadata, BLOB
  and object modes. PostgreSQL 17 covers metadata and object modes with
  synthetic object bytes.
- Pricing-pack reads and numeric admission: Run `tests.test_codeql_boundaries`
  and the exact-pack, quote-basis and primary-order cases in `tests.test_webapp`.
  Preserve valid nested catalogues and reject escaped manifests/catalogues before
  reading them. Linux CI covers real links; Windows controlled resolution tests
  retain the existing native-link qualification limit. Generator brief writes
  must use the private atomic writer, with mode 0600 checked on POSIX.
  Generic resolution, listing, public summary/detail and asset access must share
  the same fence. Unsafe entries cannot disclose their manifest or substitute a
  default catalogue; safe listing peers remain available, unrelated errors stay
  visible and valid Windows directory aliases retain their public spelling.
  Canonical string-prefix admission must include the directory separator, retain
  Unicode path spelling and keep the resolved-path checks. Exact-parent and nested
  paths must pass the same unconditional prefix admission. Cover both directory
  and asset siblings sharing a prefix before Path resolution, nested Unicode
  catalogue filenames and resolution failures.
- Diagnostic JSON privacy: Run `tests.test_codeql_diagnostic_privacy` with mocked
  providers and configuration. Live-smoke results expose fixed outcome metadata
  while keeping model and provider exception text internal. Readiness output may
  name required environment keys but must not echo their values. These tests make
  no paid provider calls or live network probes.
- Reusable company-profile import/export: Run `tests.test_profile_roundtrip` and
  the existing profile import, overwrite and export endpoint cases. Applying an
  imported profile must preserve quotation analysis, reviewed rows and workflow,
  while invalidating existing downloads even when only the layout changes.
  Database and object-storage exports must carry the exact owning profile's
  workbook, survive reimport, respect workspace isolation and refuse an unavailable
  required layout. A normal profile save must retain its existing behaviour.
- Output pricing review, manual price detection, subtotal, Excel download, or quote generation: run generator unit tests plus an app smoke test that reaches output.
  Run QuantityLayoutTest for quantity/unit output: decimal and integer tokens,
  longer units, complete centred text at the selected font size, unchanged amounts,
  shared quantity/description row budgets and page-boundary admission. Reject a
  numeric token or complete line-item block that cannot fit the selected layout.
  Its native LibreOffice regression checks rendered digit ink, since complete PDF
  text extraction can conceal a clipped leading digit. Keep the short quantities,
  selected profile column widths, print area and existing fonts unchanged.
  Acceptance and signature text must preserve every plain or rich paragraph and its
  emphasis. Test visible left/right template widths, narrow and wide unbroken text,
  combining marks, literal formula prefixes, larger fonts, dynamic signature
  offsets, exact fitting/one-row-over admission and oversized continuation. Keep
  the existing short-text positions, optional-text capacity, final labels, logos,
  print-area and font controls. Run AcceptanceSignatureLayoutTest; its native
  LibreOffice test must run in CI and checks actual glyph-box paint plus signature
  clearance. Text extraction alone cannot detect the retained clipping failure.
  Local renderer skips remain explicit gaps until native rendered proof exists.
  Exercise the actual web payload mapper into the workbook, using nested and flat
  plain acceptance/signature fields, CRLF/internal blank lines, literal HTML-like
  text and formula prefixes. Selected acceptance/signature style fonts must remain
  explicit in the master and conversion copy, with emphasis and master bytes intact.
  Keep base/Unicode-mark sequences together across rich-run boundaries, including
  nonspacing/enclosing marks with combining class zero and spacing marks. Native
  rendering must also check a larger selected font's actual PDF size and paint.
  PDF conversion must preserve the XLSX master bytes. Resolve DrawingML Latin
  theme-font references from that workbook's internal theme in a temporary
  conversion copy; retain explicit fonts, run sizes/emphasis and every other
  workbook part. Test custom major/minor fonts, explicit-font/no-theme inputs,
  unresolved/external/ambiguous themes, converter input and temporary cleanup.
  The real LibreOffice fidelity regression must measure company-header fonts
  as well as geometry, so a monospace substitute cannot pass as equivalent.
  A Calibri-compatible Linux font still does not prove exact Excel typography
  or pagination; native Excel and installed PDF comparisons remain required
  before claiming that fidelity.
  Partially formatted SpreadsheetML text runs must also materialise their
  workbook-default font and size in the conversion copy. Cover inline and
  shared strings, explicit run overrides, theme schemes and missing defaults;
  preserve plain cell inheritance and the XLSX master. The real renderer check
  must reject a monospace font for the client text, independently of the header.
  A review result with an explicit empty or diagnostic-only file list must save
  as review without entering atomic workbook publication. Test this with the real
  generator, migrated database and synthetic object backend, then resolve pricing
  explicitly and verify a real durable XLSX after owned scratch cleanup. Completed
  results with missing artifacts must still fail storage validation; partial review
  results declaring XLSX retain artifact validation. Legacy results without file
  declarations retain guarded output-directory discovery only until the saved-result
  contract is migrated; the publication owner must preserve that consumer meanwhile.
  Export diagnostics carry a server-created row token and the original source row
  ID. Test exact correspondence against the captured final brief, including
  reordered, missing, extra, duplicate and formula-prefixed identities. CSV prices
  cannot create authority. Structured results preserve manual/quote-currency FX
  and demote rejected catalogue claims before direct/resumed failure, review or
  completion adoption. Current malformed results must keep existing rows and
  refuse new artifact adoption. A direct current completion/review missing its
  structured contract must fail. Only saved-job resume may retain usable current
  rows for a legacy-format result; an empty legacy resume must not invent readiness.
  Current hard-generator/pre-generator failures may legitimately omit diagnostics:
  preserve the original failure/reference/return code and rows, with no new files.
  Missing diagnostics alone never identify an old runtime. New generation jobs
  persist their output-row contract marker before dispatch; a restored starting
  operation upgrades before its dispatch, while a present invalid marker rejects.
  Only an already-running saved job with no marker uses legacy row retention.
  Cover missing/valid/invalid marker across direct, starting and running/resumed
  operations, completion/review/failure, and present/absent result contracts.
  Run `tests.test_webapp.GenerationOutputRowsRegression`,
  `tests.test_webapp.GenerationDiagnosticReadFailureTest`,
  `tests.test_generate_quote.GeneratorDiagnosticIdentityTest`,
  `tests.test_quote_flow_reliability` and `tests.test_owner_uat_contract`.
  The generation-output harness builds immutable production source once per
  invocation and evaluates it in a fresh VM for each case. Preserve all nine
  tests, their assertions and matrices, and the 30-second subprocess limit.
  Duplicate must preserve current Output edits/subsets independently of its Reset
  snapshot, strip source-bound seals/catalogue claims, and obtain target grants
  only through the selection request Confirm sends: Confirm itself, or a
  Duplicate of a confirmed quote, which sends the copy's own ticked catalogue
  lines for the server to price afresh for the copy (never the source's prices). Cover save/reopen, manual FX,
  exclusions, wrong scope/quote/digest/unit, stale revisions, asynchronous
  operation/auth-scope changes, and genuine guarded XLSX bytes. Retain the
  original quote unchanged. The rendered resume check is
  `node scripts/playwright-owner-uat-basis-repair.mjs --resume-export --fresh-analysis --lines=0 --latency-ms=0 --currency=SGD`.
  It holds the accepted browser poll, lets the real worker commit, reloads into
  ordinary resume, and verifies automatic save plus fresh protected bytes without
  another generation, publication or provider call.
  Local synthetic tests do not establish the cause or
  job/artifact/counter outcome of a historical installed failure.
  Output's Use reference price action must synchronise the draft, verify any
  existing server grant, and request a new grant only through conditional pricing
  selection. Test missing/copied catalogue keywords against uniquely included
  basis identities, current reference checks, refusal and stale/authentication
  responses, including context changes inside the production HTTP helper's CSRF
  refresh and valid advancing selected-row ledger acknowledgements. Keep the
  edited Output subset, manual FX prices and Reset snapshot;
  never rebuild all basis rows as a side effect of selecting one price. Use
  reference price never does nothing: on an enabled control, a row it cannot
  price (editor gone or the row changed, no matching catalogue price, a row not
  linked to exactly one Quote Basis line, a catalogue item that no longer fits)
  gets a "Row N:" message saying why; a disabled control says why in its title.
  Output checks a row's price the way the table shows it: a row the server left
  without a price ("???") needs one, and a refused selection gives its reason,
  whatever the quote's commercial state (`outputRowsValid`). Run
  `python -m unittest tests.test_output_reference_selection` for the closure
  matrix (each refusal and the price rule) and a rendered duplicate, target
  grant, reopen and protected XLSX check. Section 7 of
  `scripts/playwright-reinclusion-decisions.mjs` replays the release copy's
  edited-size sequence from release UAT: a generated quote reopened with sizes changed
  on Quote Basis (Enter; Escape then click away), a price cancelled in the older
  Output, Download back to Quote Basis, Confirm: each line keeps its catalogue
  price at its new size, and a row whose price was taken away asks for one and
  is priced again by Use reference price. An excluded line keeps its X and its typed
  size through the reopen and is priced at that size once ticked, and a reference
  price that no longer fits its row is refused with the reason.
  Before each reference-outage baseline, the driver finishes the old document's
  pending draft-save owner. Queued debounce work is synchronised through the
  existing save operation; in-flight acknowledgements are awaited before either
  browser recovery string or durable metadata is captured. Failed saves or a
  changed authenticated target refuse the checkpoint. No quiet delay, timestamp
  normalisation or weakened byte comparison is used. The deterministic startup
  pack retains its prerequisite/authority matrix and proves the former prefix
  captures too early, while the completed boundary preserves both strings.
  Startup must finish pricing-reference hydration before admitting saved quote
  rows or releasing the boot persistence fence. An unavailable, malformed or
  throwing reference load, or a saved reference the server lists as unreadable
  (`pricing_references_unavailable` in `/api/profiles`), must preserve the exact browser recovery payload and
  durable quote, retain the loading hold, and dispatch no saved operation.
  Run `tests.test_startup_profile_recovery` for the prerequisite matrix. The
  rendered Output-selection regression injects a local reference-list outage,
  then reloads successfully and verifies retained catalogue/manual authority,
  FX, edited subset and Reset snapshot before protected XLSX generation.
  Include successful responses with malformed reference entries, duplicate
  identities and an unreadable saved reference. Hold current-scope priced recovery
  unchanged. A saved reference that is deleted instead opens the quote with its
  pricing review and no price of that reference, while allowing a genuinely empty new workspace to open Settings.
  Matching reference headers also need the catalogue content used by saved
  claims. Exercise missing, malformed, duplicate and inconsistent items under
  an unchanged reference basis across saved rows and Reset. Keep legitimate
  changed-basis commercial review and supported nested snapshot restoration.
- Any pull request whose `UAT:` line says OWNER_TEST_NEEDED: name there the line of the [release UAT checklist](internal-uat.md) that holds its steps, adding or extending one in the same pull request where none does. Steps a machine can judge get a test instead.
- Any change that adds, removes or renames a control in `webapp/static/index.html` or `webapp/static/app.js` (an HTML template, a `qtNode(...)` call or a `document.createElement(...)` control): update its line in the [release UAT checklist](internal-uat.md) and run `python scripts/check_uat_checklist_controls.py`; changes to the check itself also run `python -m unittest tests.test_uat_checklist_controls`.
- Files being read at Upload, and the start of an analysis: run `python -m unittest tests.test_upload_counts tests.test_upload_reads_browser` (`scripts/playwright-upload-reads.mjs`, one part per test). At most 8 files of a choice are read, and the free places are counted after the last wait (`addReferenceFiles` in `app.js`), so choices made at once never pass 8. A file that is too large or cannot be read is left out alone, and every file left out is said in the line and the popup. While a reference file is read the line says so; an analysis waits for it (`filesAreReadForAnalysis`), a second press changes nothing, and a file turned away during the wait stops the start, so staff see that before they pay. The banner says "Sending your files." until the server has taken the job, and its clock counts from the press, also after a refresh.
- Whether a file card on Upload says saved or missing: run `python -m unittest tests.test_upload_marks_browser tests.test_pictures_by_name tests.test_tab_recovery_rows` (`scripts/playwright-upload-marks.mjs`, one part per test, two at a time; made-up files, no AI). `DraftFileContents` in `app.js` is the record of what the server holds and the one place that decides a mark (`standingOf`): a tick only for a file the server said it has, a cross for a file whose content is in no place any more or that a refused save left out, and no mark while neither is known. `saved`: the large tick and the light green for 2 seconds, then the small tick, and only a small one in a quote that is opened. `refused`: the files of a save that is refused for its size have the cross and "Not uploaded. Add it again." until a save takes them, and no file has a mark while the quote was changed elsewhere. `unanswered`: a file that went along with a save that got no answer may be stored, so it has no cross until the server says what it holds, whichever save was refused before or after (`mayBeHeld`). `focus`: the keyboard stays on the same file's Remove button when the list is drawn again (`UploadCards`), and a file saved while staff are on another step has its large tick once they come back. `missing`: a missing file that is added again goes back to its own place, also at 8 files, where Upload stays on while one is missing. `waiting`: a PDF, or a picture that is still read, has its card at once, its X takes it away for good, and after a refresh it reads as missing (`FilesWaiting`). `closed` and `closedNew`: so it does where the quote opens next after its tab was closed, also once an empty new quote was opened and left, and after a sign-out in another tab. It is work of a new quote that was never saved, so New Quote opens that again. A saved quote still counts as saved: no other tab is said to hold changes, no save waits, Logout does not ask, and the closed tab's copy goes after a day. The card is gone for good once staff remove it or the quote has the file. `closedTabs` and `closedAnalysis`: Modify quote takes over only a closed tab's copy with unsaved work; of one whose quote is saved it takes the names of the files that were not added (`openClosedTabCopy`, `namesFiles`), so the quote opens as it is now, and the tab keeps its own red cards of other quotes (`FilesWaiting.besideOwn`).
- Upload intake, PDF/image handling, sample loading, browser refresh persistence, or local file state: run server tests for request validation and a rendered Playwright flow for the affected upload/persistence path. Reference image limits and the AI image copy: `tests/test_reference_image_limits.py` and `tests/test_pdf_reference_limits.py`. The first also covers text hidden in an uploaded picture's data and tables (the server writes every copy anew for the AI, a small PNG as a PNG with the same pixels, clear parts on white, while that copy is at most 1 MiB, any other as a JPEG; [what this does not cover](ai-gateway.md)), arithmetic-coded JPEGs refused before decoding, and the message that names a picture or PDF the server cannot read (damaged, or with a password), also in a large save, which a quote that already holds the file still passes.
- Frontend layout, controls, settings, privacy page, or responsive behavior: run syntax checks and a browser/Playwright visual interaction loop on the changed screen.
- Auth, permissions, retired OIDC refusal, cookies, CSRF, file download boundaries, or secret
  handling: run `tests.test_internal_password_auth`,
  `tests.test_internal_password_auth_webapp`,
  `tests.test_internal_password_identity_continuity`, focused Platform/session tests, and
  then the full unit and Playwright suites. Internal identity changes must cover
  strict bounded JSON parsing, bidirectional subject/email substitution,
  role/workspace changes, policy fingerprinting, restart, route denial without
  a cookie, and browser positive/negative flows. Session lifetime changes must
  move time through the injectable `InternalAuthState(clock=...)` (unit, HTTP and
  the browser harness clock), never by patching `time`, and cover idle expiry,
  cookie renewal flags, the ended-session sign-in note and 401 recovery. What a
  refused sign-in says, and whose email an error log line carries
  (`webapp/error_log_staff.py`), also run `tests.test_refused_sign_in`,
  `tests.test_hosted_observability_verifier` and `npm run playwright:internal-auth`:
  an approved email and an unknown one must give the same page, and the email
  must stay out of pages, API answers, ordinary lines and AI usage records. Each
  refusal is logged under its own reason: a full sign-in table is `login_capacity`,
  never a wrong setting (`login_configuration`). The same
  suite proves that no log line holds an uploaded picture's name, the lines the page
  sends included (`logClientEvent` in `app.js`). Retired local login/callback
  tests must prove safe refusal and no provider calls even with former settings.
  A staff quote delete writes its `quote_session_delete_attempt` record before the
  reply on every outcome, the untrusted-host and quote-API refusals made before any
  route included (`tests.test_internal_password_identity_continuity`). Dashboard
  401 recovery has a hand-run script no test or CI job reaches:
  `node scripts/playwright-dashboard-auth-recovery.mjs` must pass end to end after
  a change to that recovery.
  Retain old-cookie rejection, logout state-cookie cleanup and exact historical
  owner IDs. Independent Platform behavior must use local synthetic adapters only.
- CI/CD, package scripts, dependency setup, or workflow files: validate the YAML/script syntax when possible, run the nearest local command, and update `docs/current-cicd-status.md`.
  Run `python -m unittest tests.test_ci_coverage_matrix tests.test_ci_browser_scope tests.test_smoke_wiring` for command selection, trace coverage and executable wiring controls.
  All nine browser steps have runtime-prerequisite gates (five in `validate-checks`, three in
  `validate-flows`, two of them in its first leg only, the rehearsal check in `validate-rehearsal`). The full app smoke
  includes isolated mocked-provider pricing/current XLSX after reload/recovery.
  Separate recovery and live-terminal steps own fresh state; each live terminal
  case starts its own server, browser and write budget. Python discovery
  runs fresh and saved Modify/restoration pricing cases without a scope override.
  The owner contract invokes `--g3-pricing`.
- PostgreSQL migration manifest, ledger, preflight, or operator command: run
  `tests.test_postgres_migration_ledger` against the isolated CI PostgreSQL
  service and require fresh apply, complete schema, exact checksums, no-op
  replay, drift refusal, concurrency serialization, read-only preflight, and
  failed-transaction rollback evidence. For the telemetry attempt evolution,
  also prove the 009-to-010 prefix transition, renamed historical CHECK
  discovery, successor constraint name and validation, row preservation, and
  refusal of missing, duplicate, unvalidated, drifted, premature, and stale
  attempt constraints on disposable PostgreSQL 17. For the provider of an AI
  call's record, prove the 021-to-022 step the same way: rows with no provider,
  `openai` and `deepseek` unchanged, `openrouter` accepted, any other name and any
  other earlier check refused. Never point this CI test
  at a provider or production database.
- A database guard that no longer guards (a trigger dropped, switched off, on for
  replicas only, moved or given a condition, or its function emptied): one rule for each
  part answers for every check, `postgres_migrations._trigger_matches` for the trigger and
  the text in its migration for the function. Run
  `tests.test_runtime_privilege_contract` (the migration inspection and the
  privilege validator), `tests.test_quote_api_service_custody_schema` (the API's
  start check) and `tests.test_runtime_dependency_health` (the app's own start
  check, at every step from the one live has, and a real refused start) on the
  disposable PostgreSQL 17, and `tests.test_admission_schema_compatibility`
  without a database. A sound database must pass each check at every step.
- An activity record the database refuses, by a broken guard or for itself: run
  `tests.test_activity_record_refusals`. A stored change is answered as saved and the
  missing record is logged; an AI step is refused before the AI is called, and a record
  refused after the call still refuses the step. A new AI call must go through
  `gateway_request`; a new record of a change that is already stored uses
  `record_stored_change`. The same file covers a quote template save the database
  refuses (answered like the other Settings saves, nothing stored) and one stored just
  before the database is lost (answered as saved).

- Browser harness startup and cleanup: run `python -m unittest tests.test_smoke_harness_lifecycle tests.test_owner_harness_lifecycle`. Preserve non-zero startup failures, handle already-exited children, and register exit listeners before signalling. Synthetic browser login must use its actual loopback origin; generated carriers must resolve shared helper imports from the maintained source.
- Missing AI pricing import configuration: run the Markdown missing-configuration test in `tests.test_webapp` and `tests.test_pricing_import_telemetry`. Assert zero sends, unsaved/non-saveable state, a configuration-required review layout, and matching support references. Keep transport, refusal and invalid-output negative controls distinct.

- AI operation lifetime: run `tests.test_gateway_operation_lifecycle` with the gateway, telemetry and import suites. Cover all five routes, missing/malformed configuration and credentials, success, refusal, response shape and JSON failures, logger exceptions, nested same-feature parents, concurrent threads, and immutable metadata batches. Keep exactly one terminal record per actual send and canonical zero-send validation. The G3 metadata fixture must admit source-backed synthetic metadata through real gateway admission while rejecting other operations and external network access.

- AI telemetry attempt numbering, pre-transport validation, provider fallback,
  or model privacy: run `tests.test_telemetry_producer`,
  `tests.test_openai_draft_request_contract`, and
  `tests.test_ai_basis_chat_stress`. Assert attempts count actual sends,
  request-validation events persist only the canonical zero-send tuple, and
  invalid model labels are projected before logs, summaries, fingerprints,
  and telemetry. Assert too that every record names the gateway (`openrouter`)
  and takes nothing from another operation in progress, that a SQLite file at
  either earlier step is upgraded with its rows kept, and, on the disposable
  PostgreSQL 17, that a database without migration 022 refuses the AI step
  before anything is sent.
- Draft pricing authority binding, run-to-session forensic linkage, or live
  Settings selector refresh after a same-id pricing-reference save/delete:
  run the focused pricing-draft regressions in `tests.test_webapp`,
  `tests.test_forensics_feedback_retention`, and
  `tests.test_openai_draft_request_contract`, plus
  `node scripts/playwright-smoke.mjs --g3-pricing`. The browser mode starts a
  temporary local server and deterministic synthetic provider; it checks exact
  catalogue rebinding, unresolved custom rows, persisted quote state, safe
  forensic counts, feedback lookup, and immediate selector refresh without a
  live provider call. Also run `tests.test_generate_quote` to retain the XLSX
  boundary checks.
  Cover mixed identified/unidentified rows, duplicate IDs, and repeated text
  with differing quantities or units. Basis ownership must not transfer a
  selector to another row; alignment must recalculate trusted amounts and
  repeated normalization must preserve the result.
- Possible Match selection, AI Confirm ticking, quote-basis click responsiveness
  or Confirm Quotation Basis: run the `test_owner_uat_*` and `test_ledger_*`
  cases in `tests.test_webapp` and `npm run playwright:owner-uat-basis`. The
  rendered script uses the real server, UI, normalisation, persistence and XLSX
  path with a deterministic synthetic draft, a saved (`EXISTING`) quote, similar
  catalogue entries, a non-reference quote currency and injected request
  latency. It checks trusted catalogue authority, FX-correct quoted price and
  amount, review-only rows staying `???`, Output edits, reopen and protected
  XLSX amounts bound to their own workbook rows plus the totals block.
  Include a fresh Custom proposal with equivalent `pcs`/`nos` units and a
  saved catalogue `reference_section` different from its canonical section.
  Confirm must retain the server-admitted row and its authority by stable
  source ID through Output, save/reopen and XLSX; unidentified or unrelated
  rows still require section-compatible heuristic matching. The in-flight
  save regression uses `--fresh-analysis` to cover this without an initial reopen.
- Pricing trust is server state (the quote's `pricing_ledger`), never request
  JSON. A row keeps a catalogue price only while the server grants that exact
  row, item, reference digest and catalogue unit: an analysis match sealed by
  the server (`pricing_analysis_seal`, ingested into the ledger on the next
  save) or an operator selection recorded by `POST
  /api/quote-sessions/pricing-selections` against the row's current revision.
  Saves never grant: they bump the row revision on any change and permanently
  supersede a grant after a saved Exclude, Custom, removed row, other catalogue
  item, other pricing reference or incompatible unit. Manual and Included stay
  operator overrides; Use Reference Price restores only a live grant. The
  selected catalogue label is reference evidence, not additional independent
  row detail. Run `test_selected_reference_label_is_not_independent_detail`
  and `test_ledger_reference_only_label_selects_saves_and_reopens` in
  `tests.test_webapp` for canonical and leading-unit labels whose words also
  name another catalogue family, real server selection, save/reopen and final
  brief pricing. Additional conflicting detail, ambiguous identities, quantity
  divergence, incompatible units and non-Include basis lines stay refused.
  The `test_ledger_*` cases cover forged authority (variant flip, deleted authority,
  self-built catalogue authority), replay after a saved exclusion or
  replacement, stale revisions and concurrent tabs, an interrupted commit,
  legacy quotes (persisted catalogue prices kept, `HISTORICAL` rows never
  promoted), cross-user, cross-workspace and cross-quote isolation in sqlite
  database mode, and units: a quantity is reused only when both units count the
  same thing (`pcs`/`nos`, `m`/`m length`/`m run`, `sqm`, `sets`, `lot`); `10 pcs`
  is never `10 sets`, and count, lot or length is never area. Such rows stay
  unpriced for manual review; no conversion factor is inferred. The rendered
  script expects the `lot` video row to stay `???` and exactly one
  pricing-selections request at Confirm. Fresh Possible Match candidates use the same
  measured-unit and detail compatibility checks as Confirm; incompatible candidates
  are omitted without inferring a quantity conversion. The rendered script injects
  one synthetic pre-upgrade cached candidate and checks its explicit unit refusal.
  Compatible aliases retain their saved basis quantity and use the server catalogue
  unit and price. Quantity divergence refuses before any grant; original provider
  units survive draft finalisation and saved-ledger review. For timing evidence add
  `--measure-only --cpu-throttle=4 --catalog-extra=300` (optionally
  `--cpu-profile`); it reports Event Timing input-to-paint per click and the
  time until `Preparing Output` paints.
- Quote Basis tick, X, block tick or X, quantity edits, the browser recovery
  copy or quote draft saves: run `npm run playwright:click-budget` (CI job
  `Quote Basis click budget: test`, which the required `Quote Basis click
  budget` check waits for). Its probes and count checks live in
  `scripts/lib/basis-click-probe.mjs`, which Pass A of the live-data test also
  runs on the copy of live (`npm run playwright:rehearsal-check` covers that
  path). It uses real-shaped groups (Matched, Review and
  Unmatched lines with server pricing offers, AI proposals, estimated sizes) and
  about 16 MB of reference files uploaded through the real intake. At 4x CPU
  slowdown it ticks, crosses and block-ticks every group, then sends a burst of
  five Unmatched clicks. It watches each for 1.5 s, in which the deferred quote
  save must be sent (a save sent later fails), and then until that save is
  answered, however slow the server is. Each click may write the
  browser copy of the quote once, never rewrite unchanged files to IndexedDB,
  never fully re-render the list, keep every unchanged row's DOM node, and leave
  exactly the DOM a full render gives. A burst saves the quote once, without
  files the server already has, and a tick or X saves only its lines
  (`POST /api/quote-sessions/line-decisions`, at most 32 KB posted; the job
  prints the largest as `lineSaveBytes`), never the whole quote, but for the one
  tick that sets Output aside on a confirmed quote: that one may save it whole,
  once. On a reopened quote the byte budgets are its own sizes plus an allowance
  read from its own lines and Output rows (what a tick writes on a line, in the
  basis text and in the browser copy's restore key, a line's entry in the save, and in
  a whole-quote save a row's price checks, a second one where the row no longer has
  the words its price was given for), never as large as the quote, so one extra copy fails whatever its
  size; the job confirms its quote, measures what the ticks wrote, holds a
  click to no price check, and makes a click check them for Output's hidden buttons, which must fail.
  Serialised bytes, text encoding, long frames and
  input-to-paint have budgets. The build before this check was added fails it.
  The quote is then grown, reopened from the dashboard and probed as Pass A
  probes a real one (`probeOpenQuote`): at least 440,528 characters of browser
  copy, the largest real quote's, with byte budgets from its own sizes measured
  before the clicks (the browser copy once per click, the draft six times and the
  copy once per save). Each size a budget adds is bounded by something the page
  does not set (`judgeQuoteSizes`): the draft by a constant here and by the quote
  as the server holds it in Pass A (without the rendered Output rows a quote saved
  by an older version also holds), the rest by that draft or a constant. Last,
  faults put into that page before its sizes are read must each fail their own
  check: a second copy of the quote or of the draft in a click, a second browser
  copy written, a second copy of the draft in a save, a tick or X that saves the
  whole quote, a change never written or
  written only by its save, a click the app ignores, a plan that finds nothing to
  change, a save sent late, and quote data held twice in the browser copy, the
  restore key, the workspace view or the draft; a second X on an excluded line
  must be recorded as a click with nothing to change. `tests/test_live_e2e.mjs`
  judges the sizes and clicks of the two largest real quotes (counts only) the
  same way.
- The analysis seal attests only rows derived from the provider's result, in
  the unit the provider measured each row in (carried internally from the first
  normalisation, before rows re-unit to their catalogue items). Request or
  profile-default fallback rows are never sealed as analysis matches. Cover this
  through `POST /api/draft` with a deterministic provider stub, not only
  `normalize_ai_draft`.
- Database/object publication promotion publishes the staged outputs but keeps
  the draft and pricing ledger of any save that landed after staging, so a
  later saved Exclude or replacement is never undone by promotion. The
  rendered script's `--inflight-save` option starts a delayed draft save that
  is still in flight at Confirm and expects the single pricing-selections
  request to succeed (no false "changed in another tab" refusal).
- Quote template definitions: run
  `python -m unittest tests.test_quote_template_schema`. It checks the
  default-deny reader in `scripts/quote_template.py` against hostile JSON
  (duplicate keys, NaN, byte order mark, deep nesting, oversize), unknown keys
  at every level, wrong types and ranges, bad colours and fonts, hidden and
  control characters, formula-like text kept as plain text, the required item
  table and totals and the layout rules in `docs/quote-template-schema.md`. It
  also checks the Standard template against the bundled quotation layout
  (widths, hidden columns, margins, logo repeat, page rows, labels, exclusions
  text and sheet font) and pins what differs on purpose (page rows, columns F and
  I, the company box margin), so changing either one alone fails. The rendered output
  is compared with the bundled layout by `tests.test_quote_template_render`.
  Page-fit cases check each font's row limit at its boundary (small and large
  Calibri and Arial sizes) and the company details box room.
- Top section of a quote (client, date, title, project number, logo): run
  `python -m unittest tests.test_quote_top_section tests.test_typed_details tests.test_quote_line_refusals`
  and, where LibreOffice is, `python -m unittest tests.test_quote_pdf_pages`. They
  cover every address line on its own row, long lines going on in the next row
  (measured against true letter widths written in the test), the blocks and items
  below moving down, a formatted Project number, text in a hidden column (every
  text block with each choice of hidden columns), a logo
  that ends above the text and keeps its shape on every page, a top section too
  tall for page 1, and a quote date outside 2000 to 2099 or a logo that is not a
  PNG or JPEG refused by the page and the server. What the editor names beside its
  buttons (a table heading or free text the print cuts, a large total or a quote
  date under 6 points) is covered by `tests.test_quote_template_editor_model` and by
  `scripts/playwright-quote-templates.mjs`.
- Quote template rendering: run
  `python -m unittest tests.test_quote_template_render`. It renders synthetic
  quotes with the Standard template and with the bundled layout workbook and
  requires the same cell text, formulas, number formats, merges, column widths,
  print area, page breaks and hidden rows. It also renders a changed template
  and checks that added, removed, renamed and reordered table columns, moved
  header blocks, fonts and colours, logo size, place and repeat, and the totals
  formulas follow the template; that template and quote text never becomes a
  live formula; and the `--quote-template` option of `scripts/generate_quote.py`.
  Page-fit tests at 100 % scale (a compact grid, small fonts and tall rows)
  check the row each page keeps spare for Excel's printed row height, and
  columns that would print below 13 % are refused (pinned on both sides of 13 %).
  Logo and quantity-column tests check that a logo wider than its block and a
  quantity column too narrow for three digits are refused, that hidden columns
  give a company box no room, and that every accepted quantity column renders.
  Number tests check that only a number its column has no room for is set to
  shrink to fit; `tests.test_quote_pdf_pages` prints such numbers in columns 4 wide.
  Its LibreOffice PDF smoke prints Standard, the changed template, Standard at
  Calibri 9 and Standard at Arial 16 (an exact-width limit) at their largest
  accepted row counts on the expected number of A4 pages with all text inside the page; it skips locally
  without LibreOffice and fails in CI if LibreOffice is missing. Changes to the
  legacy layout path also run `tests.test_generate_quote`,
  `tests.test_profile_layout_safety` and `tests.test_quote_exclusions`.
- Words beside the amounts: run `python -m unittest tests.test_quote_words_beside_amounts`
  after any change to how a description or a section title is broken into lines. It
  checks that a first line too wide for its room is broken so that every word is
  there, that a line in Russian, Greek, Thai or another measured script keeps its
  rows when it fits, and that saved templates give the same workbook as before
  wherever nothing was cut (recorded digests). `tests/quote_template_support.py` holds
  Standard as it was saved in copies made before it printed at 70 %.
- PDF pages: run `python -m unittest tests.test_quote_pdf_pages` after any change
  to the PDF export, page breaks, row heights or page settings. It prints made-up
  quotes with the installed LibreOffice (bundled layout, Standard, admin templates
  with other fonts, row heights, margins, logos and columns, long and rich text)
  and checks in the real PDF that each page holds exactly the rows between two
  manual breaks, with its table header and logo, at the workbook's positions and
  one zoom: 70 % for Standard, from one page to more than four, and 59 % for a copy
  saved earlier; and that no word of a description prints under its amount. It skips locally without LibreOffice and fails in CI if it is missing.
- Saved quote templates: run `python -m unittest
  tests.test_quote_template_storage tests.test_quote_template_permissions
  tests.test_quote_template_generation tests.test_profile_quote_template_fields
  tests.test_pricing_reference_quote_template`.
  Storage runs on SQLite and, where `SQAG_TEST_POSTGRES_*` is set (CI), on a
  disposable PostgreSQL 17 database as the runtime role: the template limit
  checked inside the save transaction, two saves forced to meet at the last
  free slot (both are saved if the workspace lock is removed), stale save
  numbers, one default per workspace, permanent deletes, workspace isolation and
  the app before migration 013. Permissions use real loopback HTTP: only
  admins list, read, check, save, delete, set the default or tag a pricing
  reference; staff, platform viewers and blocked platform sessions are refused
  on every route, signed-out and CSRF-less calls change nothing, hostile tag
  values write nothing and run no AI step, a profile save cannot set a template
  and the profile template operation is refused for every role, and refused
  saves (limit, old save number, missing or built-in template, a tag naming a
  missing template or pricing reference) return their own reason and message,
  not the generic storage error. Generation runs the real generator through the
  job path: the template a quote's pricing reference tag picks, a profile
  pinned to another template changing nothing, the note when the tagged
  template was deleted, the run record's `source`, old quotes downloaded
  byte-identical over HTTP after the template is edited or deleted, and a
  profile with a layout workbook of its own producing the workspace default
  template's workbook. Database profiles are read through the job path too:
  new profiles store no template choice and follow the workspace default, and an oversized
  run record compacting the template definition first. Profile logos must start
  with the PNG or JPEG file signature they declare. Migration changes also run
  `tests.test_admission_schema_compatibility`,
  `tests.test_postgres_migration_ledger` and
  `tests.test_runtime_privilege_contract`.
## Manual price and restored search contract

Output defaults to editable reference prices, read-only FX and derived quoted unit prices.
The explicit Quote-currency override action stages an empty transient replacement;
only a valid cent-exact commit changes authority. Escape cancels. Catalogue no-op
and cancellation preserve authority and revision. Invalid editors block saves,
navigation and generation before effects. Resolve tagged overrides through Reference
price before switching quote currency. At an exchange rate a line is its quantity times the unit
price shown (1.01 at FX1.37 shows 1.38, so three give 4.14), worked out by `converted_line_amount`
and its copy on the page. A line saved while the whole line was converted (4.15) keeps its amount
until its quantity, its price or the rate changes, also on a page left open over the update, after
Confirm with nothing changed, in a duplicate and in its files. A changed line takes the rule also where
converting it whole gives the amount it had: the page keeps the numbers an opened quote was saved with
(`SavedLineAmounts`), the server and the Excel compare those of the row (`saved_line_amount`). The Dashboard card counts with the
whole rate and shows four decimals of it. An exact half cent rounds up (40.5 x 2,946.45 is
119,331.23), the same in the server, on the page, in the Excel's own formulas and in
the PDF, tax included; a line saved a cent low before that rule keeps its amount, also
after Confirm on Quote Basis, in a duplicate and in a new file at an exchange rate. A pricing
reference's unit price, cost times markup, rounds the same way (1.15 x 1.3 is 1.50); one saved
earlier keeps its stored prices, which the Excel uses too, until an admin saves a change to it. Run
`tests.test_commercial_amounts`, the LibreOffice recalculation below and
`npm run playwright:e2e-quote-flow -- --only half-cents`; for a quote with an exchange rate also
`tests.test_reopened_quote_money` and the scenario `converted-amounts`.
A new manual authority records `price_currency` only when it matches that quote
currency. Its value is not multiplied by FX again. Catalog prices and legacy
manual authorities without that field retain reference-currency conversion.
The server and XLSX generator reject mismatched tags and extra catalog fields.

Run `python -m unittest tests.test_owner_uat_contract` for the cross-boundary
regressions. Its rendered G3 fixture uses the native temporary directory to keep
Windows publication paths bounded; evidence stays under `_logs/browser/`.
It checks suggestion selection after Output, a distinct catalog positive
control, forged suggestion prices, FX editing and reopening, persisted visible
Dashboard search, protected download identity, and actual XLSX row amounts.
Its Output price-edit debounce check runs the real commit and save-queue code on
a fake clock: Enter commits, the render's nested change and focusout cannot commit
again, a second edit replaces the first timer, and the one save fired by hand
carries the last price. Each queued save waits the app's 650 ms delay. Three broken
copies of that code (a queue that keeps the old timer, a commit that saves at once,
a delay of 0) must fail it. Browser checks that a draft save
did not happen read the page's save owner after a real signal, never after a fixed
wait, and each has a positive control that the same probe sees a queued save.
No live provider is used. Retain existing authority, generator and commercial
regressions and require complete exact-head CI, including native output.

FXUI-R01 through R11 are bound by the owner contract suite: explicit reference and
quote denominations, catalogue no-op/cancel, immutable C17 predecessor readback,
transient staging, exact precision, previous-currency admission,
amounts from the unit price shown, rendered event/sort/mobile behavior, deferred save ordering,
and authority/current-publication protection. The immutable synthetic predecessor
in `tests/fixtures/fxui-c17-predecessor.json` was produced by C17 main
`eda4dd086b8e570632321a0b8e9f595ec6903a5b`, SHA256
`1db57ff326ad072ecef74f146c5c5c1965fe5d55c1028de0ff30dcf0ea5a0d99`.
Candidate tests consume those bytes unchanged in browser and server checks.
The rendered carrier also checks invalid editors before save/job/window effects
and consumes the protected generated XLSX, its persisted authority and SHA256.

Delayed generation synchronization must refuse keyboard editor opening while busy.
A transient invalid editor appearing across the await must block actual job
dispatch; cancel and retry must dispatch exactly one job. The shared dispatch
admission also covers saved-job retries and XLSX/PDF consumers. Verify desktop
heading text fits inside cells at 1440px and 1100px, retaining mobile readability.
Accepted large decimal prices must reopen as plain decimal text in both
denominations. Enter/Tab without changes must preserve exact authority, revision,
draft key, save count and artifact identity; precision-changing input still rejects.

## Regression Standard

### Fresh provider response admission

Run `python -m unittest tests.test_provider_response_admission` together with
`tests.test_basis_dimension_contract`, `tests.test_basis_source_provenance`,
`tests.test_openai_draft_request_contract`, `tests.test_ai_basis_chat_stress`, and
`tests.test_quote_flow_reliability`. Fixtures use synthetic data, denied outbound
sockets and explicitly mocked provider responses. Full Analyse must reject
inconsistent measurements or malformed scope before pricing and sealing, with a
support-safe error reference rather than a substitute local draft.

Cover canonical positive quantities, decimal-comma/percent/bool/nonfinite and
float underflow rejection, coherent prefix-only measurements, conflicting text,
structured and linked measurements, and unrepresentable derived prices. Keep
same-text physical rows with distinct IDs through review, actual server selection,
Output, save/reopen and protected XLSX. Coherent ID aliases and generic equivalent
units (including Unicode square metres) must preserve original provenance;
ambiguous/unbound identities reject the response without partial success. Blank
original measurement units never gain a catalogue grant from a later display unit.

Supplied arrays, objects and rows must have supported shapes, with no silent
material row removal. JSON admission accepts one bounded object and rejects
duplicate keys, array wrappers, extra objects and nested nonfinite numbers. Keep
the demonstrated fenced/trailing-prose chat consumer until its response contract
is explicitly changed. All five maintained gateway callers share shape/completion/refusal checks.
The retained legacy envelope parser tests cover historical consumers only.
Single-send analysis and pricing calls send once; text retries stay on the captured
route and never switch model, provider or response parser.
Run `tests.test_openrouter_gateway` and `tests.test_image_observation_contract`
for response framing and state. The gateway suite uses the OpenSSL CLI to
generate a temporary certificate and exercises both image modes and both Basis
routes over loopback TLS. Verify valid and interrupted closure, fixed-length and
chunked framing, explicit refusal and incompleteness, and genuine transient and
schema errors. Ordinary bodyless response mocks cover final 1xx, 204, 205 and
304 across both image modes, synthesis and both Basis routes. Assert zero body
reads, compatible status reporting, response closure, no body diagnostics or
retry, and one settlement with unknown cost. Verify that a failed image batch
preserves the saved quote and stops before synthesis in both modes.
Confidence supplied by a fresh response is an integer from 0 to 100, including
0 and 1; fractions, percent strings and conflicting aliases reject. Saved/user
confidence and commercial-number normalisers remain compatible with their existing
consumers, and saved blank seals/ledgers are never upgraded. Identified items-only
and legacy basis shapes retain optional-field support; supplied structured basis
must own every supplied material item exactly once.

Existing genuinely empty-provider-row finalisation retains request rows only for
review, and only when the reply has no line that could make a row of its own; its analysis seal grants no catalogue price to those fallback rows. The
quote finaliser owns this recovery path until the recovery contract is explicitly
replaced. Cover its unpriced save/selection boundary separately from malformed
material responses, which must reject before any partial success.

### Full-draft Responses contract

Run `python -m unittest tests.test_ai_response_contracts` with the gateway,
request, provider-admission, synthesis-repair and batch-parallelism suites below.
Use synthetic configuration, fake gateway responses, denied outbound sockets,
`SQAG_DISABLE_DOTENV=1`, disabled bytecode and approved temporary directories.
The schema setting defaults off; enable it only in explicit fake-gateway tests.
Keep existing default-off and saved/history compatibility coverage unchanged.
A field shape's plain schema lists only the fields a reader must send, and the
tests check that against what admission accepts left out; the strict schema sent
to the model still lists every key, with optional fields nullable.

| Strict final-draft state | Required effects |
| --- | --- |
| Setting absent, empty or false | Existing wire format; no schema-bearing request. |
| Exact true, valid standard or High Quality output | Canonical closed schema and strict format; local admission before business normalisation. |
| Page observations or any other operation | No final-draft schema; mismatched contract identity denied before sending. |
| Missing or altered request schema, invalid setting, oversized request | No credential read or send; complete schema included in size preflight. |
| Eligible missing field in batched synthesis | At most one same-route/schema repair within the existing budget; no page replay. |
| Missing field in single-send, repair disabled or exhausted | Reject without extra send; retain usage and missing-path diagnosis. |
| Invalid supplied value, extra property, non-object JSON, refusal or second failure | Reject without normalisation, pricing/sealing or a usable draft. |
| Endpoint/schema rejection, including local mode | Fixed terminal reason, generic referenced error, no retry/repair/fallback or dependent finalisation. |

Independently pin required `confidence_pct`, recursive `additionalProperties:false`,
`strict:true`, `text.format`, exact provider policy and safe structural fingerprints.
Mutation controls must detect removing each guard or relaxing
`require_parameters`. Exercise ignored enforcement, second failures, mixed
missing/invalid fields, schema-sized boundary preflight, null-to-absence adaptation,
known/unknown cost settlement and one terminal event per send. Assert support
reference agreement and no canary prompt/output/provider prose in diagnostics.
Run the lifecycle, spend, import telemetry, quantity/dimension, basis chat, quote
flow and API contract regressions too. Existing discovery includes this module;
no CI policy, command, secret or required-check change is introduced. Real endpoint
qualification, enabled installed-host/browser acceptance and rollout to other
operations remain separate holds requiring owner approval.

Run `python -m unittest tests.test_openai_draft_request_contract` for full-draft
request changes. This suite uses synthetic in-memory JPEG/PNG/WEBP/PDF media,
mocked transport, and a socket-level outbound-network denial backstop. No live
provider call is part of this validation.

Invalid supplied references reject the entire draft before filtering, and the
assembled Responses envelope is checked immediately before sending. Original
PDF attachments, rendered-page order/budget, catalog visuals, configured model
and reasoning, and prompt semantics remain unchanged for valid inputs. Full
drafts have one provider-send budget; unrelated routes retain their retry rules.
Draft PDF rendering does not retain local debug images.

Failure diagnostics permit only enumerated provider classifications and bounded
structural `error.param` paths supplied by the provider. Paths are never inferred
from messages. `request_shape_sha256` hashes a versioned structural projection:
field/type markers, ordered content discriminators, detail levels, and MIME
classes. Prompt text, filenames, media/base64, private identifiers/URLs, model
configuration values, credentials, headers, and raw provider bodies are excluded.
The fingerprint is not evidence of historical failure causation.

The final assembled Responses envelope enforces the application's combined
`input_file` ceiling of 50,000,000 decoded bytes, alongside per-file and
whole-envelope bounds. Retain the five-PDF control and below/exact/above aggregate
boundaries. Original PDFs, rendered pages and catalogue visuals keep their order,
detail levels and independent budgets; draft rendering keeps no debug images.

All five operation routes require explicit namespaced model, reasoning effort and
single downstream endpoint settings described in [the gateway contract](ai-gateway.md).
There are no model defaults or cross-route substitutions. Reasoning must match
one of the seven supported values exactly, without trimming or case changes.
Test each accepted effort and shape-valid unknown values on every route. Missing,
empty, malformed or unsupported settings and assembled/configured mismatches
reject with `failure_boundary=request_validation`, `attempt_number=0` and zero
sends. Missing-key tests remove their own setting; fixtures must not refill it.

Deploy configuration comes from process settings only. Poison the dotenv reader
to prove that missing Coolify settings cannot fall through to a local file.
Local development keeps its explicit dotenv source. Complete synthetic fixtures
provide all five routes, even when a test exercises just one. Every operation
captures an immutable configuration for request, retries, metadata batches and
telemetry. Change settings mid-prompt and between operations to prove snapshot
stability and later refresh. Client model/effort overrides have no effect.

Use explicit completed, incomplete, refused, malformed and mismatched-model
Responses fixtures. Do not repair envelopes or insert missing model/status fields
at test runtime. Mock only the actual bounded transport's opener, retaining the
socket denial backstop. A six-page synthetic PDF covers High Quality through real
local rendering and mocked transport. Gateway admission is followed by the same
JSON, confidence, quantity, row identity and pricing-authority validators.

Single-send analysis and pricing failures have a one-send budget. Text calls may retry
only the existing bounded transient failures on the same captured route; partial
output, refusal and auth/payment/permission failures never replay. Preserve safe
HTTP parameter/class/code controls, privacy canaries, usage availability, retry
lineage and exactly one terminal record per actual send. Provider contract,
response shape, JSON, HTTP and transport failures remain separately identifiable.
Unknown configured model labels stay out of logs and forensic derivations;
closed historical public telemetry labels retain their existing positive tests.

Pricing-import telemetry checks in `tests.test_pricing_import_telemetry` use the
actual bounded opener for success, configuration rejection, HTTP/connection,
refusal and malformed JSON paths. Preserve one send-terminal record per actual
send, distinct zero-send validation, matching import run/stage identifiers,
truthful usage and phase timings, and separate uploaded-filename response checks
from filename/provider-content exclusion in logs.

`tests.test_owner_harness_lifecycle` exercises the real harness main function in
an isolated child with a fake server. Normal return closes once and exits zero;
a serving exception closes once and retains its exception and nonzero exit.

The loaded-browser fixture uses `tests/gateway_browser_harness.py` to inject a
loopback-only opener into the actual bounded transport. It accepts only its
literal synthetic credential and fixed local fixture endpoint. Production retains
the fixed HTTPS gateway URL. Preserve the three real server-backed selected-line
proposals, pricing authority and current XLSX assertions in that browser flow.

Login source checks include `GET /login` issuance limits before nonce allocation,
a separate POST password-attempt budget, trusted client resolution and no
allocation on rate denial. Login access logs contain only the canonical `/login`
route for query keys/values, fragments, absolute-form userinfo/authority and initial
double-slash request targets. Exercise both pure projection and the actual local
HTTP handler, while retaining unrelated route logging behaviour.

Password verification controls retain identical-configuration fingerprints, secret
and identity-context rotation, UTF-8 byte bounds, and one PBKDF2 derivation plus
one fixed-length comparison for every valid, incorrect, unknown-alias or invalid
login input. Run the password policy, actual-HTTP and identity-continuity modules;
measure representative login and session-check cost without changing timeouts.
The browser authority controls in `tests.test_browser_smoke_authority` compare
public opaque recovery scope and authenticated workspace before/after quote
creation, rejecting changed authority or missing permissions without exposing a
user record. The browser final-authority test also executes the maintained smoke's
actual schema/decimal/Unicode/whitespace assertion with each negative control.

The hosted-validation verifier projects successful and failed reports through a
closed, typed public metadata vocabulary before serialization. Run
`tests.test_internal_alpha_hosted_validation_verifier` for success, exceptions,
prohibited markers, unknown keys/types/values and canaries at every string leaf.
Only reviewed environment names and readiness IDs may leave; values and arbitrary
exceptions must not appear on stdout.

Contract coverage includes exact Responses field sets, invalid envelopes, whole
request rejection, one-send failures, privacy canaries, and N-1/N/N+1 boundaries
for reference/catalog counts, decoded media/derived-image bytes, dimensions,
pixels, page budgets, and inbound/outbound JSON. Byte/pixel/JSON boundary tests
use scaled ceilings to exercise exact equality without oversized fixtures.
Hosted acceptance remains a separate gate requiring explicit live-operation
authority; deterministic local validation does not establish live acceptance.

Run `python -m unittest tests.test_synthesis_contract_repair` for synthesis
contract changes. Cover safe nested missing-field paths, the final required-field
prompt restatement, one same-input synthesis repair and strict second-failure
rejection with the shared support reference. Verify exact send/token/cost totals,
one terminal record per send, no repeated page batches, exhausted-budget refusal,
the repair switch, and no repair for single-send analysis, invalid supplied values,
JSON failures or refusals. Equivalent absent text/description/lines fields qualify
only with a structural missing-path diagnostic. Use fake provider responses and
socket-level network denial; never default confidence or accept a partial basis.

A fix is not complete until the failing behavior has a regression test at the right layer:

- Unit tests for deterministic parsing, normalization, pricing, persistence serialization, and XLSX generation.
- Mocked AI tests for prompt/response contracts and malformed provider responses.
- Playwright tests for rendered controls, navigation, refresh behavior, upload flows, and visible error handling.
- CI checks for repository-wide syntax, unit, and smoke coverage.

When production code changes without a matching automated test, the final report must say which affected feature remains manually tested or untested and why.

## Quote reopening and Next acknowledgement

For dashboard Modify/Duplicate detail loading or Next loading changes, run
`python -m unittest tests.test_quote_flow_reliability` and
`node scripts/playwright-owner-uat-basis-repair.mjs --lines=6 --latency-ms=300 --alpha2-reliability`.
The synthetic rendered mode covers a failed Customer checkpoint, visible failure
with stopped spinner, dismissal and retry, duplicate activation suppression,
failed Modify/Duplicate reads preserving saved/current drafts without a save,
and a successful Modify retry. It then covers Duplicate plus a cancelled and
confirmed pricing-reference replacement, fresh analysis and one Confirm reaching
Output with the replacement catalogue price. Dependency and analysis choices
must remain pauses; neither starts a loading request before confirmation.
Existing protected XLSX amount, pricing-ledger and reopen checks remain active.
The unit contract also covers saved Customer checkpoint address equivalence
(NFC and whitespace) while preserving display text and invalidating substantive
address changes, and fresh protected PDF reuse without a new generation job.
Run the existing G3 restored-session browser test for the first Modify path.
The native Alpha smoke additionally verifies a saved/current PDF reopens through
the protected inline endpoint without another generation job. Real LibreOffice
conversion, native PDF viewer/rendering and hosted persistence qualification
remain separate; the synthetic mode does not substitute for native PDF smoke or
owner UAT.

Quotes saved before a Customer-step field existed must still reopen where
staff left them. Run `python -m unittest tests.test_customer_checkpoint
tests.test_older_quote_reopen_browser`. The checkpoint controls cover a saved
Customer step without `known_details` (still current, reopens and rail-forwards,
the saved record never rewritten) and, against that older record, a changed
customer or show name and a null or missing project section: each reopens at
Customer. Known details and the prices are typed on Upload, so neither sends a
quote back to Customer. Only a field listed in
`CUSTOMER_STEP_CHECKPOINT_ADDED_FIELDS` that the saved record lacks takes its
default; a saved field always compares exactly, except that each white space
in the names, titles, address, show name and project number counts as one
space, as the server saves them: a job title typed on two lines is unchanged.
The rendered check
`node scripts/playwright-older-quote-reopen.mjs` builds and generates a quote in
the real UI, restarts the server on that quote saved without Known details and
reopens it with Modify quote at Output with the same pricing rows and Download
available; a later show name change reopens at Customer, and typed Known details
still reopen at Output. When a release adds a field to the
saved Customer step, add it to that list with the value an older quote means and
extend both checks; the release rehearsal's reopen of quotes saved by the live
image remains the real-upgrade check.

The same rendered check then reloads a browser recovery copy saved without
`pricingDraftVersion` (as copies were before they carried it) over the saved
quote: the copy stays on screen but must not write, the existing "Quote not
saved" dialog tells staff at once to reopen the quote, Download shows the same
message instead of doing nothing, and the server record is byte-for-byte
unchanged with no quote-session POST sent. A copy left on the Dashboard (Back to
Dashboard, or a new sign-in that ends there) is held just as firmly but quietly:
no dialog over the Dashboard on that load or the next, no write, and Modify
quote then opens the saved quote without a warning. A copy of a quote the server
never saw keeps saving as new, and its expected 404 lookup logs no error.


## Current quotation links and completed jobs

Atomic text writes use short temporary basenames in the destination directory.
Run the two `test_atomic_text_*` cases in `tests.test_quote_publication_projection`
for real-filesystem old-helper versus revised-helper path growth and replacement
failure preservation. The regression accepts an old-helper success on hosts
that support its longer path, and always checks revised-helper success and
bounded temporary names. Path-length qualification on the affected host requires
actual old-helper failure and revised-helper success; a contrary result blocks
that qualification. Retain the existing local publication staging, rollback and transaction
checks, and the rendered source-provenance XLSX download regression. Temporary
creation permissions, UTF8 bytes, flush/fsync, replacement and cleanup remain part
of the atomic-write contract.

Local unpublished publication directories use an independent short random name
ending in `.staging`. The publication-projection regressions cover bounded
same-parent staging of both exports and nonempty draft files, unchanged final
publication identity, exclusive collisions and copy-failure rollback preserving
prior metadata and bytes. Retain the controlled long-parent filesystem comparison
and the original rendered quote save/reload/XLSX check for the admitted Windows
environment. Temporary names keep their existing permissions and transaction
tracking; final publication paths, metadata and links retain their existing format.

Run `python -m unittest tests.test_quote_publication_projection tests.test_object_pdf_completion`
for current publication eligibility, saved/list/job/resume projections and protected
XLSX/PDF download plus PDF inline delivery. Historical completed status and evidence
stay unchanged when an edit, replacement, missing/corrupt artifact or unknown read
makes ordinary links unavailable. A failed attempt cannot present the independently
valid prior saved pair as its own output. Committed projection warnings retain their
bound recovery receipt; both ordinary PDF URLs remain unavailable until recovery.

New eligible links carry an optional `publication` comparison. Retained bound links
deny after replacement; old unbound URLs intentionally remain CURRENT aliases.
Empty, duplicate, malformed, wrong-kind and mismatched comparisons deny before
artifact bytes are read. This comparison grants no access: existing owner, workspace,
role and authentication checks remain the separate gate. Direct `/api/generate`
responses and asynchronous jobs never expose private publication identities or proof.

Publication fault tests first establish an eligible revision-bearing draft with
real saved profile/reference authority, then inject deletion, staleness or storage
failure. Keep staged invisibility, raw committed completion, forensic idempotence,
exact object/metadata rollback and prior byte/hash checks. Recorded but unverified
exports expose unknown `exists`/`missing`, no ordinary URL, and `unverified`
availability; preserved historical bytes are checked separately from current delivery.
Bound URL expectations join known session/kind/owner identities to independently
read persisted publication metadata, including the canonical comparison digest.
The maintained `npm run playwright:alpha-smoke` joins the accepted job's actual
generator workbook bytes to that metadata and checks the original owning-server
HTTP receipt and native browser workbook filename, URL, size and SHA256. The
authenticated protected download must equal the native browser bytes before PDF
generation. `scripts/verify_current_workbook.py` independently binds each accepted
priced/Included row's description, quantity, unit and amount (numeric, or the
literal text Included with no formula for an Included row), then checks
cached totals, dynamic formulas/currency, bold headers, centred quantities, money
formatting, hidden internal columns, original uploaded logo, header placement and
the selected quotation print area. A quote laid out by a quote template places its
logo with a one-cell anchor; the verifier binds it to the Standard template's logo
block cell and box and to the header column (`tests/test_workbook_anchor_bounds.py`). It runs before and after native PDF generation.
Currency/tax expectations come from the selected reference config; customer,
project, company name and header details come from the fixture inputs entered in
the smoke, not the generation request echo. Both header/logo anchors must remain
inside print-area rows and columns and match the selected template geometry. B20 quantity and E20 estimate headers must be centred
and right-aligned respectively, as the active quotation layout rules require.
Protected same-session reads check original render/logo bytes, Customer checkpoint
session/digest and Included authority with numeric zero amount. The maintained
alpha smoke does not claim exact complete-draft equality or saved-profile binding
through generation; the owner UAT carrier separately checks saved-profile selection.
These checks use the existing quotation layout and synthetic catalogue inputs;
they introduce no pricing aliases or product UI changes.

Run `python -m unittest tests.test_alpha_workbook_request tests.test_current_workbook_receipt tests.test_workbook_http_receipt`
for browser-request mapping, real-generator workbook proof and negative controls: swapped row amounts,
incorrect quantities, formula/currency corruption, wrong logo/print area, exposed
internal columns, stale or mismatched publication/owner/revision, wrong accepted
job bytes, forged URLs, wrong download bytes and failed owning-server HTTP status.
Negative controls also reject wrong reference currency/tax, company name/header
details shared by request and workbook, out-of-area header/logo anchors and changed
B20/E20 alignment. Run `python -m unittest tests.test_ci_smoke_reliability` for
the default-path rate-window drain, unconditional final-save status check, fatal
quote-session throttling, screenshot mode, protected readback guards and the
failure diagnostics (screenshot, server output and the quote-session 429s and
failed saves seen before the error) that CI uploads from a failed smoke, with
the broad and recovery runs' files named apart.
Both broad and isolated recovery app modes wait out the unchanged 60-second write
window before generation recovery. Resumed final saves must return HTTP 200;
any HTTP 429 observed on quote-session endpoints fails the run. The separate
`npm run playwright:smoke -- --recovery-only` CI step retains expired-job and
Customer Next selection-commit checks on fresh state; the broad default run
does not invoke those two checks. No server rate limit is loosened.

A check that nothing happened must first be able to see the thing it forbids:

- Expired jobs (`verifyExpiredQuoteJobsDoNotResume`) counts job polls as well as
  job starts, reads the planted job back as the refreshed page boots, and has three
  jobs that must be resumed. A start date that does not exist is tried with the
  clock just after the day a browser reads it as, so its age cannot refuse it.
- Duplicate job starts after a refresh are counted again once the job is over.
- A request is counted when it is sent, never when its answer arrives: the basis
  repair browser check (`network`), and the alpha smoke's saved-PDF reuse
  (`trace.jobStarts`) and its "no AI" checks (`trace.aiRequests`: any job that does
  not just make the Excel or the PDF), kept by
  `python -m unittest tests.test_ci_browser_scope`.
- The signed-out file checks (quote Excel, pricing reference template and export)
  use the server's own addresses, and the harness records each request
  (`/__harness/file-requests`): a link download shows the page no request. Signed
  in, the same click must be seen, and its own download event must have arrived
  before anything is counted: the browser reports it late.
- A refused download is waited for before its effects are read, and the Customer
  step check states the exact number of saves.
- A harness that cannot call a provider prints `ai: "switched off"`, not a count
  of zero calls.
Run both full browser commands in an environment with Playwright Chromium and,
for the native alpha smoke, LibreOffice and the declared Python PDF dependencies.
Missing local dependencies are a test gap, not a passing browser result.

Exact company signatory and title expectations come from entered company fields,
independently of the saved/readback and generation request. Run
`tests.test_alpha_workbook_request` and `tests.test_current_workbook_receipt` to
execute both actual collection expressions and reject swapped, blank or replaced
company-side footer values even when both strings remain elsewhere. The workbook
library accepts an explicit `template_path`; the smoke CLI checks only the bundled
`templates/quote-layout/quotation-layout.xlsx` geometry. Alternative library geometry
and CLI default success/foreign-geometry rejection run in
`tests.test_workbook_anchor_bounds`.

`tests.test_smoke_wiring` executes the actual terminal helper and G3 runner with
synthetic browser/server I/O. It requires four ordered case receipts, one start,
multiple polls, visible status/overlay waits, retained interruption identity, no
navigation after dispatch, fatal throttling and page errors, and cleanup on failure.
Context response observers cover the main page, other tabs and popups in both
lifecycles. The same module pins both workbook receipt invocations and the two-request
normalisation count. These VM checks complement the real terminal and alpha browser
commands; they do not prove browser rendering. Authority continuity tests execute
alpha's actual before/after fetch and helper calls with changed opaque scopes,
workspaces and permissions. The owner harness lifecycle tests use recording DNS and
connect sentinels so denial controls cannot contact an external host.

The executable renderer method
`tests.test_webapp.WebappServerTest.test_static_quote_basis_footer_confirmation_requires_resolved_confirm_lines`
uses the server-produced default dimension note. It requires that note exactly once
in Booth Details, excludes it from editable review rows and retains ordinary scope
as a review row outside Booth Details. Existing explicit dimensions stay covered.

Run `tests.test_libreoffice_workbook_values` for native recalculated priced amounts,
the Included rows' literal Included text and subtotal/tax/grand total. It clears formula caches only in a disposable
copy, converts with actual LibreOffice using an isolated profile, and binds computed
numeric values to their own description/total rows. Missing converter skips locally
but fails in CI. Preserve wrong-tax-expression, converted-row corruption and missing
conversion receipt/output controls. Cached-value/formula-text verification alone
does not establish recalculation. Native alpha proves its completed generation and
owning-server/on-disk/native-download receipt; runtime profile identity and the
owner carrier's LEFT/RIGHT price-cell assertions require their browser receipts.
Run `python -m unittest tests.test_workbook_anchor_bounds tests.test_smoke_wiring`
for oversized drawing rows, jointly shifted anchors, selected-template geometry,
field-specific failures, recovery invocation sites, protected readback calls,
fatal verifier exits and response observation across tabs/popups. Both modules
run in CI's complete Python discovery step. The live-terminal browser step checks
each visible terminal label, exactly one generation, polling, zero navigation and
retained interruption identity on its own server and browser.
The smoke uses Playwright Chromium locally as well as in CI. Screenshot mode
runs the broad visual journey without the isolated G3 tail; default CI retains it.
Native workbook PDF export uses a disposable conversion copy. Before removing a
blank second page, the same renderer must reproduce the first two pages from a
copy limited to the authored first print section. The continuation must remain
visible in the original export. The proof also works when acceptance text
appears on both pages, the sheet name differs in case from the print area, or
the column-break list is empty with equivalent zero counts, including leading
zeros, signs and surrounding XML whitespace. Real or malformed column breaks,
printed gridlines, unrelated blanks and unverifiable PDFs keep their original export.
The regression compares the retained text, geometry and pixels, including for
row fill and vertical centring. The XLSX master must remain byte-for-byte
identical. Run the native regression in Validate app on Ubuntu 24.04 with
LibreOffice Calc or locally on Windows with Microsoft Excel.

Each eligible saved/job/resume read verifies at most one actual PDF body; a list of N
eligible rows verifies at most N PDF bodies. Invalid auth, proof or expected identity
reads no PDF body. XLSX keeps its metadata/path projection; download independently
verifies its bytes. Local XLSX projection uses path/size metadata without reading its
body. Atomic completion uses already admitted committed files and adds no artifact
read. Configuration lookup, storage and file work run outside `JOBS_LOCK`. The existing
second-admission race retains its forensic admission sequencing; this correction does
not redesign job reservation or replay policy.

After a separately authorised installation, eligible PDF projections can make one
additional existing object GET per view, or N per list, plus existing ancillary
publication-authority reads. There is no new HEAD, SDK call, cache, retry or provider
request. Synthetic local, SQLite BLOB and in-memory object tests do not qualify live
S3 transport, installed performance, real PDF rendering, native viewer acceptance or
owner UAT. Direct post-commit warning coverage uses the reachable local publication
path; database/object generation finalises atomically and has no equivalent later
projection-read warning branch.

## Database work per request

`RequestWork` (see [architecture](ARCHITECTURE.md)) gives each request or job
stage one database connection where blocks run one after another, and one check
per schema. `tests.test_request_work_budget` drives the list, profiles, What's new, reopen,
downloads, save, Confirm, normalize, job start, the job worker and the job poll
over HTTP, and fails when any count moves: connections, connections still open
when the request ends, schema checks, statements, transaction ends (a commit or
rollback that closes an open transaction, one PostgreSQL round trip) or object
reads. For routes that only read it also fails when one question is sent twice
with the same values. A lower count
is the goal of the load-speed work: lower the expected number in the same
change. A higher count needs a stated reason in the PR. Adding an exported quote
must not add a connection to the list. `tests.test_request_work` covers the
connection rules: reuse, rollback on return, a failed commit or dropped socket,
nested blocks, other threads, the role check, idle age, the stage boundary
before the generator, failed schema checks and read-only blocks.

After any change to how saved quotes are read or proved, also run
`python -m unittest tests.test_stored_quote_reads tests.test_content_facts`.
The list must ask the same number of questions for 12 and for 500 finished
quotes, read every PDF (more than one at a time, never more than eight), and
keep a repeated list of 12 quotes under 50 KB from the database. After each
change under it (a file, version, run, evidence, quote, pricing reference or
profile changed or gone) and for each person, the answer with what is
remembered, with nothing remembered and with every quote read alone must be
equal. A new kind of remembered result needs a row there.

## Staff release notes (What's new)

`webapp/whats_new.json` holds the dated release notes staff will see, newest
first: each entry is one update with every change in it, grouped by place in the
app (`PLACES` in `webapp/whats_new.py`), each change a short row of up to 80
characters with, where they help, its note and what it was before (up to 240
each). `webapp/whats_new.py` reads it and refuses anything it does not know.
An entry may be dated up to 31 days ahead (`MAX_DAYS_AHEAD`), so a version is
tested with the note of its release day; staff see it as soon as it runs.
`GET /api/whats-new` answers the newest update in full and one line (date and
number of changes) for every update, and `?date=` one update in full, 404 when
there is none; only after the sign-in guard (60 reads a minute per client). It
opens no database, checks the file again only when its bytes changed, and answers a broken file with a
generic error whose reference is in the server log. Before merging a change to
the file, run `python scripts/check_whats_new.py`; it prints the first rule an
entry breaks by entry, place and change number, never the entry's text. Run
`python -m unittest tests.test_whats_new` for the reader, checker and route
(the same test runs the checker on the repository's file, so CI refuses a bad
entry), and `tests.test_request_work_budget` for the route's zero database work.
The release preflight runs `python scripts/check_whats_new.py --release
<candidate commit>`, which also refuses a candidate whose newest entry is not
dated after the release live runs, or is not newer than the newest one in live's
own notes (only their dates are read, in the format of any release), or when the
live commit lost a notes file its history held, or
anything it cannot fetch or read. It fetches live's
pin itself, gives each Git call 30 seconds and then stops it with every
program it started, one started through a shell included, names a `--repository`
that is not a repository as the problem, ignores Git's path settings in the environment,
reads the history as it was committed whatever replace refs or graft file the clone holds, never runs a signing program
(`log.showSignature` in someone's Git settings),
refuses an id that is not a commit, and answers "none
needed" only for a fix whose history, like the live commit's, never held the
notes file, read from the top of the repository whatever folder it is given
(`tests.test_whats_new.ReleaseEntryTest`, on made-up Git repositories). CI does
not run it on pull requests: an entry is owed per release, not per change.

The bell in the top bar shows them (`WhatsNewPanel` in `app.js`; the bell is the owner's option C,
INT-SQAG-202612130004, the panel of folds INT-SQAG-202612300001). Run
`python -m unittest tests.test_whats_new_browser` (or `node scripts/playwright-whats-new.mjs`): a first visit shows
the dot and the name "What's new, new update"; opening shows the newest update with every place closed and clears the
dot, also after a reload (B1), and after Logout and a new sign-in (`rememberSeen` and `storeSeenAgain`, in
`tests.test_leaving_asks_first_browser`); a newer update brings the dot back and only updates newer than the last seen
are New in the list (B2); Older updates shows one line for every update, newest first, in the same panel, a line opens
its update in the same folds, and Back to the latest goes to the newest from the list and from an older update, with the
focus in the panel (B3); the button says Older updates on the latest only, with the mark that points on, and Back to the
latest in the other two views, by pointer, Enter and Space, also while an older update loads (B18); at 1440, 390 and
320 px the places of an update, the latest or an older one, stand in one bordered box, all of them and nothing else, with
every focus ring whole, and the list of updates has no box (B17); no notes says "No updates yet" with no dot
(B4); a failed read says "Updates could not be loaded" with its
reference, in exactly the empty state's layout, no dot, and opening again tries again (B5); an answer in the wrong shape
(a line, place or change that is missing, null or not text, a month or day out of range, a place the page does not know,
a newest update that is not the first line, the former format, a bare list, a body that is not JSON) shows the same error
state with no reference and no dot, never part of an update, even beside good ones, and a malformed reference is never shown
(B5 wrong shape); note text that looks like
markup shows as text (B6); Tab reaches every control with a focus ring, Escape closes only the panel and gives the
bell its focus back, a click outside closes it, it never opens over a dialog, and a dialog that opens over it closes
first on Escape, the panel on the next one (B7); at 1440, 1280, 1024, 880, 520
and 375 px nothing overlaps or scrolls sideways and every existing top-bar control keeps its row, size and order
against the bell hidden, exactly on phones, where the bell sits beside the title's last line and the panel is a sheet
over a dimmed page that a tap closes (B8; from 504 to 551 px the one-line title wraps to make room, so only order,
overlap and scroll are checked at 520); at every width from 300 to 1340 px, on the dashboard and in the quote
workspace, the logo, the title's lines, the labels' lines and the top bar's height match the bell hidden (the bell's
room may squeeze the logo by up to 2 px in the wrapped bar and 4 px from about 500 to 560 px, where the title may
wrap; from 1261 px the logo stays 40 px, labels stay one line, and the title may take a second line, about 1271 to
1324 px, but never a third, and the top bar is never taller than with the bell hidden), nothing scrolls sideways, and the open panel stays on the screen, also at tablet sizes
and 500 px high windows (B8 sweep; where the bar wraps, 881 to 1260 px, the panel hangs from the top bar's right
edge); blocked storage still shows the dot and opens the panel (B9); while the notes load, on first load and on each retry
after an error, the panel says "Loading updates" over the typing dots in exactly the empty state's box, the old error
goes, and it gives way to the notes, the empty state or the error, also when closed and opened again meanwhile (one
read); it never shows over notes already there, sits in a polite live region of its own with the dots hidden from
screen readers, and the dots stay still with reduced motion (B10); a read with no answer, or only half of one, after
30 seconds shows the error, not yet at 29, and opening again asks again (B11); a place and a change open and close in
place by pointer, Enter and Space and say so (`aria-expanded`, a labelled region for each place), a change with nothing
more to say is plain text, and all are closed again at the next opening (B12); an older update is asked for only when its
line is pressed, and once, says when it is loading or could not be read, and a late answer never changes what is read
(B13); with every place and note of the repository's own notes open, from 375 to 1440 px nothing scrolls sideways, only
the panel's body scrolls, every button is at least 44 px on a phone, and nothing turns with reduced motion (B14); on two
tablets and two phones, upright and on their side, by touch alone, one tap on the bell shows the latest update on a panel
that fits the screen, and places, a change, Older updates, an older update and Back to the latest answer a tap; where the
page is dimmed (screens up to 880 px) the bell and the X are at least 44 px, and a tap beside the panel, on a control of
the page, closes it and presses nothing under it, on the Dashboard and on Upload; on a wider screen the page is not
dimmed, and one tap on New Quote closes the panel and opens a new quote (B15); when the sign-in ended while the page
stayed open, a press on an older update goes to the sign-in, from the Dashboard and from a quote, whose work is there
again after it, at 1340 and 375 px; a page that cannot leave yet says so and the next press asks again; the read at the
start takes nobody there, a press on the bell after it does, and a 401 that is not the app's own keeps the error (B16, B13). This browser remembers the newest date it
has shown in local storage (`swooshz_whats_new_seen_v1`), so another browser shows the dot again.

## Quotation API private uploads

Private upload custody is exercised by `tests/test_quote_upload_storage.py`
on SQLite and on the existing disposable PostgreSQL 17 service in CI. The
matrix drives the service and runner with a recording object backend. It checks
validation before PUT, scoped reads, replay, atomic publication, writer
takeover, expiry before analysis, cleanup ordering and ambiguous storage
outcomes. PostgreSQL additionally proves migration 016's runtime and maintenance
privileges. The admission compatibility and migration ledger tests verify the
older database prefixes.

## Quotation API staged results

Run `python -m unittest tests.test_quote_result_storage tests.test_quote_steps
tests.test_quote_upload_storage tests.test_s3_client_retry_config`. The result
journeys exercise SQLite and disposable PostgreSQL 17 with a recording S3
adapter and synthetic render data. They cover default XLSX, whole-batch
verification, upload and result expiry, claim recovery, a failed terminal
commit and a lost acknowledgement, scoped metadata, and hold-aware cleanup.
The loopback SDK check verifies one attempt on private reads, writes and
deletes. No hosted provider is used.

Two PostgreSQL-only cases guard the workspace lock that orders suspension with
result publication. Terminal publication and private result reads take a
shared lock on the active sandbox workspace before the request, job and attempt:

| Ordering | Test | Expected |
| --- | --- | --- |
| Publication holds the lock first | `test_publication_first_blocks_workspace_suspension_until_commit` | Suspension waits for the commit, the result is published, then reads are refused while suspended |
| Suspension holds the lock first | `test_suspension_first_blocks_publication_and_discards_the_batch` | Publication waits, sees the suspended workspace and publishes nothing |

`test_upload_expiry_at_export_read_wins_even_when_storage_fails` is the
failed-read cutoff matrix: the second private source read is intact, missing,
corrupt or unavailable, and the clock is either one second before or exactly at
the upload cutoff when that read ends.

| Source read | Before the cutoff | At the cutoff |
| --- | --- | --- |
| Intact | Completed | Failed, `RESULT_EXPIRED` |
| Missing | Needs input, `DESIGN_REQUIRED` | Failed, `RESULT_EXPIRED` |
| Corrupt | Needs input, `DESIGN_REQUIRED` | Failed, `RESULT_EXPIRED` |
| Unavailable | Still generating, lease released for a retry | Failed, `RESULT_EXPIRED` |

The deadline check runs after every source read, including a failed one, so an
expired upload always wins over a storage error.

Migration and role controls also run in `tests.test_admission_schema_compatibility`,
`tests.test_quote_api_startup_readiness`, `tests.test_postgres_migration_ledger`,
`tests.test_admission_source_acl` and `tests.test_runtime_privilege_contract`.
The 016-to-017 fixture checks atomic rollback, repeat apply, historical rows
and effective privileges as separate runtime and maintenance logins.
The API contract, staff publication and workbook tests cover the disabled
HTTP route and the existing staff workflow. The source slice has no owner
UAT action.

## Quotation API upload cleanup

The cleanup cases use the same matrix on SQLite and PostgreSQL. Maintenance
must bind the exact version and backend, establish abandonment, and prove that
the writer cannot issue or complete another PUT. A reserved file is fenced by
abandonment. A file whose PUT returned is quiescent. An uncertain PUT stays
pending even when the provider reports absence.

| Interruption or interleaving | Expected next reconciliation |
| --- | --- |
| Worker lost after the claim and before object I/O | A new claim replaces the old token. Only its holder can authorise a DELETE. |
| Hold accepted while the claim is still before dispatch | The hold blocks dispatch, including by a worker returning from a HEAD. |
| Worker lost after dispatch with the outcome still unknown | Exact-version observation only. A present object, ambiguous absence or outage stays pending. |
| Worker lost after provider deletion or while committing the result | Authoritative absence settles the same token without a second DELETE. A committed settlement is already complete on retry. |
| Hold requested during a possible DELETE | Report pending and retain the hold decision. Reconcile confirmed absence without repeating the DELETE. |
| Old claim resumes after a replacement | Its token cannot authorise a mutation or settle the new claim. |

The draft tests reach the exact upload and job lease deadlines after manifest
selection for the first or second private file. The rejected read makes zero
new GETs, spend marks or analysis calls. A current claim can read both files
before expiry. Separate cases cross a deadline during an in-flight GET, during
the final manifest read, and across the paid-marker commit. An expired upload
cannot begin analysis. A claim that expires before analysis can be reclaimed
without repeating a paid call. Intake accepts a PDF at the 48 MiB per-file
boundary, rejects larger PDFs before any PUT, and applies the 12 MiB image cap
and aggregate limits independently.

Private upload composition uses
`configured_object_storage_backend(private_reads=True)` for one transport
attempt per deadline-bound GET. The SDK transport matrix returns a retryable
503 for either file with a current claim, at exact upload expiry, or at exact
lease expiry. It also returns a region redirect, an explicit missing key,
a timeout and a clean response. No failure sends a second GET or starts
analysis. Upload expiry is terminal, lease expiry leaves the job unpaid for
a fresh claim, and a storage outage with a current claim reports capacity
unavailable. Staging verification, staff reads and cleanup keep their
ordinary SDK retry policy.

## Quotation API quotas and scheduling

Run `python -m unittest tests.test_quote_service tests.test_quote_api_registry
tests.test_quote_service_events tests.test_quote_api_tenancy tests.test_quote_upload_storage
tests.test_quote_result_storage tests.test_runtime_privilege_contract`. The
service cases run on SQLite and on the disposable PostgreSQL 17 service in CI,
with the real registry and the production event sink (`ServiceEvents`, migration
018) staged in the same transaction. They cover, for service callers:

- The 16th create in a tenant minute (`RATE_LIMITED`), the 101st create or
  redraft in a UTC day (`QUOTA_EXCEEDED`) and a third active job of a tenant
  (`QUOTA_EXCEEDED`), each with its Retry-After and with nothing written.
- The 121st read in a caller minute (`RATE_LIMITED`) for that caller only, and a
  read that passed the authority check still charged when it finds nothing.
- Every read and command after revoke, disable, scope loss, expiry or an authority
  revision change: `AUTH_REQUIRED`, nothing charged.
- Replays at every cap: the original receipt, nothing charged.
- A missing or failing audit sink, a failing active-job count and a lost counter
  compare-and-swap: `CAPACITY_UNAVAILABLE` (503), never 429, nothing written.
- Every terminal job path returns its slot exactly once: completed, needs input,
  failed step, recovery required, claims used up, expiry while held, the expiry
  sweep, claim and prepare state conflicts, and a late worker after the sweep.
  The result journeys check publication and a failed private export.
- Create-from-uploads at the cap is refused before any upload reservation or PUT;
  a cap or a closed workspace met during the upload refuses with no request, job or
  receipt, frees the stored files for the clean-up, and lets the same key go through at
  once, or for the active-job cap (Retry-After 60) once a slot is free. An unknown commit outcome, or files that cannot be freed, keep the 15-minute lease.
- Two racing creates at one active job accept exactly one.
- Runners never run more jobs at once than their bound (default 1); an elapsed
  lease holds no slot and is reclaimable.
- Staff are not charged and still get the fresh authority check on reads.
- A queued job whose client authority changed ends `AUTH_REQUIRED` at claim with
  no paid call and no claim counted: tenant or caller revoked, disabled or
  expired, either authority revision moved, a scope removed, the caller policy
  changed, the pricing reference or tax changed with no revision moved (owner
  decision Q2), or the workspace suspended or not a sandbox. The same changes
  after the claim stop the job before the paid mark, on the plain and the private
  draft. Key rotation alone does not stop work. A redraft takes the tenant's
  current pricing reference, profile and tax and runs; a job without its
  authority row, or a runner or service composed without a job authority, is
  refused; the job authority refuses to start without migration 018. Staff jobs
  get no authority row and no events.
- Each charge, claim, refusal and job end writes one content-free event (ids,
  closed codes) in the same transaction; a failed event insert rolls the charge
  back (503); refusals and caps write none; an event outside its closed schema
  is rejected before any write (`tests.test_quote_service_events`).
- Another tenant's active jobs in the same workspace never use this tenant's
  slots (dropping the tenant filter fails the case).

The registry unit cases cover each bucket's cap and edge, Retry-After at the
start, middle and end of a minute and day, the longest wait winning when several
caps are reached, and lost authority refused before any cap.

PostgreSQL-only cases: `test_create_at_the_cap_blocks_neither_claim_nor_sweep_and_the_paid_mark_waits_its_turn`
holds a create's tenant and caller locks while a runner claims a job and the
expiry sweep closes another; both finish without waiting. The claimed job's paid
mark then waits for the create's tenant lock and completes once it commits, with
no deadlock, and the create sees either the old count (refused) or the new one
(accepted). `test_an_operator_revoke_and_the_paid_mark_are_strictly_ordered_without_deadlock`
shows a revoke that commits first makes the waiting mark refuse, and a mark that
commits first makes the revoke wait. `test_claims_are_serialised_so_the_running_bound_holds_across_runners`
pauses one claim after its running count: the second waits, then gets none, and
the case fails if the claim lock is removed. The privilege-contract case races
two runtime workers for the last create of a minute: one is admitted.

Lock order, in every transaction that takes more than one:

| Path | Locks, in order |
| --- | --- |
| Create, draft, price, export | workspace read, tenant, caller, receipt, request, new job, upload attempt (create from uploads) |
| Create from uploads, first transaction | workspace read, tenant, caller, receipt, upload attempt (quota precheck writes nothing) |
| Status and basis read | workspace read, tenant, caller (read charge), job and request reads |
| Private result and file read | workspace shared lock, tenant, caller (read charge), request |
| Job claim | claim lock, request (skip locked), job, spend attempt read (no-send rerun check); spend attempts locked then updated when the claim ends the job; plain reads of tenant, caller, grant, workspace and job authority |
| Paid mark (draft, private draft) | workspace (shared), tenant (shared), caller (shared), request, job |
| Spend reservation (before every service send) | workspace (shared), tenant (shared), caller (shared), request, job, spend attempt insert |
| Spend settlement | spend attempt only |
| Runner step and finish | request, job; spend attempts locked then updated when the job ends or its paid mark clears |
| Terminal private publication | workspace shared lock, request, job, result attempt |
| Expiry sweep | request (skip locked), job, spend attempts locked then updated as each job ends |

The claim lock is a transaction advisory lock that only claims take. The paid
mark and each spend reservation are the only runner transactions that lock
registry rows: they take the workspace share lock (017's
`sqag_quote_api_lock_active_workspace`), then tenant then caller FOR SHARE,
before the request and job, the same order as every command, so an operator
change, workspace suspension included, either commits first (the mark or
reservation refuses) or waits for it. No path waits on a tenant or caller lock while holding a request
or job. Event inserts add rows only and lock no existing row.

## Quotation API service spend

Run `python -m unittest tests.test_quote_service_spend` (SQLite always; the
PostgreSQL class when `SQAG_TEST_POSTGRES_*` names the disposable PostgreSQL 17
service). The draft fake sends through the job's bound spend operation exactly
as the AI gateway calls it (reserve, then settle); `tests.test_quote_steps`
covers the real gateway and transport path. The cases prove:

- Every send commits one `reserved` row before it is made (a separate reader
  sees it at send time) and is settled after it: `answered` with the reported
  cost and token counts, ordinals 1 to n. Staff drafts get no spend operation.
- A reservation that fails on the first send makes no send and no row: the paid
  mark clears and the job reruns as unpaid work. One that fails on a later send
  stops there, and the job ends `RECOVERY_REQUIRED`, even when the draft core
  swallowed the failure and returned a draft.
- A send with no answer is `uncertain`; nothing is reserved after it, the job
  ends `RECOVERY_REQUIRED` and a reclaim never sends again. A settlement that
  cannot be written leaves the row `uncertain` at the job's close; a late answer
  may still settle an `uncertain` row, and `settled` is terminal.
- A raised draft or a reclaim with no spend attempt reruns unpaid, three claims
  at most, a raised one after its wait; the old worker's later reservation is refused by its lease token.
  Staff drafts that raised still end `RECOVERY_REQUIRED` (no ledger).
- Every authority change from the closure table (revoked, disabled, expired,
  revision, scope, caller policy, settings, workspace suspended or not a
  sandbox) made between two sends refuses the next reservation, with one
  `authority.refused` event; key rotation alone does not. A send after the lease
  elapsed is refused.
- No job reserves past 18 sends (`MAX_SENDS_PER_JOB`, pinned to the draft's
  `MAX_DRAFT_BATCH_CALLS`); operation and model values outside the 018 column
  grammars are refused before any write.
- Every way a job can end with a send still `reserved` (step raised, a draft
  returned ok, needs input or failed, worker died then reclaimed, expiry sweep,
  expiry while held, claim state conflict) turns it `uncertain` in the ending
  transaction with one `spend.uncertain` event; no `reserved` row is left on a
  job that is not running with its paid mark.
- Attempt rows, events and errors hold no note, client reference, provider
  usage key or reply text.
- PostgreSQL only: a workspace suspension and the paid mark are strictly
  ordered, and so are a suspension or a tenant revoke and a spend
  reservation, in both orders, with no deadlock. An old worker's answer that
  lands while a reclaim ends its job waits for the close's lock on the attempt
  rows and settles after it; the close does not fail.

`tests.test_quote_result_storage` `test_one_file_download_charges_exactly_one_read_unit_on_the_real_registry`
runs the result journey on the real registry and production event sink: one
file download is one read unit. `tests.test_runtime_privilege_contract`
`test_the_service_spend_writer_is_source_bound` keeps `webapp/quote_service_spend.py`
in the privilege validator's source binding.

The gateway side: `tests.test_quote_steps` sends a service draft through the real
analysis, gateway and transport (single send and a 13-page batched PDF) and
checks each send found its own reservation already committed and settled
`answered`; a timeout settles `no_answer` (uncertain, `RECOVERY_REQUIRED`, no
resend) and a complete 503 settles `answered`. `tests.test_openrouter_gateway`,
`tests.test_image_observation_contract` and `tests.test_ai_response_contracts`
pin the outcome per transport case: a body or a complete HTTP error response
(including a bodyless 1xx, 204, 205 or 304, and an error read as a schema
rejection) is `answered`; no response, a cut-off, oversized or badly framed
response is `no_answer`. `tests.test_quote_ai_spend`
`test_send_outcome_and_usage_leave_the_staff_attempts_byte_identical` keeps the
staff ledger unchanged.

## Quote service catalogue price grants

After a change to `webapp/service_price_grants.py`, the analysis seal, the size
estimates (AI, re-ask or booth-size rule), the pricing ledger or the service price and export
steps, run `python -m unittest tests.test_service_price_grants tests.test_quote_steps
tests.test_quote_api_composition`. One canned AI reply runs through the real
analysis, pricing cores and generator to the stored workbook, with fixed expected
amounts: a straight-through quote prices its matched line and leaves the other to
be discussed; a size the AI estimated in its first reply (also on a line without an
id, or whose unit stands only in its words), the size re-ask predicted
or the booth-size rule set gets no price and the quote stops for a person, while
staff keep that match; a line the AI excluded, or whose words say it is by others, is
priced later; of items with one name the line gets the price of the one staff are
shown; a likely duplicate is priced and in review, and the flag alone gives no price; at an exchange rate the amount is the quantity times the printed unit price,
and a quote in another currency with no rate stops; the rows equal the staff normalize
route's; pricing again after a price edit or a reference switch uses only the list
it runs on; on an edited list a line gets the price of its own item or none, through to
the stored workbook: its item deleted, renamed or with other remarks beside a namesake is
priced later (also where the two differ only in a third remark, after a remark's first
180 characters or by a leading "No"), and one sold in another unit stops the quote, while an edit of another item,
a change of places or ids, an added namesake or the item's own new price leaves the line
priced; a seal made before it held the item's digest prices on its own list only, and staff
get the same grants from both; an item that list no longer has (the line back in its measured unit),
a list holding the line's item twice at two prices, an item with the name in another script's other
words, an item the line's words contradict, a line refused its item and counted in the
AI's unit, a line not included, another client's item id, an invented id and a price
the AI wrote give no price; a line that only resembles an item is priced later; a changed
stored price, grant or seal prints nothing; and a price job whose reference is
gone is refused. The composition case repeats the
straight-through quote on PostgreSQL. No v1 operation is served, so browser and
owner UAT are not required.

## Quotation API service price and export

Run `python -m unittest tests.test_quote_service tests.test_quote_steps
tests.test_quote_upload_storage tests.test_quote_result_storage
tests.test_api_catalogue tests.api_spec.test_api_spec_generation` (SQLite always;
the PostgreSQL classes when `SQAG_TEST_POSTGRES_*` names the disposable PostgreSQL
17 service), then `python scripts/build_api_spec.py --check` and
`python scripts/check_api_compat.py`. The cases prove:

- A confirm-first service key prices, then exports, a drafted request; each job
  runs and is charged once, and a replay answers from its receipt. A
  straight-through key is `SCOPE_DENIED` for both and nothing is written. The
  closure matrix covers every command by state for staff, confirm-first and
  straight-through owners, and the committed spec shows `x-audiences`
  `service, staff` with `x-caller-policies` `confirm_first` for both.
- Owner decision INT-SQAG-202612140018 Q2 B: after an admin changes the active
  pricing reference, profile or tax, price takes the current settings, and export
  the current profile and tax, in their locked admission, record them with the
  job (request columns and the job authority's settings digest) and their steps
  run on them, with no redraft and no second paid analysis.
- Owner decision INT-SQAG-202612140024: an export whose price job ran on another
  pricing reference than the active one is `BASIS_STALE` with a message to price
  again, and charges, writes and runs nothing; pricing again, unpaid and with no
  redraft, makes it work on the new one, and switching back makes the old prices
  stand. `tests.test_quote_steps` proves on the real cores that nothing renders
  and that no receipt bound to the old reference reaches the later quote.
- Owner decision INT-SQAG-202612160003: the same refusal when the rows of the same
  pricing reference were edited after pricing. The old price key only replays its
  receipt; a new key prices again with no AI call. A save that leaves the currency and
  every row as they were, matching words included, does not refuse export (a staff save
  can refresh those words, so a rename may ask for a new price), and a deleted reference
  is `PRICING_REFERENCE_UNAVAILABLE`. Prices that carry no copy of their list are
  `BASIS_STALE` with no charge, and a staff job whose list was edited after it started
  drops its price-later receipt. An edit
  arriving between the check and the charge waits for the export; an export
  waits for a save already under way (PostgreSQL). An admitted export finishes on
  the rows it was priced on, whether the edit or deletion lands before the claim,
  after it or after a worker died.
- Create replays with another file name or media type, for renders and for the
  model, are `IDEMPOTENCY_CONFLICT` with nothing stored (`tests.test_quote_upload_storage`).
- Model M3, table-driven over price and export, nine changes (none, pricing
  reference, price list rows, profile, tax, caller policy, operations, authority revision, key
  rotation) and four timings: before the lookup (current settings, or
  `SCOPE_DENIED` when operations or caller policy left), between lookup and
  fence (`AUTH_REQUIRED` for any authority change), in both an export after a
  pricing reference change or a row edit is `BASIS_STALE`, after admission (refused
  at claim `AUTH_REQUIRED` with no step call, except rotation and a row edit) and
  after the claim (the unpaid step finishes on the settings recorded with its job;
  after a switch, a second claim is refused `AUTH_REQUIRED`).
- Malformed ids on reads: an id outside the path grammar on status, basis, result or file
  download, and an unpublished file kind, is `NOT_FOUND` before the fence and
  costs no read unit.
  `tests.test_quote_api_auth` proves the same over HTTP: on all four reads such an id is refused
  before admission, with no key lookup.
- Per-address limit (owner E3 Q4-A, E5 Q3-A): through the real route and admission, accepted commands,
  charged reads and quota 429s leave the address's count; replays, every 503 that charged nothing and
  every other refusal stay in it, and at the limit the next call is refused before the key lookup
  (`tests.test_quote_service`, `tests.test_quote_upload_storage`, `tests.test_quote_result_storage`; the calls
  run behind the route through `tests/quote_api_route_support.py`, which stands in for the v1 adapter).
  Repeats of a create with no receipt, and creates in a storage outage, stop at the limit; a client that
  waits 60 seconds before each retry never meets it. A create at a cap decodes nothing and leaves the
  count; one whose cap fills during its decode or PUT stays counted. One create costs one unit of each
  create quota.
- Create replay without decoding: a create replay answers from its receipt with no base64 decode
  and no media check (a spy counts zero); a changed encoded file, or invalid
  base64 under a used key, is `IDEMPOTENCY_CONFLICT`, also with no decode. A new
  key still decodes and checks every file before any reservation.
- E5 staff-mode row (controller decision C2): a runner with no staff fence
  ends a staff job `AUTH_REQUIRED` at claim with no step call and no event; a
  staff fence that refuses stops it at claim or, after a claim, before the paid
  mark.

## Quotation API startup composition

Run `python -m unittest tests.test_quote_api_composition
tests.test_quote_api_startup_readiness` (SQLite always; the PostgreSQL classes when
`SQAG_TEST_POSTGRES_*` names the disposable PostgreSQL 17 service). All data is
synthetic, the AI gateway records and never sends, and object storage is in memory. The
cases prove:

- Startup matrix (M1): the switch unset or anything but exactly `true`, failed
  readiness, a part that cannot be composed, a port that cannot open, and ready. Each
  row asserts the exit status, what was composed, the runner thread and what the log
  holds. On PostgreSQL the real `main()` refuses every database short of migration 018,
  a wrong role and drifted grants, then composes the whole service.
- Runner loop (M6): idle, working, sweeping, in error and stopping, on a made-up clock,
  with the waits, the backoff cap and the sweep cadence; closing waits for the job in
  hand, up to a bound, then gives it back; an error that cannot be logged ends neither
  the loop nor the job's settling.
- Idle database (L6): for its first 10 minutes the loop looks every 5 seconds, then it
  sleeps until the next job or request deadline or one hour; a command wakes it at once,
  even one that lands while it looks. Only the Quotation API's connections carry the
  connect, keepalive and 30-second statement limits; on PostgreSQL the service's and the
  steps' connections run with `statement_timeout` 30s and a staff connection with 0.
- Container stop (L5): SIGTERM through the real `main()` closes the service, then ends
  the process with the handler it had before; with the switch off no handler is set. A
  stopping runner claims nothing and starts no paid call; an unpaid job in hand goes back
  at once and the next process finishes it; a job whose paid call is out fails with
  RECOVERY_REQUIRED and the call is never sent again.
- No AI key (L4): startup refuses the switch before anything is composed.
- Failed jobs: each has one support reference, the same on every poll and in its
  `quote_service_job_failed` entry; a failure rolled back with its transaction is not
  logged; an oversize result and a failed publish are logged (L9). Every event the app
  writes is on the log allow-list, apart from a fixed list of older ones that may only
  shrink.
- One assembly works a made-up job from the create call to a finished workbook behind
  the app's own HTTP server, and stops with it. A confirm-first caller prices and
  exports through the composed price lists: without `price_lists` that case fails.
- A step error and a database outage are logged with a reference and no content, and
  later jobs still finish. With the production waits, through the real `run_once`, a
  failing render and a refused result write are each tried three times, 5 to 60 seconds
  apart, and logged each time; a 4-second fault costs no paid draft; a second runner
  cannot take the job sooner; a design that cannot be read is logged.
- Quote details: the captured profile and the create call's client and project reach the
  brief; left-out details print as "To be confirmed"; a profile that is hidden, deleted,
  incomplete or in another workspace ends in `PRICING_REFERENCE_UNAVAILABLE` with no
  paid call; a storage outage is not taken for a missing profile; the details leave the
  stored request when it expires and are part of what an `Idempotency-Key` stands for.
- Another client's text planted in every place a profile can hold it prints nowhere in
  the stored workbook the real generator wrote; the client, project and date cells hold
  the caller's details or "To be confirmed", and the company's own rich text still
  prints. A new rich text key fails a test until it is given an owner.
- The draft prompt carries no word of the company profile (label, description, id or
  the staff page's generator label), in the staff app and the Quotation API alike; a
  missing or foreign profile is still refused first
  (`tests.test_webapp.WebappServerTest.test_ai_prompt_carries_no_word_of_the_profile`, L10).
- The composed runner ends a staff job at claim, the composed service admits no staff
  caller, and `QuoteJobRunner` refuses the service job authority as its staff fence
  (`tests.test_quote_service`).

Not covered: the v1 HTTP operations (not served yet), a real AI call, real object
storage and a deployed process.

## Quotation API clean-up

Run `python -m unittest tests.test_quote_api_cleanup` (SQLite always; the PostgreSQL
class when `SQAG_TEST_POSTGRES_*` names the disposable PostgreSQL 17 service, as
`sqag_maintenance` with the whole ledger). The real service, runner and clean-up run over
made-up data and a recording S3 client; a staff file in the same bucket and the staff
tables must be unchanged after every case. The cases prove:

- Files go only after their own deadline plus an hour (uploads by `uploads_expire_at`,
  results by `expires_at`), never while a job of the request is queued or running; a
  list touches no storage; the client's file name goes with its upload.
- An upload that never became a request goes once its lease is past; a write whose
  answer was lost is waited out; a held request keeps every file until released; a
  delete with no answer is reported and sent again only with `--retry-unconfirmed`;
  files of another bucket are counted and left.
- Records older than 90 days go; a send record stays while its job may still run. An app
  clock ahead of the database's deletes nothing early, and the run still finishes.
- PostgreSQL itself refuses every other delete of these records (migration 021), typed as
  `sqag_maintenance` or `sqag_migrator`; its 90 days equal the clean-up's.
- A killed render's work folder goes once its lease is an hour past (a second short of
  the hour it stays); a live one, or an entry that is not a render folder, stays.
- The command lists by default, deletes only with `--apply`, prints counts only, and
  exits 0, 1 or 2; it refuses the runtime role's address, a database without 020 (the
  API stays closed there) and hides the text of a database or storage error.
- Migration 020 grants the clean-up and nothing more: the runtime role gains nothing,
  and maintenance still cannot read request content.

Not covered: real object storage, a deployed process and a scheduled run.

## Quote admission registry source

Run `tests.test_postgres_migration_placeholders` offline to parse every runner
migration with psycopg's placeholder scanner and empty bind arguments. Its
percent-pair fallback keeps this guard active when psycopg is unavailable.

Run `tests.test_admission_source_acl` offline to compare migration 012's parsed
GRANT/REVOKE statements and their order with the closed JSON privilege contract.
Mutation controls reject missing EXECUTE, extra privileges and incorrect signatures.
Recording checks ensure the PostgreSQL fixture preserves admission source ACLs,
restores every dependent immutable trigger and keeps the spend-upgrade test bound
to migration 011. These checks do not prove PostgreSQL syntax or effective privileges.

The column checks derive observations from both tables' source SELECT and UPDATE
lists, then run the validator's explicit inventory and effective-privilege checks.
Run `tests.test_admission_fixture_mutations` for rollback of temporary ACL grants
without removing original column grants, and a static scan of routine drops across
tests for admission trigger dependencies and canonical restoration. Mutation controls
cover the dedicated routine drop probe, missing dependencies, restoration and
table-level REVOKE. Older forensic-routine probes no longer drop admission triggers.

Run `tests.test_quote_api_registry`, quote API contract/auth/tenancy, migration
ledger, runtime privilege contract and internal-password auth/webapp suites.
Registry fixtures explicitly load SQLite migration 012 and use only synthetic
identities/verifiers. Snapshot denied paths, audit failures and second-update
failures. Cover immutable bindings, verifier lengths, unique/FK constraints,
closed policy, expiry equality, foreign/stale authority, UTC bucket edges,
every cap/revision ceiling, two connections and operator CAS. Keep disabled
HTTP admission and legacy staff/Platform/proxy checks in the protected preview.

Run `tests.test_quote_api_hardening` for v1 logging. Raw loopback HTTP and
direct request-line cases check that mixed separators, unknown operations,
encoded targets, misplaced targets and parser errors log only an operation
name or a generic v1 label. A synthetic HTTP rejection covers both log entries
and connection close. The assertions also cover staff and Platform log controls,
generic admission references and the 503 response after valid synthetic
admission.

Run `tests.test_admission_schema_compatibility` for a projected exact 001-011
ledger against the full manifest, real startup/health/request readiness, applied
012 drift and a model of the old runtime inventory against 012. Mutants require
012 links prematurely, reuse the shared function, remove applied objects and
change the dedicated function body, properties or ACL. The old-image check models
its forensic inventory; it does not run an old container or old strict preflight.
The disposable PostgreSQL 17 privilege-contract suite includes an explicit
011-only boot/health/request case, followed by explicit 012 application and
the same current/old-inventory runtime checks. These tests run whenever the
configured disposable service exists; they do not skip on query errors.

The existing disposable PostgreSQL 17 CI suite additionally exercises source
ACLs without fixture repair of new objects, one-ID verifier lookup, every
column/role/operation, denied authority and table writes, two runtime workers,
operator races and fresh revocation fences. Existing generic migration tests
cover fresh/rerun, rollback, prefix/suffix, drift and advisory-lock concurrency.
Local offline checks must skip all real PostgreSQL fixtures explicitly; SQLite
and static SQL splitting are not syntax/catalog/ACL/row-lock proof. Required
PostgreSQL qualification needs zero skips on its disposable target.
No browser/native UI change is made. Independent security review, production
audit/retention binding, installed behaviour and later service UAT remain separate.

## Draft prompt pricing catalogue

The draft prompt carries every pricing reference row (owner decision
INT-SQAG-202612130005, 13 Dec 2026): there is no row limit. `prompt_catalog_for_payload`
in `webapp/server.py` is the one builder for the single-pass and batched
drafts, which share one prompt. Run
`python -m unittest tests.test_pricing_catalog_prompt` after any change to the
prompt rows, the draft prompt, the draft failure messages or the forensic
`pricing_draft_counts`.

- A saved 250-row synthetic reference puts all 250 ids in the prompt, read as
  a file pack and as a captured snapshot.
- A mocked provider that, like the model, can only choose ids the prompt shows
  it picks rows 5 and 230 in a full draft (`draft_quote_basis`), single-pass and
  batched: row 230 is matched, sealed and granted exactly like row 5, and the
  forensic summary holds `catalog_rows_sent` 250 and `catalog_rows_omitted` 0.
- The stop follows each draft route's own input size
  (`OPENROUTER_DRAFT_INPUT_TOKENS`, `OPENROUTER_DRAFT_HIGH_QUALITY_INPUT_TOKENS`,
  owner decision INT-SQAG-202612140001): the catalogue may use
  `(input tokens - DRAFT_INPUT_RESERVE_TOKENS) x DRAFT_CHARS_PER_TOKEN`
  characters. At the smallest fitting input size the draft is sent; one token
  less stops it, for each mode on its own key. A row in another script counts a
  token for each character it is sent as, and the other text of the prompt, such
  as the lines of a long quote that is analysed again, takes room from the
  catalogue once it passes what the reserve keeps for it. The reserve holds the
  largest images the app sends, each attached PDF page as a picture and as text,
  and what a batched draft adds to the prompt; how many characters a token really
  holds shows only in the input tokens of real drafts. A route at or below the reserve
  is a configuration error, never the too-large message.
  `tests.test_openrouter_gateway` checks both keys are required whole numbers
  on the draft routes only. `tests.test_release_settings` checks the release
  record refuses a size the app would not accept, or one at or below the
  reserve.
- A reference whose prompt rows pass that limit stops the draft
  before any AI call: the failed job carries the fixed staff `limit_message`
  with its support reference, and the log holds the stage, reason and counts
  only (no row text). No rows are ever left out to make it fit.
- The message names the part that is too long: the pricing reference when its
  rows do not fit by themselves, else the quote's own text (its lines, Known
  details and answers), also when only the two together are too long, because
  shortening the quote then lets it run. The log keeps the room left for the
  rows even below zero.
- `build_quote_draft_prompt` refuses a call with no prompt catalogue, and runs
  the same size stop itself when given one that is too large, so no caller can
  build a draft prompt that skipped it.
- A row with no description cannot reach the prompt. When a draft leaves one or
  more out, staff read how many, why and what to do as one text line in the
  Quote Basis card's Analysis Findings list, beside any duplicate notes, also
  after a Known details size is applied; with none left out there is no line.
  Saving a reference in Settings already drops such a row, so only a reference
  stored another way can show it, and it has no release checklist line.

## One reading of the pricing reference per draft

A draft works from the pricing reference captured as it starts
(`PricingReferenceSnapshot` in `webapp/server.py`). Its rows, worked out
catalogue and lookup are built once, the first time a step asks
(`PricingReferenceReadings`), and go with that captured reference: nothing is
kept for the next draft, another quote or another workspace. Each step gets its
own copy, so one step changing a row never reaches the next. Run
`python -m unittest tests.test_draft_reference_readings tests.test_pricing_reference_storage tests.test_pricing_catalog_prompt`
after any change to the captured reference, its rows or the steps of a draft.

- The builds in one draft are counted, never timed: a fixed number on saved
  files and on a database, however many steps read the reference. A row that also
  goes by an old-style ID is one row in every copy, so each matching step reads its
  wording once.
- A change saved to the reference is in the next draft, and one saved while a
  draft runs still stops that draft.
- Two workspaces drafting at once on a reference with the same id each get
  their own prices.
- On 300 made-up references a reading equals the rows worked out afresh, in
  value, order and type.

## Cost of matching a line against the pricing reference

Each step that checks lines against a reference (draft, review, Confirm pricing,
final rows) reads the reference's wording once for all its lines and rows.
`CatalogEvidence` (`webapp/quote_engine.py`) holds that reading for one step and
goes with it: nothing is kept between steps, quotes, workspaces or versions of a
reference. A function that checks one line takes the step's `CatalogEvidence`;
given a plain list it reads the list afresh, which is right for one line only. Run
`python -m unittest tests.test_unmatched_line_cost tests.test_pricing_spatial_context tests.test_webapp`
after any change to `catalog_line_contradicts_item`, its helpers, the possible
pricing matches or the object family rules.

- Work is counted in function calls, never seconds.
- A matched line adds the same work to each step that prices it on 30 rows and on
  120: less than one call more for each added row. Reading the reference, one
  index of it or the quote's currency again for each line fails it.
- The work an unmatched line adds to a full draft grows with the rows, on 30, 60
  and 120 rows that are alike and on mixed ones. Reading the reference or one
  index of it again for each candidate row fails it.
- One shared `CatalogEvidence` gives the same answers as the reference read
  afresh for every line and row, also for a row that is not in the reference.
- The object family rule, read once for a detail, gives the same answers as
  comparing the detail with each family in turn.
- The same row ID with other wording in the next draft is read afresh.

## Industry trade know-how pack

Every AI draft prompt carries the active industry pack
(`templates/trade-know-how/<id>.json`, loader `webapp/trade_know_how.py`,
[schema](trade-know-how-pack.md); owner decision INT-SQAG-202611270004). Run
`python -m unittest tests.test_trade_know_how tests.test_validate_dynamic_pricing_reference_rules`
and `python scripts/validate_dynamic_pricing_reference_rules.py` after any
change to a pack file, the loader, the draft prompt or the guard.

- The exhibition pack loads within its prompt limit, every tip reaches the
  prompt text, and the evidence holds only its id and digest.
- The schema is default-deny: an extra key, a map or list as a tip, a blank,
  multi-line or over-long tip, too many tips, a bad id or version, or an id
  that differs from the file name is refused.
- The prompt the mocked provider receives carries every tip in a full draft,
  single-pass and batched synthesis; no draft prompt is built without a pack;
  the forensic summary keeps `trade_know_how` (pack id and sha256),
  no tip text.
- A second synthetic pack (interior) made active changes the prompt with no
  code change.
- A missing or broken pack stops the draft before any AI call, logged as stage
  `trade_know_how`, reason `pack_invalid`, with no pack text.
- The guard fails a pack that names a fixture catalogue id, holds an
  id-shaped token, writes a word-to-row mapping, names a catalogue
  description, alias, profile label or company name, or breaks the schema,
  naming the file and line; the repository's own packs pass.

## Duplicate rows in a draft

One module must not silently become two quote rows (owner report
INT-SQAG-202612040008). Owner answers INT-SQAG-202612130005: Q5 flag a
duplicated pair for staff to remove one, never merge automatically; Q7 show it
as text in the existing findings, no layout change. `DuplicateRowCheck`
(`webapp/duplicate_rows.py`) runs in `normalize_ai_draft`, the step every AI
draft reply passes (single-pass, batched, Re-analyse, the Quotation API draft
step and the applied Known details size). Run
`python -m unittest tests.test_duplicate_rows tests.test_duplicate_rows_browser`
after any change to draft normalisation, the observation, synthesis or draft
prompts, the note's wording, the Analysis Findings list, or what Reset, a
refresh, reopening or Known details restores.

- Two lines with the same pricing reference row (or none), the same words and
  the same quantity and unit are both kept with their rows and prices; each
  line's AI confidence drops to 50 and one note naming the lines by id goes
  into the draft's `analysis_findings` (its one carrier). The page words it as
  "Possible duplicate" from the lines as they stand, in the Quote Basis card's
  Analysis Findings list, so no saved draft holds wording that can go stale. The
  forensic `pricing_draft_counts.duplicate_rows_flagged` counts the extra rows
  (no text).
- Not flagged: two counters whose text says where each stands, one row with
  quantity 2, the same text with different quantities, and the same text on
  different rows. Excluded and informational lines are never flagged, and the
  words are compared plainly (no stop list, plurals or synonyms).
- Unmatched (Custom) lines listed twice are flagged too.
- A Quotation API caller sees both lines in `review`, prices and totals
  unchanged: `python -m unittest tests.test_service_unsure_lines`.
- Batched synthesis flags alike; Re-analyse with the notes echoed back shows
  each note once. The final draft carries only these server notes as findings:
  the AI's own findings stay out of the draft result as before.
- The observation prompt asks for a place-in-the-booth label per object, and
  the synthesis and draft prompts ask for one line per object, with combined
  quantities or each line saying where it stands.
- Re replaces only the selected line: a reply that copies another line's text
  keeps the same line ids and count.
- Standard service rows: `tests.test_standard_service_rows` already proves each
  is offered once and an AI suggestion that says only the service is dropped, on
  analysis and Re-analyse.
- The rendered check `node scripts/playwright-duplicate-rows.mjs` (owner-UAT mock
  harness, no paid AI) follows the note through its lines' changes, reading the
  page and the saved draft at each stage: one of the pair excluded, reopened in
  another browser, ticked back in, one quantity changed and then both alike,
  Reset, a refresh while the analysis runs, one of three excluded, and a Known
  details size applied. Re changes one line's words, then both, then one line's
  unit; a possible match is chosen on one line, then on both, with the words
  unchanged; and a Known details size makes two carpets of different sizes alike,
  so the note comes from the new draft. Re-analyse sends the notes as staff read
  them, never bare line ids. It also shows the note under Analysis Findings and 50% on both
  duplicated lines, 90% on two lines that say where each stands, every row kept
  and the standard rows once each, after analysis, after reopening in another
  browser and after Re-analyse.

## Draft pricing id containment

No draft row names a pricing id outside the selected pricing reference (the
price-reference-anchored quoting rule that every line's id comes from the
selected reference). `completed_draft_with_pricing_reference_snapshot` in `webapp/server.py`
is the one exit every draft takes (single-pass, batched, Re-analyse, the
applied staff booth size, local fallback and the Quotation API draft step); it
clears such an id with `line_items_without_foreign_pricing_ids`. Run
`python -m unittest tests.test_pricing_id_containment` after any change to
draft normalisation, the completion step, pricing authority context or
unmatched-row deferral offers.

- A mocked provider row naming an invented id comes back with no id, in its
  pricing authority context too, unmatched and unpriced; the catalogue row
  next to it still matches and prices at the reference price.
- Every basis line and row pairing (no id, a valid id for another object, the
  same invented id, a line quoting a reference row) leaves no invented id and
  grants no price; so do Re-analyse over a saved draft, a batched large-PDF
  draft and the applied staff booth size.
- The cleared row gets the same deferral offer as a row sent without an id,
  and the deferral holds through the normalize route and the generator brief,
  neither of which holds the invented id.
- A basis chat (Re) reply that plants a pricing id is refused by its contract.
- A staff Manual or Included price on the cleared row survives Re-analyse
  whether the AI repeats the invented id, names another one or names none
  (`normalize_line_items` carries it as a row without an id); a basis line
  quoting a reference row still never prices that row from the reference.
- A row saved from a draft made before this rule, with no price, a Manual or
  an Included price, loses the invented id on the normalize route and in the
  generator brief with its price unchanged, and a second save is stable. A
  reference id or a legacy alias the lookup resolves is kept; an unreadable
  lookup clears nothing.

## Quote outcome

`webapp/quote_outcome.py` builds a draft's outcome (Detected, Matched, Review,
Unmatched, per-line fields and totals). Run `python -m unittest
tests.test_quote_outcome` after any change to it, to `basisPricingGroup` or
the functions it calls in `webapp/static/app.js`, to the server row rules it is
given in `webapp/server.py` (`QUOTE_OUTCOME`), or to the draft forensic summary.

- A draft with a matched priced line, a review line, a deferred unmatched line,
  an Included line and a booth fact gives each its bucket and price status; the
  known subtotal counts the priced line only, with one deferred and one
  unresolved line.
- A price no grant gave (stated by the AI, historical, a catalogue grant for an
  id outside the reference or naming none, a Manual grant without a valid
  price) is unresolved with no amount, never 0. A priced line needs a size, and
  so does an Included line: without one it is unresolved, as the workbook
  refuses the row.
- Only lines bound for Output count in totals; a second currency is never
  summed; the line rounds half-up to cents from the grant's price in cents.
- API callers see only bucket and price status; forensic counts hold numbers
  only (a canary in line text never appears).
- Parity: a Node harness (`tests/quote_outcome_parity_harness.cjs`) runs
  app.js's own `basisPricingGroup` on about 35 drafts covering every branch of
  the rule (size fallbacks, units, variants, receipts, possible matches,
  section, text and size checks, booth facts); the server's buckets must
  match line for line and the table must reach all four groups.
- A real draft through the mocked provider records `quote_outcome_counts` in
  its forensic summary; a generation result records none.

## Money and saving checks

Expected prices, amounts and totals are figures written in the test, never
worked out with the app's own price reader, rounding or totals: a check that
asks the app twice passes when the app is wrong. `FIXED_UNIT_PRICES` in
`tests/test_webapp.py` holds the fixture price list's figures.

- `tests.test_reopened_quote_money` saves a quote, changes a quantity, saves again
  and reopens it on database storage, then builds the Excel from the reopened
  quote only. It reads each row whole (description, quantity, unit, rate and
  amount), the Excel's three totals and the three saved totals of each save.
- The saved subtotal, tax and grand total are read both from the save's answer
  and from the reopened quote (2 at 100.00, rate 1.3499, 9%: 269.98, 24.30 and
  294.28).
- The price step's stored outcome is compared with one written out in full.
- `test_both_save_routes_refuse_a_quote_whose_price_list_really_changed` saves a
  new price as an admin; neither save route has its check replaced.
- Quote template lines have amounts that equal quantity times price.

## Quotation API money

`webapp/api_projection.py::estimate_money` builds an API caller's estimate money
from the quote outcome (`webapp/quote_outcome.py`) the service price step keeps
(`webapp/quote_steps.py`). Run `python -m unittest tests.test_api_projection
tests.test_quote_steps` after any change to either, to `webapp/quote_outcome.py`
or to the server's deferral offers (`project_deferred_pricing`). The cases prove:

- Priced, Included, deferred and unresolved lines: unresolved prices are null and
  display exactly `price to be discussed`, never zero; the known subtotal counts
  priced lines only; subtotal, total and tax amount are null while any line is
  unresolved; the unresolved count is exact. A complete estimate has decimal
  half-up line amounts, tax and total. The whole view passes the contract's own
  reference check (`check_estimate`).
- A line in a second currency, or a quote currency other than the lines', is
  unresolved and never summed; a row the outcome cannot tie to one line, or whose
  size differs from its line's, is unresolved; bad currency, tax or no lines are
  refused.
- A caller line holds only bucket, price status and price from the outcome; the
  spec publishes both enums from `webapp/quote_outcome.py` and stays compatible.
- Parity: on a table of drafts (an Included line with no size among them) the
  caller's buckets (a flagged likely duplicate's aside), statuses and totals are the staff outcome's; on the composed service the stored outcome is the staff
  outcome of the rows the staff normalize route prices.
- Straight-through: a line the reference has no row for is accepted as priced
  later, the request completes in one run with no confirm call, the brief carries
  the receipt and the real generator reads it as `deferred-pricing`.
- Confirm-first: confirming the basis accepts the same offers, so the line is
  deferred, not dropped, and the export brief carries its receipt.
- `tests.test_service_unsure_lines`: a line with a quantity and a unit that only
  resembles a listed row, or writes a name in square brackets, is priced later
  and never priced from that row; two lines that differ in name, detail or
  quantity never pass for one; a price the AI states
  is never taken; likely duplicates are in `review` with the same prices and totals.
  Every line of the basis is in the estimate and counted, also one the AI gave no id, whatever its tag,
  wording, unit or pricing keyword; beside a priced line, the real export prints it as "Price to be
  discussed" or stops. A line that opens with the booth's size is priced later like any other,
  on every tag, and sized when the AI gave no size. The booth facts and notes the draft marked stay out. A name in square
  brackets is printed once with its detail, so two things with the same detail are not
  flagged as a likely repeat; a quote saved before keeps its price-later receipt.
- `tests.test_staff_bracketed_lines`: a staff quote shows a name in square brackets on the line and its row, and keeps
  the line's quantity and unit. The line reads as the same words do without brackets: where they resemble a listed
  item staff see the possible match, and pick it, type a price or leave the line out; a line like nothing listed, or
  like an item of another section or unit with no match to show, can be "Price to be discussed", unless its words say
  excluded or by others. The line keeps its whole name, also where the server refused the item of that name or the
  name starts with a unit. A listed name that only the server wrote goes with the refused item
  (`tests.test_known_details`). It reads the price list no more often than the same words without brackets. It is never
  hidden as a booth size: a name whose detail is only the booth's size is shown, on an excluded line too. Two lines
  without an id stay two lines. On Confirm a row keeps the words staff gave it. The price-later offers are the ones
  the draft itself holds.
- `tests.test_staff_lines_reach_excel`: a staff quote from a canned AI reply through the real draft,
  the page's own code, the price step and the workbook generator. Every item the AI writes is on the
  page, in Output and in the Excel, also one that mentions a standard service or opens with the
  booth's size, with or without a size of its own, or is written in booth words with a count or size that is not
  the booth's; a count only the words hold is the line's size; the service itself is not listed twice, and a line
  that says only the booth's size is not listed. Neither a small stand's own size nor a line whose row
  names an item is taken for the booth, on any tag or on an API estimate. A quote confirmed by an earlier release without such
  a floor line opens with the Output it had and shows the line for staff to decide.
- `tests.test_staff_and_api_same_quote`: one large picture, one Known details text and one AI reply, quoted by staff
  over the app's own routes and by an API caller. The AI is asked the same, and the same lines reach the staff Excel
  and the API quote's: words, sizes, prices, amounts and priced-later marks. Not compared: the page's own
  Project management and Waste disposal rows (an API quote has none), and the totals, which differ only when staff
  price Project management fee or Waste disposal.
- `tests.test_sizes_only_in_words`: a line that the AI gave no quantity while its words hold one ("28nos pine arch", or a count as a
  phrase of its own behind an item in brackets) gets that one, without "Est.", before the AI is asked again. Where the words start with a number
  that may be a count or a size, or hold a range or another count ("4 - 6 nos", "2 white, 3 nos", "USB3, 4 nos"), staff are asked; an API
  quote takes the booth-size rule there.
- `tests.test_lines_keep_their_listed_item`: a line the AI ties to a listed item keeps the item, its words and its price, in the
  staff Excel's cells and in the API draft. Where two items share a name, the AI's id decides, then the unit. Both are offered
  to staff, and the line has no price until they pick, where section, unit, name and remarks are the same (match terms,
  which staff never see, do not count), and where the AI's line names one and its row the other. Every offer, on every
  line, says its item's price and unit as the price list in use has them, also on a quote saved before; one whose item is gone shows
  no price, and two that still read alike say their section. For each offer the amount in the Excel is the price on its button times
  the quantity. `tests.test_quote_truth_browser` picks one in the page. Names that differ
  only in another script are two names. A line that no id ties to an item takes neither. Words in front of a listed name stay on the line as those behind it do; the Excel
  prints a line at its list price by the listed name alone, as before. "over", "above" and "on" say where a thing stands,
  as "at" and "near" do, when the words in front of them name the item in full; they never refuse an item, so a name that
  holds one of them ("Carpet on underlay") is read whole. A line of another object still takes no listed price, nor does
  one that means a longer listed item ("Partition wall over 3m", with "Partition wall over 3m high" listed too).
  A line whose words leave open whether it is the item the AI names has no price until staff pick from the items it may be, the
  AI's own first: work on it or a thing for it ("Labour for removal of carpet tile", but also "Supply of carpet tile"), a longer
  listed item said in part ("LED TV on stand", or "Labour after midnight" beside "Labour after office hours" or
  "Weekend after hours labour"), whatever the line says of the rest ("LED TV w/o stand"), or another item's name in
  Chinese. So does a line that says all of a longer name with a relation word in front of the thing ("Curtain, made to measure"
  beside "Made to measure curtain"), and one that says its own item is not there ("Not a gazebo", "No gazebo needed", "Gazebo not provided",
  "Gazebo, white, by others", "Gazebo not included: client brings own", "Gazebo no longer needed", "Gazebo by client", "Client's own gazebo",
  "[ Gazebo ] - 3m x 3m by client", "Gazebo by others 2 nos",
  or the common Chinese words for the same, in front of the name or behind it;
  not "no sides", "not white", "no gazebo weights" or "Gazebo (not included: sides)"). A listed part of the item ("Cushion for bar
  stool") is no longer name of it: "Bar stool, no cushion", "Bar stool has cushion" and "Bar stool + cushion" keep the stool's price.
  "Bar stool cushion" waits, also with a size, a count or "only" behind it ("Bar stool cushion 5cm thick"), and so does a line where another
  thing has the part ("Bar stool cover + cushion"). Where the AI named the longer item, the shorter one that the line says is offered too. A size in front in a unit the app
  reads ("4 pcs of") says nothing of that. An area the AI writes out ("24 square metres") reads sqm in the line's words, but for
  one in a listed item's name. Names that differ only in capitals, stops, commas, hyphens (any dash), brackets or the
  unit in front are one name, to the server and on the page; a minus sign tells two apart. A quote confirmed or drafted by an earlier release keeps its prices and its "Price to
  be discussed" when it is made again. `LeftOpenTest` words every pair of a made-up list in 25 ways, plain and in brackets: no line
  that was refused before gets a price without staff. `tests.test_service_price_grants` proves the same of an API quote that is
  priced on a changed price list, and that an API draft of an earlier release keeps its prices on its own list.

## Pricing match measurement

`scripts/measure_pricing_matches.py` reads a guarded copy of live and writes
ids, counts, dates and digests only. Run
`python -m unittest tests.test_measure_pricing_matches` after any change to it
or to what it reads: the pricing ledger and analysis seal, saved draft rows,
stored pricing references and their order, or the forensic
`pricing_draft_counts`.

- A synthetic SQLite store holds a 250-row reference, analysis, staff,
  replaced, pre-ledger and same-row grants, duplicate rows and one forensic
  draft run. Each outcome and miss reason has a case with a count above zero,
  the row limit that quotes drafted before its removal carried is checked
  at its boundary (position 179 carried, 180 not),
  and duplicate groups and the `--since` window have exact counts.
- An unpriced line is searched for in the whole reference the analysis read and
  counted as no plausible row, plausible rows (listed by place, for a person to
  check) or not checkable with a reason; a row at place 237 is found, a bare
  shared number is not a match, and a changed, missing or unrecorded reference
  or damaged ledger is not checkable. The same search on lines whose row is
  known shows how often it finds one. The report and the output say that staff
  replacing nothing is not proof of no wrong matches.
- A canary planted in customer, project, line, note and reference text, and
  in a pricing reference id shaped like a price-list name, never reaches the
  report, stdout or stderr: references are numbered per report. The schema
  check refuses an unlisted key, text in an id or count field, a slug in a
  session, branch or reference field, an unknown reason and a malformed
  digest. Text planted in a quote's counts makes the command exit 1 with no
  file written.
- The command refuses, before any database call: live's URL, a URL off the
  guarded branch, a non-Neon host, a guard that refused or is over 12 hours
  old, a run without the Neon key, a schema-only `rehearsal-<run id>` branch
  (from the guard file or Neon's fresh answer), a map without the data copy
  branch, and an existing report file. A read failure prints its type only.

The tests do not open PostgreSQL. A fake `psycopg` shows the connection is
opened with autocommit off and `read_only` on before its first statement, so
psycopg starts each transaction with `BEGIN READ ONLY`. A successful M1 run on
a copy proves the script connects and reads; it does not prove that writes are
refused.

## Past quotes with undecided lines

`scripts/count_undecided_confirmed_quotes.py` counts, on a guarded copy of live,
the quotes that Confirm may have under-quoted by dropping undecided lines. Run
`python -m unittest tests.test_count_undecided_confirmed_quotes` after any change
to it, to `scripts/lib/undecided-basis-lines.mjs`, to
`scripts/measure_pricing_matches.py` (its guarded connection), to the app's
undecided-line rule (`unresolvedConfirmLines` and what it uses in
`webapp/static/app.js`) or to how a quote is saved.

- Made-up quotes go through the app's own save step, one per case: an undecided
  line missing from Output, with its row, with no id, with an id two lines share,
  a typed price not yet confirmed, the booth size line, a line taken off, a draft
  never confirmed, a confirmed quote with no Output rows left, a text-only basis
  (with two undecided lines counted as two, not as one entry; also under a heading the app does not show, which is listed, not read as no
  basis, with every such line in its number, as the output says) and no basis
  at all. A hit quote that staff
  touched again (a line ticked or taken off, analysed again, Output cleared, the
  basis wiped) is listed as not confirmed now or as one it cannot tell.
- The output and the report carry the same fixed sentences on what the count
  cannot find, pinned word for word so "maybe" and each limit keep their
  meaning. Every group lists every one of its quotes, on screen and in the
  report. Every workspace and every quote is read, in one query.
- The release runbook runs the count from a `main` checkout with the full path
  of the run's output folder, and names the steps that need `main`'s guard in
  the list itself, not only in the note's `git diff` command.
- The rule runs from the app.js the command names: a changed rule changes the
  count, and an app.js without a working rule is refused.
- A damaged record, or a basis the app cannot open, is counted as unreadable and
  listed, and the command exits 3.
- A canary planted in every typed text, file name and quote id never reaches the
  report or the output. Live's URL, one that hides another host and one Neon did
  not confirm are refused before any connection.
- On CI's PostgreSQL 17 the real query counts 120 saved quotes in two workspaces, and a write in its
  session is refused. The test skips locally without that service.

## Quote engine score

`scripts/score_quote_engine.py` scores AI quotes against a person's labels
([files and figures](quote-engine-score.md)). Run
`python -m unittest tests.test_score_quote_engine tests.test_measure_pricing_matches`
after any change to it, to `scripts/counts_report.py` or to the quote outcome's
line fields.

- The synthetic golden set (`tests/fixtures/golden_synthetic/`: 250 reference
  rows, two jobs, two engines) runs through the real draft path with a mocked
  provider and every total is exact. It proves the scorer, not an AI model.
- Scope left out, left unpriced and wrongly priced are counted apart and all
  count as missed; any of several valid rows is right, and the row a price must
  be worked out from is not. Swapped rows look right without links and wrong
  with them. Labels, links or inputs nobody gave are `not_measured` with nulls,
  and 94.99 per cent is never shown as 95.
- A figure that rests on an undecided or unlisted label is `partly_measured`,
  never a clean score. An object nobody could size is in no quantity or unit
  figure, for both engines alike, and does not make one partial. Neither does a
  job where nothing has a size, or a settled job where nothing has a row of its
  own: checking the labels and scoring both name that job.
- Like objects score the same as one row of 2 or as two rows, with one label or
  two, with links or without; a further line for the right row is a duplicate and
  a wrong size. Every order of the labels and lines gives the same figures, tried
  on every small mix of sizes, kept-out and unsized objects.
- No change that makes a quote worse (a price left out, a wrong row, a size that
  fits nothing, a line dropped or one too many) covers more, leaves out less or
  puts a size or unit right: tried on every pair of five objects with one or two
  of seven lines, in every order, and on 5,000 larger mixes in shuffled orders,
  with like and unlike objects staff kept out. The sizes are not compared where
  the line that loses its price or row, or goes, is one the report counted as a
  duplicate, shares an object with an `only_these` line, or makes up an object
  staff kept out with another: the other line's size can then be the right one. Covered and left out always are, except where
  an added line is the first one, or the first with the right row, for an object:
  that line is not one too many.
- Two or three walls quoted right and two or three of them charged again, at
  their size or another: no worse quote puts a size right (750 mixes, and 400 with
  some lines in another unit), and where the scorer answers, its figures are those
  with every line named for its own wall (3,000 mixes, half of them with lines
  that may be in another unit, less those a stated pick decides). Where a line
  too many could be on top of two walls and that decides a size or a unit, it
  asks. A line in another unit never has a wall's size. Where it decides
  neither, the figures a gate reads are those of either wall, and only
  figures no gate reads, and the object `to_check` names, follow the
  scorer's pick. With an undecided wall in the list, no pick decides whether the
  wrong matches are measured, only whether they are partly measured or not
  measured at all. Neither answers a gate.
- In every order, a line of a wall's size goes on a wall before one that fits
  nothing, and a line that fits nothing goes on a wall staff kept out before it
  is a second charge, as the guide's list of picks says. Where its row is right,
  or may be, for a wall they want and not for that one, the scorer asks. It also
  asks where lines that fit nothing are together exactly fewer walls than lines,
  so that a wall left out never hides; a dozen walls all quoted in a wrong size
  are read at once. Readings
  that only units, or a wall without a unit, tell apart each have a case too, so
  a planted change to the conditions behind them fails one.
- A right quote scores as right with a line per object, with objects together in
  one line or with one object in two, also where a person named the object of
  some lines only: 8,000 mixes, most with objects staff kept out. Where the
  scorer asks, the test answers as the refusal says until there is a score.
- A list that can be read another way with no more lines out of place and other
  figures is refused, whichever of its lines causes the doubt, and naming one
  object or adding `only_these` is always accepted. A list with
  too many different sizes is refused, not left running, and so is a size too
  small to compare, with its place.
- Lines for nothing in the renders are counted whether they have a row or not.
- Objects without a size, and undecided ones, are named apart with their job,
  when the labels are checked and in the report.
- A failed or missing job counts against its engine's matches and sizes, never
  for its mean cost or time, and is named with every job's cost and time. An
  engine with no result at all is named. Line value differences that cancel in a
  total still show.
- Prices staff put in by hand, "included" and "price later" are corrections; a
  note the app never sends to Output is not.
- Labels that do not match `--posted-digest` are refused, and a score made
  without it says so.
- The commands in the guide run as written on its made-up example
  (`docs/examples/quote-engine-score/`), and the guide shows what they print.
- The measurement's check on known rows searches only the line's own words, never
  the row name the app copied into it.
- Refused, with the place but not the value, and no file written: label stages
  out of order or made for another file, an object dropped or added on the way,
  a row in the scope stage, a mapping that does not fit its rows, a label or
  quote row outside the reference, links made for other files, an unlinked line
  and an existing report. A field typed twice in one group of fields is refused
  with its line and column, also in UTF-16. A canary in labels, line ids and broken files never
  reaches the report or output.

## Quote delete-block classifier (read-only)

`scripts/classify_quote_delete_block.py` reports, for named saved quotes, which
fail-closed step of the app's delete would refuse each one: the saved record
(class 1), its owner (class 2), the database deletion hold with one answer per
branch of the live hold function (class 3), its stored files (class 4), or no
match (class 5, already gone). It writes hashed ids, counts, booleans and fixed
codes only. Run `python -m unittest tests.test_classify_quote_delete_block`
after any change to it, to the delete path it mirrors
(`DatabaseSqagStorage.delete_quote_session`, the object read-back before a
stored file is deleted), or to the hold function's migration.

- File-only tests: the targets file and its refusals, settings refused before
  any call, the bucket wrapper passing only `head_object` and `get_object`, and
  the hold branches taken from the function's own migration source (a changed
  final answer is refused, not guessed).
- PostgreSQL tests (the disposable PostgreSQL 17 service, the migrations live
  has, the runtime role): quotes saved by the app's own writer, files stored
  through the app's S3 adapter into a fake bucket, one fixture per class
  (metadata naming another quote; no owner; a publication version whose run is
  gone; an enabled legal hold on the quote's run; a dangling hold row in
  another workspace, which blocks both of its quotes; a missing, a changed and
  a mis-keyed stored file) plus a clean quote, a quote already gone, a same-Ref
  quote with another project number and one in another workspace. The branch
  that reads only the legal-hold table must be null (not evaluated), every
  quote must say its legal holds were not checked, the workspace count must
  show how many quotes the hold function blocks, and a hold answer that is not
  true or false must be `hold:unexplained`, never deletable. Each verdict is then
  checked against the app's real delete on the same rows, as the owner and as
  an admin. A write inside the run's own transaction must fail with
  `ReadOnlySqlTransaction`, and canary customer, project, file, workspace, user
  and bucket text never reaches the report.

The live read (needs the owner's OK naming it) runs from the laptop.
quote-internal's runtime-role URL goes into the credential store as
`SQAG_CLASSIFY_DATABASE_URL` (its own owner OK, at the live read), never typed
into a terminal or a chat; it reaches the run with the live read-only bucket
token through the credential store:

```powershell
node "<toolkit>/repo/scripts/toolkit-env.cjs" run --names SQAG_CLASSIFY_DATABASE_URL,SWOOSHZ_SQAG_LIVE_R2_READONLY_ENDPOINT_URL,SWOOSHZ_SQAG_LIVE_R2_READONLY_ACCESS_KEY_ID,SWOOSHZ_SQAG_LIVE_R2_READONLY_SECRET_ACCESS_KEY -- python scripts/classify_quote_delete_block.py --targets <targets.json> --bucket <live bucket> --report <evidence file>
```

The tests prove the run reads only and mirrors the delete path on synthetic
rows; they do not prove what live holds. The runtime role cannot read
`sqag_legal_holds`, so on live every quote says `legal_holds_checked: false`
and `workspace_hold_rows` is null. `hold:legal_holds_table` means the function
blocks with no other branch true, so the block comes from that table: an
enabled hold on this quote's records, or a malformed or dangling hold row
anywhere in the workspace. A workspace-wide hold row blocks every quote, so the
workspace count then shows all quotes blocked; fewer than all means the block is
on this quote's own records. A hold alongside another true branch is not shown.
