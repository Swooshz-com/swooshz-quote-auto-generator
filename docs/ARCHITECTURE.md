# Quote engine architecture

## Drafting

The staff draft route and draft worker both enter through
`webapp/server.py::draft_quote_basis`. The server checks media and pricing
authority, captures the selected catalogue and provider configuration, and
prepares the prompt and media. It passes those inputs through
`OpenAIDraftRequest` to `webapp/quote_engine.py::QuoteDraftRunner`.

The prompt carries every row of the selected pricing reference, with no row
limit (owner decision, 13 Dec 2026). `prompt_catalog_for_payload` builds those rows once for the
single-pass and batched drafts, which share the prompt. `build_quote_draft_prompt`
takes that catalogue and the draft route's input size as required arguments
and runs its size stop itself: a reference whose rows are too large for the
draft model's input (`OPENROUTER_DRAFT_INPUT_TOKENS` or
`OPENROUTER_DRAFT_HIGH_QUALITY_INPUT_TOKENS`, less a reserve for the rest of
the request, `webapp/draft_input_budget.py`, and less what a long quote's own text takes
beyond that reserve) stops the draft before any AI call with a fixed staff message
naming the reference, or the quote's own text when the reference fits by itself;
rows are never left out to make it fit. The draft's forensic
counts record `catalog_rows_sent` and `catalog_rows_omitted`; a row with no
description cannot be sent, and staff are told how many were left out in the
draft's `analysis_findings`.

A draft reads the pricing reference once, as it starts (`PricingReferenceSnapshot`),
and every later step takes its rows from that captured reference, worked out once
(`PricingReferenceReadings`). Each step gets its own copy. The readings go with the
draft, so nothing is shared between drafts, accounts or workspaces; the live
reference is read again only at the end, to stop a draft whose reference changed.

A price check, a price pick, the start of an Excel or PDF and its run in the background
each read the pricing reference once too (`payload_with_one_price_list`). The copy is
taken where that step first read the reference, so a damaged, deleted or edited one is
refused where it was before; a pick takes it inside the quote's lock, after the quote is
read. A file, its rows and its proof name one pricing reference, except rows to price
later, which read the live one once more on purpose (`project_deferred_pricing`). The copy is the
server's own object, never one from a request, and is dropped before a run's record, a
save and publishing, which read the live one (`payload_without_price_list`). A
reference changed while a step is at work is found by the step after it: the next price
check, or the run after its start. A run already past that check gives its file, made with
the reference its proof names, and no later press is given that file as new.
Its tax alone does not count as such a change. The start of a Re, which pays for an AI
answer right after its checks, has no copy: each check reads the live reference.

The draft prompt also carries the active industry trade know-how pack
(`webapp/trade_know_how.py`, data in `templates/trade-know-how/`, schema in
[trade-know-how-pack.md](trade-know-how-pack.md)): general trade tips and tips
for counting each physical object once (owner decision INT-SQAG-202611270004:
know-how comes with the product as a swappable pack per industry, exhibition
first). The batched synthesis starts from the same prompt, so it reads the pack
too. A missing or broken pack stops the draft before any AI call; forensic
evidence keeps the pack id and file digest only. A pack never sets or grants a
price.

`normalize_ai_draft` also runs `DuplicateRowCheck` (`webapp/duplicate_rows.py`):
lines that share a pricing reference row (or none), their words and
their quantity and unit are flagged, never merged or dropped. Each keeps its
row; its AI confidence drops to 50 and one note per group goes to the draft's
`analysis_findings`, the only place the notes travel. A note names its lines by
id and holds no wording (a Quotation API caller sees only that its lines are in
`review`, through `webapp/quote_steps.py::flagged_line_ids`): `currentAnalysisFindings` in `webapp/static/app.js`
words it from the lines as they stand, for the Analysis Findings list and for
what Re-analyse sends, so it goes once staff make the lines differ or exclude
one, and Reset brings it back with its lines.

Where staff apply a booth size from Known details, `staff_footprint_rescale`
resizes a sqm line as large as the booth the AI drew only where
`reads_as_the_booth_floor` finds in the line's own data that it is the floor. A
wall can be as large by chance, so every other such line stays as drafted.
`staff_booth_rescale_findings` names both kinds, each with its section, in
`analysis_findings`. The size card says `floor_checked`; the page drops a card
without it, which an earlier build made and this browser or a finished analysis
still held, so that Re-Analyse makes a new one.

A price list item whose own name gives a size that the booth passes
(`items_a_booth_passes`) is priced for another size, so the applied draft takes it
off every line that has it and offers it again. `booth_sizes_in` alone reads the
sizes of a name, each by itself in sqm: an area or a width x depth, in metres or
feet. The booth passes each size between its old and its new area, and the one it
had, also where that one is an end of a range ("36 - 72 sqm"): "package 3 - 72 sqm"
looks the same, so code cannot tell. Staff can choose such an item before they
answer the card, so the card carries those items (`passed_items`), and the page
takes them off by the same rule and names the lines.

Only a row of the selected pricing reference can grant a price, so a draft row
whose `pricing_keyword` names any other id is already unmatched. The completion
step every draft leaves through (`completed_draft_with_pricing_reference_snapshot`)
also clears that id, in the row's pricing authority context too, so no new
draft holds an id from outside the reference. The row then gets the same
deferral offer as an unmatched row sent without an id. A staff Manual or
Included price on it carries over on Re-analyse when the AI repeats the
invented id, names another id outside the reference or names none. Rows saved
from drafts made before this rule lose such an id on the normalize route, the
pricing-selections answer and the generator brief
(`line_items_within_pricing_reference_lookup`), with their price unchanged; an
id or legacy alias the reference lookup still resolves is left to
normalisation.

Design files are read by `webapp/model_intake.py::read_design` into `DesignEvidence`:
a design package or a `.glb` directly, a `.blend`, `.fbx`, `.3ds` or `.obj` through a
`webapp/design_converter.py` converter. `HelperConverter` sends the file to the Blender
helper (`blender_helper/`, signed with its own `client.py`, one deadline for the whole
call), checks the answer again and reads its `.glb` like any other; `NoConverter`
refuses in plain words. A conversion can take minutes, so only a background job may
pass a converter: the staff analysis job does. `main()` makes the converter once from
`SQAG_BLENDER_HELPER_URL` and `SQAG_BLENDER_HELPER_SIGNING_KEY`; with one of the two missing or
unusable the app does not start and names the settings. On a server each app has a helper of its own, on
a network that holds only the two ([Blender helper](blender-helper.md), On a server).

A staff quote can hold one such file beside its pictures and PDFs. `STAFF_DESIGN_FORMATS` in
`model_intake.py` lists the kinds, with the media type and largest size of each, and
`reference_file_mime_type` in `webapp/server.py` says what a file is: a 3D file by its first bytes
and the end of its name together, never by the type a browser gives it. A picture or PDF that comes
under another type is given its own where a request is read (`label_reference_files`), so a save, an
analysis and an Excel see the same file. A file that is neither is refused, never left out. A 3D
file is sent to the server once. Every answer lists it without its contents and with `held: true`
(`design_without_contents`), and a save names it by its key: `HeldDesignFiles` looks the key up in
the quote, or in the quote it is a copy of when this person may open that one, checks the stored
bytes against their recorded checksum and saves them again. A key that names no such file refuses
the whole save. An Excel and a PDF take only its size and checksum. A Re needs nothing of it: its
page names each file by name and type alone. The page keeps such a file in its list as the server
described it (`isHeldDesign` in `app.js`): a save, an analysis and the first save of a copy name it
by its key, also in the browser that added the file. Save as a new quote first asks the server
whether the other quote still holds it (`DraftFileContents.filesForCopy`): if not, a browser with the
contents sends them, and any other saves the copy without the file and says so.

A file a request names by its key is what the quote recorded, not what the page calls it
(`payload_with_saved_pictures`): a PDF saved without a type is read as the PDF it is. The analysis job
reads the 3D file before the draft (`payload_with_design_read`, called by `finish_draft_job`), with no
database connection open, and never goes on without it: a refusal ends the job before any AI call.
`ModelReadings` in `webapp/model_readings.py` owns the reading. It converts a file once for everyone in a
workspace who asks at the same time, lets as many files in as the helper has places (three) and tells the
next one busy before its bytes are read. It keeps what the helper answered in memory only (64 MiB in all,
two hours unused, gone with a restart), until a quote that used it is deleted or no longer holds the file, or
the files a save just stored cannot be read again (the save still answers as stored, and the
`design_readings_dropped` log event has the kind of error only).
A design package, and a `.glb` with a picture or PDF beside it, need no helper and are read each time. A
`.glb` on its own gets its pictures from the helper; its sizes stay unconfirmed, and its pictures name no
side, because the file does not say which way is up. The model's pictures come after the pictures staff
added, within the same limits (8 pictures, 128 MiB). While the helper works on a file or the job waits for
it, the job's status has `stage: "reading_3d_file"`. The answer has `design_model`
(`model_intake.design_model`): what the file says about the booth and each quote line, by the line's id. A
booth it measures is looked at before the app's own default of 6 x 6 m (`booth_size_beside_3d_file` in
`webapp/server.py`): the draft never says that no size was found, and a default that differs from the file
is named on the page. The page keeps it as one finding with the id `design-model`, which no later analysis
reads. Each reading writes one `design_file_read` log event with its kind, time and outcome, and nothing
of the file; none when storage fails while the file is loaded.

## Quote Basis confirmation

`webapp/basis_confirmation.py` decides whether a save may confirm its Quote Basis. Every
quote save, file or database, passes `require_confirmable_basis` in `webapp/server.py`
before it writes: a draft marked confirmed with an undecided line (tagged Confirm, or
Custom whose typed price was not accepted) is refused with 409 and nothing is saved,
whatever page sent it. Confirm's first request for catalogue prices is refused the same
way, unless the draft already holds Output, which asks for one row's price on the same
route. A draft stays confirmed through its later saves, so an older quote confirmed with
undecided lines still opens, edits, duplicates and generates: the save goes through while
it is that same Confirm (the same decisions, and first Output rows for the same lines).
A request for an Excel or PDF is refused too while the quote is not confirmed and has an
undecided line (`refuses_files`, before the run is admitted); it is judged by the draft it
sends, else by the saved one.
The refusal carries the reason code of a stale draft, so a page loaded before this rule
also stops, plus `basis_undecided`, for which the page shows the plain reason. The page
answers Confirm itself with its own copy of the rule (`unresolvedConfirmLines` in
`webapp/static/app.js`); `tests/test_basis_confirmation.py` runs the same quotes through both.
A quote kept as plain text, without sections, is cut into lines where the page cuts it
(`basis_text_lines`, the page's `splitLines`). A confirmed quote with an undecided line opens
at Quote Basis, not at Output (`openingQuoteSidePanel`); opening it saves nothing.

## Quote outcome

`webapp/quote_outcome.py` turns a draft into its outcome: Detected booth facts,
then each line in Matched, Review or Unmatched with its price-ref id (from a
catalogue grant only), size, quantity rule, evidence references (empty until
the drafts supply them), confidence and price status (`priced`, `included`,
`deferred` or `unresolved`), and totals over the lines bound for Output:
the known subtotal of priced lines, the deferred and unresolved line counts and
a `complete` flag. A price no grant gave is unresolved, never zero, and a line
in a second currency is never summed. Every line bound for Output needs a positive
quantity and a unit, an Included one too, or it is unresolved: generation refuses
a row without a size (`validate_generation_payload` and the generator's
`confirmation_issues`), and an Output row built from a Quote Basis line with no
size starts at an editable 1 nos. A line the AI marks `note` in the draft
contract stays in the Quote Basis without a size and never goes to Output
(`is_unsized_note_line`, mirrored by `basisLineIsUnsizedNote`) until staff give
it one; the AI's own size on a note is dropped when its reply is read, and a size in
its words ("36 sqm floor area assumed") stays in the words and is never read as its
quantity (`normalize_basis_lines`, `normalizeBasisLines`), in the AI's draft and Re
replies too (`provider_row_measurement`); a Re reply sets a note's size only to the whole
size staff asked for in their own messages, leaves it alone when they only changed words, and is
refused with nothing changed when the message does not settle it or the reply left a part of the
asked size out (`revise_note_size`). A time of day the line shows, and a split into as many
sentences as the new words have, are no size (`revise_size_request`); any other number may be one. Once staff size the note, its Output row leaves
the size in the words out (`basis_line_row_text`, `basisLineRowText`). On every line and
row a quantity in its field wins over a size at the start of the words ("2 nos stool set").
With no quantity, that size gives the quantity and the unit, also over a unit in its field; with
a quantity and no unit, it gives its unit only when it says the same number. A catalogue name or
the words a price was given for are never read for a size (`normalized_line_text_quantity_parts` and `row_quantity_parts`, mirrored by
`normalizedLineTextQuantityParts` and `normalizeLineItem`). When the AI's reply gives one
line two sizes, or a number without a unit, the draft keeps the line at the first with
`quantity_estimate.asked`, a finding names what the AI gave (or, where that is no whole size staff could type, such as
"5,5 nos", says that no clear size was given), and Confirm waits, on the page and on
the server, until staff type the size with its unit (`ask_staff_for_sizes`,
`basis_confirmation.py::line_is_undecided`, `basisQuantityIsAsked`). A quote-service request has no
one to ask and is refused as before. The outcome is built on demand
(`webapp/server.py::draft_quote_outcome`) and stored only with a service
request's priced rows, where the caller's estimate money is read from it
(`webapp/api_projection.py::estimate_money`); a draft's forensic
summary records its lines per bucket and price status as numbers only
(`quote_outcome_counts`). The Quote Basis keeps its own copy of the bucket rule
(`basisPricingGroup` in `webapp/static/app.js`); `tests/test_quote_outcome.py`
runs both copies on the same drafts. API callers may see only a line's bucket
and price status (`caller_line_view`).

The runner sends a single prepared draft or coordinates observations and
synthesis. The server adapter builds and validates the existing provider
requests and admits their responses. The existing batch runner, send budget
and `webapp/ai_gateway.py` own parallel submission, spend claims and usage.
Synthesis may repair eligible missing fields once within the same send budget.
The server maps failures, applies protected-mode rules and rechecks the
catalogue snapshot before returning a draft.

The gateway option `OPENROUTER_DRAFT_IMAGE_SCHEMA_ENABLED` defaults off and
is independent of the synthesis schema setting. When enabled, the gateway
adds the strict `draft_image_observations_v1` schema only to Standard and High
Quality image batches. Each request contains one prompt and one to six
high-detail images. The gateway checks the provider envelope and bounded
JSON with nonblank observations before marking the send successful. The server
still checks one observation per source, preserves source order and labels,
and controls synthesis and quote creation. A rejected response stops drafting
with a support reference. The gateway reads up to 8 MiB for a successful
response or 128 KiB for an HTTP error, plus one byte to detect an oversized
body. Fixed-length reads must match the declared length. Chunked reads
require the final blank line after the zero chunk and any trailers, with
separate limits on framing bytes. Conflicting or unsupported framing is
rejected. An incomplete, oversized or invalidly framed body supplies no
diagnostics, usage or cost, and the gateway does not retry it. Complete
transient HTTP errors remain eligible for retry on Basis routes. For a
complete image-batch error, the gateway checks the provider's machine
fields before filtering diagnostics. Schema rejections require an explicit
schema target or a schema-specific marker, with no contradictory error
marker.

The current batch runner also supports the default-off request format.
Retire that format after both installed routes qualify for the strict schema
and the operator accepts the change.

## Pricing and output

Provider draft evidence enters catalogue matching during server-side draft
normalisation. The shared engine matches rows and calculates amounts against
the resolved catalogue. This is the entry point for a future pass that
shortlists matches against the full selected snapshot before choosing a row.
The server verifies pricing authority and grants, and owns quote versions and
publication. `scripts/generate_quote.py` independently validates the trusted
brief and produces the XLSX with the quote template the server picked from its pricing reference.
The server starts it through `scripts/start_generate_quote.py`, which lets Python keep the
compiled builder between runs.

### A line left to price later at a typed size

A line the analysis found no item for can be "Price to be discussed". Staff may type another size for it, on
Quote Basis or in Output, and it stays so. Only the server grants that (`project_deferred_pricing`): it signs a
receipt for one user, quote, pricing reference and list, line, section, words and size, and everything else in a
request is only what the page says. The page decides no more than whether to ask.

| State of the row | Who may keep it "Price to be discussed" | What proves it | Checked at the row's size now | Otherwise |
| --- | --- | --- | --- | --- |
| At the size of its receipt | Staff, by the tick that took the offer | That receipt | All below | "Unit price is required" |
| At another size typed on Quote Basis | The same tick, or a new one | The analysis' own receipt, for the size and words the quote's kept analysis has | All below | The same |
| At another size typed in Output | The same tick | The receipt for its line's size, or the analysis' own | All below | The same |
| Its receipt lost at such a size in an earlier release | Staff: one tick if the size was typed on Quote Basis, Reset Draft on Output if there | The analysis' own receipt | All below | The same, also after Confirm |
| Other words or another section, never offered, or a receipt that is forged, of another quote, line, user or reference | Nobody | Nothing does | | The same |
| Another item under the same line id, from a new analysis | Staff, by a tick of the new line; what was typed in the older Output is not about it | The new analysis' receipt | All below | The same |
| A typed price that ended with its unit | Nobody until staff type a price, press Reset Draft on Output or, where the line stands under "Unmatched" on Quote Basis with its own unit back, tick it there | The page does not ask; after a tick, the analysis' own receipt | All below | The same, also after Confirm, a sort, a refresh, in a second window and in a copy |

- **All below:** the pricing reference as it is now does not list the item, also in the unit just typed; the line is
  ticked, has no question open about its size and no item chosen; the row has a size and no price; line and row have the
  same section and words. The new receipt is for the size the row has now and proves no other.
- **Words:** a size the words begin with leaves them once staff type it ("6 nos bar stool" at 6 nos), so the words of the
  row, its line and the analysis are the same, whole or without that size (`same_words_but_their_size`).
- **Not widened:** an offer, a copy's offer and a quote without staff (the quote service) need the row at the line's own
  size.
- **No row stops asking by itself:** a row in Output that asks for a price is never put back to "Price to be discussed" by
  a Confirm. After a refresh nothing saved tells one that an earlier release made ask from one whose typed price ended with
  its unit, so both go on asking. Staff end the question: by a tick on Quote Basis while the line stands there under
  "Unmatched" - its own, or that of its section or block, pressed for other lines too - which leaves it for later, or by a
  tick of the new item after a new analysis gave the line other words.
- **Quote Basis says the same:** a line left for later stands there under "Unmatched" with "Price to be discussed", also at a
  size typed in Output. One reading (`basisUnmatchedOffer`) decides the block, the label and what an X or tick of the line,
  its section or its block does. After an X the Output set aside still says that its row was left for later, also at a size
  typed there since. The server decides at Confirm.
- **A block's X and then its tick** puts back every line that X took out: the X notes its block on them (`block_x`), and the
  tick finds them wherever they stand since. One that Re gave other words then asks for its price. Two stay out, for staff to
  tick themselves: a line that moved to another block and that they X'd again on its own, and one that got another item
  meanwhile, as nobody saw that price. Every line that stands in the block goes in with its tick, also one staff X'd on its own. A block
  left with no line is not shown; its lines go back by a tick where they stand.
  The note stays on the line of the Quote Basis: no row, price or Quotation API answer holds it.
- A saved quote is not rewritten: it changes when staff next confirm it.

The external quotation API remains disabled. Staff access and persisted quote
data are governed by the existing server and storage boundaries.

## Quote application service

`webapp/quote_service.py` owns the quotation API's persisted state (migration
014: `sqag_quote_requests`, `sqag_quote_jobs`, `sqag_quote_receipts`, with
workspace state and caller grants). `QuoteService` admits each command in a
fixed order (catalogue scope, audience and caller policy; open workspace;
authority fence; idempotency receipt; owner; expiry; state rule) and writes the
request change, the queued job and the receipt in one transaction, guarded by a
compare-and-swap on the request's `state_revision`. `QuoteJobRunner` claims
jobs under a lease token, records the paid draft step and commits before the
paid call, and ends a job whose paid mark survives a reclaim, or whose drafter
raised, as `RECOVERY_REQUIRED` instead of calling again. Unpaid steps rerun, three
claims at most. Each service command records the authority its job was admitted
under (`sqag_quote_job_authority`, migration 018: authority revision and a digest
of the client's settings); `ServiceJobAuthority` checks it again at claim (plain
reads) and, holding the workspace, tenant and caller share locks, before the
paid mark and before every provider send, so a suspended workspace or a revoked,
disabled, expired or changed client stops a queued job before any paid call.
It refuses to start until 018 and its runtime grants pass the readiness check.
Every provider send a service job makes is reserved first: the runner hands the
draft a `ServiceSpendOperation` (`webapp/quote_service_spend.py`), which
`FeatureSteps` binds to the AI gateway's spend seam; each send commits one
`reserved` row in `sqag_quote_api_spend_attempts` and is settled after
(`answered` with cost and tokens, or `uncertain` when no complete response came).
No send follows an uncertain one, and a job that ends with a send still
`reserved` turns it `uncertain`. A service job with no spend attempt made no
send, so a reclaim or a raised draft reruns it as unpaid work instead of
`RECOVERY_REQUIRED`. Claims, refusals, spend attempts, job ends and every quota
charge write content-free events (`ServiceEvents`, `sqag_quote_api_events`) in
the transaction they record. The feature code runs behind the injected `QuoteSteps` (draft,
price, export); export receives the tenant's captured tax, `None` meaning blank
tax and no tax line (`scripts/generate_quote.py` `"tax": {"blank": true}`).
`webapp/quote_steps.py` (`FeatureSteps`) implements those steps over the staff
paths' own feature cores in `webapp/server.py`: `draft_quote_core` (the staff
job guards `quote_job_preflight` and `quote_job_admission`, in staff order, then
the analysis), `price_line_items` (the normalize route's pricing chain) and, for
export, the generate job's profile defaults, checks and reference detail with
`render_quote_files` (the generator run, split from quote-session publication
and forensics). It builds the staff feature payload from the request (design
files, notes as known details, captured pricing reference, profile and tax) and
maps each core result to a step outcome through one table; a result no row
covers raises, never a silent ok. Before the paid call it reads every design
file again (size, SHA-256, media) and lets the draft guards refuse, and marks
spend only once they pass. The draft step's `RequestWork` ends its stage right
before the analysis, before the page batches of a render PDF past 12 pages
(sent from pool threads) and before each send on its own thread
(`RequestWork.end_stage_before_ai_calls`, which staff paths never use), so no
connection stays open through the paid call. When the provider gives no answer
to any send, single, batch or synthesis (no reply, an HTTP error status, no or
a malformed credential), the draft core raises
`ProviderUnavailableError` and the runner ends the request
`RECOVERY_REQUIRED`, never calling again; a reply that arrived but cannot be
used is `ANALYSIS_FAILED`, and one that found no booth in the files is
`DESIGN_REQUIRED`, after the paid call. Each step runs in one `RequestWork` scope. Export writes no
staff quote session, publication or forensic run. The dormant private worker
loads its own verified originals before the seven-day upload deadline. It uses
the captured workspace and a shared, readable profile. After the renderer
starts, the job lease and the 30-day request deadline govern staging and
finalisation. The worker registers the whole batch, writes immutable objects
and verifies them before a single transaction selects the manifest and
completes the request and job.

`webapp/quote_results.py` owns the manifests and the exact-version
maintenance primitive. A staged or superseded result offers no metadata.
Only an owned current committed result yields scoped internal descriptors.
An artifact lookup verifies the bytes privately and rechecks read authority
before returning metadata. An uncertain write needs positive evidence that
the writer can no longer finish. After a possible deletion, maintenance only
observes the exact version until authoritative absence. Interrupted render
scratch requires positive custody and writer-exit evidence before the exact
directory can be removed. There is no automatic cleanup scheduler.

`webapp/quote_api_composition.py` (`QuoteApiAssembly`) is the composition root. `main()`
builds it only with `SQAG_QUOTE_API_SERVICE_ENABLED` exactly `true`, after the startup
readiness check and before the port opens, and hands it to the HTTP server, which starts
its `RunnerLoop` (one daemon thread: claim and run jobs, expire requests past their
deadline, log errors without content, back off and carry on) once the port is bound and
stops it on close. It composes no staff authority or staff fence and no maintenance
cleanup. `webapp/quote_api_details.py` (`ServiceQuoteDetails`) supplies each quote's
company details from the request's own workspace and captured profile, and its client
and project from the create call. No v1 HTTP operation reaches the service yet.
A service request has no quote session, where staff quotes keep their catalogue
price grants, so each price job issues its own (`webapp/service_price_grants.py`):
it reads what the analysis matched from the draft's seal, takes that very item on
the price list of the analysis, and keeps the grants with the rows it priced. On any
other list it takes the item with the same section, name and remarks, sold in the same
unit. The seal knows them by a short digest of every word (`catalog_item_wording_digest`;
only capitals and runs of spaces are read alike); items alike in all of that are one
offer at one price, and at two prices the line gets none. The export holds exactly
those grants. A line whose item that list no longer has is priced later, also where
only the item's section, name or remarks were edited after the draft, and so is one
that is not ours to supply: the AI excluded it (the seal marks its row) or its words say so (owner
INT-SQAG-202612240011). A predicted size (the AI's own estimate, the size
re-ask or the booth-size rule; the seal marks its row) is unknown, so its line gets
no grant (owner INT-SQAG-202612180002 and -0003). The export stops for a person (`NEEDS_INPUT`) for a
line with such a size, whose unit does not fit, whose item is now sold in another unit
(also "m" for "m run") or gone while one of the same wording is listed in another unit,
or whose stored price or grant was changed, for a matched line on an edited list
whose draft was sealed before the seal held that digest, and for a matched line of a
quote in another currency than its price list when no exchange rate is named. Staff
jobs stay on the in-memory `JOBS` dict until the staff screens move onto the
API.

## Request database work

Each HTTP GET or POST, and each stage of an Excel or PDF job, runs inside one
`RequestWork` (`webapp/server.py`). It owns that request's database
connections and the schema checks that passed. A block that asks for a
connection gets one that no other block holds. When the block ends cleanly the
connection is rolled back and kept for the next block with the same database
URL and session role, for at most 30 seconds; an error leaving the block, or a
failed rollback, closes it. A block opened inside another gets its own
connection, so transactions, locks and what each one sees stay as before. The
PostgreSQL role check runs once per physical connection. A passed schema check
is not repeated in the same request or stage; a failed one is. On PostgreSQL the
columns of every table and the forensic objects are asked for once per request,
and each check judges its own list. A block that only reads takes
`read_connection()`: the same connections, plain selects only, and no
transaction, so ending it costs no round trip. A connection that could not be set
back after such a block is thrown away, never handed to one that writes. A reader
that is handed an open connection keeps using it. A block that writes, locks or
uses a savepoint takes `connection()`. A job closes its
idle connections before the generator runs, and publication is a new stage.
Only the thread that started the request sees its `RequestWork`. Deletes,
draft and basis-chat jobs, retention, migrations, scripts and warm-up open one
connection per block as before. No connection, access decision or row outlives
the request; what does is in the next section. Because a rollback does not reset session-level
PostgreSQL state, code that runs on these connections must not use any: no
`SET` without `LOCAL`, no `set_config(..., false)`, no session advisory locks
(use the `_xact_` forms) and no temporary tables. Each returned connection costs
one rollback round trip when its block left a transaction open; closing it
used not to wait. `tests/test_request_work_budget.py` holds each
route's connection, schema-check, statement and object-read counts.

### Reading saved quotes once

The quote list, an opened quote and a finished job's answer each read through
one `OneAnswerQuoteStorage` (`webapp/server.py`): the database storage with
every rule its own, where each stored row and each proof is read once for that
answer. `StoredQuoteReads` (`webapp/stored_quote_reads.py`) asks for the rows of
all the quotes in a fixed number of grouped questions. `ContentFacts`
(`webapp/content_facts.py`) is the only thing kept between requests: small
results worked out from one stored text, found again only with the SHA-256 the
database reports for that text in the request that asks. It holds at most 16 MB.
Results that can hold a customer's words are also dropped after 30 minutes
unused, by the server's own loop also when no request comes, and with their quote
when this process deletes it; what another request still had in hand of a quote
is then not kept either. A quote deleted by another process, such as the
retention script, leaves by the 30 minutes. The short profile
values of a run stay until the size limit. Files are delivered (download and
view) by the plain storage, with fresh reads.

What each read protects, and what does it now:

| Rule | What proves it |
| --- | --- |
| Who may see a quote, open it or change it | Decided for every quote in every request, from its owner and progress. Never kept. |
| A quote, version or evidence text is the stored one | The database works out its SHA-256 in this request. Another fingerprint means the text is read and judged again. A quote with no creation date is never kept, because its answer uses the time of now. |
| A quote's own proof matches its text | Judged once when its text is read, for the workspace and quote it is stored under; one changed letter judges it again. |
| The version is published, active and of this quote; the run is completed, active and of this job | These columns are read in this request for every quote. |
| An evidence text is the recorded one | The database's fingerprint of the text now is compared with the recorded one in this request. A mismatch proves nothing, and the profile that the quote and its proof name decides. |
| A finished quote's files are the ones it was issued with | `quote_session_issued_publication_proof` (`webapp/server.py`) for the list, an opened quote, a job's answer, a download, View PDF and a save: the quote's own proof, for the pricing reference (id and source) and the company profile that the quote still names. The profile is the one the run saved, or, for a run that saved none, the one the quote and its proof both name. Where the run's published version has a proof, it has to name the same profile and pricing reference too. What the pricing reference or the profile holds now is never read, so changing or deleting either in Settings takes no file away. Whether a run now would make the same file is another question, asked only by Download Excel on Output (`quote_files_are_as_made_now`). |
| Every PDF shown in the list is whole | Read and checked (size and SHA-256) in every list before its link shows, at most eight at once and together at most 16 MB by their recorded sizes; a larger file is held alone. That it was checked is never kept. |
| A version text is damaged | A `publication` that is not an object is refused as the storage refuses it: the list and that quote do not open. A text that is no object at all proves nothing, and that quote alone has no link. |
| A file is still the quote's after its bytes came | A version's file never changes. For a file in the older place, one more question after the files; a changed record answers that quote again with its own check. |
| The quote did not change between two reads of one answer | There is one read of it. A link names the exact publication, and delivery proves it again. |
| An admin's short rows of other people's drafts | Kept apart from the full row; which of the two an admin gets is decided in every request from the owner, whether the quote was generated and its step. No draft, file or record is read for them. |

## Access and protected data

The app protects company profiles with their layouts and logos, pricing
references, quotes with their uploads and files, sign-in sessions and launch
tokens, the AI, database and object storage credentials, and the repository
itself. The guards below assume four kinds of actor: a signed-in person trying
to reach another person's or workspace's data, an outside site or caller that
forges a host, origin or callback, a malformed or hostile upload, and a
contributor who commits private data by mistake.

`webapp/server.py` checks every request in this order:

- `block_untrusted_host` refuses an unknown `Host`; only the exact health GET
  skips it.
- `block_unauthenticated_request`, when sign-in is required, answers a caller
  without a session only for static files, `/api/health`, `/privacy`, `/terms`
  and the sign-in and launch routes. A deploy whose sign-in or proxy settings
  are incomplete answers 503.
- `block_unsafe_post` guards changes, deletes and the support feedback detail
  and evidence reads (the feedback list has only the sign-in and permission
  checks): an `Origin` or `Referer`, when sent, must match the host, the CSRF
  header must be right, and a rate limit applies: by client address, and for the
  three quote save routes by client address and signed-in person
  (`rate_limit_client_id`).

Cross-origin preflight is refused outside the Platform finalisation and quote
API admission routes. `send_security_headers` sets no-store, nosniff, frame denial,
same-origin referrer, opener and resource policies, a strict content security
policy and a permissions policy. Static and download paths must resolve inside
their own root.

In database storage, profiles, pricing references and quotes come only from the
workspace's own rows; a missing row stops the work, and the local and bundled
packs are never used instead. While `protected_job_routes_enabled()` is true
(deploy mode, database storage, database or object artifacts, or Platform
launch), `/api/jobs/{id}` answers only the person who started the job, in the
same workspace, `/api/jobs/{id}/files/...` is 404, and a failed AI draft stops
with a support reference. The local starter draft exists only in plain local
mode.

Reading the stored evidence behind a feedback report
(`GET /api/support/feedback/{id}/evidence?reason=...`) needs the support permission and
the CSRF header. It resolves the exact run, reads and hashes the stored files
again when the run lists any, and writes audit events. Each minute allows 12
detail reads, 30 status changes and 6 evidence reads.

## Reading uploaded PDFs

The server never opens an uploaded PDF itself. PDFium cannot be stopped inside a page, so
`webapp/pdf_pages.py` runs it as a program of its own that the server ends at a time limit.
Three owners hold the state:

- `PdfUser` (`FOR_A_REQUEST`, `FOR_AN_ANALYSIS`): the places, memory and time of one kind of work.
- `PdfWork`: one request's or one draft's time left, page counts and counting program. A staff
  request makes one in `read_json`; a draft has one in `DraftImageCopies`.
- `PdfProgram`: one running program and the place it takes, given back together by `end()`.

| | Save, size check, API upload | Analysis (staff and API) |
| --- | --- | --- |
| Places | 2 | 2, for counting and drawing together |
| Memory of one program (Linux) | 192 MiB | 384 MiB |
| Time for all its PDFs | 5 seconds, waiting for a place included | 180 seconds, waiting not included |
| Time for one PDF or page | what is left of the 5 seconds | 10 seconds to count, 60 to draw a page |
| Programs | one counts all its PDFs | one counts all its PDFs, then one draws each |

The four programs take at most 1,152 of the container's 2,048 MiB, which leaves 896 MiB for the
server. One save with 127 MiB of pictures needs at most 574 MiB of it: an upper bound, because the
sender and the test storage ran in the same process when it was measured. So the 384 MiB stay: a plan
of a million strokes needs about 570 MiB, and two such programs beside two counts (1,584 MiB) would
leave the server 464 MiB, while two saves can run at once. The programs of an analysis run at lower
priority than the server.

PDFium leaves a picture out of the page without a word when it is refused memory for it. So no memory
is refused: a page is drawn whole, or its program ends (`pdf_memory_limit`).

- A thread in the program looks every 5 milliseconds at the memory asked for and ends the program above
  its limit, or when it cannot tell (`end_when_over`). Do not add a limit of the system (`RLIMIT_DATA`)
  as a second net: it would refuse memory.
- PDFium gives unpacked pictures back once a page holds more than 100 MiB of them, instead of
  keeping all until the page is closed (`answer_pdfs`). Up to 100 MiB nothing changes. Photos inside a
  form (a placed page or a group) still all stay.

A program that crashes leaves no crash dump, which would hold the staff's PDF (`limit_program`).

What each does with each kind of PDF (`test_what_each_kind_of_work_does_with_each_kind_of_pdf`
in `tests/test_pdf_reference_limits.py` runs every cell):

| PDF | Save | Size check of a large request | API upload | Analysis |
| --- | --- | --- | --- | --- |
| Ordinary | passes | passes | passes | drawn |
| Over the page limit | refused, 413 | refused, 413 | `DESIGN_REQUIRED` | `pdf_page_limit` |
| Damaged | passes | refused as unreadable | `DESIGN_REQUIRED` | refused as unreadable |
| Slow to count | passes, logged | passes, logged | passes, logged | `pdf_time_limit` |
| Slow to draw | passes | passes | passes | `pdf_time_limit` |
| Ends the program when counted (too much memory, or a crash) | passes, logged | passes, logged | passes, logged | `pdf_memory_limit` |
| Ends the program when drawn | passes | passes | passes | `pdf_memory_limit` |
| The program or its clock cannot start | passes, logged | passes, logged | passes, logged | fails as the server's fault |

A PDF that passes a save or an upload without its count is checked in full by the analysis,
before any AI call. The log says `pdf_not_counted` for a PDF that took too long or too much memory,
and `pdf_program_not_started` for a server that could not start the program. An API job ends as
`DESIGN_REQUIRED` at the first `pdf_time_limit` or `pdf_memory_limit`; when the program cannot
start, the job is tried again later. Staff read that the PDF is too large or too detailed to read
here, and can upload the pages they need as pictures.

A program ends when its work is done, at its time limit, and when its input closes. The input
closes when the server is gone, however it ended, so no program outlives it. The program gets only
the settings Python needs to start, no key and no database address, and what it says about an error
is thrown away.

Known limits: an analysis holds its place while its files are checked, and again for each whole
PDF it draws. While two analyses with crafted or very long PDFs run, a third one with a PDF waits
without a message, for up to 180 seconds of PDF work of the one that ends first plus the time the
server takes to write its pages. Saves, uploads and analyses without a PDF do not wait. The export
of an API quote with a PDF checks its files again and waits for the same two places, also without a
limit. The 180 seconds leave out the start of each program, which may take up to 60 seconds. A page
that needs more than 384 MiB is refused as `pdf_memory_limit`, measured on Linux:

- more than about 650,000 separate strokes with widths and greys of their own, or 1,200,000 plain ones
  (CI draws 300,000 and refuses 2 million);
- more than 9 photos of 12 megapixels in one form;
- one very large progressive JPEG, which PDFium must hold whole: from about 110 megapixels in the usual
  kind (4:2:0), 60 in full colour detail (4:4:4), 44 in CMYK and 185 in grey. A baseline JPEG of that
  size is drawn.

Windows, used for development only, has no memory limit or lower priority for the program.

## Draft files, publication and generation records

In object artifact mode a draft's reference files are stored objects, and the
saved row never holds their bytes inline. Opening a draft checks each file's name, type, size and
SHA-256; a missing or different file answers 503. A read never repairs: an
older row that still holds inline bytes answers 503 with `recovery_required`
until the maintenance tool in
[storage mode](platform-scoped-storage-mode.md#maintenance-tools) moves it. The
name shown to staff is kept apart from the stored name. Generation is refused
with 409 when the files sent differ from the saved draft's.

Generated files are staged under their run first. One transaction then checks
the stored size and hash again, marks the old version superseded and switches
the quote row only if its publication state has not changed since. A draft or
pricing saved meanwhile is kept. A job removes only the scratch folders it
created itself (`scratch_ownership`). A failed cleanup after publication is
logged as a warning; before publication it fails the job.

A generated quote keeps its own record of the profile and price list that made
it (id, name, source and a checksum of those), so renaming or deleting either
later does not change it (`quote_session_generation_snapshot`).

The generation record (`webapp/forensics.py`) starts with a short request record
(`request_manifest`: counts and ids). The quote's rows and Quote Basis follow as
`request_rows` just before the file generator gets them, so a refused run keeps
none: its short record has the error code, the draft version, a fingerprint of the
rows and the numbers of the refused rows. The rows hold at most 8 MiB, more than a
quote within the Quote Basis size limits needs; a larger or invalid request is
recorded as a refused run (`request_evidence_too_large`,
`request_evidence_invalid`). The manifest has the same limit and keeps the quote's
rows and Quote Basis whole up to it; over 1 MiB in all, its copies of the pricing
reference, profile, layout and brief are cut to summaries. At startup, a run that is
unfinished after 15 minutes and not active is marked `abandoned`, with its manifest,
audit event and telemetry in one transaction.
