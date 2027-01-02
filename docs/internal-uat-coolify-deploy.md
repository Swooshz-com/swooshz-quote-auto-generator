# SQAG Hosted Validation Notes

## Temporary internal-alpha authentication

The committed template describes server-only staff password access with an exact
semicolon allowlist, stable identity bindings and one fixed workspace. Configure
actual values only through a separately approved host secret-manager operation.
The single-instance contract is in [staff password access](internal-password-auth-mode.md)
and inference configuration is in [the gateway contract](ai-gateway.md).

## Purpose

This note preserves the SQAG app-specific hosted validation checklist shape for
an already-prepared host. It is metadata-only local guidance only. It does not
deploy anything, configure infrastructure, add secrets, prove live hosting, or
claim hosted/protected/deploy/production readiness.

SQAG is an internal Koncept Images Pte Ltd quote generator module, not
ecommerce or public SaaS. Koncept profile, pricing, and layout packs are
workspace-imported tenant data only. A new workspace starts with no real
Koncept pack until an authorized import or seed action targets that workspace.

## Internal redeployment flow

Every release is rehearsed on a throwaway copy of the app before live gets the
same image. The one-time setup is mapped in the repository, so each run is
create, test, delete, with no new decisions per run.

- **Map:** `deploy/rehearsal/resources.json` lists every rehearsal resource,
  who creates it, where each secret comes from and how it is deleted. It holds
  names and sources only, never a secret value.
- **Rehearsal app:** `deploy/rehearsal/compose.yaml` has the same shape as the
  live internal compose file: one pinned local image, never pulled. It runs no
  storage or other third-party container. Its files go to a rehearsal-only
  Cloudflare R2 bucket that each run empties.
- **Release settings:** `deploy/internal/release-settings.json` records the
  non-secret settings both apps share (modes and AI model, effort, provider
  and draft input size settings) and every secret by name only. The app never reads this file.
- **Scripts:** `scripts/build_internal_image.sh` (archive and image build),
  `scripts/check_rehearsal_map.py`, `scripts/check_release_settings.py` and
  `scripts/check_whats_new.py` (preflight checks), `scripts/clear_rehearsal_bucket.py` (empties the
  rehearsal bucket), `scripts/rehearsal-check.mjs` (checks against the
  rehearsal or live URL) and `scripts/verify_release_identity.py` (identity).
- **Live-data check:** step 8 tests the candidate on a copy of live data
  before live switches (Pass A: `deploy/rehearsal/compose-live-copy.yaml`,
  `scripts/copy_live_objects_to_rehearsal.py`), then walks live read-only
  after the switch (Pass B). Both walk the quotes in
  `deploy/rehearsal/live-cases.json` (opaque quote ids the owner approves)
  plus the operator's newest quotes, reopen each one, check its files are
  unchanged and check every block, the booth box and the quantity boxes.
  Pass A also runs the Quote Basis click probe on the largest of those quotes.
  Between the two, the agent and then the owner test the candidate on the copy
  (UAT), and live waits for the owner's UAT pass. If Pass B fails,
  `scripts/live_rollback.py` puts the previous image back and asks live which
  version it runs. After Pass B
  the agent runs the same feature checklist on live with made-up items, and
  live is rolled back if it fails (step 8.6). Paid AI on a
  run is capped at US$1 (`scripts/lib/ai-budget.mjs`) and never starts without
  `--ai-ok`.
- **3D helper:** each app has a Blender helper of its own beside it, on a closed
  network that holds only the two ([what it is](blender-helper.md)).
  `deploy/blender-helper/instances.txt` names the networks and addresses,
  `scripts/blender_helper_host.sh` starts, checks and stops a helper on the
  server, `scripts/set_blender_helper_key.py` gives it and its app the same new
  key, and `scripts/check_blender_helper.py` sends one made-up file through the
  app. The app and its helper speak one signed language, so they change
  together, forward and back.
- **Production-branch guard:** `scripts/neon_branch_guard.py` checks a database
  URL before anything writes to a rehearsal database. It refuses live's
  default-branch endpoint listed in the map's `production_guard` and its
  per-compute hosts (`ep-<id>-<suffix>`, with or without `-pooler`), a branch
  Neon marks as default or one whose name does not start with `rehearsal-`,
  and any host it cannot place. It also refuses a URL the database library
  could read as another host (a `#`, or an `@` after the host) and a run with
  `PGHOSTADDR`, `PGSERVICE`, `PGOPTIONS` or `PGSSLSNI` set. It prints the host
  and branch name only.
  It asks Neon's API with the key `NEONDB_SWOOSHZ_API_KEY` from the
  credential store; that key is scoped to the one project, so the guard reads
  the project by the map's `neon_project_id`. After it passes,
  `scripts/rehearsal_database_url.py` is the only way a rehearsal step uses a
  database URL, except that `scripts/copy_live_objects_to_rehearsal.py` and
  `scripts/count_undecided_confirmed_quotes.py` run the
  same guard, then use the copy branch's URL themselves. `set-service` writes a
  rehearsal service's `SQAG_DATABASE_URL` through Coolify's API, `set-rights`
  gives a schema-only branch live's rights on the database itself, and
  `run-migrator` runs each migration step. All three run the guard again on the exact URL they use and refuse one that is not on the
  guarded branch's endpoint. They, and the live object copy, refuse a guard
  result that Neon's API did not confirm (`neon_api: not_checked`, the key
  not set). Writing checks on
  a rehearsal host, and every check on the copy of live, refuse to start
  without `set-service`'s record for that service (`--db-guard`).

- **A candidate with older guard scripts**, such as a live fix cut from
  live's commit: when
  `git diff --stat <candidate commit> origin/main -- scripts/neon_branch_guard.py scripts/rehearsal_database_url.py scripts/copy_live_objects_to_rehearsal.py`
  lists a change, the candidate's copies lack `main`'s later guard fixes.
  Then run these from a checkout of `main`, with the same full-path `$out`
  and the URLs held in the same session: the production-branch guard
  (`scripts/neon_branch_guard.py`), `rehearsal_database_url.py set-service`
  and `set-rights`,
  `rehearsal_database_url.py run-migrator --step check`,
  `scripts/copy_live_objects_to_rehearsal.py` and the past-quotes count in
  8.1. Run `run-migrator --step pre-apply`, `apply` and `post-apply` only
  from the candidate's own checkout, straight after the check from `main`,
  in the same shell with the same URLs: they apply the checkout's own
  migrations, and `main`'s may be newer than the candidate's, so the
  rehearsal database would no longer match the candidate. Those three steps run
  the candidate's own guard, which may look for the Neon key under another name:
  its `NEON_KEY_ENV` in `scripts/neon_branch_guard.py`. Hand the saved key over
  under that name inside the one command, never in a file.
  The walks of 8.1, 8.2 and 8.4 always run from one checkout of `main`, with the
  same `$out`, kept as it is until 8.5 is done (8.1 says so again).

### One-time rehearsal setup

Only these outlive a run. Everything else in the map is created and deleted
by each run.

1. Live's OpenRouter key in the laptop credential store: the saved key the
   owner's OK for this release names. The owner chose to reuse it rather than
   keep a separate test key, so rehearsal AI calls count against live's key. It
   sits on the rehearsal app for one run only, and `--no-ai` keeps reruns free.
2. The R2 bucket `sqag-rehearsal`, used by nothing else, and an R2 token with
   object read and write on that bucket only. The token and the account's R2
   S3 endpoint sit in the laptop credential store under the entry names the
   map lists.
3. The laptop's Neon access to the `swooshz-sqag` project.
4. The laptop's SSH host alias `swooshz-vps` (Windows OpenSSH) and Coolify
   access to the server and project that host live.
5. The release settings file with no pending values. A null value is filled
   from the owner's approved record of the live value, never by an agent
   reading live.
6. The laptop's tools for `scripts/rehearsal-check.mjs`: `npm ci`,
   `npx playwright install chromium` and the Python packages in
   `requirements.txt` (it validates the downloaded PDF with them).
7. The operator's own live sign-in in the laptop credential store under
   `SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL` and
   `SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD`. The owner adds them once with
   `toolkit env edit`. Only two things read them, both through
   `toolkit env run`: the live read-only check (8.4) and, with the owner's OK
   for that release (8.2), the feature run on live (8.6). So the values never
   pass through a chat or a command line, and the rehearsal's synthetic logins
   never reach live. The feature run also uses a test staff sign-in, which the
   owner adds to live and to the credential store the same way, under
   `SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL` and
   `SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_PASSWORD`. Nothing else reads it. Until
   it is there, the run records the staff lines `NOT RUN`; it never uses the
   admin sign-in for them.
8. An R2 token with Object Read only on live's bucket, in the laptop
   credential store under the `live-r2-readonly` entry names in the map. Only
   the copy script reads it. The owner creates it.
9. The quote manifest `deploy/rehearsal/live-cases.json` approved by the
   owner: its `approval` names the date and the issue comment or commit that
   approved the listed quote ids. A walk refuses an unapproved manifest.
10. The owner's recorded OK for paid AI (`--ai-ok`) naming its release, runs
    and cap; one ledger file shared by every check caps each run at US$1. The
    feature run on live has its own cap and ledger (8.2, 8.6).

The owner's standing scope confirmation for this flow lets each run create and
delete the resources the map names as rehearsal, and copy live's migration
ledger rows into the rehearsal branch, without asking again. It never covers
live resources, live env changes, live migrations, new keys or image pruning.
Those keep their own approvals.
It does not cover the 3D helper either: a test app's helper, its network, its
key and its two settings each need the owner's own OK for that release
(INT-SQAG-202612310007). Step 1 asks for them.

### Per-release order

Run the PowerShell blocks on the laptop from the repository folder. Replace
`<candidate commit>` with the full 40-character commit.

1. **Preflight.**
   - CI is green on the exact candidate commit.
   - Record the image id live runs now (the pin on the `deployment/internal`
     branch) and the previous image id. Keep both images on the server.
   - Record that Coolify auto-deploy and preview deployments are off for live.
   - Check how much of the Neon project's data transfer limit is left before
     making any copy. The copies share live's project, so a rehearsal uses up
     the same limit; on 17 Dec 2026 it ran out and stopped the databases,
     live's too. Record what is left before and after each rehearsal's
     copies. If less is left than the last rehearsal used (or, with no
     record yet, if little is left), make no copy: tell the owner, and wait
     until the limit resets or the owner raises it. Live stays on its current
     version meanwhile. Also read the project's data transfer of this month:
     from 80% of the plan's 500 GB, warn the owner before going on.
   - **Room for the 3D helper.** Look; this changes nothing:

     ```powershell
     ssh.exe swooshz-vps "docker version --format '{{.Server.Version}}'; docker buildx version; nproc; free -g; df -h /var/lib/docker; docker inspect --format '{{.Config.Image}}' coolify"
     ```

     Go on with Docker 28 or newer, a line for `buildx`, 6 GB of memory under
     `available` and 10 GB of free disk. With less, stop and tell the owner.
     Write down the number of processors and the last line, Coolify's version.
   - Each release adds a plain-words entry to `webapp/whats_new.json` before
     it deploys: at the top, merged before the image is built, dated the day
     of the release, naming every change staff can notice: each a short row
     (80 characters) under its place in the app, with its full note and what it
     was before where they help (240 each); what staff must check or do goes
     under "Check these first". No run ids, infrastructure, security details or
     private data. The date may be written
     up to 31 days ahead, so the version tested is the one that goes live;
     staff see the entry, with its date, as soon as that version runs. Staff
     read it from the bell in the top bar (What's new). The agent drafts it;
     the owner approves its wording during the UAT on the copy (8.2), before
     the deploy.
   - The checks pass on the candidate:

     ```powershell
     git fetch origin main deployment/internal
     python scripts\check_rehearsal_map.py
     python scripts\check_release_settings.py --require-complete
     python scripts\check_whats_new.py --release <candidate commit>
     ```

     The last one refuses a candidate whose newest entry is not dated after
     the release live runs (the commit its pin names, by Singapore date), or
     is not newer than the newest entry live already has, and says which. Of
     live's notes it reads only the dates, whatever format that release has. When
     the commit live runs lost its notes file, it refuses too and says what to
     compare by hand. It
     fetches the pin itself and names the fetch to run for a commit this
     computer does not have. The file holds one entry per date, so a second
     release on the day of live's commit, or on or before the date of live's
     newest entry, needs an entry with a later date: date it the next free
     day, or ask the owner whether this release goes without a note.
   - A fix cut from a release that has no What's New panel needs no entry:
     staff could not see one. Run the last check from `main` with the fix's
     commit, as the fix may not have the script. It answers "none needed" only
     when neither the fix nor the commit live runs has `webapp/whats_new.json`
     anywhere in its Git history; keep that line as the record. Any other
     candidate without the file, or with a broken one, is refused.
   - **Ask the owner once**, before any test app is made, for every answer this
     release needs that can be given now: paid AI, the copy of live with its test
     staff sign-in, live migrations, changes of live's settings and the 3D helper.
     For the 3D helper, name each thing: a helper, its network, its key and its two
     settings for `quote-rehearsal`, the same for `quote-rehearsal-copy`, the same
     for live when its helper is new or changes, the network lines in live's compose
     file when they are not there yet, and the restart of Coolify's
     proxy in step 7 when it is due. Both test apps name their helper's network,
     so without that OK neither can be deployed. For paid AI,
     list the checklist lines marked `$` with the app each runs on, count their
     calls with the checks' own (steps 4 and 6, and `verify` and the
     helper-off check on the copy), and ask
     for that sum and a third more. Run those lines together, last on each app.
     Only the picked quotes (8.1) and the UAT pass (8.2) are asked later.
   - The candidate leaves out nothing live has. A live fix may sit on its own
     branch, not in `main`'s history, so list live's commits that the
     candidate lacks. Live's commit is the one its pin names, on the first
     line the block prints:

     ```powershell
     git show origin/deployment/internal:deploy/internal/compose.yaml | Select-String "Application image source"
     git fetch origin <live commit>
     git log --oneline <candidate commit>..<live commit>
     ```

     For each commit listed, record where its change is: the candidate's
     commit that carries it. If one is missing, stop and add it, or get the
     owner's OK to drop it. An empty list needs no record. Cut the next live
     fix from live's commit, never from the release before it.
   - Keep the branch or tag on GitHub that holds live's commit for as long as
     live runs it or can be rolled back to it, which is while its image is kept
     as the current or the previous one (step 9). The steps above read that
     commit, after a rollback too, and GitHub may drop one that no branch or
     tag holds.

2. **Build.** Make the archive from a clean worktree, never the primary
   checkout, then build on the server. The archive keeps LF line endings and
   records the commit in its header, which the build checks.

   ```powershell
   $sha = "<candidate commit>"
   $short = $sha.Substring(0, 7)
   git fetch origin main
   git worktree add --detach "_tmp\deploy-$short" $sha
   & "$env:ProgramFiles\Git\bin\bash.exe" -c "cd _tmp/deploy-$short && bash scripts/build_internal_image.sh archive --commit $sha --out ../deploy-$short-out"
   scp.exe -o BatchMode=yes "_tmp\deploy-$short-out\sqag-$short.tar" "swooshz-vps:/root/sqag-build-$short.tar"
   scp.exe -o BatchMode=yes "_tmp\deploy-$short\scripts\build_internal_image.sh" "swooshz-vps:/root/sqag-build-$short.sh"
   $tarSha = "<tar_sha256 from the archive record>"
   ssh.exe swooshz-vps "rm -f /root/sqag-build-$short.exit"
   ssh.exe swooshz-vps "nohup bash -c 'bash /root/sqag-build-$short.sh build --commit $sha --tar /root/sqag-build-$short.tar --tar-sha256 $tarSha > /root/sqag-build-$short.json 2> /root/sqag-build-$short.log; echo `$? > /root/sqag-build-$short.exit' < /dev/null > /dev/null 2>&1 &"
   ssh.exe swooshz-vps "until [ -e /root/sqag-build-$short.exit ]; do sleep 15; done; cat /root/sqag-build-$short.exit"
   ```

   The build takes about five minutes. The wait prints the build's exit code
   once the record is complete; require `0`. Then read the record and require
   `"result":"pass"`. It holds the image id, the four font checks, the Python
   version, the server import and the image's env names.

   ```powershell
   ssh.exe swooshz-vps "cat /root/sqag-build-$short.json" | Set-Content -Encoding utf8 "_tmp\deploy-$short-out\build-record.json"
   $build = Get-Content "_tmp\deploy-$short-out\build-record.json" -Raw | ConvertFrom-Json
   $build.result
   $build.image_env_names | Set-Content -Encoding ascii "_tmp\deploy-$short-out\image-env-names.txt"
   ```

   **The 3D helper's image.** See which helpers are on the server. An error that
   asks for an argument means there is none:

   ```powershell
   ssh.exe swooshz-vps 'docker inspect --format ''{{.Name}} {{.State.Status}} {{.Image}} {{index .Config.Labels `com.docker.compose.project.config_files`}}'' $(docker ps -aq --filter label=com.docker.compose.service=blender-helper)'
   ```

   Each line names the helper, its state, its image id and a file in its folder
   (`/root/sqag-helper-build-<its commit, short>`).
   - **Live has one and nothing of it changed:** the first command here prints
     nothing. Keep that helper: take its image id and folder, build nothing, and
     only look at it in 8.3.

     ```powershell
     git diff --stat <its commit> $sha -- blender_helper deploy/blender-helper scripts/blender_helper_host.sh
     $helperImage = "<its image id, sha256:...>"
     $helperFolder = "<its folder>"
     ```

   - **Else build it** from the archive that is already there. The first number
     must be `0` and the last line `pass`:

     ```powershell
     python "_tmp\deploy-$short\scripts\fetch_blender_helper_dist.py" "_tmp\deploy-$short-out\blender-dist"
     scp.exe -r -o BatchMode=yes "_tmp\deploy-$short-out\blender-dist" "swooshz-vps:/root/sqag-helper-dist-$short"
     ssh.exe swooshz-vps "rm -f /root/sqag-helper-$short.exit"
     ssh.exe swooshz-vps "nohup bash -c 'bash /root/sqag-build-$short.sh build-helper --commit $sha --tar /root/sqag-build-$short.tar --tar-sha256 $tarSha --dist /root/sqag-helper-dist-$short > /root/sqag-helper-$short.json 2> /root/sqag-helper-$short.log; echo `$? > /root/sqag-helper-$short.exit' < /dev/null > /dev/null 2>&1 &"
     ssh.exe swooshz-vps "until [ -e /root/sqag-helper-$short.exit ]; do sleep 15; done; cat /root/sqag-helper-$short.exit"
     ssh.exe swooshz-vps "cat /root/sqag-helper-$short.json" | Set-Content -Encoding utf8 "_tmp\deploy-$short-out\helper-build-record.json"
     $helper = Get-Content "_tmp\deploy-$short-out\helper-build-record.json" -Raw | ConvertFrom-Json
     $helperImage = $helper.image_id
     $helperFolder = $helper.workdir
     $helper.result
     ```

   - **Keep the helper's folder on the server** for as long as that helper is
     there: `check`, `stop` and `start --keep-key` run from it. The made-up
     models are in it too (`models`).
   - **Keep the archive and `/root/sqag-helper-dist-<short>` until step 9.**
     Coolify's nightly clean-up may remove an image that no container uses. So
     look before each helper is started: this must print the id. If it does not,
     build it again with `--workdir` and a new folder:

     ```powershell
     ssh.exe swooshz-vps "docker image inspect --format '{{.Id}}' $helperImage"
     ```

3. **Create the rehearsal from the map.**
   - Create the Neon schema-only branch `rehearsal-<short>` of live's default
     branch in `swooshz-sqag`. A schema-only branch copies tables but no rows,
     so its migration ledger is empty and the migration preflight would refuse
     it. Right after creating it, run the production-branch guard below on the
     branch's URL. Then read live's
     `public.sqag_schema_migrations` rows (`sequence_no`, `migration_id`,
     `checksum_sha256`, `applied_at`; nothing else) and insert the same rows
     into the branch's table.
   - A schema-only branch also leaves every `sqag_` table and function owned
     by `neondb_owner` instead of `sqag_migrator`, and readiness refuses that.
     On the branch only, run `GRANT sqag_migrator TO neondb_owner`, then
     `ALTER TABLE ... OWNER TO sqag_migrator` for each `sqag_` table and
     `ALTER FUNCTION ... OWNER TO sqag_migrator` for each `sqag_` function,
     then `REVOKE sqag_migrator FROM neondb_owner`. Table, function and schema
     grants already match live; the database's own do not.
   - **Production-branch guard**, before the first write to the branch. Hold
     the branch's URL in this session only, never in a file or the chat. The
     guard checks the branch with Neon's API when `NEONDB_SWOOSHZ_API_KEY`
     is set (through `toolkit env run`, under that credential-store name);
     without it, it checks the endpoint only and records
     `neon_api: not_checked`, which every writing step below refuses. Hold
     the branch's plain endpoint host, `ep-<id>` or `ep-<id>-pooler` as Neon's
     console shows it, never a per-compute host (`ep-<id>-<suffix>`): Neon's
     API does not know those, so the guard refuses them as unreachable.
     Require exit 0 and the printed branch name `rehearsal-<short>`:

     `$out` is the full path of the run's output folder, so a step run from
     another checkout (see "A candidate with older guard scripts") reads and
     writes the same files:

     ```powershell
     $out = (Resolve-Path "_tmp\deploy-$short-out").Path
     $env:SQAG_GUARD_DATABASE_URL = <the rehearsal-<short> branch's URL>
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names NEONDB_SWOOSHZ_API_KEY -- python scripts\neon_branch_guard.py --database-url-env SQAG_GUARD_DATABASE_URL --result "$out\db-guard.json"
     Remove-Item Env:SQAG_GUARD_DATABASE_URL
     ```

     The result (under 12 hours old) is the `--guard-result` of every
     `scripts/rehearsal_database_url.py` step on this branch. Run the guard
     again if the branch's URL changes.
   - Once the guard has passed, give this schema-only branch live's rights on
     the database itself, or the post-apply check in step 5 fails. The script
     runs the guard again on the URL, sets the five rights the owner's standing
     OK (INT-SQAG-202612240024) covers and no other, reads them back into its
     record and exits 0 only when they are live's:

     ```powershell
     $env:SQAG_REHEARSAL_OWNER_DATABASE_URL = <the rehearsal-<short> branch's neondb_owner URL>
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names NEONDB_SWOOSHZ_API_KEY -- python scripts\rehearsal_database_url.py set-rights --guard-result "$out\db-guard.json" --database-url-env SQAG_REHEARSAL_OWNER_DATABASE_URL --result "$out\db-rights.json"
     Remove-Item Env:SQAG_REHEARSAL_OWNER_DATABASE_URL
     ```

     A branch with data (step 8) brings these rights with it: the script
     refuses every branch with "copy" in its name.
   - Before the role password reset, check that the migrator URL you hold is
     the guarded branch's, with the guard only (`--step check`). Then reset
     the roles' passwords on the branch the result names: its `branch_id`,
     recorded when the guard checked Neon's API (`--step check` refuses a
     result without it). Never reset a
     password on the default branch. Then set the migrator URL with the new
     password and run the read-only preflight through the same script (see
     [the migration runbook](postgres-migration-runbook.md)). It must report
     ready, with live's applied IDs and only the candidate's new migrations
     pending:

     ```powershell
     $env:SQAG_MIGRATOR_DATABASE_URL = <the branch's migrator URL>
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names NEONDB_SWOOSHZ_API_KEY -- python scripts\rehearsal_database_url.py run-migrator --guard-result "$out\db-guard.json" --step check --result "$out\migrator-check.json"
     # reset the roles' passwords on the result's branch_id, then hold the migrator URL with its new password
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names NEONDB_SWOOSHZ_API_KEY -- python scripts\rehearsal_database_url.py run-migrator --guard-result "$out\db-guard.json" --step pre-apply --result "$out\migrator-pre-apply.json"
     ```

     Each step exits 2 and runs nothing when a URL it holds is not on the
     guarded branch's endpoint.
   - In Coolify, create the Docker Compose service `quote-rehearsal` on the
     same server and project as live and paste `deploy/rehearsal/compose.yaml`.
     Set each variable from the source the map gives it: shared settings from
     the `shared` values in `deploy/internal/release-settings.json`, generated
     secrets, the credential-store entries the map names (the R2 token and
     endpoint), the AI key (the saved key the owner's OK for this release names)
     and the run values. Set `REHEARSAL_IMAGE_ID` to
     the image live runs now. **Retired names:** an image from before the
     one-route Re change (Re on `BASIS_LINE` only) needs every AI route set, or all its AI
     stops. While live runs such an image, also set `OPENROUTER_BASIS_ANSWER_MODEL` = `openai/gpt-5.4-nano`, `OPENROUTER_BASIS_ANSWER_REASONING_EFFORT` = `high` and `OPENROUTER_BASIS_ANSWER_PROVIDER_ONLY` = `["openai"]` on the
     rehearsal service for steps 4, 5 and 7, which run the current image;
     the candidate ignores them. Give it the host
     `quote-rehearsal.<server-ip>.sslip.io`. Coolify services have no basic
     auth, so access control is the app's own sign-in with the run's test-only
     logins.
   - Never paste the database URL into Coolify. `set-service` writes the
     service's `SQAG_DATABASE_URL` through Coolify's API from the runtime URL
     you hold in this session, after it runs the guard again on that exact
     value. It reads only the service's name (it must be a `coolify_service`
     in the map), never its environment values, and its record is the
     `--db-guard` file of every check below. Run it again whenever the URL
     changes:

     ```powershell
     $env:SQAG_REHEARSAL_RUNTIME_DATABASE_URL = <the branch's runtime URL, after the password reset>
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names NEONDB_SWOOSHZ_API_KEY,COOLIFY_SWOOSHZ_API_URL,COOLIFY_SWOOSHZ_API_TOKEN -- python scripts\rehearsal_database_url.py set-service --guard-result "$out\db-guard.json" --database-url-env SQAG_REHEARSAL_RUNTIME_DATABASE_URL --service-uuid <quote-rehearsal service uuid> --result "$out\db-url-set.json"
     Remove-Item Env:SQAG_REHEARSAL_RUNTIME_DATABASE_URL
     ```
   - **Start the 3D helper before the first deploy**, with the owner's OK from
     step 1. The app's network must be there first, and the key script needs the
     service to exist:

     ```powershell
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names COOLIFY_SWOOSHZ_API_URL,COOLIFY_SWOOSHZ_API_TOKEN -- python scripts\set_blender_helper_key.py --app rehearsal --app-uuid <quote-rehearsal service uuid> --image $helperImage --host-folder $helperFolder --result "$out\helper-key.json" --execute
     ```

     It makes the network, starts the helper with a new key, writes both settings
     to the app and reads both names back. Go on only at exit 0. That exit also
     shows that this Coolify takes both settings in one call and that the key
     reaches the server. At any other exit do what the last line says and do not
     deploy: one setting without the other stops the app's start.
   - Apply every compose or variable change, and every image swap, with
     Coolify's deploy API for the service: `POST /api/v1/deploy?uuid=<service
     uuid>`. A service restart does not re-render the compose, so it keeps the
     old image and values. "Redeploy" below always means this call.
   - Derive `SQAG_TRUSTED_PROXY_CIDRS` from the rehearsal service's own
     network, never a fixed value. The proxy joins that network, so a
     request reaches the app from there and not from the shared `coolify`
     network. Set every other value first, then deploy once so the network
     exists: with the value empty the app exits at start ("auth boundary",
     exit 2) and restarts in a loop, which is expected here and never a pass.
     List the container's networks: there are two. The one that starts with
     `sqag-blender-helper-` is the helper's, and its subnet is never the value.
     Read the subnet of the other one, the service's own network, set it as the
     value and redeploy at once. It must be one exact subnet, never a trust-all
     range. The last command, the proxy's label, must print that same own
     network: it is the one the proxy uses to reach the app. If it prints the
     helper's or nothing, stop: the proxy could not reach the app.

     ```powershell
     ssh.exe swooshz-vps 'docker inspect --format ''{{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}'' <rehearsal app container>'
     ssh.exe swooshz-vps 'docker network inspect --format ''{{range .IPAM.Config}}{{println .Subnet}}{{end}}'' <rehearsal service network>'
     ssh.exe swooshz-vps 'docker inspect --format ''{{index .Config.Labels `traefik.docker.network`}}'' <rehearsal app container>'
     ```

   - Wait for health. Then check the bucket is empty from inside the
     rehearsal container. The image under test may predate the clear script,
     so first run the map's `clear_setup` on the server: it copies the
     reviewed script and map from the candidate's build folder into the
     container's `/tmp/rehearsal-tools`. Then run the map's `clear_command`
     with `--mode check`. If a failed run left files, run it with
     `--mode clear` first. A redeploy replaces the container, so run
     `clear_setup` again before any later check or clear. The script refuses
     any bucket or workspace that is not the rehearsal's, so it cannot touch
     live.

   - **Look at the helper beside its app.** These two are `check` and the address
     line from here on; for another app change the name after `--instance` and at
     the end of the second:

     ```powershell
     ssh.exe swooshz-vps "bash $helperFolder/scripts/blender_helper_host.sh check --instance rehearsal --image $helperImage"
     ssh.exe swooshz-vps 'docker network inspect --format ''{{range .Containers}}{{println .Name .IPv4Address}}{{end}}'' sqag-blender-helper-rehearsal'
     ```

     The first must say `"result":"pass"` and `"app_connected":true`. The second
     must show the helper and the app, each at its address in
     `deploy/blender-helper/instances.txt`, and nobody else. To compare, `check`
     makes a container for a moment, never starts it and removes it again.

   - **The first time a deployment of a test app fails**, whatever the reason,
     look in its log in Coolify for the error in Docker's own words, and write
     down what it says. Step 8.5 tells the reader to know a fault on live by such
     words, and nobody has seen yet that Coolify prints them unchanged. If it does
     not, correct 8.5 before live.

4. **Seed on the current image.** `scripts/rehearsal-check.mjs` reads its
   credentials from the environment only and refuses them as arguments. For
   the rehearsal, sign in as the compose file's synthetic admin alias with the
   run's generated admin password. Set them in the same PowerShell session from the run's generated values, never by
   typing them into the command. Writing profiles refuse any host that does
   not say rehearsal and any host in `SQAG_REHEARSAL_LIVE_HOSTS`.

   ```powershell
   $env:SQAG_REHEARSAL_LOGIN_EMAIL = "rehearsal-admin@example.com"
   $env:SQAG_REHEARSAL_LOGIN_PASSWORD = <the run's generated admin password>
   $env:SQAG_REHEARSAL_LIVE_HOSTS = "<live host>"
   $rehearsal = "https://quote-rehearsal.<server-ip>.sslip.io"
   $out = (Resolve-Path "_tmp\deploy-$short-out").Path
   $ledger = "$out\ai-ledger.json"
   $guard = "$out\db-url-set.json"
   node scripts\rehearsal-check.mjs --profile seed --base-url $rehearsal --result "$out\seed.json" --ai-ok --ai-ledger $ledger --db-guard $guard
   ```

   It saves the synthetic pricing reference (waiting up to 120 seconds for
   the save) and a synthetic company profile, makes a quote to XLSX and PDF
   and a saved draft, and records their ids and file hashes in `seed.json`.
   A rerun reuses the saved company profile. Saving the pricing reference
   makes one small AI call when the app has an AI key; the ledger counts it
   as US$0.10 because the app does not report its cost. A damaged pricing reference has no app route, so its fail-closed
   message stays covered by the unit tests only. Each later profile writes its
   own result file; a failed step holds promotion.

5. **Migrate the rehearsal database** if the candidate has pending migrations:
   pre-apply check, one apply, post-apply check, all on the branch and each
   through `scripts/rehearsal_database_url.py run-migrator`. Hold the
   branch's migrator, runtime and maintenance URLs in this session only; each
   step guards every one it holds (post-apply needs all three) and runs
   nothing if one is not on the guarded branch's endpoint. The post-apply
   check fails while the branch lacks the five database rights of step 3:

   ```powershell
   foreach ($step in "pre-apply", "apply", "post-apply") {
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names NEONDB_SWOOSHZ_API_KEY -- python scripts\rehearsal_database_url.py run-migrator --guard-result "$out\db-guard.json" --step $step --result "$out\migrator-$step.json"
     if ($LASTEXITCODE -ne 0) { break }
   }
   ```

   Then run the reopen profile on the current image to prove it still serves
   the seed on the new schema:
   `node scripts\rehearsal-check.mjs --profile reopen --base-url $rehearsal --seed-file "$out\seed.json" --result "$out\reopen-migrated.json" --db-guard $guard`.

6. **Upgrade.** Set `REHEARSAL_IMAGE_ID` to the candidate image id, redeploy
   and run
   `node scripts\rehearsal-check.mjs --profile verify --base-url $rehearsal --seed-file "$out\seed.json" --result "$out\verify.json" --asset-out "$out\rehearsal-app.js" --ai-ok --ai-ledger $ledger --db-guard $guard`.
   It signs in, reopens every seed item and checks their files are unchanged,
   makes a new quote to XLSX and PDF, validates both, checks the PDF uses only
   the release fonts (Carlito and Liberation Sans), runs AI image analysis on
   the repository's drawn booth (`scripts/lib/live-run-booth.svg`) and captures
   the served `app.js`. It refuses to start the analysis if the run could pass
   the cap, and an analysis whose cost the app does not report stops every
   later paid call. `--no-ai` (without the AI flags) skips the paid call on a
   rerun.

   When the AI analysis itself fails, its `ai_answer` in `verify.json` says why,
   and `error_reference` finds the matching server log entry:

   | `ai_answer` | What it means |
   |---|---|
   | `nothing_to_quote` | The AI answered that the picture shows nothing to quote. |
   | `not_usable` | The AI call failed, its answer could not be used, or the app failed while working on it. |
   | `not_an_ai_answer` | The app refused the job for another reason, or no result came in time. |

   The step never pays for a second try by itself. Read the log entry first,
   then run it once more only if the owner's recorded paid-AI OK still covers
   it. A second failure, of any kind, holds promotion.

   **The 3D helper on the candidate.** Send the six made-up models through the
   app, one after the other. It takes some minutes and no AI:

   ```powershell
   ssh.exe swooshz-vps "cd $helperFolder/models && for model in booth.blend booth.fbx booth.obj booth.3ds booth.glb booth_heavy.blend; do docker exec -i <rehearsal app container> bash -lc python\ /app/scripts/check_blender_helper.py\ `$model < `$model; done" | Tee-Object "$out\helper-models.jsonl"
   ```

   Six lines, each with `"result": "read"`, 4 pictures and the booth's size:
   6 x 3 x 2.55 m with 9 parts, but 6 x 3 x 2.5 m with 8 parts for `booth.3ds`.
   Any other line holds promotion.

   Then one of them the way staff send it. Fetch the made-up `.blend` once, and
   run the check that adds it to a new quote and has it analysed. It is one paid
   analysis:

   ```powershell
   scp.exe -o BatchMode=yes "swooshz-vps:$helperFolder/models/booth.blend" "$out\booth.blend"
   node scripts\rehearsal-check.mjs --profile design-file --design-file "$out\booth.blend" --base-url $rehearsal --result "$out\design-file.json" --ai-ok --ai-ledger $ledger --db-guard $guard
   ```

   It waits for a slow 3D file as long as the app itself does (33 minutes, on top
   of the 4 minutes a picture gets). It must pass. Exit code 3 with
   `"result":"not_tested"` means that the page takes no 3D files: that is right
   only for a release whose page does not take them yet, and is recorded as not
   tested, never as passed.

7. **Rollback drill.** Set `REHEARSAL_IMAGE_ID` back to the current image,
   redeploy and run the reopen profile with `--db-guard $guard` (result
   `reopen-rollback.json`). Then
   switch forward to the candidate again and run it once more (result
   `reopen-forward.json`). Any failed check holds promotion.

   **The 3D helper in the drill.** Leave the helper, its network and the two
   settings as they are when you go back: that is how a rollback leaves them on
   live, and the current image must start beside them.
   - After each of the two deploys, run `check` and the address line again
     (step 3). The app must have the same address each time.
   - **Helper off**, on the candidate. Stop it, then send `booth.blend` alone as in
     step 6. The line must say `"result": "refused"` and "The 3D converter could
     not convert this file right now":

     ```powershell
     ssh.exe swooshz-vps "bash $helperFolder/scripts/blender_helper_host.sh stop --instance rehearsal"
     ```

     When the page takes 3D files, also start an analysis there with a picture,
     with a PDF and with a `.glb` beside a picture: all three must work without
     the helper. They are paid, so count them in step 1.
   - **Helper on again**, with the key it has. Then `check`, and `booth.blend`
     once more, which must be read:

     ```powershell
     ssh.exe swooshz-vps "bash $helperFolder/scripts/blender_helper_host.sh start --instance rehearsal --image $helperImage --keep-key"
     ```

   - **Coolify's proxy**, before live gets its first helper and again after an
     update of Coolify. It needs the owner's OK and a quiet hour: every site on
     the server, live too, stops answering for some seconds. In Coolify open the
     server, then **Proxy**, and restart it. Then open live and the other sites:
     they must answer. This list must not name a `sqag-blender-helper-` network:

     ```powershell
     ssh.exe swooshz-vps 'docker inspect --format ''{{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}'' coolify-proxy'
     ```

     If the proxy does not start, or the list names one, go at once to
     [No site on the server answers](#no-site-on-the-server-answers).

   **Then the feature run on this test app, before a copy of live exists:**
   `scripts/live-feature-run.mjs` in full, with both sign-ins, as 8.2 runs it on
   the copy and with an OK of its own for this host. This app has a staff sign-in
   from the start (`rehearsal-staff@example.com` and the run's generated staff
   password). A fault of the script or the app is mended and the run repeated
   here. The hand lines that need nothing of live's data can start here too. Make
   the copy only once this run has passed, so that it lives hours, not days.

8. **Promote after the owner approves the tested image id.** Six parts, in
   order. Live changes only after the owner's UAT pass: in 8.3 (the switch),
   8.5 (a rollback) and 8.6 (the feature run's own items, or a rollback).

   **8.1 Pass A: the candidate on a copy of live data**, before anything on
   live changes. Every write goes to the copy. Only what needs live's data is done
   there: Pass A, the database updates, old quotes and their files, quotes of other
   staff, the signed-out pages, the lines marked "On the copy only" and one full
   made-up quote for each sign-in, which the feature run makes (8.2).
   - Create the Neon branch `rehearsal-copy-<short>` of live's default branch
     with data, as the map's `neon-data-branch` says, and record the time.
     Before anything writes to it, run the production-branch guard (step 3)
     on its URL, with the branch's plain endpoint host as in step 3, and the
     result `"$out\db-guard-copy.json"`. Require exit 0 and the branch name
     `rehearsal-copy-<short>`. Run the guard again if the URL changes.
   - As in step 3, with `--guard-result "$out\db-guard-copy.json"` and
     result files named `copy-migrator-<step>.json`: run `run-migrator --step
     check` on the migrator URL you hold, reset the roles' passwords on the
     result's `branch_id` only, then apply the candidate's pending migrations
     with `run-migrator` as in step 5.
   - **Count the past quotes the Confirm bug may have under-quoted**,
     only for the live fix that makes Confirm wait for every line. Run it now: after the
     copy passed its guard and before any check writes to the copy, so it
     counts only what live held. Run this one command from a checkout of
     `main`, even when the rest of the release runs from the candidate's own
     checkout: a candidate cut before this script has neither the script nor
     this step. `--app-js` is the candidate's app.js that step 6 captured, so
     the candidate's rule is still the one used. `$out` must be the full path
     set in step 3, or the `main` checkout looks for the files in its own
     folder, finds none and stops with exit 2:

     ```powershell
     $out = (Resolve-Path "_tmp\deploy-$short-out").Path   # from the release's own folder, before moving
     Push-Location <a checkout of main>
     $env:SQAG_COUNT_DATABASE_URL = <the copy branch's runtime URL>
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names NEONDB_SWOOSHZ_API_KEY -- python scripts\count_undecided_confirmed_quotes.py --guard-result "$out\db-guard-copy.json" --database-url-env SQAG_COUNT_DATABASE_URL --app-js "$out\rehearsal-app.js" --out "$out\past-quotes-count.json"
     Remove-Item Env:SQAG_COUNT_DATABASE_URL
     Pop-Location
     ```

     It runs the guard again on that URL, reads in a read-only session and
     writes quote ids and counts only: quotes that may be under-quoted
     (confirmed, or not confirmed now), quotes with an Excel or PDF whose
     Output is gone so it cannot tell, quotes whose basis is only text with an
     undecided line or with lines under headings the app does not show
     (their number of lines also counts every line under such a heading,
     decided or not), quotes it is unsure about, and records with no saved
     quote. Exit 0 means every saved quote was read, not that every
     under-quoted quote was found. It cannot find a quote whose undecided
     lines were all decided or taken off later, a quote deleted since, or a
     quote whose Output was cleared and that has no Excel or PDF on record.
     Exit 3 means some quotes could not be read: they are listed and in no
     group, so look at each before relying on the numbers. Any other exit
     holds the release. Save the file as evidence, and before the deploy
     question show the owner the numbers together with the limits the command
     prints.
   - On the branch, read the one `workspace_id` in
     `public.sqag_quote_sessions` (an opaque id; read nothing else).
   - This run's copy password is made on the copy app and stays there. When
     the agent sets the copy service's values below, its script makes the
     password (the map's generated rule) and writes it straight to
     `SQAG_INTERNAL_ADMIN_LOGIN_PASSWORD` of `quote-rehearsal-copy` in Coolify,
     without printing it. It is the copy's sign-in for the checks and for the
     UAT in 8.2, never the owner's live password. No agent sees it, and it is
     never written in a chat or a file: a check's script reads it from Coolify
     into the one command that needs it, and the owner reads it in Coolify
     (8.2). Not `toolkit env`: that takes a value from the owner only.
   - **Stop the first test app's 3D helper** (`stop --instance rehearsal`, as in
     step 7). The server has room for one test helper at a time (owner,
     INT-SQAG-202611270010). `quote-rehearsal` then refuses 3D files, which is
     right.
   - In Coolify, create the service `quote-rehearsal-copy` from
     `deploy/rehearsal/compose-live-copy.yaml` with the host
     `quote-rehearsal-copy.<server-ip>.sslip.io`. Set its values as for
     `quote-rehearsal` in step 3, with `REHEARSAL_IMAGE_ID` the candidate,
     this run's copy password as the admin password and the
     map's `live_copy` run values: the workspace id, the owner's own sign-in
     email (twice) and `[]` for the identity bindings, or the one row the
     owner supplies. Give it the test staff sign-in now, before the first
     deploy, so that no check waits for it: a made-up email after the owner's in
     the allowed emails (never in the admin ones), and a generated staff
     password. Set its `SQAG_DATABASE_URL` only with `set-service` as in
     step 3, from the copy branch's runtime URL, with
     `--guard-result "$out\db-guard-copy.json"`, the copy service's uuid and
     `--result "$out\db-url-set-copy.json"`. Before the first deploy, start its
     3D helper as in step 3, with `--app rehearsal-copy`, the copy service's uuid
     and `--result "$out\helper-key-copy.json"`. Derive the proxy subnet as in
     step 3 (the first deploy restarts in a loop until it is set), read the
     proxy's label too, and wait for health. Then run `check` and the address line
     for `rehearsal-copy`.
   - Then six parts, in this order: list the copy ids, plan the copy, copy,
     list the candidates, the owner approves the manifest, walk (Pass A).
     Opening a quote loads its uploaded files, and on the fresh copy those
     are only in live's bucket until the copy runs, so the candidates come
     after the copy.
   - **Use `main`'s scripts for all of it.** Run every `rehearsal-check.mjs`
     command of 8.1, 8.2 and 8.4 from one checkout of `main`, with the full-path
     `$out` and this release's approved `live-cases.json`, whatever the release
     was cut from. A release cut from live's commit brings older scripts that do
     not know `--live-quotes`: there Pass A stops at once. Keep that checkout as
     it is until 8.5 is done, for Pass B needs the very scripts of Pass A.
   - **List the copy ids.** On a host that says rehearsal the walk signs in
     with the rehearsal names, so live's password never reaches the copy:

     ```powershell
     $copy = "https://quote-rehearsal-copy.<server-ip>.sslip.io"
     $copyGuard = "$out\db-url-set-copy.json"
     $env:SQAG_REHEARSAL_LOGIN_EMAIL = "<the owner's own sign-in email>"
     $env:SQAG_REHEARSAL_LOGIN_PASSWORD = <SQAG_INTERNAL_ADMIN_LOGIN_PASSWORD of quote-rehearsal-copy, read from Coolify by the script that starts this command, never shown>
     node scripts\rehearsal-check.mjs --profile live-readonly --base-url $copy --manifest deploy\rehearsal\live-cases.json --targets-out "$out\walk-targets.json" --targets-only --result "$out\copy-ids.json" --db-guard $copyGuard
     ```

     From the quote list alone, before it opens any quote, it writes
     `walk-targets.json`: the `quote_ids` of the manifest quotes and every
     other quote the login owns, newest first, at most 50 (the step `copy ids
     file` counts any owned quotes past that). Then it opens the listed
     quotes for their candidate reasons, which fails on this first run
     (`Quote readback returned HTTP 503`: the files are not copied yet). The
     result says so and the ids file stays: that is this part's expected
     outcome. A failure of any other kind, or in a step before `targets file`,
     holds the run.
     This first list also says which quotes came from live, so make it before
     anything writes to the copy and keep it: Pass A walks no other quote. A
     listing that finds quotes made since stops and leaves the file as it is.
   - **Plan the copy, then copy** those quotes' files from live's bucket into
     the rehearsal bucket. The copy branch's URL is a per-run value set in
     this session only; the bucket tokens come from the credential store.
     The script runs the production-branch guard on that URL before any
     call, reads live with the read-only token, writes only to
     `sqag-rehearsal` and reports counts only. It copies what the walk reads
     for each listed quote: its uploaded files, its published quote files and
     the layout of the company profile it names (`rows_by_owner_type` counts
     each kind); pricing reference files are not needed. With 3D files in it the
     copy can be large, at most about 7.8 GiB or some 25 minutes at 100 Mbit/s,
     so read the size in the plan before the second command:

     ```powershell
     $env:SQAG_LIVE_COPY_DATABASE_URL = <the copy branch's runtime URL>
     $r2 = "NEONDB_SWOOSHZ_API_KEY,SWOOSHZ_SQAG_LIVE_R2_READONLY_ENDPOINT_URL,SWOOSHZ_SQAG_LIVE_R2_READONLY_ACCESS_KEY_ID,SWOOSHZ_SQAG_LIVE_R2_READONLY_SECRET_ACCESS_KEY,SWOOSHZ_SQAG_REHEARSAL_R2_ENDPOINT_URL,SWOOSHZ_SQAG_REHEARSAL_R2_ACCESS_KEY_ID,SWOOSHZ_SQAG_REHEARSAL_R2_SECRET_ACCESS_KEY"
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names $r2 -- python scripts\copy_live_objects_to_rehearsal.py --targets "$out\walk-targets.json" --source-bucket <live bucket> --expect-dest-bucket sqag-rehearsal --mode plan --confirm-live-read --report "$out\copy-plan.json"
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names $r2 -- python scripts\copy_live_objects_to_rehearsal.py --targets "$out\walk-targets.json" --source-bucket <live bucket> --expect-dest-bucket sqag-rehearsal --mode copy --confirm-live-read --report "$out\copy.json"
     Remove-Item Env:SQAG_LIVE_COPY_DATABASE_URL
     ```

   - **List the candidates.** Run the same listing command again, with the
     result `"$out\copy-targets.json"`. It must pass. It writes the same
     `quote_ids` and now the `candidates` list (reason codes, section and
     line counts of at most 30 listed quotes), which is what the owner picks
     manifest cases from. `walk-targets.json` holds quote ids and counts only.
   - **The owner approves the manifest**: the cases they pick from the
     candidates go into `deploy/rehearsal/live-cases.json` with its
     `approval` (prerequisite 9). Every manifest quote must be in
     `walk-targets.json`'s `quote_ids`, so its files were copied; if one is
     not, list the copy ids again and copy again before the walk.
   - **Walk the copy (Pass A)** before anything writes to it, then run the
     writing checks on it under the same ledger. Nothing else may start on the
     copy until Pass A has passed: a picked quote that a check or a person
     saves first can no longer be compared with live (8.4). If Pass A itself is
     wrong and has to be mended, keep its result file and leave the picked
     quotes alone until it has run again: the first passing `pass-a.json` is
     the one Pass B needs. When one of the walked quotes was saved before any
     Pass A passed, this copy can give none: make a new copy.
     When Pass B (8.4) refuses Pass A's result as made by other scripts, run
     Pass B from the checkout that made it.
     `--live-quotes` is the first list. Without it, with the list of another
     copy or with one that lacks a picked quote, Pass A does not start:

     ```powershell
     node scripts\rehearsal-check.mjs --profile live-readonly --base-url $copy --manifest deploy\rehearsal\live-cases.json --targets-out "$out\pass-a-targets.json" --download-files --live-quotes "$out\walk-targets.json" --click-budget --result "$out\pass-a.json" --asset-out "$out\copy-app.js" --db-guard $copyGuard
     node scripts\rehearsal-check.mjs --profile seed --base-url $copy --result "$out\copy-seed.json" --ai-ok --ai-ledger $ledger --db-guard $copyGuard
     node scripts\rehearsal-check.mjs --profile verify --base-url $copy --seed-file "$out\copy-seed.json" --result "$out\copy-verify.json" --ai-ok --ai-ledger $ledger --db-guard $copyGuard
     ```

     The walk reopens every manifest quote and the newest quotes the login
     owns that came from live. The step `walk targets` counts the others as
     `not_from_live`: live never had them, so Pass B must not look for them.
     Its last line and result name in `saved_on_copy` each walked quote that was
     saved on the copy after the first list. Pass B refuses a result with one.
     It downloads each quote's current XLSX and PDF and checks them
     against their recorded hashes; a quote with no current PDF (Excel-only,
     the default) is recorded, not failed. It checks that every block has its
     own tick and X, the booth box is filled and every line has a quantity
     box, and fails if anything tried to write. `--click-budget` then runs
     the Quote Basis click probe (the CI click-budget job's) on the two
     largest manifest quotes the login can edit, in a separate browser that
     answers every save itself and counts it, so nothing reaches the copy. A
     quote made by another staff member opens view only for the login: the
     walk reads and downloads it, records `view_only` in its step and does not
     probe it (step "click budget leaves view-only quotes"). The copy runs with
     its own generated `SESSION_SECRET`, so the browser recovery scope saved
     in every quote's Customer checkpoint differs there. Quote Basis opens;
     Quote Company and Output wait ("Click Next in Customer..."), as they would
     for a user of the copy. The probe records that in the step's
     `customer_step`: which checkpoint fields differed (names only;
     `copy_only` is true when only `recoveryScope` did). It fails with those
     facts when Quote Basis is locked, or when a saved checkpoint differs in
     another field too. Such a lock would show on
     live too, so that failure goes to the controller as a hold. Its exact counts
     (browser storage writes, IndexedDB puts, renders, rebuilt rows, bytes
     copied, saves per burst) fail the walk; its timings are recorded only,
     because the laptop's speed varies. The byte budgets come from the sizes
     the step records: a click may serialise the quote's browser copy once
     (on a reopened quote that copy also holds the restore key, so it is
     about twice the draft) and a save the draft six times and the copy once,
     so a second copy fails. Those sizes have limits of their own: the draft at
     most the step's `draft_limit`, 1.75 times the quote as the server holds it
     (`saved_quote_bytes`), the copy and the restore key that draft once each,
     the workspace view 4 KiB. A quote save must be sent within 1.5 s of the last click; only its
     answer may be later. A click on a line already in that state is
     recorded in `clicks_with_nothing_to_change`; one that changes nothing
     although a line was not in that state fails. A failure that names the
     number of writes, renders, rows or bytes is real on any computer, but for
     these two, which a healthy release can give:
     - **A busy computer.** The five clicks of a `burst` came too far apart, so
       the page saved twice in place of once. That one burst then gives one or
       more of these four messages, and no other: "wrote the quote to browser
       storage more than once per click that changed it", "serialised too much
       data", "saved the quote more than once" and "sent a quote save after
       the 1500 ms click window". The last one can also come on its own. Run
       Pass A once more with nothing else running, and hold if it comes back.
     - **A redrawn list.** "rebuilt unchanged basis rows" with `kept_rows` 0,
       and no other message, on a quote with duplicate lines: the click made
       the note about them ("Possible duplicate: ...") come or go, and the
       page then draws the whole list again. This is no fault and holds
       nothing: write down the quote's id and count that check as passed. On a
       quote without duplicate lines it is real.

     Both quotes are probed even
     when the first fails, and a failed step keeps all its facts in its
     `detail` (sizes, budgets, lock, samples, every failure in `failures`);
     its `error` is cut.
     Two failures of the click check are the check's own, not the app's:
     - **A redrawn list**, as above, and no other message on any quote.
     - **An app too old for the check:** the step has no `samples` and an error
       such as "is not a function" or "is not defined", so it measured nothing.
       Another sign, only for an app built before 2 January 2027 (commit
       `2527681`), when a click stopped checking every row's price and the check
       stopped allowing for it: "serialised too much data" and no other message, on
       a quote with priced Output rows.
       Measure those clicks with the candidate's own scripts: Pass A with
       `--click-budget` from the candidate's checkout, without `--live-quotes`,
       which its scripts do not know, its result in a file of its own. That click
       check must pass.

     The result still says `fail`, which Pass B refuses. So when every failed step
     is one of these two, keep that result under another name and run the same
     walk again at once without `--click-budget`, before anything is saved on the
     copy: this result is the `pass-a.json` for Pass B. Every other failed click step counts against the
     app, one that ran out of time or found another lock too, and the walk is never
     run without the check to get past it. A failed click check alone needs no new
     copy: as long as none of the walked quotes was saved in between, the next
     Pass A on this copy, a mended candidate's too, is good for Pass B.
     Pass A passes only if all three checks pass, `pass-a-targets.json` lists the
     same ids as `walk-targets.json`, in any order (the first walk only), and
     `copy-app.js` has the same hash as `rehearsal-app.js`. Any failure holds
     promotion. Keep the copy up for 8.2.

   **8.2 UAT on the copy, before live: the agent first, then the owner.**
   The copy stays up on the candidate with the copy of live data and files.
   It holds real customer data on a public host behind the app's sign-in, so
   it stays up for at most 24 hours from the hand-off unless the owner
   extends it. AI calls made during UAT use live's key and cost the same as
   on live. Changes made during UAT stay on the copy and are deleted with it.
   - **Agent UAT.** The agent signs in to the copy in a browser as the owner
     would (the owner's email and the copy's password, which the script that
     signs the browser in reads from Coolify and never shows)
     and goes through every line of the [release UAT checklist](internal-uat.md)
     on the copy, plus this release's own UAT steps. A line that needs nothing of
     live's data counts here too when it was recorded on the first test app (step
     7), on this same candidate image. `scripts/live-feature-run.mjs`
     runs the lines it has steps for, exactly as 8.6 does on live, as the
     first thing after 8.1: what it reads as `PART` or `NOT RUN` is the list for
     the hand work, which starts after it. It needs an
     OK of its own for the copy's host and the copy's `--db-guard` record, takes
     step 6's made-up 3D file with `--design-file "$out\booth.blend"`, and
     signs in with `SQAG_REHEARSAL_LOGIN_EMAIL`, `SQAG_REHEARSAL_LOGIN_PASSWORD`
     and, for staff, `SQAG_REHEARSAL_STAFF_LOGIN_EMAIL` and
     `SQAG_REHEARSAL_STAFF_LOGIN_PASSWORD`. The agent does the rest by hand,
     here on the copy and never on live (8.6). It records each line with one
     of the checklist's results before the owner is asked, and leaves none
     at `PART`. A failure goes back to the
     builder and blocks the release when no open task's plan covers it and
     it is new in this release or breaks a safety or pricing rule (the
     checklist's Results section names those rules and their lines). A
     safety or pricing failure that a plan covers never passes as known and
     planned: it goes on the owner's list with its task and slice, and only
     the owner may defer it. Any other failure a plan covers is known and
     planned and stays off the owner's list; any other failure goes to its
     area's open task. The owner's UAT list is the checklist's human-eye
     lines (the wording of this release's What's New entry is one, SI-09),
     the lines and release steps the agent could not run, and each
     failure that does not block, with a fix-before-live-or-later decision
     for each. Expect every quote of your own saved on live, with its Customer
     step saved, to reopen on the copy with Quote Company and Output locked until
     Next in Customer is pressed: the copy's `SESSION_SECRET` differs from live's (see the Pass A walk above). A quote made by another
     staff member opens view only instead, with no lock: every step with
     content opens, its files download, and nothing can be changed or
     saved. Only that lock is expected,
     the one Pass A records as `copy_only` in the `customer_step` of each walked
     quote; a quote locked there without `copy_only`, a quote Pass A failed
     with any other lock, or a lock that stays after Next in Customer, is a
     failure.
   - **Measure the 3D helper on the copy**, before the hand-off, and write each
     number down. Send one file at a time, and none while live's own helper works
     on one (part 2 of the 3D helper in 8.3 shows how to look).
     1. **Live beside it.** Send step 6's six models through the copy app. In a
        second window ask live every 3 seconds, first with nothing running, then
        while one converts, and open the other sites too:

        ```powershell
        1..100 | ForEach-Object { curl.exe -s -o NUL -w "%{http_code} %{time_total}`n" "https://<live host>/api/health"; Start-Sleep 3 }
        ssh.exe swooshz-vps "free -m"
        ```

        If live answers with an error or clearly slower, or `available` falls under
        1000, stop the helper and hold: the owner decides.
     2. **Time and memory of each model:** `seconds` and
        `helper_blender_peak_bytes` in the six lines. The helper refuses a file
        after 600 seconds. If one comes near that, tell the owner.
     3. **The whole container, not Blender's number alone.** The 4 GB cap of the
        helper and the 2 GB cap of the app count everything in the container.
        Read both after the largest file:

        ```powershell
        ssh.exe swooshz-vps 'for c in <helper container> <copy app container>; do id=$(docker inspect --format {{.Id}} $c); d=$(dirname $(find /sys/fs/cgroup -path \*$id\* -name memory.peak | head -n 1)); echo $c $(cat $d/memory.peak); grep oom_kill $d/memory.events; done'
        ```

        `oom_kill` must be 0 for both, else hold: it goes back to the builder. The
        number beside the name is the highest use in bytes since the container
        started. It also counts file pages the system can drop, so near the cap is
        a warning, not a failure: tell the owner.
     4. **The largest file through the real address.** Staff may add 128 MiB, which
        travels as about 179 MB of text. Coolify's proxy waits 60 seconds for a
        whole request, so a line that sends slower than about 24 Mbit/s is cut off.
        Add `booth_heavy.blend` to a quote on the copy, save, reload and reopen it.
        Write down the seconds of the upload and the speed of the line. If it is cut
        off, tell the owner, who chooses between a longer wait in the proxy (it
        counts for every site on that server) and telling staff. 128 MiB is the
        owner's decision and is never lowered without them.
     5. **Cloudflare before live?** The test hosts are not behind it, so number 4
        cannot show this. The command prints a line when live is behind it. Its
        smaller plans refuse a request over 100 MB: tell the owner before 8.3.

        ```powershell
        curl.exe -sI "https://<live host>/api/health" | Select-String "cf-ray"
        ```

     6. **Helper off** (checklist line ER-13). The check does the staff side and
        says when it is your turn:

        ```powershell
        node scripts\rehearsal-check.mjs --profile design-file --helper-off --design-file "$out\booth.blend" --base-url $copy --result "$out\copy-helper-off.json" --ai-ok --ai-ledger $ledger --db-guard $copyGuard
        ```

        When it asks, stop the copy's helper (`stop --instance rehearsal-copy`, as
        in step 7) and press Enter, or make the file it names. It then adds a
        `.blend` to a new quote. Staff must read "The 3D converter could not
        convert this file right now. Try again later, or send the design package or
        a .glb export.", and that analysis must cost nothing. A picture must be
        analysed all the same. When it asks again, start the helper with
        `--keep-key`, wait until its `check` passes, and press Enter: a `.blend` is
        then analysed. Two paid analyses. The app keeps what it read of a file for
        two hours, so the very same file would be analysed without the helper: the
        check sends another file each time. By hand, use a file this copy has not
        had yet.

        If the check ends before that last analysis passed, it says
        `helper_left_off`: start the helper again yourself.

     Numbers 4 and 6 need the page. While it takes no 3D file (checklist line
     RU-09), record them `NOT RUN` with that reason.
   - **Hand-off message**, from the acting thread to the owner:

     > The test app is ready for your UAT: https://quote-rehearsal-copy.<server-ip>.sslip.io.
     > Sign in with your own email and this copy's own password (not your live
     > password). To see it, open Coolify, then the project and environment live
     > is in, then the service quote-rehearsal-copy, then Environment Variables,
     > and press the eye beside SQAG_INTERNAL_ADMIN_LOGIN_PASSWORD. Only look,
     > change nothing there, and check the service's name first: live and the
     > first test app are on the same page. It runs candidate <short> on a copy of live data taken at
     > <recorded time>; what you change there stays on the copy. On this copy
     > only, a quote of yours that you reopen keeps Quote Basis locked until
     > you press Next in Customer; live does not do this. A quote another
     > staff member made opens view only, on the copy and on live. The agent's
     > UAT passed: <evidence link>. Please check only these: <the gaps list>.
     > Please approve the wording of this release's What's New note, or say
     > what to change: <the entry's rows and notes, by place>.
     > Please decide fix before live or later for each of these failures:
     > <each non-blocking failure, with its task and slice where planned>. It
     > stays up until <hand-off time + 24 hours> unless you extend it.
     >
     > "UAT pass <short>" approves all of this, for this release only:
     > 1. Put the candidate on live.
     > 2. The agent then runs the same checklist on live, signed in with your
     >    saved live sign-in, on made-up items named "TEST - live check <tag>".
     > 3. It changes and deletes on live only what that run itself made.
     > 4. That run spends at most US$<cap> on AI, any repeat of it included.
     > 5. It puts live back to the version before if the live check, that run
     >    or your own test on live fails. These known failures do not count:
     >    <each, with its task>. One exception: if the live check fails only
     >    because a quote it checked on the copy is gone from live, or because
     >    it had nothing to compare, live stays when staff say they deleted that
     >    quote, or when the agent finds the quotes in order by hand. If not, it
     >    goes back.
     > 6. The live run signs in as two people: your saved admin sign-in and the
     >    test staff sign-in.
     >
     > Reply "UAT pass <short>", or tell me what failed or which of the six
     > you do not approve.

   - **UAT pass line.** Live waits for the owner's typed `UAT pass <short>`
     in the acting thread. Nothing else counts as the pass. Record it on the
     release's task. It is never a standing OK: each release asks again. If
     the owner leaves out any of the six, do not switch until that is settled.
   - **The run's OK.** Once the owner has typed the pass, the same comment that
     records it also carries one fixed line, alone on its line with an empty
     line above it, which the feature run reads back from GitHub before it opens
     a browser:

     `LIVE-RUN-OK v1 release=<full commit> host=<host> roles=admin+staff ai_cap_usd=<cap> high_quality=<yes or no> expires=<time like 2026-12-31T23:59:59Z>`

     Write the same facts in an OK file outside the repository:
     `{"schema": "sqag-live-run-ok/v1", "record": "<comment id>",
     "release_commit": "<full commit>", "host": "<host>", "roles": "admin+staff",
     "ai_cap_usd": <cap>, "high_quality": false, "expires_at": "<time>"}`. The
     run does not start unless both say the same. For a test app the comment
     says the word `server-ip` where its host has the server's address
     (`quote-rehearsal-copy.server-ip.sslip.io`); only the file, which stays on
     this computer, has the real host. The rule is the same for every host: a
     part with a digit in it is written `server-ip`, and so are eight hex letters,
     whole or in pairs, and a line that shows one is refused, however the address is written. Any
     address in the file would fit that word,
     so compare the file's host with the app's address in Coolify before the run.
     The comment holds the line
     once, and it ends within 24 hours of that comment. No script writes either
     one. The copy of live and live are two hosts, so each needs
     its own comment and file; the one for the copy is recorded before the agent
     UAT, under the owner's OK for paid AI (prerequisite 10).
     The cap is for the OK, not for each run: every run and clean-up under one
     comment uses the same AI ledger, kept in `_logs/live-run/ai-ledgers/` of
     this computer's main checkout, so use one computer for one OK. Once the cap
     is used, or a cost was not reported, paid steps are `NOT RUN` until the
     owner gives a new OK.
   - **UAT fail.** The fix goes back to the builder. The next candidate
     replaces the image on the same copy: set its `REHEARSAL_IMAGE_ID`,
     redeploy and run 8.1's walk and checks again, then this step again.
     - When the fix changed the 3D helper (the `git diff` of step 2), build the
       helper and give the copy the new one with a new key (step 3) before that
       redeploy.
     - Give every file they write a new name (`pass-a-2.json`,
       `pass-a-targets-2.json`, `copy-app-2.js` and so on). As it stands, the
       command writes over the first `pass-a.json`, the one file Pass B needs.
     - The walk takes the same `walk-targets.json`. Do not list the copy ids or
       the candidates again, and do not copy files again, once something wrote to
       the copy. So it walks no quote that the checks, the feature run or the UAT
       made here. It proves that this candidate opens the quotes, and may name
       some in `saved_on_copy`. A picked quote deleted on the copy stops it: that
       needs a new copy.
     - The past-quotes count (8.1) stays the first one: run again, it also counts
       what was made here, and `walk-targets.json` cannot tell them apart, as it
       lacks the quotes of other staff.
     - **Straight after that walk, compare this candidate with the first Pass
       A**, on the copy, from the same checkout of `main` and in the same session
       (the rehearsal sign-in):

       ```powershell
       node scripts\rehearsal-check.mjs --profile live-readonly --base-url $copy --manifest deploy\rehearsal\live-cases.json --expect-files "$out\pass-a.json" --result "$out\candidate-2-compared.json" --db-guard $copyGuard
       ```

       Like Pass B it compares the recorded files, whether each is offered and
       whether the quote counts as generated, never how a quote looks. So a
       candidate that answers one of those differently stops here, as it would on
       live, where a healthy release would then go back. Do not go on to 8.3 with
       such a difference:
       - It is a mistake: back to the builder.
       - It is wanted: the first Pass A no longer fits. Give Pass B this
         candidate's own Pass A if its `saved_on_copy` is empty, else make a new
         copy (8.1).
       - A quote saved here reads `changed since`, one deleted here `no longer on
         live`, and that one, or nothing left to compare, fails the last step. That
         is no fault of the candidate: compare those quotes' `files` and
         `generated` in the two Pass A results by hand.
   - **Cap and cleanup.** Without a pass or an extension 24 hours after the
     hand-off, or when the owner abandons the candidate, live is not touched
     and step 9 runs.

   **8.3 Switch live**, after the owner's UAT pass.
   - Live migrations first, if any, in the runbook order and with their own
     approval.
   - Compare live's env names with the settings file without reading values.
     On the server, list the names only and drop the values before they leave
     the server, then check them with the image's names (from the build
     record) ignored:

     ```powershell
     ssh.exe swooshz-vps 'docker inspect --format ''{{range .Config.Env}}{{index (split . `=`) 0}}{{println}}{{end}}'' <live container>' | Set-Content -Encoding ascii "_tmp\deploy-$short-out\live-env-names.txt"
     python scripts\check_release_settings.py --env-names "_tmp\deploy-$short-out\live-env-names.txt" --ignore-names "_tmp\deploy-$short-out\image-env-names.txt"
     ```

     Fix a missing or unexpected name only with the owner's approval for that
     env change. The first deploy of the one-route Re change reports
     the three `OPENROUTER_BASIS_ANSWER_*` names as must-be-unset: removing
     them from live is an env change for the owner's own OK, and the deploy
     summary asks for it together with putting them back on a rollback
     (8.5). The first deploy of the change that ties the draft's pricing
     reference size stop to each draft model's input size reports
     `OPENROUTER_DRAFT_INPUT_TOKENS` and
     `OPENROUTER_DRAFT_HIGH_QUALITY_INPUT_TOKENS` as missing: each draft
     model's maximum input tokens, from the owner-approved values recorded in
     the settings file (the preflight `--require-complete` check fails until
     they are). Adding them to live is an env change for the owner's own OK,
     made before the switch: the candidate stops every AI feature at
     configuration without them. An earlier image ignores them, so a rollback
     can leave them set.
   - **The 3D helper of live**, when its helper is new or changed (step 2). Each
     part needs the owner's OK that names it: the helper with its network, the two
     settings, the lines in live's compose file. If live's helper is kept, do only
     the check of the lines in part 4, and the look right before the deploy below.
     1. Stop the copy's helper, now that the owner's test is done
        (`stop --instance rehearsal-copy`).
     2. Count what runs on live. A new key cuts off a file that is being converted,
        and the deploy ends every analysis. Wait until it says `0 running now`, or
        tell the person first:

        ```powershell
        Get-Content -Raw scripts\live_read_only_facts.py | ssh.exe swooshz-vps "docker exec -i <live container> bash -lc 'python - running'"
        ```

        - `not answered` is not a zero: find out why before going on.
        - An analysis has no longest time: each AI answer may take up to 30 minutes,
          and a 3D file up to 33 minutes before that.
        - `cut off by a deploy or restart`: an earlier deploy ended these. They do
          not run and never become 0, so do not wait for them.
        - A Re message is never counted, and the deploy ends it too. Ask staff
          whether somebody waits for one.
     3. Give live its helper. Go on only at exit 0:

        ```powershell
        node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names COOLIFY_SWOOSHZ_API_URL,COOLIFY_SWOOSHZ_API_TOKEN -- python scripts\set_blender_helper_key.py --app live --app-uuid <live app uuid> --image $helperImage --host-folder $helperFolder --result "$out\helper-key-live.json" --execute
        ```

        From here until the deploy has finished, a live that already took 3D files
        refuses them: "The 3D converter could not convert this file right now", in
        its log `helper_unauthorised`. So deploy soon. Pictures and PDFs work as
        before.
     4. When they are not there yet, put these lines into
        `deploy/internal/compose.yaml` on `deployment/internal`, in the same commit
        as the pin below. The service's `networks:` stands beside its `image:`:

        ```yaml
        services:
          quote-internal:
            networks:
              blender-helper:
                ipv4_address: "10.213.47.19"
        networks:
          blender-helper:
            external: true
            name: "sqag-blender-helper-live"
        ```

        Then check the file, also when the lines were there already. Push only at
        `"status": "ok"`. Coolify takes the old container away before it starts the
        new one, so a fault in these lines leaves live down:

        ```powershell
        python scripts\check_rehearsal_map.py --live-compose <deployment/internal checkout>\deploy\internal\compose.yaml
        ```

   - Commit the one-line image pin and its source comment on the
     `deployment/internal` branch, and push it.
   - Coolify holds live at one fixed commit and builds that one, whatever the
     branch says. In Coolify, app `quote-internal`, **Git Source**: when the
     commit there is a fixed one (not `HEAD`), set it to the full id of the
     commit just pushed, save, and read it back. Without this, Coolify builds
     the previous version again and the deployment still says finished.
   - Count what runs on live once more, whatever this release holds (the
     command in part 2 above): the deploy ends it.
   - **Right before the deploy, look at live's 3D helper**, a kept one too; skip
     this only when live has none. With a fault in one of these two live does not
     start and is down:
     - Its network is there and live's address is free. This must say
       `"result":"pass"`: then nobody is on the network but the helper and live.
       Anything else: do not deploy, look it up in
       [3D files are refused on live](#3d-files-are-refused-on-live).

       ```powershell
       ssh.exe swooshz-vps "bash $helperFolder/scripts/blender_helper_host.sh check --instance live --image $helperImage"
       ```

     - Both settings are there. In Coolify, live's **Environment Variables**, look
       for `SQAG_BLENDER_HELPER_URL` and `SQAG_BLENDER_HELPER_SIGNING_KEY`, at the
       names only. One of the two is missing: do part 3 again. The first time, the
       names check above still calls both missing: it reads the running container,
       which gets them with this deploy.
   - Deploy in Coolify. Record the UTC time the deployment finished as
     `$switchedAt` (for example `2026-11-21T03:00:00Z`). If it failed, open
     live. When it does not answer, go back at once (8.5): **Live is down because of
     the 3D helper's network lines** when the deployment's log says so, else **A
     rollback by hand**.
   - Ask live. These two must print the same id, and it must not be the
     previous version's (the second line with the previous commit). Until they
     do, live has not switched: read the commit in Coolify again, before 8.4.

     ```powershell
     curl.exe -sf "https://<live host>/static/app.js?asked=$(Get-Random)" -o "$out\live-app-new.js"; git hash-object --no-filters "$out\live-app-new.js"
     git rev-parse <candidate commit>:webapp/static/app.js
     ```

     If both versions have the same `app.js`, use another file of
     `webapp/static` that differs, or look at the image live runs.

   - **Look at live's 3D helper**, when live has one. This only looks; no file is
     sent:
     - `check` for `live` passes with `"app_connected":true`, and the address line
       shows the helper and live, nobody else.
     - The proxy's label on live's container (step 3) names live's own network,
       never the helper's.
     - The names check above, run again, no longer calls the two names missing.

     When the label names the helper's network, nobody reaches live: go back now
     (8.5), and take live's network lines out as well. When live does not answer for
     another reason, go back too. Any other fault leaves pictures and PDFs working:
     put it right as [3D files are refused on live](#3d-files-are-refused-on-live)
     says.

   **8.4 Pass B: the live read-only walk.** From the checkout of `main` that
   made Pass A (8.1), run the live read-only check with
   the same manifest and the first passing Pass A's result, `pass-a.json`, also
   when a later candidate was walked on the copy (8.2 has the one exception). It
   reads the live sign-in from
   `SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL` and
   `SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD` only, never the rehearsal
   names, and `toolkit env run` feeds them from the credential store to this
   one command. Clear the rehearsal values from the session first:

   ```powershell
   Remove-Item Env:SQAG_REHEARSAL_LOGIN_EMAIL, Env:SQAG_REHEARSAL_LOGIN_PASSWORD -ErrorAction SilentlyContinue
   node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL,SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD -- node scripts\rehearsal-check.mjs --profile live-readonly --base-url https://<live host> --manifest deploy\rehearsal\live-cases.json --expect-files "$out\pass-a.json" --result "$out\live-readonly.json" --asset-out "$out\live-app.js"
   ```

   It signs in, loads the quote list, walks the same quotes as Pass A and
   captures the served `app.js`. It makes no AI call and writes nothing to
   live, telemetry included: it downloads no file (a download writes a
   telemetry row) and builds no candidate list. Instead it compares each
   quote's recorded XLSX and PDF hashes and sizes on live with what Pass A
   downloaded and checked on the copy, unless the quote was saved again after
   the copy was taken. It does not start when a picked quote is missing from
   Pass A's result, when other scripts than these made that result (run both
   passes with the same scripts), or when a quote in it was saved on the copy
   first (give it the first passing one). A run that did not start checked
   nothing and writes no result: mend what it names and run it again, before 8.5.
   Its last line says how many picked quotes it compared (`compared`).
   `compared_by_record` names those of them with a file that the copy did not
   offer, for example because the quote was edited after its files were made: the
   hash and size in the app's record are the same on both sides. A file that the
   copy offered and live does not is a difference: saving or deleting a pricing
   reference or a company profile takes no file away. That proves the record, not each
   stored file. `not_compared` names each other picked quote, and each other
   quote of Pass A that is gone, with the reason:
   - `changed since`: staff saved it after the copy was taken. The check can pass
     with such a quote, so ask about each one as 8.5 says, before live is kept.
     If one is not in order, go back by hand (8.5): after a passing check the
     rollback command keeps the new version.
   - `no file on either side`: no file of it is recorded on the copy or on live.
   - `no longer on live`: the app answers that it has no such quote. It says the
     same for a quote staff deleted and for a stored one it cannot read.
   - `check not finished`: the walk stopped first.

   A file or a record that differs, or that is gone for another reason, stops the
   check. A run that misses a quote Pass A walked, picked or one of the newest,
   or that compared none, goes on to its end and then fails on its last step,
   `files compared with Pass A`: see 8.5. Every channel it opens is read-only: the browser and
   its own API requests send only reads and the sign-in form, refuse
   anything else before it is sent, and list both in the result. It never
   runs the click probe: a click on live would save. Then run
   `scripts/verify_release_identity.py` with the expected source commit and
   image id and `--served-asset "$out\live-app.js"`; its hash must equal the
   rehearsal's `rehearsal-app.js`.

   **8.5 Roll back unless Pass B fully passed.** Precondition, for 8.6 too: the
   owner's UAT pass covers the rollback (8.2, point 5). If it does not, run it
   without `--execute`: it only prints the plan, and the owner approves the
   rollback first. `--deploy-checkout` is a clean checkout of
   `deployment/internal`, still pinned to the candidate. That branch does not
   have this script, so run it from the checkout of `main` that ran Pass B:

   ```powershell
   node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names COOLIFY_SWOOSHZ_API_URL,COOLIFY_SWOOSHZ_API_TOKEN -- python scripts\live_rollback.py --pass-b-result "$out\live-readonly.json" --live-url https://<live host> --switched-at $switchedAt --candidate-image <candidate image id> --candidate-source <candidate commit> --previous-image <current image id from step 1> --previous-source <its source commit> --deploy-checkout <deployment/internal checkout> --live-app-uuid <live app uuid> --record "$out\rollback.json" --execute
   ```

   **Retired names on rollback:** when the previous image is from before the
   one-route Re change and the three `OPENROUTER_BASIS_ANSWER_*`
   names were removed in 8.3, put them back on live first, with `OPENROUTER_BASIS_ANSWER_MODEL` = `openai/gpt-5.4-nano`, `OPENROUTER_BASIS_ANSWER_REASONING_EFFORT` = `high` and `OPENROUTER_BASIS_ANSWER_PROVIDER_ONLY` = `["openai"]`
   (the owner's OK from the deploy summary), then run the rollback. Without
   them that image stops every AI call: draft, High Quality, Re and pricing.
   The candidate ignores them. Pass B and the rollback record make no AI
   call, so they would not show it. The same applies to a rollback by hand.

   It keeps the candidate only for a passing Pass B result that walked live's
   host (compared by hash), started after `$switchedAt`, downloaded nothing
   and compared the files with Pass A. Otherwise it goes back in this order: it
   pins the previous image and pushes the pin, moves the commit Coolify holds
   for live to that new commit and reads it back (Coolify builds the commit it
   holds, whatever the branch says; with none held it takes the branch's
   newest and nothing is moved), deploys, and then asks live. Its exits:
   - **0** keeps the candidate.
   - **10** means that live itself answers with the previous version: the page
     files under `/static/` that differ between the two versions are the previous
     version's. It does not show the image id or the settings. Run Pass B again
     on the previous image and record the release as failed. Its record is kept:
     the same command again is refused (2) and says what the file holds, and a
     later rollback needs a new `--record` file.
   - **2** refused: this run changed nothing, and it did not ask live, which
     may already run either version. When an earlier run left a record, go on
     from that one, and ask live (the last step of a rollback by hand, below).
     Else correct what it names and run it again, or go back by hand.
   - **1** stopped part way, or live did not show the previous version: live may
     still run the candidate.
     - Do not run it again. Go back by hand at once, from the record's `next`.
       Only when `next` says that the run changed nothing (Coolify did not
       answer at the start) may it be run again.
     - The record says what was done (`steps`), what may or may not have happened
       (`under_way`) and what was not done (`not_done`).
     - The same command again is refused (2) and gives the same next step. The
       script never writes over the record of a run that began, however it
       ended, nor over a file it cannot read as its own.
     - Once live has answered with the previous version, the run is settled. Keep
       its record with the release's evidence and give a later rollback a new
       `--record` file. That is safe: every run checks the checkout's pin before
       it changes anything, and asks live at its end.
     - When the two versions have the same page files, it always ends as 1,
       because live's answer cannot tell them apart (the plan without
       `--execute` says it beforehand): look at the image live runs.

   When `files compared with Pass A` is the only step
   of Pass B that failed, a person decides before the rollback is run:
   - `no longer on live`: the quote came from live, for Pass A walks no other.
     Ask staff who deleted it; a quote of an earlier feature run may have been
     cleaned up since (its id is in that run's `items.jsonl`). Somebody did: in
     order. Nobody did, or you cannot find out: the release lost it.
   - Nothing compared: look at each quote in `not_compared`. `changed since` is
     in order when staff say they saved it after the copy was taken; the
     recorded hashes and sizes are in both results, in the `files` of its
     `reopens read-only` step. `no file on either side` is in order when it is a
     draft: Pass A has `generated` false.

   All in order: record who said what and what was compared, and keep the
   candidate without the rollback command, which rolls back every failed result.
   Anything else: run it. A failed identity check also means going back, by
   hand as below.
   - **What staff see after a rollback** (seen on 25 Dec 2026 on the version
     before): a quote analysed on the newer version and not yet confirmed opens,
     but Duplicate says "Failed. Please try again." and makes no copy; confirm
     it first. Nothing is lost. A download that answers 404 just after the file
     was made works when it is pressed again.
   - **3D files after a rollback to a version that does not know them.** That
     version opens the quote, but leaves its 3D file out of an analysis without a
     word, and drops the file at the next save that changes the quote's files.
     List those quotes and tell staff not to change their files or analyse them
     until live is on the new version again. It prints ids only:

     ```powershell
     Get-Content -Raw scripts\live_read_only_facts.py | ssh.exe swooshz-vps "docker exec -i <live container> bash -lc 'python - 3d-quotes'"
     ```

   - **The 3D helper stays through a rollback:** its network, both settings and
     the network lines in live's compose file too. The version before starts beside
     them. The one exception is the point **Live is down because of the 3D
     helper's network lines** below.
     Only when this release changed a helper that live already had, the version
     before needs its own helper back: give live that image and folder with a new
     key (8.3, part 3), then run the rollback, whose deploy brings the key to the
     app.
   - **3D files off without a rollback**, with the owner's OK: in Coolify remove
     both settings from live together, never one, and redeploy. Staff then read
     that the 3D converter is not set up here. The network lines stay.
   - **Live is down because of the 3D helper's network lines.** The version before
     has the same lines and would stop at them too, so they go out with the pin.
     - How to know it: in Coolify the deployment failed, and its log has one of
       these: `Address already in use`, `no configured subnet contains IP address`,
       or `declared as external, but could not be found`. Or the proxy's label on
       live names the helper's network (8.3).
     - What to do: **A rollback by hand** below, from its first step. In its step 2
       also delete exactly these lines from `deploy/internal/compose.yaml`, in the
       same commit. The first three stand under `quote-internal:`, the last four at
       the end of the file. An address or a name typed wrong goes out just the same:

       ```yaml
           networks:
             blender-helper:
               ipv4_address: "10.213.47.19"
       networks:
         blender-helper:
           external: true
           name: "sqag-blender-helper-live"
       ```

     - `scripts/live_rollback.py` leaves these lines in, so do not use it here. If it
       ran already and stopped at its deployment, the pin is back: in step 2 only
       delete the lines, then go on with step 3.
     - Both settings and the helper stay. Until the lines are back with a later
       release (8.3, part 4), staff read that the 3D converter could not convert the
       file. Pictures and PDFs work.
   - **A rollback by hand** goes the same way as the script, in this order. If the
     log of the failed deployment names the helper's network or address, the
     network lines go out in step 2 (the point above):
     1. The settings that must go back first (**Retired names on rollback**,
        above). The script does not set them either.
     2. Both lines `scripts/live_rollback.py` changes, in one commit on
        `deployment/internal`, pushed: the image pin and its
        `# Application image source:` line, set to the previous version's commit.
        Step 1 of the next release reads which version live runs from that
        source line, so a pin put back alone makes the next release compare
        itself with a version live no longer runs.
     3. In Coolify, app `quote-internal`, **Git Source**: when the commit there
        is a fixed one (not `HEAD`), set it to the full id of the commit from
        2, save, and read it back. Without this, Coolify builds the candidate
        again and the deployment still says finished.
     4. **Redeploy**, and wait until the deployment has finished.
     5. Ask live. These two must print the same id, and it must not be the
        candidate's (the second line with the candidate's commit):

        ```powershell
        curl.exe -sf "https://<live host>/static/app.js?asked=$(Get-Random)" -o "$out\live-app-back.js"; git hash-object --no-filters "$out\live-app-back.js"
        git rev-parse <previous commit>:webapp/static/app.js
        ```

        Until they do, live is not back: read the commit in Coolify again
        (step 3), then go on from there. If both versions have the same
        `app.js`, use another file of `webapp/static` that differs, or look at
        the image live runs.
   - Keep the previous version's branch or tag on GitHub until the owner's
     own test on live has passed (8.6): until then live may go back to it,
     and step 1 reads its commit.
   - When a live migration is applied, move `LIVE_MIGRATION_HEAD` in
     `tests/disposable_database_mode.py` and the expected head in
     `tests/test_disposable_database_mode.py` in the next change, so CI keeps
     recording live's schema. The app's database mode in CI runs on live's head,
     or on `APP_MIGRATION_HEAD` there while that is newer: the oldest head the
     whole app works on, which the release applies on live before its
     deploy.

   **8.6 The same feature run on live, then the owner's turn.** A release is
   done only when the feature run that passed on the copy has also passed on
   live, and then the owner's own test (owner, INT-SQAG-202612170004). Run it
   as soon as 8.4 and 8.5 keep the candidate, inside the OK of 8.2.
   - **How:** `scripts/live-feature-run.mjs`, the same script as on the copy
     (8.2), not the `seed` and `verify` profiles: they write, so they refuse
     live, and that check is never worked around. Do not write another script
     for a release: its own UAT steps go in a file given with `--steps`.
   - **Read a steps file before it runs.** What its steps do in the app's pages
     passes through the same guard. A connection it opened itself would not, and
     nothing in the run can stop that. So a session that did not write it reads
     all of it first, and refuses it when it imports anything or uses `import()`,
     `require`, `process`, or Node's own `fetch` or `WebSocket` outside a page.
     Record its sha256 then, and check that `extra_steps` in the result has the
     same one.
   - **Start it** with `toolkit env run` and the two sign-ins of prerequisite 7,
     as in 8.4, so the agent never sees them:

     ```powershell
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL,SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD,SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL,SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_PASSWORD -- node scripts\live-feature-run.mjs run --ok "<OK file>" --design-file "$out\booth.blend" --steps "<this release's steps file>"
     ```

     Leave out the two staff names while that sign-in does not exist, and
     `--steps` when the release has none. The script must be as it is in the
     release, or as it is on main. It checks the host, the app version and who
     is signed in, and with which role, before its first write.
   - **What stops it:** its browser has no network of its own. Every request is
     judged and sent by one guard, which refuses a write that is not to one of
     the run's own items and then stops the run. Exit code 0 is a pass. 1 is a
     run that did run, and failed, left something behind or could not write its
     result: it says which, and without its result it is no pass. 2 is a run that
     did not start and made nothing. The clean line gives 0 when nothing of the run
     is there, 1 when something is left, or when it could not check that or write it
     down, and 2 when it did not start, so it took nothing away.
   - **Ctrl+C ends it at once** when it was started on Windows through
     `toolkit env run`, as above: its items stay on the app until the clean line
     below has been run. Closing the window or stopping the task does the same,
     however it was started. Started straight, the run ends the step in hand at
     Ctrl+C and then takes its items away itself; a second Ctrl+C ends it at once.
   - **If it was stopped half way** (Ctrl+C as above, a closed window, a stopped
     task, a crash, a closed laptop), run the clean line it printed first, started
     as here. So do it whenever the window is back at its prompt and the run has
     not said how many lines pass, or ends with "Clean-up is not complete" and
     that line: then an item on its list is, or may be, left. The line needs no OK,
     works after a rollback too, and can be run again until it reports nothing
     left. If it says that an item may still appear (its save was never answered),
     it ends with that sentence each time: run it once more before step 9, and that
     is enough:

     ```powershell
     node "<home folder>/.ai-agent-toolkit/source/ai-agent-toolkit/repo/scripts/toolkit-env.cjs" run --names SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_EMAIL,SWOOSHZ_SQAG_LIVE_READONLY_LOGIN_PASSWORD,SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_EMAIL,SWOOSHZ_SQAG_LIVE_TEST_STAFF_LOGIN_PASSWORD -- node scripts\live-feature-run.mjs clean --run "_logs\live-run\<tag>\items.jsonl"
     ```
   - **What runs:** every line of the [release UAT checklist](internal-uat.md),
     plus this release's own UAT steps. The script's result file
     (`_logs/live-run/<tag>/result.json`, and `lines.md` to read) has every line
     for each of its roles and widths, `PART` where it saw only a part of the
     line. A line it has no step for, or that live has no sign-in or workspace
     for, and the lines marked "On the copy only", read `NOT RUN` there, never a
     pass. Leave `PART` and `NOT RUN` so. Neither fails the run: record beside each
     where the line, or the rest of it, last passed, normally the agent UAT (8.2)
     of this same release.
     **Never do a line by hand on live:** no guard is there, and the run has
     already deleted its items. The script keeps the steps it has (owner,
     INT-SQAG-202701010001). Only this release's own UAT steps are added, in its
     steps file.
   - **Made-up items only:** the run makes its own quotes, pricing reference,
     template and profile, named `TEST - live check` with the run's tag (the
     checklist's `UAT ...` names stand for these), and keeps a list of them.
     Before the first write, record what exists and the workspace's default
     template. The run refuses, before it is sent, any write to an item that
     is not on its list, so a quote staff save meanwhile is safe too. At the
     end, delete what it made and check that nothing else is gone and that the
     default template is unchanged. An item staff deleted themselves meanwhile
     is not a failure. When another default template is set, the run says what it
     was and what it is now, and is no pass: it never sets it, but cannot tell a
     person from a fault of the app. Ask the admins. If one of them set it, record
     that beside the result: it is no failure of the app either, but only when the
     result names nothing else. So `stopped`, `errors` and `notices` are empty, and
     no line reads `FAIL`. Anything there is a failure as ever, and the screen names
     it too, also when it came in the run's clean-up or at the last Logout. The
     clean line says the same of the template and still gives 0. The run
     leaves nothing for the owner to look at: the owner makes their own quote in
     their own test. An item the result names as left, or as new and not proved the
     run's (`not_proved_ours`), needs a person to look at it.
   - **3D files:** when the page takes them and `release-settings.json` names the
     3D helper, this run adds step 6's made-up `.blend` to its first quotes, one
     of each sign-in. The admin's is analysed with it: the same one paid analysis as
     without it. The app must say that it reads the 3D file and give the booth its
     6 x 3 m, and the run waits for it as long as the app itself may take (33
     minutes, on top of the run's own 20). Otherwise the result says "3D upload not
     switched on: not tested" and UP-02 reads `PART`. That is a fault of
     the release's settings. Where the OK has no paid AI, or its cap is used up,
     nothing reads the file: the result says so, and UP-02 reads `PART` too.
     A `.glb` is not sent: steps 6 and 7 have it. The
     case without the helper (ER-13) is never done on live. Nothing else sends a 3D
     file to live.
   - **Paid AI** stays inside the cap agreed in 8.2, for this run and every
     repeat together, in the OK's own ledger. A run whose ledger can no longer
     be read stops its paid AI, takes its items away and is no pass: nobody can
     then say what was spent.
   - **A known failure does not roll live back:** one the owner accepted
     beforehand in 8.2 (point 5), recorded with its task, such as a step that
     also fails in the version live ran before (on 17 Dec 2026: Duplicate on a
     re-analysed quote).
   - **Any other failure rolls live back.** Delete the run's items first, the
     pricing reference before the rest, because staff can pick it; if the app
     cannot, do it right after the rollback. Go back by hand, as 8.5 says.
     Run Pass B again on
     the previous image, record the release as failed and send the fix to the
     builder. A fault in the run's own script is not an app failure: correct
     it through a reviewed and merged change and repeat the run, which has not
     passed until then. The repeat has only what is left of the OK's AI cap.
   - **After a failure on live**, step 9 deletes this run's rehearsal and
     copies. The fixed candidate starts again at step 1 with new ones: a new
     copy of live data, a new UAT on it (8.2) and the owner's new
     `UAT pass <short>` for that candidate.
   - **Then the owner:** tell the owner live passed, what was not run on live
     and why, that staff should save and reload any page opened before the
     switch, and the few lines that need a human eye. If the owner says
     their test on live failed, roll back and fix it the same way. A bug the
     owner reports while passing the release (as on 17 Dec 2026,
     INT-SQAG-202612170011) goes to its task and does not roll live back; ask
     the owner when it is not clear which they mean. Step 9 does not wait for
     the owner's test.

9. **Delete and record.** Runs after the live deploy (the agent's run in 8.6
   passed or live was rolled back), or when the owner abandons the candidate
   or its 24 hours run out (8.2).
   - Empty the rehearsal bucket: run the map's `clear_setup`, then its
     `clear_command` (`--mode clear`, which reports zero remaining). Then
     delete the `quote-rehearsal` and `quote-rehearsal-copy` services in
     Coolify and the `rehearsal-<short>` and `rehearsal-copy-<short>` Neon
     branches. The bucket itself stays. Never delete anything whose name does
     not say rehearsal.
   - **Then the two test helpers**, after their apps: the script refuses the other
     order, and Coolify would make an open network for an app whose network is gone.
     Each must say `"result":"pass"`:

     ```powershell
     ssh.exe swooshz-vps "bash $helperFolder/scripts/blender_helper_host.sh stop --instance rehearsal --remove"
     ssh.exe swooshz-vps "bash $helperFolder/scripts/blender_helper_host.sh stop --instance rehearsal-copy --remove"
     ```

     Keep the image and the folder of live's helper and of the one before it. The
     archive and `/root/sqag-helper-dist-<short>` are no longer needed.
   - Drop the run's generated secrets. The copy's password went with the
     `quote-rehearsal-copy` service.
   - Store the build record, the preflight outputs, the guard results, every
     check result, the copy reports, the UAT results and AI ledgers of the copy
     and of live, and any rollback record in the evidence store, then remove
     the worktree with `git worktree remove`.
   - Image retention: keep the current, previous and candidate images. Removing
     any other image or old container is a separate owner-approved server
     action.

### 3D files are refused on live

Pictures, PDFs and a `.glb` beside a picture work without the helper, so there is
time to do this in order. **After a restart of the server look at the helper
first**, before staff ask.

1. See which helper live has. Set the two values from the line that says
   `sqag-blender-helper-live`:

   ```powershell
   ssh.exe swooshz-vps 'docker inspect --format ''{{.Name}} {{.State.Status}} {{.Image}} {{index .Config.Labels `com.docker.compose.project.config_files`}}'' $(docker ps -aq --filter label=com.docker.compose.service=blender-helper)'
   $helperImage = "<its image id, sha256:...>"
   $helperFolder = "<its folder, /root/sqag-helper-build-...>"
   ```

2. Compare it with what it should be:

   ```powershell
   ssh.exe swooshz-vps "bash $helperFolder/scripts/blender_helper_host.sh check --instance live --image $helperImage"
   ```

3. See what the app says of the last five files, each with its time, the newest
   last. It names no quote and no person:

   ```powershell
   ssh.exe swooshz-vps "docker exec <live container> bash -lc 'grep -rh design_file_read `$QUOTE_LOG_ROOT | sort | tail -n 5 | grep -oE timestamp_sgt[^,]*,\|kind[^}]*'"
   ```

| What you see | What it means | What to do |
| --- | --- | --- |
| `check` passes, the app says `converter_busy` | Three files are being read already. | Nothing. Staff try again in some minutes. |
| `check` passes, the app says `model_...` | That one file is the cause. | Staff follow the sentence they got. |
| `check`: "the helper is not running" | It was stopped. | Start it with its key (below), then `check`. |
| `check` passes, the app says `helper_unauthorised` | The app and the helper have two different keys. | If a new key was just made, deploy live: it takes the key then. Else a new key (below). |
| `check`: "there is not exactly one helper", or no line in 1 | The helper is gone, or its start was cut off. | A new key (below). |
| `check`: "another container is on the network" | Something joined that does not belong. | Take that container off the network, then `check`. |
| `check`: "more than one container is on the network as the app" | An old container of live was left, and it may hold live's address. | Do not deploy live. Find out which one serves live; the other one goes off the network, with the owner's OK. |
| `check`: "the network ... is missing" | Somebody removed it. Live's next start fails. | Do not restart or deploy live. A new key (below) makes the network again. |
| `check`: "the network is not internal", "the network has IPv6", "the network is not isolated from this server", "the network has a second address range", "the network's addresses are not those of live", or "the network has free addresses, so anything can join it" | It is not the network the script makes. | Do not deploy live. Ask the owner: live and the helper must leave it before it can be made again. |
| `check`: "the helper is not on its own network alone", or "the helper differs from the compose file" | Somebody changed the helper, or 1 named another image or folder. | Compare with 1 first. If it still differs, a new key (below) makes the helper again. |
| Staff read "not set up here" | Live has neither of the two settings. | It was switched off (8.5). Ask the owner before switching it on. |

- **Start it with its key.** The app needs no deploy:

  ```powershell
  ssh.exe swooshz-vps "bash $helperFolder/scripts/blender_helper_host.sh start --instance live --image $helperImage --keep-key"
  ```

- **A new key** needs the owner's OK, as it writes live's settings and ends with a
  deploy. First give its record a folder:

  ```powershell
  $out = (New-Item -ItemType Directory -Force "_tmp\live-helper-key").FullName
  ```

  Do parts 2 and 3 of the 3D helper in step 8.3 and its look right before the
  deploy, then deploy live.
  Nobody can look the old key up. When there is no line in 1, the image and folder
  are those in the last release's `helper-build-record.json`.

### No site on the server answers

Coolify's proxy carries every site. If it took the network of a 3D helper, it may
not start again. The first command shows its state and its networks. Take it off
each one that starts with `sqag-blender-helper-`, then start it:

```powershell
ssh.exe swooshz-vps 'docker inspect --format ''{{.State.Status}} {{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}'' coolify-proxy'
ssh.exe swooshz-vps "docker network disconnect <that network> coolify-proxy"
ssh.exe swooshz-vps "docker start coolify-proxy"
```

Then open live. If it answers, run `check` for that helper. If the first command
names no such network, the cause is another one: read `docker logs coolify-proxy`.

## Hosted Object Artifact Posture

The hosted internal-alpha deploy scaffold uses database metadata plus object
storage for generated artifact bytes:

- `APP_MODE=deploy`.
- `SQAG_STORAGE_MODE=database`.
- `SQAG_ARTIFACT_STORAGE_MODE=object`.
- `SQAG_DATABASE_URL` is configured only through the host secret manager.
- The canonical `SQAG_OBJECT_STORAGE_*` names are configured only through the
  host secret manager.
- Platform/workspace launch context is required for protected hosted use in
  Platform mode; internal password access uses its fixed configured workspace instead.
- `SQAG_TRUSTED_PROXY_CIDRS` is configured in the host environment manager with
  only the exact Coolify/Traefik proxy network CIDRs that connect directly to
  SQAG. A trust-all network is not permitted.
- The object-storage credential must permit the read-only bucket probe used by
  deploy startup readiness, plus runtime read, write, and delete operations.
  Public `/api/health` is process-only liveness and does not call object
  storage.
  A provider delete failure returns HTTP 503 and keeps the profile, pricing
  reference, or quote session available for a later retry instead of reporting
  false deletion.
- Database rows store metadata and workspace-owned app records only.

Database/BLOB artifact mode is local-UAT/synthetic evidence only. It must not
satisfy hosted, protected, deploy, or production readiness.

## Nixpacks Production Build Contract

The `nixpacks.toml` file enforces an exact Python-only production build contract:

- `providers = ["python"]` — Node is never a production provider.
- Start command: `python webapp/server.py` (locked in `[start].cmd`).
- Python version: `3.12.13` bound in `.python-version` and pinned through
  `[phases.setup].nixpkgsArchive` to the immutable Nixpkgs commit
  `5c994fe2b1e540ff83aa59ba370918ad5aae4776` (python312: 3.12.12 -> 3.12.13).
- Dependencies: `requirements.txt`.
- Exact ordered workbook-PDF/font packages in `[phases.setup].nixPkgs`:
  `["...", "libreoffice", "fontconfig", "carlito", "liberation_ttf"]`.
  `libreoffice` provides the existing workbook-mode `soffice` converter;
  `fontconfig` provides runtime discovery including `fc-match`; `carlito`
  supplies Calibri-compatible regular/bold faces and `30-calibri.conf`;
  `liberation_ttf` resolves to the pinned `liberation_ttf_v2` Arial-compatible
  regular/bold family. The `...` entry preserves Python provider packages.
  Missing entries, wrong order, duplicates, malformed arrays and alternate,
  misplaced or Apt-substituted converter/font bindings fail closed.
- Locked `[phases.setup].cmds` preserves the provider setup hole and creates
  `/etc/fonts/fonts.conf` during the image build. It registers the packaged
  `/root/.nix-profile/share/fonts` directory, includes the pinned fontconfig
  package's standard substitution rules and Carlito's `30-calibri.conf`, maps
  Arial to Liberation Sans and builds the cache. The packaged rule directory
  must resolve to exactly one path; an absent or ambiguous path fails the
  build. These rules preserve the generic sans/serif/monospace substitutions.
  Nixpacks otherwise has no default fontconfig file and can fall back to
  DejaVu despite those fonts being installed. Registration is part of the
  source build; it requires no runtime environment override or host changes.
- Internal-alpha PDF is a required second export path. An explicit PDF request
  regenerates a fresh XLSX from the current reviewed quote state, converts that
  workbook with the installed LibreOffice/soffice path, persists and
  session-associates the PDF, then permits the authorized PDF download. XLSX
  remains the customer-ready master/default export; repository checks do not
  prove live hosted PDF success.
- The root `package.json` is preserved for local Playwright scripts, CI
  smokes and `npm audit`; it must not cause Nixpacks to select Node.

Validate the contract before deployment:

```powershell
python scripts\validate_nixpacks_python_contract.py
python -m unittest tests.test_nixpacks_python_contract
```

CI uses Ubuntu Apt packages `libreoffice-calc`, `fontconfig`,
`fonts-crosextra-carlito` and `fonts-liberation`. The deployed pinned Nix
attributes are respectively `libreoffice`, `fontconfig`, `carlito` and
`liberation_ttf`; the package-manager names are not interchangeable.

Before accepting a font-runtime packaging change, build a fresh disposable
image through the normal Nixpacks build with this archive. Do not mount host
fonts, install packages after build or modify the built image manually. Inside
that same image, require `soffice` and `fc-match`, then verify family/style:

| Request | Required compatible family/style |
|---|---|
| `fc-match "Calibri"` | Carlito / Regular |
| `fc-match "Calibri:style=Bold"` | Carlito / Bold |
| `fc-match "Arial"` | Liberation Sans / Regular |
| `fc-match "Arial:style=Bold"` | Liberation Sans / Bold |

The actual generated-workbook PDF must also embed the Carlito-resolved regular
and bold faces; font discovery alone is insufficient. Keep the XLSX's Calibri
font requests, render the synthetic multi-page workbook twice, and verify bold
Quantity/Service/Estimate headings on page 1 and a continuation page, complete
logos, page-1-only right header text, final signature clearance, continuation
content, expected page count and no trailing blank page. Equivalent rendered
layout/font behavior is required; metadata-dependent PDF byte identity is not.
Do not accept DejaVu Sans fallback or a regular/book face for bold text.

This source-controlled packaging contract does not authorize a live host font
installation, Coolify configuration/environment change or deployment. Hosted
Alpha acceptance remains separate from disposable build/render evidence.

## Host Boundary

This repo owns only the app-specific shape:

- Build provider contract: `nixpacks.toml` and `.python-version`.
- Start command: `python webapp/server.py`.
- Health path: `/api/health` is process-only liveness and returns HTTP 200 with
  `{"status":"ok"}` without probing dependencies. Deploy startup performs
  one internal forced dependency-readiness probe before constructing the
  listener and refuses to start when that probe is blocked; readiness is not a
  public endpoint.
- Deploy-mode environment variable names.
- Metadata-only validation commands.
- SQAG private-data and tenant-import guardrails.

Infrastructure runbooks outside this repo own VPS purchase, Coolify
installation, SSH access, DNS, TLS, firewall, reverse proxy, backups on the
host, and server maintenance. They also own discovering the actual
Coolify/Traefik proxy CIDRs. SQAG owns the application-side rule that only a
configured direct proxy peer may supply forwarding metadata.

## Environment Names

Use `deploy/internal-uat/coolify/sqag.uat.env.example` as the placeholder
checklist. Copy names into the host secret/environment manager and replace
placeholders there. Do not commit populated values.

Required names for any future hosted validation environment:

| Area | Names |
| --- | --- |
| App/auth | `APP_MODE`, `AUTH_REQUIRED`, `SQAG_AUTH_MODE`, `SESSION_SECRET` |
| Security/tracking | secret `SQAG_TRACKING_HMAC_KEY`; non-secret configuration `SQAG_TRACKING_HMAC_KEY_VERSION` |
| Storage | `SQAG_STORAGE_MODE`, `SQAG_ARTIFACT_STORAGE_MODE`, `SQAG_DATABASE_URL`, `SQAG_OBJECT_STORAGE_PROVIDER`, `SQAG_OBJECT_STORAGE_ENDPOINT_URL`, `SQAG_OBJECT_STORAGE_BUCKET`, `SQAG_OBJECT_STORAGE_REGION`, `SQAG_OBJECT_STORAGE_ACCESS_KEY_ID`, `SQAG_OBJECT_STORAGE_SECRET_ACCESS_KEY` |
| Temporary staff password access | `SQAG_AUTH_MODE=internal_password`, `SQAG_PLATFORM_LAUNCH_MODE=disabled`, `SQAG_PUBLIC_BASE_URL`, `SQAG_INTERNAL_WORKSPACE_ID`, operator and admin settings documented in [Internal staff password access](internal-password-auth-mode.md) |
| Reverse proxy | `SQAG_TRUSTED_PROXY_CIDRS` |
| 3D helper | `SQAG_BLENDER_HELPER_URL`, secret `SQAG_BLENDER_HELPER_SIGNING_KEY`: both or neither, written only by `scripts/set_blender_helper_key.py` |
| Runtime housekeeping | `QUOTE_DATA_ROOT`, `QUOTE_OUTPUT_ROOT`, `QUOTE_TMP_ROOT`, `QUOTE_LOG_ROOT`, `PORT` |

Password mode ignores retired Google settings and rejects mixed OIDC or Platform
configuration. Keep the workspace and existing user IDs for continuity. Set
staff roles in the active password-mode email lists. Actual credentials and identity-continuity
qualification remain separate host operations, not repository validation. See
[internal staff password access](internal-password-auth-mode.md) for the exact
admission and session contract. The local OIDC adapter is retired. The independent
Platform adapter retains its own contract; it is not a password-mode requirement
or fallback authentication.

`SQAG_TRUSTED_PROXY_CIDRS` is mandatory in deploy mode. Set it to the exact
CIDR or comma-separated CIDRs for direct Coolify/Traefik peers, not public
client ranges and never a catch-all network. SQAG ignores `X-Forwarded-For`
from an untrusted socket peer. For a trusted peer, it accepts only a bounded
chain of valid IP addresses, walks right-to-left past trusted proxy hops, and
uses the first untrusted address for both Platform-launch and normal mutable
route rate limits. Missing, malformed, oversized, or overlong forwarding data
falls back to the socket peer. Missing or malformed trusted-proxy
configuration blocks deploy preflight and startup.

`SQAG_TRACKING_HMAC_KEY` is a dedicated secret and must be supplied only by
the host secret manager. `SQAG_TRACKING_HMAC_KEY_VERSION` is non-secret
configuration and must contain 1-24 ASCII letters, digits, dots, underscores,
or hyphens, matching deploy runtime preflight. Neither value may be printed.

Rate-limit state is also bounded per SQAG process. The ordinary map holds at
most 4,096 client/normalized-route buckets. At capacity, unseen identities
share one overflow bucket per normalized configured route instead of evicting
an active ordinary client; the overflow map is capped at one per configured
rate-limited route and fails closed if that finite state is unavailable.
Traffic triggers global stale-bucket pruning at most once every 15 seconds.
This is a per-process availability guard, not a cross-replica global throttle.

`QUOTE_DATA_ROOT` and `QUOTE_OUTPUT_ROOT` are not durable product-visible
storage in this posture. Quote-domain records must use workspace-owned database
rows. Production generated artifact bytes must use object storage, not database
BLOB rows or local runtime roots.

## Validation Commands

Run the placeholder template check locally before copying names into the host:

```powershell
python scripts\verify_internal_uat_deploy_template.py
```

Run the metadata-only blocked hosted validation bundle with synthetic data:

```powershell
python scripts\verify_internal_alpha_hosted_validation.py --work-dir _tmp\validation\hosted-blocked
```

The bundle composes the existing synthetic evidence:

```powershell
python scripts\verify_database_backup_restore.py --work-dir _tmp\validation\backup-restore
python scripts\verify_hosted_observability.py --work-dir _tmp\validation\hosted-observability
python scripts\verify_hosted_smoke.py --work-dir _tmp\validation\hosted-smoke
```

`verify_hosted_smoke.py` is a synthetic/local hosted-contract smoke verifier.
It binds only to `127.0.0.1`; it does not test a public hosted URL and is not
live Neon/R2 evidence or Platform handoff evidence.

Run the readiness checker with database metadata plus object artifact mode:

```powershell
python scripts\check_production_readiness.py --with-backup-restore-evidence --with-hosted-observability-evidence --with-hosted-smoke-evidence --with-object-storage-evidence --with-object-artifact-lifecycle-evidence
```

The readiness checker is expected to keep both `internal_alpha_ready=false` and
`production_ready=false` until live object provider, live retention/delete,
DB+object backup/restore, hosted operations, and hosted smoke evidence are
actually available.

Before any separately authorized live retention/delete evidence run:

1. Run `python scripts\preflight_sqag_migrations.py`; it is read-only.
2. Require a present, exact ordered trusted ledger, zero pending migrations,
   and ready tables, indexes, triggers, and routines.
3. If migration application is needed, obtain separate authorization and use
   the migration runbook; verification does not grant that authority.
4. Re-run the read-only preflight and require zero pending migrations.
5. Only then may the live retention/delete evidence drill be separately
   authorized.

A verification command never grants itself migration authority, creates or
repairs the ledger, executes migration payloads, or runs DDL.

## Hosted Smoke Checklist

After a real host exists, record only metadata and never paste secrets, DB URLs,
cookies, platform tokens, generated quote contents, customer data, artifact
bytes, host IPs, or private paths into issue/PR output.

- App build completes.
- App starts with the documented start command.
- `/api/health` returns process-only `{"status":"ok"}` JSON and HTTP 200.
- Deploy startup's internal readiness probe confirms the database schema,
  object-artifact metadata schema, and object bucket before the listener is
  constructed.
- After accepted Platform launch or finalization admission, the app may start
  one short-lived advisory runtime-database warm attempt using only the
  configured runtime database role and `SELECT 1`; it cannot satisfy readiness
  or change auth/session outcomes.
- Unauthenticated protected routes block or redirect.
- Platform/workspace launch reaches the app.
- Cross-subdomain finalization permits only the exact Platform origin, sets
  only the host-only SQAG cookie, and rejects replay.
- Every authenticated SQAG API request is revalidated with Platform; current
  role/authority changes and Platform unavailability fail closed immediately.
- Distinct clients behind the trusted proxy receive independent Platform
  launch and mutable-route rate-limit buckets, while repeated requests from
  the same effective client still receive HTTP 429.
- A direct client cannot select its rate-limit identity by supplying
  `X-Forwarded-For`, and an attacker-prepended address cannot override the
  first untrusted hop nearest the trusted proxy side of the chain.
- Intended workspace starts without a Koncept pack until import.
- Workspace-owned profile pack import/save/use works.
- Workspace-owned pricing reference import/save/use works.
- Quote generation persists metadata through database quote sessions.
- XLSX/PDF artifacts require object storage before hosted/protected/deploy or
  production readiness can be claimed.
- Internal-alpha hosted PDF validation must exercise the explicit PDF request
  flow: regenerate the current reviewed quote state to a fresh
  `quotation.xlsx`, convert that workbook with the installed
  `libreoffice`/`soffice` dependency, persist and session-associate the PDF, and
  verify authorized PDF download. XLSX remains the master/default export;
  repository CI does not establish live PDF success.
- Delete makes the session and artifacts inaccessible.
- Concurrent save/delete probes for the same profile, pricing reference, and
  quote session resolve to a consistent save-wins, delete-wins, or generic-503
  outcome; no active object metadata remains without its workspace owner.
- Logout/sign-out behaves safely.
- Legacy direct job file downloads remain disabled in deploy/database/platform
  paths.
- Logs remain metadata-only and omit secrets, provider responses, private data,
  generated quote contents, and artifact bytes.

## Production Routing And Reputation Evidence

The only approved production routing shape is:

- `https://swooshz.com`: Platform and the only allowed browser finalization
  Origin.
- `https://www.swooshz.com`: permanent redirect to the apex, preserving only
  safe intended paths/query behavior.
- `https://quote.swooshz.com`: SQAG and the exact `SQAG_PUBLIC_BASE_URL`.
- `app.swooshz.com`: not a production origin or redirect target.

Before recording hosted evidence, verify trusted certificates and SAN coverage
for each served hostname. No route may expose a Traefik default 404/503,
self-signed certificate, wrong-host response, or wrong-port origin. Test the
apex/www/quote behavior from desktop and mobile user agents and Googlebot.
Capture sanitized evidence for redirects, certificate trust/SAN, screenshots,
forms, iframes, external resources, API requests, and every redirect/CORS
origin. Verify Google Safe Browsing status separately for each hostname. If the
operator already has Search Console access, record sanitized URL Inspection
results; this runbook does not authorize requesting indexing, review, or
reconsideration.

## Not Proven

This scaffold does not prove:

- Live VPS/Coolify host health.
- DNS, TLS, firewall, reverse proxy, or server operations.
- The live Coolify/Traefik network CIDRs or forwarded-header behavior; those
  remain hosted evidence and must not be copied into repository or PR output.
- Real OIDC provider behavior.
- Live Swooshz Platform integration.
- Real object-storage provider wiring.
- DB+object backup/restore or live object retention/delete evidence.
- Live Postgres advisory-lock behavior under concurrent SQAG replicas; local
  tests cover deterministic SQLite interleavings and synthetic Postgres SQL
  ordering only.
- Production observability export or alert delivery.
- Production readiness.
