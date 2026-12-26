// A Duplicate is an exact copy of its source's saved state, for whoever makes it (#445, INT-SQAG-202611270013).
// copiedQuoteStateDifferences compares two saved quote records (GET /api/quote-sessions/<id>) field by field and
// returns every difference except the ones a copy is meant to have, each named below with its reason:
// - Ids, owner and timestamps: the copy is a new quote of whoever made it, with its own save version. The source's
//   quote id reads as the copy's id wherever the source names itself (its Customer checkpoint), and the Customer
//   checkpoint names the service of whoever made the copy.
// - Files (owner answer B3, INT-SQAG-202611270008): the copy has no Excel or PDF until Generate.
// - Prices are granted by the server for the copy itself (PR 454): its ledger is its own, and only rows in its
//   Output are priced. Its Reset rows, the rows Output was first built from and the Output that waits for the next
//   Confirm (heldOutput) keep their rows and wording without the source's prices, and so does the line item kept for each
//   line X'd in Quote Basis (INT-SQAG-202612020003): ticked on the copy, its next Confirm prices the line afresh. A
//   copy of a quote that never reached Output has no prices until its own Confirm. A row's
//   status says how its price was set and is compared everywhere, with one change the copy is meant to have: a row
//   without its source's catalogue price reads "unmatched" (as Duplicate marks it).
// - The server's receipts for a row with no catalogue match (deferred_pricing, unmatched_pricing_offer) are signed for
//   the quote they were issued to: the copy holds one of its own wherever its source does, and never its source's.
// - The analysis' seal stays with the source; the copy notes the pricing reference that seal names, and which lines its
//   source held at their catalogue price, so Quote Basis shows them in the same group until its Confirm.
// - A row set to Included has no price: its price mode is compared, and the numbers and label the page leaves on it until
//   the quote is reopened are not.
// - A row staff re-worded and have not priced again keeps the numbers of its ended price in the source's record, where
//   Output does not show them: the copy, which never holds a price the server has not accepted, must have none (the
//   same numbers in both are a difference).
// - Output's messages after an edit (outputErrors) go when a quote is opened, the source too, so a copy starts without.
// - The booth size card's own rows are held in the copy as the page writes a row without its price: with an empty price label,
//   without its catalogue section, and without a receipt for a row the card gives another quantity (its next Confirm gives one).
// A number saved as text on one side and as a number on the other (a quantity of "36" and 36) is the same value, and so
// are the two ways a row without a price is saved (null and "").

const SKIPPED = new Set([
  "session_id", "owner", "created_at", "updated_at", "draft_version", "page_saves", "draft_state.savedAt",
  "draft_state.customerStepCheckpoint.recoveryScope", "draft_state.outputErrors",
  "exports", "publication", "generation_snapshot", "status.quote_generated", "status.xlsx_exported", "status.pdf_exported",
  "status.draft_modified", "draft_state.downloadFile", "draft_state.pdfFile", "draft_state.downloadFileRevision",
  "draft_state.pdfFileRevision",
  "pricing_ledger", "draft_state.originalAnalysisSnapshot.pricing_analysis_seal",
  "draft_state.originalAnalysisSnapshot.pricing_reference", "draft_state.originalAnalysisSnapshot.copied_matches",
  "draft_state.knownDetailsSize.proposal.applied.pricing_analysis_seal",
  "draft_state.knownDetailsSize.proposal.applied.pricing_reference", "draft_state.knownDetailsSize.proposal.applied.copied_matches",
]);
// Rows that keep their rows and wording in the copy, without the source's prices.
const UNPRICED_ROWS = new Set(["draft_state.originalOutputRows", "draft_state.pricingMatches",
  "draft_state.heldOutput.rows", "draft_state.heldOutput.confirmedRows",
  "draft_state.originalAnalysisSnapshot.line_items", "draft_state.knownDetailsSize.proposal.applied.line_items"]);
const PRICE_FIELDS = ["pricing_authority", "catalog_description", "catalog_unit_price", "pricing_keyword",
  "pricing_reference_description", "unit_price_override", "amount", "approved_quote_amount", "effective_unit_price",
  "pricing_basis_amount", "pricing_basis_currency", "pricing_basis_digest", "pricing_reference_id", "pricing_reference_source"];
// The server's receipts, which a copy has of its own (see above).
const ROW_OWN_FIELDS = new Set(["deferred_pricing", "unmatched_pricing_offer"]);
// What an Included row may still hold on one side only (see above).
const INCLUDED_LEFTOVERS = new Set(["catalog_unit_price", "effective_unit_price", "pricing_basis_amount", "display_price"]);
// What a row whose price has ended may still hold in the source only (see above): its numbers, and what they were in.
const ENDED_PRICE_NUMBERS = ["unit_price_override", "effective_unit_price", "pricing_basis_amount", "approved_quote_amount"];
const ENDED_PRICE_FIELDS = new Set([...ENDED_PRICE_NUMBERS, "pricing_basis_currency", "pricing_basis_digest", "pricing_reference_id", "pricing_reference_source"]);
const ROW_LISTS = /^draft_state\.(lineItems|outputRows|originalOutputRows|pricingMatches|heldOutput\.(?:rows|confirmedRows)|originalAnalysisSnapshot\.line_items|knownDetailsSize\.proposal\.applied\.line_items)\[\d+\]$/;

// The rows of the booth size card, and what one may lack in the copy (see above).
const SIZE_CARD_ROW = /^draft_state\.knownDetailsSize\.proposal\.applied\.line_items\[\d+\]$/;
const SIZE_CARD_LEFT_OUT = new Set(["display_price", "reference_section", "unmatched_pricing_offer"]);

const outputIds = (record) => new Set((record?.draft_state?.outputRows || []).map((row) => String(row?.source_basis_line_id || "")));
const plain = (value) => value && typeof value === "object" && !Array.isArray(value);
const sameNumber = (a, b) => (typeof a === "number" && typeof b === "string" && b.trim() !== "" && Number(b) === a)
  || (typeof b === "number" && typeof a === "string" && a.trim() !== "" && Number(a) === b);
const bothEmpty = (a, b) => (a === null || a === "") && (b === null || b === "");
const priceEnded = (row) => row.pricing_authority?.variant === "historical";
const endedPriceLeftOut = (a, b, key) => ENDED_PRICE_FIELDS.has(key) && priceEnded(a) && priceEnded(b) && (b[key] ?? "") === "";
const bothIncluded = (a, b) => a.price_mode === "Included" && b.price_mode === "Included";

function withoutPrices(rows) {
  return Array.isArray(rows) ? rows.map((row) => {
    if (!plain(row)) return row;
    const kept = { ...row };
    for (const field of PRICE_FIELDS) delete kept[field];
    // Without its catalogue price a row is unmatched, as Duplicate marks it (copiedQuotePricingRow); any other status stays.
    if (row.pricing_authority?.variant === "catalog") kept.status = "unmatched";
    return kept;
  }) : rows;
}

export function copiedQuoteStateDifferences(source, copy) {
  const differences = [];
  const sourceId = String(source?.session_id || "");
  const copyId = String(copy?.session_id || "");
  const sourceOutput = outputIds(source);
  const copyOutput = outputIds(copy);
  const walk = (a, b, path) => {
    if (SKIPPED.has(path)) return;
    if (UNPRICED_ROWS.has(path)) {
      a = withoutPrices(a);
      b = withoutPrices(b);
    } else if (path === "draft_state.lineItems" && sourceOutput.size) {
      // The kept rows of lines X'd in Quote Basis hold the source's prices, and the copy's hold none.
      const kept = (rows, output) => (Array.isArray(rows)
        ? rows.map((row) => (output.has(String(row?.source_basis_line_id || "")) ? row : withoutPrices([row])[0])) : rows);
      a = kept(a, sourceOutput);
      b = kept(b, copyOutput);
    } else if (path === "draft_state.lineItems") {
      // Before Output nothing in the copy is priced yet: Confirm prices it.
      a = withoutPrices(a);
      b = withoutPrices(b);
    }
    if (typeof a === "string" && sourceId && a === sourceId) a = copyId;
    if (a === b || sameNumber(a, b) || bothEmpty(a, b)) return;
    if (Array.isArray(a) && Array.isArray(b)) {
      if (a.length !== b.length) differences.push({ path, source: `${a.length} entries`, copy: `${b.length} entries` });
      for (let index = 0; index < Math.min(a.length, b.length); index += 1) walk(a[index], b[index], `${path}[${index}]`);
      return;
    }
    if (plain(a) && plain(b)) {
      if (ROW_LISTS.test(path) && priceEnded(b)) {
        for (const key of ENDED_PRICE_NUMBERS) {
          if ((b[key] ?? "") !== "" && (b[key] === a[key] || sameNumber(a[key], b[key]))) differences.push({ path: `${path}.${key}`, source: "an ended price", copy: "its source's ended price" });
        }
      }
      for (const key of [...new Set([...Object.keys(a), ...Object.keys(b)])].sort()) {
        if (ROW_LISTS.test(path) && ROW_OWN_FIELDS.has(key) && a[key] && b[key] && a[key] !== b[key]) continue;
        if (ROW_LISTS.test(path) && ROW_OWN_FIELDS.has(key) && a[key] && a[key] === b[key]) {
          differences.push({ path: `${path}.${key}`, source: "its own receipt", copy: "its source's receipt" });
          continue;
        }
        if (ROW_LISTS.test(path) && endedPriceLeftOut(a, b, key)) continue;
        const next = path ? `${path}.${key}` : key;
        if (!(key in a) || !(key in b)) {
          if (ROW_LISTS.test(path) && bothIncluded(a, b) && INCLUDED_LEFTOVERS.has(key)) continue;
          if (SIZE_CARD_ROW.test(path) && SIZE_CARD_LEFT_OUT.has(key) && (b[key] ?? "") === "") continue;
          if (!SKIPPED.has(next)) differences.push({ path: next, source: key in a ? "present" : "absent", copy: key in b ? "present" : "absent" });
          continue;
        }
        walk(a[key], b[key], next);
      }
      return;
    }
    differences.push({ path, source: JSON.stringify(a)?.slice(0, 200), copy: JSON.stringify(b)?.slice(0, 200) });
  };
  walk(source, copy, "");
  const analysed = (record) => record?.draft_state?.originalAnalysisSnapshot;
  const reference = (snapshot) => snapshot?.pricing_analysis_seal?.reference || snapshot?.pricing_reference || null;
  walk(reference(analysed(source)), reference(analysed(copy)), "the analysis' pricing reference");
  return differences;
}
