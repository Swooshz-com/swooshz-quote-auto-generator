# Release UAT checklist

The agent runs every line of this checklist twice in a release: on the copy of
live before the deploy (release runbook
[step 8.2](internal-uat-coolify-deploy.md)), and on live straight after it
(step 8.6), with made-up items only. The release is done when both have passed
and then the owner's own test on live. The owner's own UAT is only the lines
marked for a human eye, any line the agent could not run, and a
fix-before-live-or-later decision on each failure that does not block (see
Results). The list covers the app as it is
on `main`: every screen, button, menu, setting and message staff use, in the
order they use them, with the expected result.

When a change adds, removes or renames a control or a message, the same change
updates its line here. CI checks the controls: the Release UAT checklist
controls job (`scripts/check_uat_checklist_controls.py`) fails when a button,
link, field or editable area of the app has no line naming it in `Controls`,
or a line names one the app no longer has. Name a control by its most specific
name: its id (`#id`, or `#prefix-*` for an id built at run time), else its
action attribute, else another data attribute, link path or own class. When
that gives a control several names (an Output cell's `[data-output-label]`,
`[data-output-edit-field]` and `[data-output-row]`), list every one. A data
attribute with a fixed value is named with that value
(`[data-x-action="value"]`, `[data-side-panel="images"]`); one whose value is
computed is named without (`[data-remove-image]`). A name covers only the same
name: listing one value does not cover another value, and a listing without a
value does not cover a fixed value. A shared name a control merely carries, and
the form it sits in, do not count. A listed data attribute must be a control's
name: one that names no control (such as a backdrop clicked to close a panel)
fails unless the allow-list gives a reason, and that entry fails once a control
takes the name. Controls the check cannot name (made with
`document.createElement`, with attributes built by string joining, named only by
their form, or with no id, data attribute or own class) are listed by kind,
with their exact count and a reason, in
[internal-uat-controls-allowlist.json](internal-uat-controls-allowlist.json):
a new one of any kind fails until it gets a name or the count is raised. Other
deliberate exceptions go there too, each with its reason. The check still
misses a new control whose names a line already lists for another control (a
second button with the same fixed value, or the same data attribute with a
computed value), a listed id, class or link path that names a screen or panel
and is later taken by a new control, a control that replaces another of the
same counted kind, and a helper called again with new arguments (it reads each
call site once): name those by hand. Messages and the testing plan are not checked: keep quoted
messages current by hand.

## How to run it

- **Where:** on the copy of live, signed in as the runbook says, after Pass A
  passes (runbook step 8.1). Lines that need a fresh workspace or a second
  sign-in (staff role, another browser) may also run on a local synthetic
  server, and lines that need nothing of live's data on the first test app
  (runbook step 7), on the same candidate; say which in the result. The second run is on live, after the
  runbook's read-only check: the same lines, except those marked "On the copy
  only" and those live has no sign-in or workspace for (`NOT RUN`, with the
  reason).
- **With:** `scripts/live-feature-run.mjs` (runbook steps 8.2 and 8.6), which
  has steps for the core lines, makes its own items and takes them away again.
  Its `lines.md` has one row per line, role and width. `NOT RUN` means that the
  run did not do that row; it works at the desktop width only. `PART` means that
  it saw only a part. Look for "not covered:" beside it: it names the rest. On
  the copy of live the agent does both by hand. On live nobody does: the runbook
  (step 8.6) says what is recorded.
  The run reads the tables below, so a line it has a step for cannot be
  renumbered or lose that role unnoticed.
- **Not in the run, and who does them:**
  - AN-04 the agent on a test app, with the owner's OK on its cost. AN-06 the
    agent there, on a draft that asks a question. ER-04 the agent, on an analysis
    that fails by itself. UP-10 the agent on the copy, on such an old quote.
    Without such a draft, failure or quote the line is `NOT RUN`.
  - AN-07, QB-14 and QB-15: the agent by hand on the local made-up server. Their
    CI tests do not make them a `PASS`.
  - XP-07, LF-03 and LF-04: the owner.
- **What no step does yet, and why:** the lines of staff that need a paid
  analysis (the staff sign-in may use no paid AI in the run); shared profiles
  (the run may not touch what it did not make); an old Excel kept beside newer
  prices, another currency at rate 1 and a typed price on Waste disposal (its
  second quote has one rate and one priced service row, to keep the run short);
  the 375 px width; SI-11 and SI-12, which use up the sign-in tries or end the
  sign-in that the rest needs. Do these by hand on a test app.
- **Order:** top to bottom. Earlier sections make the quotes, profiles and
  references that later sections use.
- **Role:** `A` admin, `S` staff (the operator role), `B` both. A `B` line runs
  once per role. Staff lines need a staff sign-in; where the copy has none,
  run them on a local server in staff password mode
  ([internal-password-auth-mode.md](internal-password-auth-mode.md)) or
  record them NOT RUN with the reason. That server needs database storage
  for QC-02 to QC-04: with local file storage a password-mode session lists
  no saved profiles and cannot save, delete or export them, so those lines
  are N/A there.
- **Width:** `D` desktop (1440 px wide), `M` 375 px wide, `DM` both. The agent
  checks `M` in a resized browser window: nothing cut off, no sideways page
  scroll, nothing overlapping, every control reachable and usable.
- **Eye:** `H` marks a line that needs a human eye: how it looks and feels,
  wording the owner approves, the file in desktop Excel, or a real phone. The agent still runs its
  working part and records what it saw; the owner judges the rest.
- **AI:** lines marked `$` make paid AI calls. Run them under the release's
  AI ledger and its recorded cap; High Quality also needs the owner's OK on
  its cost first. A paid line not run for cost is NOT RUN, with the reason.

## Data and privacy

- Make every quote, profile, template and pricing reference for this run with
  synthetic names, for example `UAT <date> Quote A`, `UAT Profile`,
  `UAT Template`, `UAT Catalogue`. Synthetic images, PDFs and CSV files only.
- The copy holds real customer quotes. Open them only where a line says so
  (reopen, view only, downloads). Never change a quote the run did not make,
  except where a line asks for it on a quote the login owns.
- On live, never change, delete or duplicate an item the run did not make,
  whatever a line asks: run such a line on a made-up item of this run instead,
  or record it `NOT RUN`. The clean-up at the end is in runbook step 8.6.
- Evidence holds ids, counts, hashes, sizes, timings and screenshots of
  synthetic quotes only. Never copy customer names, prices, files or quote
  text into evidence, chat or issues.
- Do not commit, paste into GitHub, or include in PR evidence: real customer
  data, real company or bank details, real quote or profile exports, files
  with `logo_data_url` or embedded Base64 logos, runtime quote-session
  folders, private pricing or profile imports, or any XLSX or PDF from a real
  quote.

## Results

Record one row per line, role and width in the run's evidence:

| Line | Role | Width | Result | Saw (ids, counts, short text) |
| --- | --- | --- | --- | --- |
| DB-01 | A | D | PASS | 12 rows, counts 12 / 7 / 7 |

- **`PASS` needs a record of the whole line:** everything its `Do` and `Expect`
  name was seen in this run, in that role and at that width, and `Saw` says what
  was seen. With a part missing it is `PART`, and `Saw` says what is left. When
  the hand work is done no line is `PART`: it is `PASS`, `FAIL`, or `NOT RUN`
  naming what is left and the CI test that holds it, if one does. A CI test, the
  other role or an earlier version never makes a line `PASS`. Words that show
  only while the app works, such as "Preparing Output", need no record, nor does
  a case that the line itself keeps to another setup ("local server").
- **Result:** `PASS`, `PART`, `KNOWN, PLANNED` (see below), `FAIL` (what was seen
  instead, and how to repeat it), `NOT RUN` (why), or `N/A` (the control is
  not shown in this setup, and why).
- **Before marking a line `FAIL`,** check whether a planned change already
  covers it: the open tasks under the programme's parent issue (named in
  `.github/toolkit-programme.json`), their task pages and recorded decisions,
  and their G0 plans in the evidence store. If one does and the failure is
  not a safety or pricing failure (next bullet), the result is
  `KNOWN, PLANNED`, naming the task and slice (for example "task <number>,
  slice R2"). It does not block the release and stays off the owner's list;
  the hand-off message names it as a known failure (runbook step 8.2).
- **A safety or pricing failure** is never settled by a plan alone. It is
  one where customer output shows internal cost, markup, GST workings or
  supplier notes; a price, quantity or total is wrong; someone sees or
  changes a quote, profile or setting their role should not reach; text
  becomes a live Excel formula; or saved data is lost or silently dropped.
  The lines that check these are SI-08, SI-13, DB-02, DB-15, DB-17, DB-18, QC-04,
  QB-06, QB-09, OUT-03 to OUT-10, XP-03, PR-02, PR-08, QT-07, RO-04, RO-05,
  ER-03 and RU-01 to RU-08. When a plan covers one, the result is `FAIL`
  with that task and slice named, and it goes on the owner's list; only the
  owner may defer it.
- **A `FAIL` blocks the release** when no plan covers it and it is either new
  in this release or a safety or pricing failure. It goes back to the
  builder before the owner is asked.
- **Any other `FAIL`** is recorded on its area's open task (or a new task, if
  none fits).
- **On live** (the second run, runbook step 8.6), the runbook decides what a
  failure does, not the bullets above: any failure rolls live back unless the
  owner accepted it beforehand in step 8.2. `KNOWN, PLANNED` alone never
  keeps live on the new version.
- **The owner's list** is every `H` line and every `NOT RUN` line (not one
  left out on live that passed on the copy), each in one plain sentence with
  where to click, then every `FAIL` that does not block (planned safety or
  pricing failures included, with their task and slice), each with a
  fix-before-live-or-later decision for the owner.
  Nothing else goes to the owner.

## Lines

In each table, `Who` is the role, `Width` the widths and `Eye` the human-eye
mark; `Controls` names the ids or attributes of the controls the line uses.

### 1. Sign-in, top bar and sign-out

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| SI-01 | Open the app's address while signed out, then press Sign in. | "Sign in required": "Sign in to open the quote generator.", then "Staff sign in": "Enter your approved staff email and the password for your role." with Email, Password, Sign in, Terms and Privacy Notice. It lists no allowed emails. | B | DM | | `/login` |
| SI-02 | Sign in with a wrong password, then with an email that is not allowed. | The same page both times: "Could not sign in", "The email or password is not right. Check both, then press Try again. If this keeps happening, contact support with reference ..." and Try again back to the form. It never says which of the two is wrong. | B | D | | `/login` |
| SI-03 | Sign in with the right email and password. | The Dashboard opens. The top bar shows "Signed in as <email> (Admin)", or "(Operator)" for staff, and Logout. | B | DM | | `#topbarAuthState`, `#topbarLogoutLink` |
| SI-04 | Refresh the browser on any screen. | Still signed in, on the same screen. | B | D | | |
| SI-05 | Use the top bar: the Swooshz Quote Generator name, Dashboard, New Quote, Settings. | The name and Dashboard open the Dashboard (Dashboard shows only inside a quote). On a new quote still on Upload with a file or Known details, both first ask "Leave and lose this work?": Cancel keeps it, Leave anyway drops it. An empty one leaves without a question. New Quote starts an empty quote at Upload. Settings opens Settings for an admin; for a staff member it is off and says "Only admins can open Settings." | B | DM | | `#topbarBrandButton`, `#backToDashboardButton`, `#newQuoteButton`, `#settingsButton` |
| SI-06 | Open Terms and Privacy Notice in the top bar. | Each opens in a new tab and shows its page. | B | DM | | `/terms`, `/privacy` |
| SI-07 | Press Logout, then open the app's address again. | "Signed out": "Your session has ended. Sign in again to open the quote generator." with Sign in again. The app's address shows "Sign in required" until a new sign-in. | B | DM | | `#topbarLogoutLink`, `/logout`, `/signed-out` |
| SI-12 | On a run quote, change a field and press Logout at once. Sign in and open the quote. Then `$` press Re-Analyse, and while it runs press Logout, then Cancel. Press Logout again, then Log out anyway. | The first Logout may show "Saving your quote" for a moment, then signs out; the changed field was saved. While the analysis runs, Logout asks "Log out and lose this work?" and says "The analysis is still running and its answer will be lost." Cancel stays signed in and the analysis goes on. Log out anyway shows "Signed out". | B | D | | `#topbarLogoutLink`, `#resetDraftConfirmModal` |
| SI-08 | Open a run quote in one window and the Dashboard in a second window of the same browser. In the first window, change a field, then log out in the second (if it asks about the work in the other tab, press Log out anyway). Look at the first window without touching it, press Sign in again there and sign in with the same login. Open the quote, then press Logout. | The first window goes to "Signed out" by itself. (A session that ended by itself goes to the sign-in form instead, which says "Your session has ended. Sign in again to continue.") The sign-in works at the first try, the changed field is there, and Logout works at the first press. In a first window with a Re message typed but not sent, the quote and the message stay instead, and Send works after signing in again in the second window. | B | D | | `/signed-out`, `/login` |
| SI-09 | Press the bell in the top bar (What's new). Press an older update, then Back to latest. Close it with the X, Escape and a click outside, then open it again. | A panel opens under the bell (where the top bar wraps onto two rows, under the top bar at its right edge; on a phone, a sheet over a dimmed page): "What's new", "Updated <date>", how many updates are new since this browser's last visit, and the newest update marked New. A dot on the bell shows while an update is new to this browser and goes once the panel is opened, also after Logout and a new sign-in. An older update or Full changelog shows every update, newest first, in the same panel; Back to latest returns. Where no older update is listed (there is only one, or each is still new), use Full changelog. While the updates load it says "Loading updates" with moving dots. With no updates it says "No updates yet"; if they cannot be read, "Updates could not be loaded" in the same layout. Each way closes it, and Escape puts the focus back on the bell. The newest update is this release's note: the owner approves its wording here, before the deploy (a fix to a release without this panel has no bell and no note: N/A). | B | DM | H | `#whatsNewButton`, `#whatsNewCloseButton`, `#whatsNewViewButton` |
| SI-10 | `$` Start an analysis on a new quote. While it runs, log out in a second window of the same browser (it asks about the work in the other tab first: press Log out anyway). In the first window press Sign in again and sign in with the same login. | The first window goes to "Signed out" by itself. After signing in, the same quote opens again and its analysis finishes there with its lines. The analysis is not started a second time. | B | D | | `#analysisConfirmStartButton`, `/login` |
| SI-13 | Open a run quote in one window and the Dashboard in a second window of the same browser. Log out in the second window, then sign in there with the other role's login. Look at the first window without touching it. | The first window goes to "Signed out" by itself when the second one logs out, and stays there while the other login works in the second one. Its app address then opens the other login's Dashboard. The quote and its unsaved changes are gone from the screen, and no message shows. | B | D | | `/signed-out` |
| SI-14 | On a run quote press Re on a line, type a message and press Dashboard; Cancel, then Dashboard again and Leave anyway. Then, as an admin, change a price in Settings without saving and press Logout in a second window of the same browser; Cancel. | Dashboard asks "Leave and lose this work?" and says "Your Re message is not sent and will be lost." Cancel keeps the message in its box; Leave anyway opens the Dashboard with the box closed. Logout asks "Log out and lose this work?" and says "Work in another tab is not saved and may be lost."; Cancel stays signed in and the first window keeps the changed price. | A | D | | `#basisChatPrompt`, `#backToDashboardButton`, `#topbarLogoutLink`, `#resetDraftConfirmModal` |
| SI-11 | Do this line last in this section, because it uses up the sign-in tries for a minute. Open the sign-in form in two tabs, sign in with the first one opened, then with the second. Log out, open the form again, leave it for 11 minutes, then sign in with it. Press Try again and send a wrong password over and over until the words change (at most 11 tries within a minute). Wait one minute and sign in. | The first tab is refused and the second one signs in. "Could not sign in" says why each time: "This sign-in form has expired, usually because it was left open too long, or because another one was opened in this browser. Press Try again to open a new form, then sign in.", then for the wrong password the words in SI-02, then "Too many sign-in tries in a short time. Wait one minute, then press Try again." Each shows a reference and a code. After the minute, the right details sign in. | B | D | | `/login` |

### 2. Dashboard

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| DB-01 | Open the Dashboard. | "Loading sessions..." then "Showing 1-N of M sessions." The Total sessions, Generated and Exports ready counts match the rows. Record how long the list took. | B | DM | | `#dashboardSessionCount`, `#dashboardTotalSessions`, `#dashboardGeneratedSessions`, `#dashboardExportedSessions` |
| DB-02 | Compare the rows each role sees. | A staff member sees only their own quotes. An admin sees every quote in the workspace, and a selected quote says who made it ("Created by", or Unknown). | B | D | | `#dashboardSessionsList` |
| DB-03 | Search for a run quote's synthetic customer name, then for text no quote has, then clear the box. | Only matching rows and "Showing 1-N of N matching sessions."; then "No matching sessions."; then every row again. | B | DM | | `#dashboardSearchInput` |
| DB-04 | Sort by Date Created, then Modified Date. | The order follows the chosen date, newest first. | B | D | | `#dashboardSortSelect` |
| DB-05 | Date range: Today, Last 7 days, Last 30 days, All dates, then Custom range with From and To. | Only quotes in the range. Custom range shows From, To and the "Date filter" summary. | B | DM | | `#dashboardDateFilter`, `#dashboardDateStartInput`, `#dashboardDateEndInput`, `#dashboardDateFilterSummary` |
| DB-06 | Status: All, Draft, Draft Modified, Generated. | Only quotes with that status. | B | D | | `#dashboardStatusFilter` |
| DB-07 | With more quotes than one page: Show 5, 10, 20 and All sessions; pick each Range. | The rows and the "Showing" line follow the page size and range. | B | DM | | `#dashboardPageSizeSelect`, `#dashboardRangeSelect` |
| DB-08 | Click a run quote's row; then use Enter, Space, the arrow keys and Delete on the list. | Each row shows customer, project, Show name, Project number, Ref, Created, Total, Quote Company, Modified, Subtotal and its status, and no AI spend. The keys select, open (Enter on the selected row), move and ask to delete. The Selected session panel shows customer, project, Created and Modified, Created by, status, Ref, Grand Total, Subtotal, Currency / FX, Pricing Reference, Tax / Rate, Show Name, Project Number, Quote Company, the XLSX and PDF links, Duplicate Quote, Modify quote, Delete session and Clear selection. The figures match the quote's Output. | B | DM | | `[data-quote-session-id]`, `#dashboardSelectedSessionPanel` |
| DB-09 | The XLSX and PDF links of a quote with current files, one with stale files and one with none. | Current: a Download link; hovering says "XLSX ready" (or "PDF ready") and the file downloads. Stale with the old file kept: the link reads "XLSX (stale)" and hovering says "XLSX stale - needs regeneration". Stale with no file, or none: plain "XLSX" or "PDF", not a link; hovering says why ("XLSX needs regeneration", "PDF unavailable" for a PDF never made, or "Missing PDF"). | B | D | | `.dashboard-export-link` |
| DB-10 | Modify quote. | "Opening quote" shows, then the quote opens at the step it was saved at, with its inputs, rows and totals. When only the tax of its pricing reference changed since, a message says both taxes, and the totals stay (not for a tax staff typed). | B | DM | | `[data-dashboard-panel-action="modify-session"]`, `#dashboardLoadingModal` |
| DB-11 | Duplicate Quote on a run quote (one with Excel), then open the copy; Download Excel on it. Also Duplicate a quote left at Quote Basis and open that copy. Then Re-Analyse a run quote and Duplicate it before its new Confirm; Confirm it, type a price and new wording on one row and new wording alone on another, change a third row's quantity, and Duplicate it again; then price the open row in that copy and Download Excel. In a run quote with a matched line, press X on that line in Quote Basis, Confirm, tick the line back in, Duplicate the quote before its next Confirm, then Confirm the copy and Download Excel. If a run quote has a line not in the pricing reference that is left to price later, also Duplicate that quote, open the copy and type a price on that line. | When a copy with Output is made and every row is priced, a note says "Quote copied. The copy has the same Output but no Excel or PDF yet: open it and press Download Excel or View PDF to make them."; when a row of the copy still needs a price, the note says "Quote copied, but the copy is not ready for Excel or PDF yet: open it, do what Output asks first (such as a price for each row that needs one), then press Download Excel or View PDF." and Download Excel stays off with "Price every row first.". The copy of the run quote opens at Output with the same customer, company, Quote Basis decisions and prices, and no Excel or PDF until you press Generate; then its Excel builds. The copy of the Quote Basis quote opens at Quote Basis with the same decisions, and no note shows. The re-analysed quote copies without an error: before its new Confirm the copy opens at Quote Basis with the new lines; after it, the copy has every row, with the typed price and wording. The line X'd and ticked back in is ticked in the copy, under the same heading as in its original; after Confirm on the copy its row is in Output with its price, and in the Excel. A line left to price later is left the same way in the copy, which does not ask for its price, and takes a typed price there. Every row of a copy reads as its original's does: new wording, unit, quantity, section, typed price and Included stay, also on a row that still needs a price. The originals are unchanged and keep their files; all show on the Dashboard. | B | D | | `[data-dashboard-panel-action="duplicate-session"]` |
| DB-12 | Delete session on a run quote: Cancel; then again, Delete session. | "Delete quote session?" says "This deletes this quote session and its saved exports from the workspace. This cannot be undone." Cancel keeps the quote. Delete session removes the row, and its files no longer download. | B | DM | | `[data-dashboard-panel-action="delete-session"]`, `#cancelQuoteSessionDeleteButton`, `#confirmQuoteSessionDeleteButton` |
| DB-13 | Select; tick two run quotes; Select all visible; untick back to the two; Delete selected. Then tick two more run quotes, delete one of them in another tab, and press Delete selected here. | Bulk selection says "2 quote sessions selected" and lists them, each with an x that takes it off the selection. Select all visible ticks every shown row. Delete selected asks once, then removes both. The second time the other quote is still deleted, both leave the list, and "Delete not confirmed" says 1 of the 2 selected quotes could not be confirmed as deleted and names the quote deleted in the other tab (customer, project, Ref). | B | D | | `#dashboardSelectModeButton`, `[data-dashboard-select]`, `[data-dashboard-panel-action="delete-selected"]`, `[data-dashboard-remove-selected]` |
| DB-14 | Clear selection, and the panel's close button. | The panel goes back to "No session selected". | B | D | | `[data-dashboard-panel-action="clear-selection"]` |
| DB-15 | Open a quote another staff member made (Modify quote). | The note "View only: this quote was made by another staff member. You can read every step and download its files, but not change it." Every step with content opens; existing Excel and PDF files download, and where a file is missing, hovering Download Excel or View PDF says "Only an existing file can be opened in a view-only quote."; no field, tick or button changes anything and no save is sent; nothing new is generated. On one opened at Quote Basis with no Output yet, Next is greyed and pressing it shows "This step is blocked. This quote has no Output yet. Code: STATE_CONFLICT." in the red popup, on every press. | B | DM | | `#sideNextButton`, `#sideDownloadButton`, `#sideViewPdfButton` |
| DB-16 | Sign in with a login that has no quotes (local server). | "No quote sessions yet" with a New Quote button that starts a quote. | S | DM | | `#dashboardEmptyState`, `#dashboardEmptyNewQuoteButton` |
| DB-17 | As admin, with other staff members' quotes in the list: Select, then Select all visible. Do not press Delete selected. | Every shown row is ticked, other staff members' quotes included, and the panel lists every ticked quote before Delete selected would ask. Clear selection unticks them all. | A | D | | `#dashboardSelectModeButton`, `[data-dashboard-select]`, `[data-dashboard-panel-action="clear-selection"]` |
| DB-18 | On the copy only (it would put a copy of a real customer's quote on live): as admin, select a quote another staff member made and press Duplicate Quote in the Selected session panel. | The original is unchanged and still opens view only (DB-15). Duplicate Quote makes a new quote of your own that you can change, an exact copy of the original: it opens where the original ended (at Output for a finished quote, with the same customer, company, Quote Basis decisions and prices) without asking for Next in Customer again, and has no Excel or PDF until you press Generate. | A | D | | `[data-dashboard-panel-action="duplicate-session"]` |

### 3. New quote: Upload

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| UP-01 | New Quote. | Upload opens empty. The rail shows Upload, Customer, Quote Company, Quote Basis and Output; the later steps are locked and say "Add reference files before opening this step." on hover. | B | DM | | `#newQuoteButton`, `button[data-side-panel="images"]`, `#customerDetailsButton`, `#quoteCompanyButton`, `#quoteBasisButton`, `#outputButton` |
| UP-02 | Choose Files with a JPG, a PNG, a WebP and a PDF. | A status says they were added; each is listed with a remove button. | B | DM | | `#imageInput`, `#fileList` |
| UP-03 | Drag and drop two images onto the drop area. | Both are added. | B | D | | `#imageInput` |
| UP-04 | Remove one file. | It leaves the list; the others stay. | B | DM | | `[data-remove-image]` |
| UP-05 | Add a 12 MP photo and three photos between 6 and 16 MiB. | All accepted. | B | D | | `#imageInput` |
| UP-06 | Try a 9th file, a file over 48 MiB, files over 128 MiB in total, a GIF or TXT file, the same file twice, and PDFs over 96 pages in total. | "Maximum 8 reference files reached. Remove one before adding more.", "Choose files up to 48 MiB each.", "Choose up to 128 MiB of reference files in total.", "Add JPG, PNG, WebP or PDF files only." (by picker or drag and drop) and "1 duplicate file skipped."; PDFs over 96 pages are refused as they are added: "PDF references can have up to 96 pages in total across PDFs." A PDF the page cannot count (with a password, or damaged) is checked by the server when the analysis starts, or when a large quote is saved, and named (ER-10). The files already listed stay. | B | D | | `#imageUploadStatus` |
| UP-07 | Type in Known details, including more than 2,000 characters. | The text stays; it stops at 2,000 characters. | B | DM | | `#knownDetails` |
| UP-08 | Reset Draft on Upload, then Cancel; again, then Reset Draft in the dialog. | It asks "Reset this step? Your changes on this step will be lost." Cancel (or Escape, or a click beside the dialog) changes nothing. Reset Draft in the dialog clears the files and the later steps lock again. | B | D | | `#resetImagesButton`, `#resetDraftConfirmModal`, `#cancelResetDraftButton`, `#confirmResetDraftButton` |
| UP-09 | Next: Customer; Back on each later step. | Next moves one step on, Back one step back; Back is off on Upload. | B | DM | | `#sideNextButton`, `#sideBackButton` |
| UP-10 | On the copy only (it changes an old quote): on a quote that held PDFs over 96 pages in total before that limit, save, add a photo, then Duplicate Quote. | It still saves, takes the photo and duplicates. | B | D | | `#imageInput`, `[data-dashboard-panel-action="duplicate-session"]` |
| UP-11 | New Quote, add a picture and type in Known details. Close the tab, count to ten, open the app in a new tab and press New Quote. Press Next once, then Dashboard, then New Quote again. | The first New Quote opens the quote of the closed tab at Upload, with its picture and Known details, and says "This new quote was left in another tab. To start an empty one, press Dashboard, then New Quote." The line goes with Next. The second New Quote opens an empty Upload. | B | D | | `#newQuoteButton`, `#stepMessagePopup`, `#backToDashboardButton` |

### 4. Customer

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| CU-01 | Open Quote Pricing Reference; pick one. | It lists the workspace's pricing references; picking says "Selected. Continue to apply this pricing reference." and Reference basis shows its currency and tax. With no references at all (local server) it is off and says "No pricing references found. Please contact an admin or import a pricing reference in Settings before generating a quote." | B | DM | | `#profileSelect` |
| CU-02 | On a quote that already has Quote Basis or Output, pick another pricing reference and press Next: Cancel; then again, Continue and Clear. Repeat after adding a reference file on Upload. | "Apply changed pricing reference?" (or "Apply changed reference files?"): "This will clear the current Quote Basis and Output." Cancel keeps the old inputs and results. Continue and Clear applies them and clears Quote Basis and Output. | B | D | | `#quoteDependencyConfirmModal`, `#cancelQuoteDependencyConfirmButton`, `#confirmQuoteDependencyChangeButton` |
| CU-03 | Currency: each listed one, then Custom with `jpy`, then Custom with `12`. Exchange rate 1.35, then 0, -1, blank and `abc`; with it blank, refresh the page. With a unit price typed in Output, choose another currency; close the message with its X and choose again; then X that line in Quote Basis and choose again. | The currency and the rate (as FX) show on Output. Custom becomes `JPY`; digits are dropped. A rate of 0 or less, blank or text is refused: the field says "Enter an exchange rate above 0." and Next: Quote Company is off, its hover text naming "Exchange rate above 0"; after a refresh it is still blank and Next still off. A currency chosen while a price is typed goes back, every time, and the red message at the bottom right names the lines with their prices and says what to press (with Output closed, to confirm the quotation basis first); with the line X'd the currency is taken, and ticked again the line asks for a price. The reference currency keeps a rate of 1, also when a quote with USD at 1.35 goes back to it; the 1.35 is there again when USD is chosen again. A rate typed in the reference currency goes back to 1 with a message. | B | D | | `#quoteCurrency`, `#quoteCurrencyCustom`, `#quoteExchangeRate` |
| CU-04 | Tax GST, then VAT; Rate 9, then 101, then -1. | The label and rate show on Output, with the Total worked out with them at once; a rate above 100 or below 0 is held at 100 or 0, and the box says 100 or 0 once you leave it. | B | D | | `#quoteTaxLabel`, `#quoteTaxRate` |
| CU-05 | Fill Client name, Client address, Attention person, Attention title, Quote date, Quotation Title, Show name and Project number. Use B, I and U (and Ctrl+B, Ctrl+I, Ctrl+U) on some text, the Project number and the date. Give the address five lines and the client a long name in capitals. Then type the date with the year 27 and press Next. | Each value is kept. The formatting shows in the box and in the Excel. In the Excel and the PDF every address line has its own row, a long line goes on in the next row and no text is cut or covered. The year 27 is refused: Next asks for "Quote date with a year from 2000 to 2099". | B | DM | | `[data-rich-command="bold"]`, `[data-rich-command="italic"]`, `[data-rich-command="underline"]`, `[data-date-format-command="bold"]`, `[data-date-format-command="italic"]`, `[data-date-format-command="underline"]`, `#quoteDate`, `#showName`, `#clientNameEditor`, `#clientAddressEditor`, `#clientAttentionEditor`, `#clientTitleEditor`, `#projectTitleEditor`, `#projectNumberEditor` |
| CU-06 | Leave each required field empty in turn: pricing reference, Client name, Client address, Attention person, Attention title, Quotation Title, Show name, Quote date, Project number. | Next: Quote Company is greyed and its hover text names the missing field. Pressing it shows "This step is blocked. Complete Customer details: (the field). Code: NEEDS_INPUT." in the red popup, on every press, also after its X. | B | DM | | `#sideNextButton` |
| CU-07 | Fill everything; Next: Quote Company. | Quote Company opens; the Customer step is saved. | B | DM | | `#sideNextButton` |
| CU-08 | On a quote with Quote Basis, Reset Draft on Customer, then Cancel; again, then Reset Draft in the dialog. | It asks "Reset this step? Your changes on this step will be lost." It adds "This also clears Quote Basis and Output." Cancel (or Escape, or a click beside the dialog) changes nothing. Reset Draft in the dialog clears the Customer fields, Quote Basis and Output. | B | D | | `#clearCustomerButton`, `#resetDraftConfirmModal`, `#cancelResetDraftButton`, `#confirmResetDraftButton` |

### 5. Quote Company and company profiles

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| QC-01 | Open Current Profile; pick one; Load: Cancel; then Load. | It lists Profile Templates and Saved Profiles (your own and the shared ones only). Picking says `Selected "<name>". Click Load to apply it.` Load asks `Load "<name>"?` with "This will replace the current quote company fields." and `Unsaved edits in this section will be overwritten by "<name>" defaults.`; Cancel changes nothing; Load fills them and says `Loaded "<name>".` For staff, Delete Profile is greyed on a shared profile and does not say why. | B | DM | | `#presetSelect`, `#loadPresetButton`, `#cancelProfileLoadButton`, `#confirmProfileLoadButton` |
| QC-02 | Save New with an empty name, then `UAT Profile`; Save New again with the same name: Cancel; then Overwrite. | "Enter a reusable profile name before saving." Then `Saved "UAT Profile".` and it is listed. The same name asks `Overwrite "UAT Profile"?`; Overwrite replaces it. | B | D | | `#savePresetButton`, `#profileNameInput`, `#cancelProfileNameButton`, `#confirmProfileNameButton`, `#cancelProfileOverwriteButton`, `#confirmProfileOverwriteButton` |
| QC-03 | More Actions: Export Profile; Import Profile with the exported file, then with a JSON file that is not a profile; Delete Profile on `UAT Profile`: Cancel; then Delete; Delete Profile on a profile template. Open and close the menu with the keyboard too. | Export downloads `<id>.quote-company-profile.json`. Import offers it to save as your own copy; with the name of a profile you can change, it asks `Overwrite "<name>"?` first and Cancel keeps that profile; the wrong file says "This is not a company profile file. Choose a .json file saved with Export Profile." `Delete "UAT Profile"?` then Delete says `Deleted "UAT Profile".` and the quote's filled fields stay. A profile template says `Cannot delete "<name>"`: "Profile templates are read-only." | B | DM | | `#profileActionsMenuButton`, `#exportPresetButton`, `#importPresetButton`, `#importPresetFile`, `#deletePresetButton`, `#cancelProfileDeleteButton`, `#confirmProfileDeleteButton` |
| QC-04 | As staff, save and delete a profile of your own, then try to change a shared profile; as admin, look for another user's personal profile. | Staff manage their own profiles but cannot change a shared one (Delete Profile is greyed out for it). Nobody, admin included, sees another user's personal profile. | B | D | | `#presetSelect` |
| QC-05 | Header logo: click the box, and press Enter on it; choose a PNG, then a JPEG; then try a PNG of about 3 MB and a GIF renamed to `.png`. | The logo shows in the box. The picker offers PNG and JPEG only; the 3 MB PNG is refused at once with "Use a PNG or JPEG logo of 2 MB or less."; the renamed file is refused at once with the same message. | B | D | | `#headerLogoPreview`, `#headerLogoInput` |
| QC-06 | Fill Header details, Terms heading, Payment terms, Notes heading, Standard notes and every Signature field, with B, I or U on some; use a square header logo. | Each is kept and shows in the Excel and PDF. The logo ends above the text under it, on every page, and keeps its shape. | B | DM | | `[data-rich-command="bold"]`, `[data-rich-command="italic"]`, `[data-rich-command="underline"]`, `#headerDetailsEditor`, `#termsHeadingEditor`, `#paymentTermsEditor`, `#notesHeadingEditor`, `#standardNotesEditor`, `#quoteCompanyNameEditor`, `#companySignatoryEditor`, `#companyTitleEditor`, `#companyDateLabelEditor`, `#acceptanceTextEditor`, `#personLabelEditor`, `#stampLabelEditor`, `#dateLabelEditor` |
| QC-07 | Look for a quote template choice on Quote Company, as staff and as admin. | There is none: the template comes from the quote's pricing reference (PR-11). Making and downloading a quote works as usual. | B | D | | `#quoteCompanyPanel` |
| QC-08 | Reset Draft on Quote Company, then Cancel; again, then Reset Draft in the dialog. | It asks "Reset this step? Your changes on this step will be lost." Cancel (or Escape, or a click beside the dialog) changes nothing. Reset Draft in the dialog clears the Quote Company fields only: with USD, 0.74 and a tax of 8 on Customer, they and the total in Output stay. | B | D | | `#clearQuoteCompanyButton`, `#resetDraftConfirmModal`, `#cancelResetDraftButton`, `#confirmResetDraftButton` |
| QC-09 | Look at the Next button. | "Start Analysis" on a new quote; "Next: Quote Basis" once the quote has a Quote Basis. | B | DM | | `#sideNextButton` |
| QC-10 | Leave each required Quote Company field empty in turn: Header logo, Header details, Quotation Company, Acceptance text, Company signatory, Signatory title, Person label, Stamp label; press Start Analysis. | Refused: "Complete Quote Company details before starting analysis: <field>." | B | D | | `#sideNextButton` |
| QC-11 | Load `UAT Profile` in two browsers. In the first change Payment terms and Header details and save it under the same name; in the second change Standard notes and Header details and save it under the same name; Cancel, look, then save again. | The second save says "Not saved: a newer version of this company profile was saved after you loaded it. ..." and names Header details as changed in both. Quote Company then shows the first browser's Payment terms with the second's own changes. The save after that keeps all of them. | B | D | | `#savePresetButton`, `#cancelProfileNameButton`, `#confirmProfileOverwriteButton` |

### 6. Analysis

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| AN-01 | On a quote at Quote Company, Reset Draft on Upload (and Reset Draft in its dialog), then try to open Quote Company and Start Analysis. | Customer and every later step lock with "Add reference files before opening this step.", so analysis cannot start (the app's own refusal is "Add at least one reference file before starting analysis."). No AI call is made. | B | D | | `#sideNextButton` |
| AN-02 | Start Analysis, then Cancel. | The "Start Analysis" dialog says analysis cannot be stopped once it starts and offers Run High Quality (3 credits), Cancel and Run Analysis (1 credit). Cancel closes it with no AI call. | B | DM | | `#analysisConfirmModal`, `#analysisConfirmCancelButton` |
| AN-03 | `$` Run Analysis on synthetic booth images with Known details "Booth is 8 m x 9 m, 2 open sides". | "AI analysis running." with "This will take about 10 to 15 mins." and the elapsed time, then the Quote Basis draft, with no AI spend line on Quote Basis or Output. The stated size is used. | B | D | | `#analysisConfirmStartButton` |
| AN-04 | `$` Run High Quality on the same quote, after the owner's OK on its cost. | As AN-03, with the High Quality cost. | A | D | | `#analysisConfirmHighQualityButton` |
| AN-05 | `$` Re-Analyse on Quote Basis after deciding some lines, typing a price in Output on one line and giving another new words and then a price. Do it again after Reset Draft on Quote Basis. | The Start Analysis dialog opens; afterwards every line is back at Confirm, Project management fee and Waste disposal too, and no line is doubled. Every line reads as the analysis writes it, also the one given new words. After Confirm the typed prices are still there where the analysis wrote the line as before (section, words, unit and item). Analysis Findings names the line whose new words were replaced, with its price and those words ("Re-Analyse put its own words or section back and kept the price given for yours: ..."); a line written with other words, section, unit or item, or given other words with Re before, whose price was not kept ("Re-Analyse wrote the line anew ..."); and a line that is gone ("Re-Analyse found no line for ..."). An analysis that fails changes no decision. | B | D | | `#analyseAgainButton` |
| AN-06 | `$` Answer the clarification questions, if the draft asks any, and Generate final Quote Basis (a new paid analysis). | Quote Basis and Output stay locked until every question is answered; then the final draft shows. | B | D | | `#clarificationForm`, `[data-clarification-index]` |
| AN-07 | Analyse a booth whose parts have names such as Cookie Counter, Token Desk or Password (a local synthetic server may stand in for a paid analysis). | Quote Basis shows every section with its lines and prices, also after a refresh, and the Excel is made. "AI analysis running" goes. | B | D | | |

### 7. Quote Basis

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| QB-01 | Look at the draft. | "Quote Basis" with the review and output line counts, the legend, the Detected booth card when a size is known, and the Matched, Review and Unmatched groups of blocks. Each line has its text, a quantity with its unit, a tick, an X and Re; each block has its own tick and X. Estimated sizes carry "Est.". Areas say `sqm`. The booth profile is information, never a quote line. A note (an assumption or a fact to confirm) keeps its full words, also a size in them, and its quantity button says "Note". | B | DM | H | `#basisReviewSurface`, `[data-revise-line-index]` |
| QB-02 | Tick a line, X another, then tick the X'd one. | Each changes at once (record the time per click). | B | DM | | `[data-basis-tag="Include"]`, `[data-basis-tag="Exclude"]` |
| QB-03 | A block's tick, then its X. | Every review line in that block changes together. | B | DM | | `[data-basis-section-action="Include"]`, `[data-basis-section-action="Exclude"]` |
| QB-04 | Tick an AI proposal line (one not in the pricing reference). | It is accepted as a custom line. | B | D | | `[data-basis-tag="Custom"]` |
| QB-05 | Use a line's possible pricing-reference match. | The line takes that match. | B | D | | `[data-basis-section]`, `[data-basis-line-index]`, `[data-basis-possible-match-index]` |
| QB-06 | Click a quantity, type a new one, press Enter; another, press Escape; a third, click away mid-edit; a fourth, type `none` and click away. On a line that says "Note", type `2 nos`. Reopen the quote. | Enter and clicking away keep the new value; Escape restores the old one; `none` is put back and a note says it was not entered and what to enter; the note now shows 2 nos and is a quote line; the kept values are there after reopening. | B | DM | | `[data-basis-quantity-edit="1"]`, `[data-basis-section]`, `[data-basis-line-index]`, `.basis-quantity-input` |
| QB-07 | On a new quote, find Project management fee and Waste disposal: tick one, X the other; Dashboard; Modify quote; Reset Draft (and Reset Draft in its dialog). | Both start at Confirm. The tick includes it at no charge (Included); X leaves it out. Both are kept on reopen; Reset Draft returns both to Confirm. | B | D | | `[data-basis-tag="Include"]`, `[data-basis-tag="Exclude"]`, `#resetQuoteBasisButton` |
| QB-08 | `$` With a booth size in Known details: on the "Booth size update" card, Discard; Re-Analyse (a paid analysis, as AN-05); then, with the new card unanswered, open the quote again from the Dashboard in another browser; then Apply. | Discard keeps the current size. The unanswered card is there again in the other browser. Apply sets the booth and floor lines to the Known details size, which stays after Reset Draft and reopening. Analysis Findings names each line it resized, and each line as large as the old booth that it left as drafted because it may not be the floor (such as a wall). A line that was ticked and whose size Apply changed needs one more tick; the others keep theirs, but for the next kind. A line whose item name holds a size the new booth passes (such as "up to 72 sqm", "up to 8m x 9m - 72 sqm" or "up to 20ft x 20ft") loses that price and its tick, is named, and offers the item again first, also where the item is sold by the lot or the piece, or staff chose it before Apply. A price staff typed stays, and so does the price of a range ("36 - 72 sqm") while the booth moves inside it, but not once the booth leaves a size at its end. The line keeps the item's name, with any detail added through Re behind it. | B | D | | `[data-known-details-size="discard"]`, `[data-known-details-size="apply"]` |
| QB-09 | Confirm Quotation Basis with a line still at Confirm, also after the Re-Analyse of AN-05 on a quote that already has an Excel; with a quantity left blank that cannot be filled; with a clarification question unanswered. | Refused with "Rows need a decision. Resolve all review lines before confirming quotation basis.", "Enter a quantity for every line before confirming quotation basis." and "Answer all clarification questions before confirming quotation basis." With lines at Confirm, each press goes to and marks the first of them from the top, through Matched, Review and Unmatched. Press Confirm again: the same reason shows on every press, also after its X, in the red popup at the bottom right, never "AI analysis blocked." It closes once nothing is left to decide. The first reason also shows when the page itself does not check (a page opened before an update): the server refuses it and nothing is saved. | B | D | | `#sideNextButton` |
| QB-10 | Resolve every line; Confirm Quotation Basis. | "Preparing Output", then Output with one row per included line. Every row has a quantity and a unit: 1 nos where the line had no size, and the typed size on a note that was given one. A line that still says "Note" has no row. | B | DM | | `#sideNextButton` |
| QB-11 | Reset Draft on Quote Basis, then Cancel; again, then Reset Draft in the dialog. | It asks "Reset this step? Your changes on this step will be lost." Cancel (or Escape, or a click beside the dialog) changes nothing. Reset Draft in the dialog takes every line back to the first analysis draft; what was typed in Output comes back with the next Confirm, except on a line that Confirm finds changed. | B | D | | `#resetQuoteBasisButton`, `#resetDraftConfirmModal`, `#cancelResetDraftButton`, `#confirmResetDraftButton` |
| QB-12 | On a generated quote: tick again lines that were X'd when it was saved, change a quantity, then Dashboard. | The changes save and the Dashboard opens; reopening shows them. | B | D | | `[data-basis-tag="Include"]`, `#backToDashboardButton` |
| QB-13 | `$` Analyse a new quote whose Known details say "Booth is 6 m x 6 m" (the same as the default size). | The "Booth size update" card offers 6 m x 6 m. After Apply the size is used as stated in Known details and no line says "Booth size defaults to 6m x 6m because no clear dimensions were found". | B | D | | `#basisReviewSurface` |
| QB-14 | On a draft with a "Possible duplicate" note under Analysis Findings (a local synthetic server may stand in for a paid analysis): X one of the two lines it names; tick it back; change one line's quantity; then Reset Draft, and Reset Draft in its dialog. | The note says how many lines read the same, with their quantity. It goes when one is X'd, returns when it is ticked back, goes when the quantities differ, and is back after Reset Draft. Every line keeps its row throughout. | B | D | | `#basisReviewSurface`, `[data-basis-tag="Exclude"]`, `[data-basis-quantity-edit="1"]`, `#resetQuoteBasisButton` |
| QB-15 | On a draft with more than 200 lines (a local synthetic server may stand in for a paid analysis): tick every block; Confirm Quotation Basis; Generate; Dashboard; Modify quote; Duplicate. | No message about a number of rows. Output, the Excel, the reopened quote and the copy each hold every line, with its price. A change asked of Re is shown and can be applied. | B | D | | `[data-basis-section-action="Include"]`, `#sideNextButton`, `#backToDashboardButton` |
| QB-16 | On a finished quote with a price typed in Output, a line set to Included and one left to price later: as admin change its pricing reference's currency (delete the list, then import it again under the same name in the other currency); open the quote, choose the reference again on Customer and press Next; look at its Dashboard card; then Confirm Quotation Basis twice, type the price again and Download Excel. | The card shows no amount until the new prices are in. The first Confirm stays on Quote Basis and names the typed price with its old amount and currency ("... no longer count"); the second goes on. That line reads "???" until a price is typed, the Included line stays Included and the other stays at "Price to be discussed". The Excel is in the new currency. | A | D | | `#sideNextButton`, `#stepMessagePopup` |

### 8. Revise a line (Re)

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| RE-01 | Re on a line; close with x; open again and click outside the panel. | "Revise basis line" opens with the line as context; both close it with no change. | B | DM | | `[data-revise-section]`, `[data-revise-line-index]`, `#basisChatCloseButton`, `[data-basis-chat-close]` |
| RE-02 | `$` Ask about the line (for example "what does this line cover?"), then something unclear (for example "size not correct"), then a change (for example "make this 4 m wide"); Discard the proposal. Then press Send with an empty box, and paste more than 1,000 characters. | Every message waits for the AI. The question gets an answer and the unclear one a question back, both with Apply off; the change shows a preview of the whole row with Discard and Apply. Discard leaves the line as it was. An empty box sends nothing; the box stops at 1,000 characters. If a reply cannot be used: "The AI reply could not be used, so the line was not changed. Please say the change another way. To change the quantity, you can also click it on the line and type it." | B | D | | `#basisChatPrompt`, `#basisChatSendButton`, `#basisChatKeepButton`, `[data-basis-chat-action="discard"]` |
| RE-03 | `$` Ask again and Apply; Confirm Quotation Basis. | The line changes in Quote Basis and its Output row follows. A price the row already held is kept. | B | D | | `#basisChatApplyButton`, `[data-basis-chat-action="apply"]` |
| RE-04 | `$` On a generated quote, Re on a line and Apply, then open Output. | The Output row follows the revised line; a line ticked back keeps its tick. | B | D | | `#basisChatApplyButton` |

### 9. Output

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| OUT-01 | Look at the header. | The status pill (Draft, Confirm Quote Basis while Quote Basis has edits not yet confirmed, Needs pricing or Ready), the pricing reference name, currency, tax, FX and the number of approved lines match the Customer step and the rows. Ready shows only when every row has a size and a price (or is Included). With lines priced later, the total is labelled "Total excl. N lines" ("Total excl. 1 line" for one), else "Total". | B | DM | | `#outputStatusPill`, `#outputSourceLabel`, `#outputTotalLines` |
| OUT-02 | Look at the table; Sort by each of Pricing Reference, Category A-Z, Name A-Z, Category + Name. | Section, Description, Quantity, Unit, Reference price, FX, Quoted unit price, Amount and Actions; each sort reorders the rows on the screen only: the quote, its total and its files stay as they are, and a message that names a row uses its number on the screen. At 375 px the table scrolls inside its box, not the page. | B | DM | | `#outputSortMode`, `#pricingMatchesBody` |
| OUT-03 | Click a quoted unit price, type a new one, press Enter; another, press Escape. Then click a row's Section, Description, Quantity and Unit, change each and press Enter (in Description press Tab: Enter only adds a line there); do this once on a priced row and once on an Included row (such as Project management fee). | Enter keeps the price and the amount becomes quantity times price, with no FX on a custom price. Escape restores the old one. The new section, description, quantity and unit are kept and the amount follows the quantity. A new section, description or unit asks for the row's price again, except on an Included row (such as Project management fee), which stays Included. | B | D | | `[data-output-label]`, `[data-output-edit-field]`, `[data-output-row]`, `[data-output-edit-field="unit_price_override"]`, `[data-output-price-entry="quote"]`, `.output-unit-price-editor` |
| OUT-04 | In the price editor, Included. | The row reads Included and adds nothing to the total. | B | D | | `[data-output-included-action="true"]` |
| OUT-05 | In the price editor, Use reference price, on a row with a catalogue price and on one without. | The catalogue price returns; without one the button is off and says "Catalogue price unavailable". | B | D | | `[data-output-reference-action="true"]` |
| OUT-06 | Del on a row: Cancel; then Delete. | "Delete output row?" Cancel keeps it; Delete removes it and the totals follow. | B | D | | `[data-output-delete-row]`, `#cancelOutputDeleteButton`, `#confirmOutputDeleteButton` |
| OUT-07 | Type `abc` as a price and press Enter; type `-5` and press Enter; then leave a row with no price. | The price editor refuses `abc` and `-5` with "Enter a nonnegative price with exact cent precision, or cancel with Escape." and keeps the old price. Enter says it in the red popup too, and so does each press of Download Excel, View PDF, Back or Back to Dashboard while the refused price is open; the page goes back to that price box, and Escape takes the refused price away. A row with no price: Download Excel and View PDF stay off, hovering either says "Price every row first.", and the review messages name the row ("Row N: Unit price is required.", or the row's pricing review message). | B | D | | `#pricingReviewMessages`, `#sideDownloadButton` |
| OUT-08 | Type a quantity on Output; Reset Draft, then Cancel; again, then Reset Draft in the dialog. | It asks "Reset this step? Your changes on this step will be lost." Cancel (or Escape, or a click beside the dialog) changes nothing. Reset Draft in the dialog takes the rows back to the first Output. | B | D | | `#resetOutputButton`, `#resetDraftConfirmModal`, `#cancelResetDraftButton`, `#confirmResetDraftButton` |
| OUT-09 | Add up the amounts. | Subtotal is the sum of the amounts, tax is the rate times the subtotal, and the grand total is their sum, to the cent. | B | D | | `#pricingMatchesBody` |
| OUT-10 | On Output, change one row's description and type its price, and change the quantity on two others. Back to Quote Basis, change nothing, Confirm Quotation Basis again. Then back again, change the size there of one of the rows whose quantity you typed, and Confirm Quotation Basis again. Last, delete one row in Output, X the line of the row you re-worded, Confirm, tick that line back in and Confirm. | After the first Confirm every row reads as you left it. After the second, Output follows the size changed in Quote Basis and a message above the rows names that row: "Quote Basis changed, so what was typed in Output was replaced for "..." (Quantity). Check this row." The other rows still read as you left them. At the end the re-worded row is back with your words and price, and the deleted row is still out. | B | D | | `#sideBackButton`, `#sideNextButton` |

### 10. Excel and PDF

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| XP-01 | Download Excel. | "Regenerating Excel": "Building the workbook from the current reviewed rows.", then the page downloads `quotation.xlsx` and closes the box by itself. No "Excel ready" box follows: that one shows only when the page was refreshed while an Excel was being made. Press it again with nothing changed: the same file comes at once, with no new run. After a changed price, tax, company profile, pricing reference or quote template it is a new file. Record both times. | B | DM | | `#sideDownloadButton`, `#excelGeneratingModal`, `#excelGeneratingActionButton`, `#excelGeneratingCloseButton` |
| XP-02 | View PDF. | "Generating PDF": "Building the workbook first, then preparing its PDF export.", then "PDF ready": "Your PDF is ready. Click Open PDF to view it in a new tab." Close comes before Open PDF; Open PDF opens it in a new tab. Record the time. | B | DM | | `#sideViewPdfButton`, `#excelGeneratingActionButton`, `#excelGeneratingCloseButton` |
| XP-03 | Read the Excel as a file. | Header logo and details sit inside the print area; table headers bold; quantities centred; amounts with thousands separators and two decimals; totals are live formulas equal to the app's totals; Included rows say Included; X'd rows are absent; exclusions are listed before the terms; notes and signature follow. | B | D | | |
| XP-04 | Open the Excel in desktop Excel. | It opens with no repair prompt, fits A4 when printed, and looks right. | A | D | H | |
| XP-05 | Generate with a pricing reference tagged to a saved template (PR-11) and with one left on "Default". | Each Excel follows its pricing reference's template; the totals and rows are the same in each; the untagged one comes out in the workspace default. | B | D | H | `#pricingReferenceTemplateSelect` |
| XP-06 | Read the PDF. | The same rows and totals as the app; no blank page; the signature follows the notes. | B | D | | |
| XP-07 | Open the PDF on a real phone. | It opens and reads well. | B | M | H | |
| XP-08 | Generate the quote without pressing View PDF. | No PDF is made; the Dashboard's PDF link says "PDF unavailable". | B | D | | `.dashboard-export-link` |
| XP-09 | On the copy only (it changes an old quote's files): export again a quote made before templates. | The Excel comes out in the workspace default, with the same rows and totals; the total may be 1 cent higher than in the old file. | B | D | H | `#sideDownloadButton` |

### 11. Settings: pricing references

Settings is for admins. Run these as admin, with `UAT Catalogue` made in this
run; never change or delete a pricing reference the run did not make.

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| PR-01 | Settings as admin; close with x, Cancel and a click outside; open again. | "Settings" opens on Pricing Reference, Manage. Each way closes it. | A | DM | | `#settingsButton`, `#settingsPricingTab`, `#pricingReferenceManageTab`, `#pricingReferenceCloseButton`, `#pricingReferenceCancelButton`, `[data-pricing-reference-close]` |
| PR-02 | Settings as staff. | The button is off with "Only admins can open Settings."; if Settings is reached, "No access" says the role cannot create, edit, import, delete or save pricing references, and Quote Templates is off with "Only admins can change quote templates." | S | D | | `#settingsButton`, `#pricingReferenceNoAccess` |
| PR-03 | `$` Import: Choose File with a synthetic 4-row CSV (section, description, unit, cost, markup), then a synthetic .xlsx and a .md. | "Preparing import preview" with the elapsed time, then the preview: "No missing required info detected" or "Needs attention" with each problem (missing columns, rows that need edit, skipped rows with the reason, name already exists), and Review N Rows. Name, tax label, tax rate and currency appear only after every row that needs an edit is fixed in Review N Rows (PR-05), not with the first preview. | A | D | | `#pricingReferenceImportTab`, `#pricingReferenceFile`, `#pricingReferencePreview`, `#pricingReferenceMetadataSetup` |
| PR-04 | `$` Fill name `UAT Catalogue`, tax GST 9, currency SGD (and Custom with a 3-letter code); Save Reference. Then import again with the same name. | Save Reference stays off, and says why on hover, until the rows and fields are valid; then "Saved successfully." and the reference is listed in Manage and on Customer. The same name is refused: `A pricing reference named "UAT Catalogue" already exists. ...` | A | D | | `#pricingReferenceName`, `#pricingReferenceTaxLabel`, `#pricingReferenceTaxRate`, `#pricingReferenceCurrency`, `#pricingReferenceCurrencyCustom`, `#pricingReferenceSaveButton` |
| PR-05 | Review the imported rows: edit a row, Add Row, Remove a row, Undo, Done. | "Review Imported Rows" lists Section, Description, Unit, Cost, Markup, Remarks, Status and Actions. Each change shows at once; Undo reverses the last; after a row's Section is changed, the next edit and Remove still act on that row; Done returns to Settings. Status reads OK, or what is missing (for example "cost required", "markup must be above 0"). | A | DM | | `[data-pricing-reference-table-open]`, `#pricingReferenceAddRowButton`, `[data-pricing-reference-remove-row]`, `[data-preview-field]`, `[data-preview-row]`, `#pricingReferenceUndoButton`, `#pricingReferenceTableCloseButton`, `[data-pricing-reference-table-close]` |
| PR-06 | `$` Manage: pick `UAT Catalogue`, Review its rows, change a cost, type the remark `Our price excluding supplier A rebate` on a row, Save Changes; reopen. | The box says "No unsaved changes." and Review lists the rows ("N editable pricing rows"); the button reads Save Changes; the change is kept after reopening, and the remark is still under Remarks, not in the Description. | A | D | | `#deletePricingReferenceSelect`, `[data-pricing-reference-table-open]`, `#pricingReferenceSaveButton` |
| PR-07 | Manage: Export Selected. Import: Download Template. | Export downloads `UAT Catalogue` as an Excel workbook that imports again; Download Template downloads `pricing-reference-template.xlsx`. Each button shows only on its own tab. | A | D | | `#exportPricingReferenceButton`, `#pricingReferenceTemplateButton` |
| PR-08 | `$` Use `UAT Catalogue` on a new quote (Customer, CU-01) and analyse. | Reference prices on Output come from `UAT Catalogue`'s rows. | A | D | | `#profileSelect` |
| PR-09 | Manage: Delete on `UAT Catalogue`: Cancel; then Delete. Then pick a built-in or default reference. | `Delete UAT Catalogue?`: "This removes the saved pricing reference from this workspace. Existing quotes already generated from it are not changed." Cancel keeps it; Delete removes it from Manage and from Customer. Delete is off for built-in and default references, saying why. | A | D | | `#deletePricingReferenceButton`, `#cancelPricingReferenceDeleteButton`, `#confirmPricingReferenceDeleteButton` |
| PR-10 | Import a file of the wrong type, a file over 10 MB, an empty (0-byte) CSV, and a CSV with only the template's header row (from Download Template) and no rows. Do not use a file with other columns: that goes to the paid AI import. | "Upload a .xlsx, .csv, or .md pricing reference file.", "Pricing reference file is larger than 10 MB.", "This file has no rows to import." for the empty file and the header-only CSV, each with no AI call; nothing is saved. | A | D | | `#pricingReferenceFile` |
| PR-11 | Manage: pick `UAT Catalogue`; set Quote template to `UAT Template` with the mouse; then with the keyboard step to "Default (...)" and press Enter; step again and press Escape. Pick a built-in reference. | The list starts with "Default (<workspace default>)", then the templates. A pick saves at once: "Saved", `Quotes priced with "UAT Catalogue" now use UAT Template.`, "Quotes already made keep their files. The next Excel or PDF uses this template." Arrow keys only preview; Enter saves; Escape goes back. A built-in reference cannot be tagged ("Not available"). After the tagged template is deleted (QT-08) the box says "Template deleted" and its quotes use the workspace default. | A | DM | | `#pricingReferenceTemplateSelect` |
| PR-12 | `$` Open `UAT Catalogue` in Manage in two browsers. In the first change the cost of one row and press Save Changes; in the second change that cost to another amount and the cost of a second row, press Save Changes, look, then press it again. Then change a cost in the first and Delete in the second. | The second save says "Not saved: a newer version of this pricing reference was saved after you opened it. ..." and names the row both changed with both costs; the rows show the second browser's changes on the newest version, the names stay while rows are corrected, and the next press saves them. The delete says "Not deleted: a newer version ..."; Save Changes still works after Cancel; pressing Delete again deletes it. | A | D | | `#pricingReferenceSaveButton`, `#deletePricingReferenceButton`, `#confirmPricingReferenceDeleteButton` |

### 12. Settings: quote templates

Run as admin with templates made in this run. Only QT-10 changes the workspace
default, and only on the copy: all staff share it. On live, check at the end
that it is the template it was before the run.

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| QT-01 | Settings, Quote Templates. | "Quote templates" lists Standard (Built in) and the saved templates, each with how many pricing references use it ("Used by N pricing references" or "Not used by any pricing reference yet"; untagged ones count for the default), the Default badge on the workspace default, and "N of 10 saved". Loading shows "Loading templates..."; a failed load shows "Templates could not be loaded." with Try again. | A | DM | | `#settingsTemplatesTab`, `#qtList`, `#qtCounter`, `#qtListRetry` |
| QT-02 | Make a copy on Standard; clear the name, then try to type 61 characters, then the name of another template, then `UAT Template`; Save template. | The editor opens as `Copy of Standard`. "Give the template a name."; the name box stops at 60 characters; "Another template already has this name." Save template then says `"UAT Template" is ready to tag to a pricing reference in Pricing Reference > Manage.` and it is listed. | A | DM | | `#qtNameInput`, `#qtSaveButton` |
| QT-03 | New template; make a change; Cancel; All templates. | After a change the footer says "Unsaved changes" and Cancel becomes Discard changes with "Your unsaved changes will be lost."; nothing is saved. | A | D | | `#qtNewButton`, `#qtCancelButton`, `#qtBackButton` |
| QT-04 | In the editor: Page style (font, text size, text and heading colour, column widths, Hidden, Add column, Remove column); click each block (Logo, Company details, Client details, Quote date, Project title, Item table, Totals, Free text, Terms, Notes, Signature, Acceptance) and change its position, order (by drag too), size, logo width and the item table's columns, headings and alignment; click a column letter and press a block under Used by; drag a column edge on the ruler; Whole page, zoom in and out. | The side panel shows the selected item's settings; changes show on the page at once; the column width follows the drag; a block under Used by is selected and shown; zoom runs from 30% to 150% and changes the view only. At 375 px, tapping a block or a column letter edits it and the page scrolls sideways inside its box. | A | DM | H | `#qtPaperWrap`, `#qtSide`, `#qtZoomFit`, `#qtZoomIn`, `#qtZoomOut`, `[data-fk]`, `[data-fk="chid"]`, `[data-fk="up"]`, `[data-fk="down"]`, `[data-col]`, `[data-block]`, `[data-block-type]`, `.qt-col-letter`, `.qt-chip` |
| QT-05 | Make the logo wider than its space, the columns too wide for the page, Totals above the item table, and a block only on hidden columns; Save template; press the status button; press Done to show the page style and press a problem in its list. Then mend them and give the Quantity column a heading of about 30 letters. | Each problem is marked in red with a plain message (for example "The columns are too wide to fit across the page. Make some narrower." and "Totals must come after the item table. Move it down."). The status button reads "N things to fix" and jumps to the first; a problem in the page style list selects its block and shows it; Save says "Fix the N items marked in red, then save." and saves nothing. The long heading is named beside the buttons ("The heading "..." is wider than its column and will be cut in print. Shorten it or widen column B."), and the template can still be saved. | A | D | | `#qtStatus`, `#qtSaveError`, `.qt-problem` |
| QT-06 | Preview Excel and Preview PDF. | "The sample Excel file was downloaded." and "The sample PDF was downloaded." (`quote-template-preview.xlsx` and `.pdf`), each the template filled with sample data. | A | D | H | `#qtPreviewExcel`, `#qtPreviewPdf` |
| QT-07 | Edit `UAT Template`, change a label to `=1+1`, Save template. | It saves; the label shows as text in previews and quotes (RU-04). | A | D | | `#qtSaveButton` |
| QT-08 | On `UAT Template` (tagged to `UAT Catalogue` in PR-11): Edit; the more menu's Make a copy, then Delete (Cancel, then Delete template). | Edit opens it; the copy opens in the editor. `Delete "UAT Template"?` says how many pricing references use it and that they switch to the workspace default. Delete template removes it; quotes already made keep their layout, and the next quote priced with `UAT Catalogue` uses the workspace default with the note "The template tagged to this pricing reference was deleted, so the default template was used." | A | DM | | `#qtMore-*`, `#qtDeleteCancel`, `#qtDeleteConfirm` |
| QT-09 | On the copy only (a full list stops staff saving theirs): save templates up to the limit (10 unless the workspace sets another). | "Limit reached." with "You have 10 saved templates, the most a workspace can keep. Delete one to add or copy another." New template turns off; Make a copy turns off and hovering says "You have 10 saved templates. Delete one first." Delete the extra ones afterwards. | A | D | | `#qtNewButton`, `#qtLimitMessage` |
| QT-10 | On the copy only (staff share the default): save a template `UAT Default`; the more menu's Make workspace default on it; make `Standard` the default again; make `UAT Default` the default once more and Delete it. | Make workspace default says `"UAT Default" is now the workspace default. Pricing references without their own template use it.`, moves the Default badge, and Manage's "Default (...)" choice follows. The delete dialog says "It is the workspace default, so Standard becomes the default.", and the badge is back on Standard. | A | DM | | `#qtMore-*`, `#qtDeleteConfirm` |

### 13. Reopen, reload, another browser and the recovery copy

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| RO-01 | Reload the browser on each step of a run quote, with an unsaved edit on the step. | The same step opens with every input, decision and price, the edit included. Only when the quote was changed elsewhere meanwhile and no longer goes that far (Quote Basis changed and not confirmed, or no reference files left) does its furthest step open. | B | D | | |
| RO-02 | Dashboard, then Modify quote, on quotes left at Customer, Quote Basis and Output. | Each opens at the step its work has reached, with the same rows and totals. Looking at another step does not move that, and a quote whose Confirm was taken back opens at Quote Basis. A generated quote opens at Output with its rows and Download available. | B | DM | | `[data-dashboard-panel-action="modify-session"]` |
| RO-03 | Sign in with the same login in another browser (or a private window) and open a run quote. | The saved quote opens with what the server holds: same steps, rows and totals. | B | D | | |
| RO-04 | With the same run quote open in two browsers, change a price in one, then in the other. Also start an analysis in the second, then open the quote in the first and save a change there while it runs (a first browser that had it open before is the one told). On a quote made for this, delete it in the first browser, then change a line in the second. | The second shows "Quote not saved" at once: "This quote changed in another tab or session. Reopen it to see the latest version, or save your work as a new quote. ...", with Close, Reopen and Save as a new quote. Save as a new quote opens a new quote holding the second browser's work (a finished analysis included) and says "Saved as a new quote, Ref ...". Reopen shows the first browser's change. After Close, Back to Dashboard asks again; Logout asks "Log out and lose this work?" first, and Cancel there shows "Quote not saved" again; nothing is left behind. The server keeps the first change. For the deleted quote it says "This quote is no longer in the Dashboard: it was deleted, or you can no longer open it. ..." at once, with Close and Save as a new quote, without Reopen. | B | D | | `#excelGeneratingModal`, `#reopenQuoteButton`, `#saveAsNewQuoteButton` |
| RO-05 | Make an edit (a tick, a size, a file or a Reset Draft), wait 3 seconds, close the tab, sign in again and Modify the quote. | The edit is there. Closed sooner than that, the last edit may be missing, or the "Quote not saved" dialog says to reopen the quote; the saved quote is never overwritten by an older copy. | B | D | | |
| RO-06 | On the copy only: Modify a quote of your own saved on live, then Next in Customer. | Quote Basis is locked ("Click Next in Customer to save this step before continuing.") until Next in Customer; then every step opens. Only this copy lock is expected (runbook step 8.2). | A | D | | `#sideNextButton` |
| RO-07 | Open a quote saved by the release now on live, made before the standard rows existed. | It opens where it was left; no standard rows are added; its totals are unchanged. | A | D | | |
| RO-08 | Go to a later step through the rail while a step is locked. | The rail button is off and its hover text says what to do first (for example "Confirm Quotation Basis before opening Output."). | B | DM | | `#customerDetailsButton`, `#quoteCompanyButton`, `#quoteBasisButton`, `#outputButton` |

### 14. Feedback

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| FB-01 | Feedback in the top bar, where shown (it is hidden for signed-in staff, then N/A): Cancel; then fill Report type, Short title, Description, Impact, the optional fields and Manual reference, untick the diagnostic link, and Submit feedback. | "Report a quote issue" opens. Cancel closes it. Without a title and description it says "Add a short title and description before submitting." Submit shows "Feedback submitted. Support reference: ..." and clears the text fields. Use synthetic text only. | B | DM | | `#feedbackButton`, `#feedbackForm`, `#feedbackCategory`, `#feedbackShortTitle`, `#feedbackMessage`, `#feedbackExpectedResult`, `#feedbackActualResult`, `#feedbackReproductionSteps`, `#feedbackImpact`, `#feedbackManualReference`, `#cancelFeedbackButton`, `#submitFeedbackButton`, `#feedbackIncludeLink` |

### 15. Errors and refusals

Force each where it can be done safely (offline browser, a second sign-in, a
synthetic file); otherwise record NOT RUN.

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| ER-01 | Make a change with the browser offline, then online again. Also press Next on a filled Customer step while offline, and again right after changing the quote date, and Start Analysis on Quote Company while offline. | "Quote not saved": "The connection was interrupted, so this page cannot tell whether your last change was saved. Please try again. Code: CONNECTION_LOST." The change saves once online. Next on Customer shows the same dialog every time. Start Analysis shows "AI analysis failed." in the red popup at the bottom right, which stays until you press its X. | B | D | | `#excelGeneratingModal`, `#stepMessagePopupClose` |
| ER-02 | Save after the session ended (as SI-08). | "Quote could not be saved. Please sign in again and try again.", the sign-in form with the ended note, or "Signed out" after a Logout in the same browser; nothing is lost. | B | D | | |
| ER-03 | Any failure message. | It is plain, carries a support reference where the server gave one, and ends with its code ("Code: ..."), one of those in [Error codes](error-codes.md). Try a .txt in Upload, a .json that is not a profile in Import Profile, and a .txt in Pricing Reference > Import: each says why in the popup. It shows no internal names, stack traces, keys or file paths. Step messages show in one popup at the bottom right, above Back and Next: an error is red and stays until you press its X (or Escape), its cause is fixed, or you open the Dashboard; a closed analysis or pricing review error does not come back until its cause changes, and any other error shows again on the next failure. A warning is amber and fades by itself. | B | DM | | `#stepMessagePopupClose` |
| ER-04 | Analysis fails (when it happens in the run). | The red popup at the bottom right: "AI analysis failed. Please try again. Contact support if this keeps happening." with a support reference and "Code: ANALYSIS_FAILED."; it stays until you press its X, and goes when the next analysis starts. The quote stays as it was. If it already had lines (Re-Analyse), they stay and Confirm Quotation Basis works on them as before. If it was the quote's first analysis, Confirm Quotation Basis says the same failure again, with the same reference, on every press, also after its X, and its hover text says it too; after a refresh it says "There is no quotation basis to confirm yet. Press Re-Analyse to run the analysis." | B | D | | `#stepMessagePopupClose` |
| ER-05 | The Dashboard list cannot load (offline). | "Quote sessions unavailable" with "The connection was interrupted. Check your internet connection, then try again.", a support reference and "Code: CONNECTION_LOST.", and the count line reads "Sessions could not be loaded."; both stay until the list loads again. | B | D | | `#dashboardErrorState` |
| ER-06 | Act while the app is busy (press Next twice fast, or Download during a save). | The second press does nothing; nothing runs twice. | B | D | | |
| ER-07 | `$` Run Analysis on a PDF that is not a booth render, such as a quote template preview or a page that only lists a booth's items. | The red popup: "Please upload the booth render images first so I can analyze the design and prepare the quote. This analysis was still charged." with a support reference and "Code: DESIGN_REQUIRED.", not "Failed"; it stays until you press its X. | A | D | | `#stepMessagePopupClose` |
| ER-08 | Delete the company profile a test quote used (QC-03), open that quote at Output and press Download Excel. Then go Back to Dashboard, open the quote again and press Re-Analyse. | The red popup: "Select a valid company profile before generating a quote. Code: PROFILE_UNAVAILABLE." It stays until you press its X; no file downloads, and the quote stays Generated with its total and its earlier Excel. Re-Analyse: "AI analysis blocked. Choose a company profile under Current Profile before starting analysis. Code: NEEDS_INPUT.", with no start window. | A | D | | `#sideDownloadButton`, `#stepMessagePopupClose` |
| ER-09 | Open a run quote in two tabs. In one, Generate the quote again; in the other, press Download Excel in the "Excel ready" dialog it showed earlier, or the Dashboard's XLSX link, before reloading. Also open that older View PDF link in a tab, and press Download Excel with the browser offline. | The red popup: "This file is no longer available: a newer file replaced it, its pricing reference changed, or the quote was deleted. Open the quote again to get a current file. Code: NOT_FOUND.", over the Dashboard too; no file is saved. The older PDF tab reads the same words, not code-like text. Offline: "The file could not be downloaded. Please try again. ..." with a reference and "Code: CONNECTION_LOST." Each press says it again, also after its X. On the Dashboard, the X closes only the message: the selected quote stays selected. | B | D | | `#sideDownloadButton`, `#excelGeneratingActionButton`, `.dashboard-export-link`, `#stepMessagePopupClose` |
| ER-10 | Rename a text file to test.png, add it beside a booth picture and press Start Analysis. Then, on a new quote, add it with three photos of about 14 MB each. | The red popup: "AI analysis failed. We could not read test.png. Save it in another format, such as JPG, and upload it again." with a support reference and "Code: FILE_UNREADABLE."; for a JPG or WebP file it says PNG. A damaged PDF, or one with a password: "We could not read plan.pdf. It is damaged or needs a password. Save it again as a PDF without a password, or as pictures, and upload it again.", with the same code. No AI call is made. With the large photos the save itself is refused: "Quote could not be saved. We could not read test.png. ..." with the same code. | B | D | | `#imageInput`, `#analysisConfirmStartButton`, `#stepMessagePopupClose` |
| ER-11 | Price a quote. Then three times: change a price in its pricing reference in another tab, go back to the first tab, do one of these, and follow the steps the message gives before the next. (a) On Output press Download Excel. (b) On Customer edit a field, such as Show name. (c) On Quote Basis press Re-Analyse, then Run Analysis in the Start Analysis dialog (refused before anything is sent to the AI, so nothing is charged). | Each says, (a) at once, (b) as soon as the field is edited, (c) after Run Analysis and not before, "Pricing review required: the pricing reference changed after this quote took its prices. On the Customer step, choose the pricing reference, then press Next. The new prices come in when you press Confirm Quotation Basis on the Quote Basis step. Code: PRICING_REFERENCE_UNAVAILABLE." The pricing reference box on Customer reads "Choose a pricing reference" until you pick one, also when there is only one, and Next is off until then. If you go to Output before Confirm, Download Excel says that the pricing reference changed and to press Confirm Quotation Basis. After those steps the quote goes on, with its rows and the edit kept. Next with nothing edited goes on without a message; after a refusal the later steps stay locked until the steps are done. | B | D | | `#showName`, `#analyseAgainButton`, `#stepMessagePopup`, `#profileSelect` |
| ER-12 | On Output type a quantity of 1234.567 on one row and press Download Excel; then shorten it to 1234.57 and press it again. | The red popup names the row, its words and the quantity: "... is too long for the Excel's quantity column. Shorten it, for example to 1234.57, then try again." with a support reference and "Code: NEEDS_INPUT." After shortening it the Excel is made. A whole quantity that is too long, such as 123456789, says "Use a larger unit with a smaller quantity, type the price again if it was cleared, then try again." | B | D | | `#sideDownloadButton`, `#stepMessagePopup` |

### 16. Quoting rules

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| RU-01 | Try to analyse or generate without reference images (AN-01, and the analysis request with no images). | Refused in the app ("Add at least one reference file before starting analysis." or "Please drop at least one reference file before analysis."); the server's answer is "Please upload reference images first so I can analyze the design and prepare the quote." No quote comes from text alone. | B | D | | `#sideNextButton` |
| RU-02 | Search the app, the Excel and the PDF of a run quote for `m2`, m with a raised 2, and `sq m`. | None; square metres read `sqm`. | B | D | | |
| RU-03 | Search the Excel and PDF for cost, markup, supplier notes or internal remarks, also a remark in the pricing reference that speaks of prices (PR-06). | None of them; only quoted prices, tax and totals. | B | D | | |
| RU-04 | Put `=1+1`, `+1`, `-1` and `@SUM(1)` in Client name, Quotation Title, Payment terms, Standard notes, a template label and (`$`, through Re) a line's text. | Each shows as plain text in the app, the Excel and the PDF; no Excel cell holds them as a formula. | B | D | | |
| RU-05 | Generate a quote. | Only the Excel is made unless View PDF is pressed (XP-08). | B | D | | |
| RU-06 | Try to reach Output before Confirm Quotation Basis. | Refused until the basis is confirmed. | B | D | | `#outputButton` |
| RU-07 | Leave a line with no price. | It shows in the pricing review messages, not in the customer file (OUT-07). | B | D | | `#pricingReviewMessages` |
| RU-08 | Check prices come from the quote's pricing reference. | Reference prices on Output match that reference's rows (PR-03). | B | D | | |

### 17. Look and feel

| Line | Do | Expect | Who | Width | Eye | Controls |
| --- | --- | --- | --- | --- | --- | --- |
| LF-01 | Every screen and dialog above at 1440 px and 375 px. | Nothing cut off, overlapping or scrolling sideways; one main action per screen; footers never cover content. Screenshots of each. | B | DM | H | |
| LF-02 | Tab through each screen. | Every action is reachable and the focus outline shows. | B | D | | |
| LF-03 | Sign in, open a quote, review Output and open the PDF on a real phone (iPhone Safari and Android Chrome). | Everything works and reads well. | B | M | H | |
| LF-04 | Read every label, note and message met in this run. | Plain words staff use; no internal names, units or ids. | B | DM | H | |

## Bug report format

```text
Date and time:
Browser and width:
Role:
Line:
Steps:
Expected result:
Actual result:
Screenshot (synthetic data only):
Error reference shown, if any:
```
