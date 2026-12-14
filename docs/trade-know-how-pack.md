# Industry trade know-how pack

An industry pack is the trade know-how the AI draft reads before it analyses a
booth: general tips an experienced estimator would apply, and tips for
counting each physical object once. It comes with the product, one pack per
industry (owner decision INT-SQAG-202611270004, 27 Nov 2026: exhibition booths
first, interior design later), so adding an industry is a new data file, not a
change to the analysis.

- **Where:** `templates/trade-know-how/<id>.json`. The active pack is
  `ACTIVE_PACK_ID` in `webapp/trade_know_how.py` (today `exhibition`).
- **What reads it:** every AI draft (single-pass, batched synthesis,
  Re-analyse and the Quotation API draft step) adds the pack's tips to the
  draft prompt, before the quote context. Edits to the file apply on the next
  draft.
- **What it never does:** set, change or grant a price. The selected pricing
  reference stays the only price authority, and the prompt says the pricing
  catalogue, staff-confirmed facts and the draft rules come before any tip.
- **If it breaks:** a missing pack file, or one that breaks the schema, stops
  the draft before any AI call with the generic configuration failure; the log
  records stage `trade_know_how`, reason `pack_invalid`, never pack text.
- **Evidence:** a draft's forensic summary keeps `trade_know_how`
  (`pack` id and `sha256` digest of the file), never the tips.

## Schema (version 1)

The loader refuses anything outside this shape (default-deny):

| Key | Type | Rule |
|---|---|---|
| `schema_version` | integer | `1` |
| `id` | string | lowercase slug, equal to the file name without `.json` |
| `label` | string | one line, at most 80 characters; read as "Trade know-how for <label>" |
| `general_tips` | list of strings | 1 to 30 tips, each one line of at most 300 characters |
| `duplicate_tips` | list of strings | same rule; how to count each physical object once |

No other key is allowed, and a tip is plain text: no objects, lists or maps.
The pack's whole prompt text stays within 8,000 characters, inside the draft
request's text reserve.

## What a tip may say

General trade know-how only (AGENTS.md Engineering). Keep one tip per line in
the file so the guard can name the line. `python
scripts/validate_dynamic_pricing_reference_rules.py` (run in CI) fails a pack
that:

- breaks the schema above;
- names any pricing reference id or profile id shipped in `templates/` or the
  test fixtures, or holds an id-shaped token (a slug of three or more parts
  such as `floor-finish-row`);
- writes a word-to-row or word-to-word mapping (`->`, `=>`, `maps to`,
  `alias of`, or `'word': 'word'`);
- names a pricing row description, section or alias, a profile label, preset
  name or company name of two or more words from that data;
- holds any literal the source-code guard already bans.

So: "a curved run is measured along the curve" is a tip; "curved wall uses row
X" or a list of words that mean a row is not.

## Adding an industry

1. Add `templates/trade-know-how/<id>.json` in this schema.
2. Run `python scripts/validate_dynamic_pricing_reference_rules.py` and
   `python -m unittest tests.test_trade_know_how`.
3. Point `ACTIVE_PACK_ID` at it. Choosing a pack per workspace or pricing
   reference is not built yet: it needs a setting and owner-approved screen
   work.
