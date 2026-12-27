# Pricing Catalog Import Preview

## Purpose

Pricing catalog import lets Settings create a reviewed company pricing reference from supplier catalog files without saving the raw upload as the final reference.

## Desired AI-assisted flow

1. An admin opens Settings -> Pricing References -> New / Import.
2. The admin enters a Pricing Reference name and chooses the GST/VAT label and rate.
3. The admin uploads a `.xlsx`, `.csv`, or `.md` pricing catalog.
4. The server extracts bounded content only.
5. AI normalizes messy catalog content into pricing reference rows when needed.
6. AI enriches every parsed row with source-backed matching metadata.
7. The UI renders an editable preview table.
8. The admin edits invalid or uncertain rows.
9. Save Reference stays disabled until required fields and AI metadata enrichment are valid.
10. Nothing is saved until the admin confirms Save Reference.

## Supported input types

- `.xlsx` workbook files.
- `.csv` files.
- `.md` Markdown catalog notes.

Normalized `.xlsx` and `.csv` templates can be parsed deterministically for row data, but every user-facing import preview must complete AI metadata enrichment before Save Reference is enabled. Messy workbook, CSV, and Markdown layouts use AI normalization first, then the same mandatory metadata enrichment step.

Missing AI configuration keeps the preview unsaved and Save Reference disabled. The response retains a configuration-required review state and a support reference that matches the server log. Transport failures, refusals and invalid model output remain failed imports; they do not become successful empty previews.

## Messy import regression coverage

Messy workbook import coverage uses synthetic generated workbooks in automated tests. Do not commit ad hoc pricing-reference workbooks under `docs/` for manual import testing; keep raw pricing uploads in ignored local/runtime storage and delete generated pricing-reference packs after any manual test.

Imported repo pricing-reference packs must not become the app-level default merely because their folder name sorts first. The protected default should come from the active profile's `default_pricing_reference`; imported test packs should remain deletable unless a profile explicitly uses them as its default.

## Safe extraction boundaries

- Upload size is bounded before parsing.
- XLSX zip entries, total uncompressed XML, shared strings, rows, and columns are bounded.
- Extracted AI context is row-oriented and limited to non-empty cells and short text snippets.
- Raw upload content is not saved as the pricing reference and is not returned in public responses.
- Formula-like text beginning with `=`, `+`, `-`, or `@` is neutralized before preview/save.

## Multi-row description and remarks stitching

Real catalogs may split one pricing item across physical rows. Import should detect continuation rows where core pricing fields are blank but description or remark cells contain text. Continuation description text is appended to the previous item with `; `. Continuation remark text is appended to previous remarks with `; `.

The stitcher must preserve casing, all-caps remarks, dimensions, units, and technical wording. It must not merge independent priced rows such as rigging points when those rows include their own unit, cost, markup, or other pricing identity.

For recognized section-numbered pricing workbooks, bullet or note-style continuation rows belong in remarks, not in the customer-facing pricing reference description. A bullet or note in the description column that says what a price does not include stays in the description.

Remarks are internal. A text stays in the column the file or the admin gave it, whatever it says: the app never puts a remark into the description, on import or on Save Changes. When the AI reads a sheet and answers a price condition as a remark, the import gives it back to the description only where the file has it in the one cell that also holds the item's name. What a column holds is never guessed: a condition in another cell, or in two cells of the item's rows, stays under remarks. Where the AI itself writes a remark into a description, the app cannot tell, so the admin reviews every row before saving. Remarks go to the AI together with the price list when a quote is drafted. Remarks that an earlier release put into a description stay there until an admin takes them out.

Import cleanup has two layers:

- Optional ignored local rules may be placed at `_pricing-references/import-cleanup-rules.json` for safe known cleanup such as typography, word-slash spacing, customer-facing `m2` to `sqm`, and audited typo replacements. The repo does not track pricing-reference cleanup data by default.
- AI normalization for messy/unrecognized workbooks should infer additional obvious spelling, OCR, spacing, and unit cleanup from that workbook's own repeated terms, nearby rows, section headings, and standard unit notation. AI must not paraphrase, market-polish, simplify, or rename technical catalog descriptions.

After save, the pricing reference text is authoritative. Later quote-basis and output logic must use the saved customer-facing description word for word.

AI provider routing:

- Import normalisation uses the explicit `PRICING_IMPORT` route; matching metadata before and after save uses `PRICING_METADATA`.
- Both use the fixed OpenRouter Responses transport and the complete configuration in [the gateway contract](ai-gateway.md), with no source model defaults or alternate-provider fallback.
- Each operation captures one immutable model/effort/endpoint configuration. Metadata batches share that snapshot. Missing or unsupported configuration fails before transport.
- Each pricing call has one send and an explicit configured timeout. A failure remains visible through the pricing review flow with a safe support reference.

AI normalization and metadata responses share strict JSON-object and provider
completion admission with the other AI routes. Refusal or incomplete status cannot
be accepted merely because a partial response contains valid JSON. Duplicate keys,
array wrappers and nonfinite numbers reject. An invalid response never becomes
a successful import preview or triggers an alternate provider.
Saved pricing values, selected currency/tax and source-backed matching metadata
remain authoritative and are not inferred from response formatting.

## Saved order and matching metadata

Saved pricing rows carry:

- `category_order`: the source category index, or first-seen category order when the source has no numeric index.
- `item_order`: the source row order.
- `match_terms`: item-level search terms. Deterministic parsing adds only literal terms from the saved description, aliases, remarks, section, and unit; mandatory AI metadata enrichment adds additional source-backed terms derived from that uploaded catalog.
- `object_families`: source-backed family labels supplied by mandatory AI metadata enrichment or edited reference data. Deterministic parsing preserves this field when provided but does not invent catalog families in Python.

Quote-basis sorting should prefer `category_order` and `item_order` when the selected sorting mode follows the pricing reference. AI matching and repair should use saved `match_terms` and `object_families` from the pricing reference instead of adding customer/sample-specific runtime keyword patches.

## AI normalization schema

AI normalization returns rows with these fields:

- `section`
- `description`
- `unit_hint`
- `internal_cost`
- `markup_multiplier`
- `remarks`
- `aliases`
- `match_terms`
- `object_families`
- `warning` or `status`

AI should preserve short technical catalog rows, include aliases/remarks useful for retrieval, and keep each text in the column it comes from: a commercial note in the item's own cell stays in the description, one in a remarks column stays in remarks. AI should derive `match_terms` and `object_families` from the uploaded catalog's own wording, nearby rows, remarks, headers, and product context. Deterministic save-time enrichment may append literal `match_terms`, but it must not replace mandatory AI metadata, overwrite AI-provided values, or generate hardcoded semantic families.

## Editable preview table

The preview table exposes section, description, unit hint, internal cost, markup multiplier, remarks, aliases, and warning/status. Invalid rows remain visible for correction where possible. Save is disabled until required fields are valid, duplicate IDs are handled, and AI metadata enrichment succeeds.

A row with a description but no usable cost or markup, such as a file that gives only a unit price, is an invalid row: it stays in the table with the missing number empty for the admin to enter. The import never derives a cost or markup from another number. Only a row without a description, or over the row limit, is left out, and the preview names each such row and why.

Internal cost is what the company pays; the selling price is cost times markup, to the cent, with exactly half a cent rounded up (1.15 x 1.3 is 1.50). A saved reference keeps its stored prices, on screen and in the Excel, until an admin saves a change to it; that save works out every row's price again. A list that is already in selling prices takes markup 1, and the markup cell's hover text says so. A file with no rows to read (an empty file, blank cells only, a CSV with only a header line, or blank Markdown) is refused with "This file has no rows to import." before any AI call.

## User confirmation before save

Preview generation is not persistence. The company pricing reference is written only after the admin clicks Save Reference.

## Deferred items

- Full DB-backed persistence.
- Advanced multi-sheet workbook inference.
- Richer human-in-the-loop AI editing UI.
- Full profile CRUD.
- Deployment/auth architecture changes.
