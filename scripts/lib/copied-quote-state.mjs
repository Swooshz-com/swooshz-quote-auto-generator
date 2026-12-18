// A Duplicate is an exact copy of its source's saved state, for whoever makes it (#445, INT-SQAG-202611270013).
// copiedQuoteStateDifferences compares two saved quote records (GET /api/quote-sessions/<id>) field by field and
// returns every difference except the ones a copy is meant to have, each named below with its reason:
// - Ids, owner and timestamps: the copy is a new quote of whoever made it, with its own save version. The source's
//   quote id reads as the copy's id wherever the source names itself (its Customer checkpoint), and the Customer
//   checkpoint names the service of whoever made the copy.
// - Files (owner answer B3, INT-SQAG-202611270008): the copy has no Excel or PDF until Generate.
// - Prices are granted by the server for the copy itself (PR 454): its ledger is its own, and only rows in its
//   Output are priced. Its Reset rows and the rows Output was first built from keep their rows and wording without
//   the source's prices. The source keeps a line item for each line X'd in Quote Basis; the copy keeps none, so
//   un-X'ing that line on the copy asks for a price (INT-SQAG-202612020003). A copy of a quote that never reached
//   Output has no prices until its own Confirm. A row's status is the server's label for how its price was set and is
//   compared everywhere, with the changes the copy is meant to have: a row without its source's catalogue price reads
//   "unmatched" (as Duplicate marks it), and the server labels the copy's rows again, so a price typed on an unmatched
//   row reads "manual-price" (the price itself is compared) and the page's "included" on an Included row (a standard
//   service row) reads empty.
// - The server's receipts for a row with no catalogue match (deferred_pricing, unmatched_pricing_offer) are signed for
//   the quote they were issued to, so a copy never holds its source's. A row whose price its source left for later
//   then asks for a price in the copy; no check here covers that yet (#445).
// A number saved as text on one side and as a number on the other (a quantity of "36" and 36) is the same value.

const SKIPPED = new Set([
  "session_id", "owner", "created_at", "updated_at", "draft_version", "draft_state.savedAt",
  "draft_state.customerStepCheckpoint.recoveryScope",
  "exports", "publication", "generation_snapshot", "status.quote_generated", "status.xlsx_exported", "status.pdf_exported",
  "status.draft_modified", "draft_state.downloadFile", "draft_state.pdfFile", "draft_state.downloadFileRevision",
  "draft_state.pdfFileRevision",
  "pricing_ledger", "draft_state.originalAnalysisSnapshot.pricing_analysis_seal",
]);
// Rows that keep their rows and wording in the copy, without the source's prices.
const UNPRICED_ROWS = new Set(["draft_state.originalOutputRows", "draft_state.pricingMatches",
  "draft_state.originalAnalysisSnapshot.line_items"]);
const PRICE_FIELDS = ["pricing_authority", "catalog_description", "catalog_unit_price", "pricing_keyword",
  "pricing_reference_description", "unit_price_override", "amount", "approved_quote_amount", "effective_unit_price",
  "pricing_basis_amount", "pricing_basis_currency", "pricing_basis_digest", "pricing_reference_id", "pricing_reference_source"];
// Fields a copy has of its own on every row: the server's receipts (see above).
const ROW_OWN_FIELDS = new Set(["deferred_pricing", "unmatched_pricing_offer"]);
const ROW_LISTS = /^draft_state\.(lineItems|outputRows|originalOutputRows|pricingMatches|originalAnalysisSnapshot\.line_items)\[\d+\]$/;

const outputIds = (record) => new Set((record?.draft_state?.outputRows || []).map((row) => String(row?.source_basis_line_id || "")));
const plain = (value) => value && typeof value === "object" && !Array.isArray(value);
// The labels the server gives the copy's rows again (see above). The hand-set price authority and the price mode are
// compared as any other field.
const relabelledForCopy = (a, b) => (a.status === "unmatched" && b.status === "manual-price" && b.pricing_authority?.variant === "manual")
  || (a.status === "included" && !b.status && a.price_mode === "Included" && b.price_mode === "Included");
const sameNumber = (a, b) => (typeof a === "number" && typeof b === "string" && b.trim() !== "" && Number(b) === a)
  || (typeof b === "number" && typeof a === "string" && a.trim() !== "" && Number(a) === b);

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
      // The kept rows of lines X'd in Quote Basis hold the source's prices; the copy's line items are its Output rows.
      a = Array.isArray(a) ? a.filter((row) => sourceOutput.has(String(row?.source_basis_line_id || ""))) : a;
      b = Array.isArray(b) ? b.filter((row) => copyOutput.has(String(row?.source_basis_line_id || ""))) : b;
    } else if (path === "draft_state.lineItems") {
      // Before Output nothing in the copy is priced yet: Confirm prices it.
      a = withoutPrices(a);
      b = withoutPrices(b);
    }
    if (typeof a === "string" && sourceId && a === sourceId) a = copyId;
    if (a === b || sameNumber(a, b)) return;
    if (Array.isArray(a) && Array.isArray(b)) {
      if (a.length !== b.length) differences.push({ path, source: `${a.length} entries`, copy: `${b.length} entries` });
      for (let index = 0; index < Math.min(a.length, b.length); index += 1) walk(a[index], b[index], `${path}[${index}]`);
      return;
    }
    if (plain(a) && plain(b)) {
      for (const key of [...new Set([...Object.keys(a), ...Object.keys(b)])].sort()) {
        if (ROW_LISTS.test(path) && (ROW_OWN_FIELDS.has(key) || (key === "status" && relabelledForCopy(a, b)))) continue;
        const next = path ? `${path}.${key}` : key;
        if (!(key in a) || !(key in b)) {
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
  return differences;
}
