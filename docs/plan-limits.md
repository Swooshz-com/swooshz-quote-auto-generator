# Plan limits

<!-- Made by scripts/build_plan_limits_page.py from webapp/plan_limits.py and the code that owns each safety limit.
Do not edit by hand: change the source and run python scripts/build_plan_limits_page.py. -->

Everything a purchased plan could change in this app, with what it is today.

- There are no plans yet: every workspace has the values below.
- "Can be" is how far a plan could go. The higher end is the safe maximum, and no plan may pass it.
- To change a value, ask for it by its name here. It is changed in one place in the code, and this page follows.

## Limits the app keeps to

### Saved quote templates

- **Today:** 10 templates for each workspace
- **Can be:** 0 to 100
- **What counts:** All templates a workspace keeps at one time; the built-in Standard is not counted. Deleting one makes room. At the limit, only adding or copying a template is refused.
- **Why no more:** The server refuses a setting above it.
- **Server setting:** `SQAG_QUOTE_TEMPLATE_LIMIT` changes it for the whole server
- **Key:** `quote_templates`

### Reference files

- **Today:** 8 files for each quote
- **Can be:** 1 to 8
- **What counts:** Pictures and PDFs on one quote, and its 3D file.
- **Why no more:** What the AI can read in one analysis is worked out from it.
- **Key:** `files_per_quote`

### PDF pages

- **Today:** 96 pages for each quote
- **Can be:** 1 to 96
- **What counts:** The pages of all PDFs on one quote, added up.
- **Why no more:** One analysis may send only so much to the AI.
- **Key:** `pdf_pages_per_quote`

### Size of all reference files

- **Today:** 128 MiB for each quote
- **Can be:** 1 to 128
- **What counts:** All reference files on one quote, added up.
- **Why no more:** The server holds them in memory while it works.
- **Key:** `upload_mib_per_quote`

### Rows in a pricing reference

- **Today:** 500 rows for each pricing reference
- **Can be:** 1 to 500
- **What counts:** All rows of one pricing reference. An import leaves out the rows above the limit and lists them as skipped.
- **Why no more:** Every analysis reads the whole pricing reference.
- **Key:** `price_list_rows`

### Quotation API requests a day

- **Today:** 100 requests for each workspace each day (UTC)
- **Can be:** 1 to 100
- **What counts:** New quotes and new drafts asked for through the Quotation API. It counts for each API customer, and each of those belongs to one workspace.
- **Why no more:** The database refuses more, so a higher number needs a database change.
- **Key:** `api_requests_per_day`

### New Quotation API quotes a minute

- **Today:** 15 requests for each workspace each minute
- **Can be:** 1 to 15
- **What counts:** New quotes asked for through the Quotation API, counted the same way.
- **Why no more:** The database refuses more, so a higher number needs a database change.
- **Key:** `api_requests_per_minute`

### Quotation API jobs at once

- **Today:** 2 jobs for each workspace
- **Can be:** 1 to 2
- **What counts:** Jobs of the Quotation API that wait or run at the same time, counted the same way.
- **Why no more:** The owner has approved no more so far.
- **Key:** `api_jobs_at_once`

### Quotation API reads a minute

- **Today:** 120 reads for each API key each minute
- **Can be:** 1 to 120
- **What counts:** How often one API key may ask for a status, a result or a file.
- **Why no more:** The database refuses more, so a higher number needs a database change.
- **Key:** `api_reads_per_minute`

## No maximum yet

These can be limited one day, each when a plan first needs it. Until the app can keep to a maximum, the list refuses a number here, so that no plan promises one that does not hold.

### Saved quotes

- **Today:** no maximum, and nothing in the app keeps to one yet
- **Would count for:** each workspace, in quotes
- **What counts:** All quotes a workspace keeps at one time, not new quotes a month. Deleting one makes room.
- **Key:** `saved_quotes`

### Company profiles

- **Today:** no maximum, and nothing in the app keeps to one yet
- **Would count for:** each workspace, in profiles
- **What counts:** All company profiles a workspace keeps at one time, shared and private.
- **Key:** `company_profiles`

### Pricing references

- **Today:** no maximum, and nothing in the app keeps to one yet
- **Would count for:** each workspace, in pricing references
- **What counts:** All pricing references a workspace keeps at one time.
- **Key:** `price_lists`

### AI uses

- **Today:** no maximum, and nothing in the app keeps to one yet
- **Would count for:** each workspace each month, in uses
- **What counts:** One press that uses the AI is one use, big or small. An uploaded quote template counts only when the upload works. The Swooshz Platform decides what happens when they run out.
- **Key:** `ai_uses`

### Space for stored files

- **Today:** no maximum, and nothing in the app keeps to one yet
- **Would count for:** each workspace, in MiB
- **What counts:** All files a workspace has stored, added up.
- **Key:** `storage_mib`

## On or off

A plan could have these or not. No workspace has a switch of its own yet.

### Quotation API

- **Today:** off
- **What it is:** Other systems ask for quotes without the app's screens.
- **Switched by:** a server setting, then one entry for each workspace
- **Key:** `quotation_api`

### 3D files on a quote

- **Today:** on; the kinds that must be converted first only where the converter is set up
- **What it is:** Staff add a 3D file beside pictures and PDFs.
- **Switched by:** server settings
- **Key:** `design_files`

### AI reading of an imported pricing reference

- **Today:** on where the AI is set up
- **What it is:** The AI sorts an imported file into rows and adds the words lines are matched by.
- **Switched by:** server settings
- **Key:** `price_list_ai_import`

### Quote template from an uploaded Excel

- **Today:** not built yet
- **What it is:** The AI makes a quote template from a customer's own Excel file.
- **Switched by:** nothing yet
- **Key:** `template_upload`

## Safety limits no plan changes

These keep the app safe or working. They are here because staff, or a system that uses the Quotation API, can meet them.

### Size of one file

- Picture: 48 MiB
- PDF: 48 MiB
- 3D file: 128 MiB, and one on a quote
- Pricing reference file: 10 MiB
- Logo on a quote: 12 MiB
- Logo of a company profile: 2 MiB
- Sent through the Quotation API: picture 12 MiB, PDF 48 MiB, 3D file 64 MiB

### Inside one quote, template or pricing reference

- Text of a Quote Basis: 1 MiB
- Blocks in a quote template: 30
- Columns in a template's item table: 8
- Pictures in a pricing reference: 80, and 3 for one item

### Requests a minute, against abuse

- Sign-in tries: 10
- Analyses, chat messages and Excel runs together: 30
- Quote saves: 30, counted for each person
- Pricing reference imports: 10
- Quote template previews: 6
- Everything else: its own number, from 6 to 180
- All but the quote saves count for each internet address, so an office shares them

### Work on the server

- Times one analysis may send to the AI: 18
- Quotation API jobs running at once on the server: 1 to 8, by a server setting

### Signing in

- With a staff password: signed out after 3 days without use
- Through the Swooshz Platform: 8 hours at most
- People with a staff password: 100

## Not on this list

- **Number of staff:** the Swooshz Platform decides who belongs to a workspace.
- **How long quotes are kept:** the app deletes no saved quote because of its age, and no plan should.
- **Plan names, prices and credits:** they belong to the Swooshz Platform.
