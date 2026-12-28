"""Output step: greyed Download Excel and View PDF say why, and the status follows Quote Basis (#443).

Runs the production browser functions in Node with synthetic state. File freshness, row
validation and pricing stats are inputs to the functions under test, so they are set per case.
"""
import subprocess
import unittest

from tests.test_webapp import ROOT, require_node

SCRIPT = r"""
const fs = require("fs");
const assert = require("assert");
const source = fs.readFileSync("webapp/static/app.js", "utf8");
function extract(name) {
  const match = new RegExp(`(?:async )?function ${name}\\(`).exec(source);
  assert.ok(match, `Missing production function ${name}`);
  const body = source.indexOf(") {", match.index) + 2;
  let depth = 0;
  for (let i = body; i < source.length; i++) {
    if (source[i] === "{") depth++;
    if (source[i] === "}" && --depth === 0) return source.slice(match.index, i + 1);
  }
  throw new Error(`Unclosed production function ${name}`);
}

function button() {
  const attributes = {};
  return { title: "", href: "", download: "", textContent: "", tabIndex: 0,
    classList: { values: new Set(), toggle(name, on) { on ? this.values.add(name) : this.values.delete(name); } },
    setAttribute(name, value) { attributes[name] = value; }, getAttribute(name) { return attributes[name]; } };
}
const elements = { sideDownloadButton: button(), sideViewPdfButton: button() };
let state = {};
let rowsValid = true;
let reviewRequired = false;
let freshXlsx = false;
let freshPdf = false;
let pendingRows = 0;
let rowErrors = [];
function outputRowsValid() { return { valid: rowsValid, errors: rowErrors }; }
function quoteCommercialReviewRequired() { return reviewRequired; }
function downloadFileIsFresh() { return freshXlsx; }
function pdfFileIsFresh() { return freshPdf; }
function matchSummaryStats() { return { totalPending: pendingRows }; }
// The pricing reference as it is now, and rows whose catalogue price came from it or from the version before.
const current = "sha256:" + "1".repeat(64);
const currentPricingReference = () => ({ digest_sha256: current });
const pricingReferenceAuthorityBasis = (reference) => ({ digest: reference.digest_sha256 });
const effectiveOutputUnitPrice = (row) => (row.pricing_authority.catalog_digest === current ? row.pricing_authority.price : null);
const outputPricingIsDeferred = () => false;
const typedPriceInOtherCurrency = () => null; // tests/test_changed_reference_prices.py
const pricedRow = (digest) => ({ source_basis_line_id: "row-a", price_mode: "Priced", pricing_authority: { variant: "catalog", price: 12, catalog_digest: digest } });
const oldRow = pricedRow("sha256:" + "0".repeat(64));
// What a redraw of Output leaves of the row: the old price's proof is gone.
const redrawnRow = { ...oldRow, pricing_authority: { variant: "historical" } };
function textConstant(name) {
  return source.match(new RegExp(`^const ${name} = "(.*)";$`, "m"))[1];
}
const COMMERCIAL_DETAILS_REASON = textConstant("COMMERCIAL_DETAILS_REASON");
const VIEW_ONLY_FILE_REASON = textConstant("VIEW_ONLY_FILE_REASON");
const PRICE_CHANGED_REASON = textConstant("PRICE_CHANGED_REASON");
const OLDER_OUTPUT_REASON = textConstant("OLDER_OUTPUT_REASON");
const QUESTIONS_FIRST_REASON = textConstant("QUESTIONS_FIRST_REASON");
let shownErrors, shownReason;
const appIsBusy = () => false;
const STEP_BLOCKED_TITLE = "";
const renderOutputValidationMessages = (errors) => { shownErrors = errors; };
const showBlockedAction = (reason) => { shownReason = reason(); };
eval(["outputIsOlder", "outputWaitsForConfirm", "pricedFromOldReference", "pricesWaitForConfirm", "sayDownloadBlocked", "downloadButtonBlockReason", "pdfRowsValid", "updateDownloadButton", "outputHeaderStatus"].map(extract).join("\n"));

function check(name, setup, expected) {
  state = { activeSidePanel: "output", isGenerating: false, isPreparingOutput: false, quoteViewOnly: false,
    outputRows: [], originalOutputRows: [],
    downloadFile: { url: "/synthetic.xlsx", name: "quotation.xlsx" }, pdfFile: { url: "/synthetic.pdf" } };
  rowsValid = true; reviewRequired = false; freshXlsx = true; freshPdf = true;
  setup();
  updateDownloadButton();
  const { sideDownloadButton: excel, sideViewPdfButton: pdf } = elements;
  assert.deepStrictEqual(
    { excel: [excel.title, excel.getAttribute("aria-disabled")], pdf: [pdf.title, pdf.getAttribute("aria-disabled")] },
    expected, name);
}

check("ready", () => {}, { excel: ["", "false"], pdf: ["", "false"] });
check("a row needs a price", () => { rowsValid = false; },
  { excel: ["Price every row first.", "true"], pdf: ["Price every row first.", "true"] });
check("commercial review", () => { reviewRequired = true; },
  { excel: ["Check the quote's commercial details first.", "true"], pdf: ["Check the quote's commercial details first.", "true"] });
// Prices of an earlier version of the pricing reference come in at Confirm, not by hand (#250): the reason names that
// button, also after a redraw of Output, which drops the old price's proof.
const CONFIRM = "The pricing reference changed. On the Quote Basis step, press Confirm Quotation Basis to bring in its new prices.";
const PRICE = "Price every row first.";
const both = (reason) => ({ excel: [reason, "true"], pdf: [reason, "true"] });
const oldPrices = (rows, more = {}) => () => { rowsValid = false; Object.assign(state, { outputRows: rows, originalOutputRows: [oldRow], ...more }); };
check("old prices", oldPrices([oldRow]), both(CONFIRM));
check("old prices after a redraw", oldPrices([redrawnRow]), both(CONFIRM));
check("a row that never had a price", oldPrices([{ ...redrawnRow, source_basis_line_id: "row-b" }]), both(PRICE));
check("prices of the reference as it is now", oldPrices([pricedRow(current)], { originalOutputRows: [pricedRow(current)] }), both(PRICE));
check("old prices, opened to read", oldPrices([oldRow], { quoteViewOnly: true }), both(PRICE));
check("old prices while a review stands", () => { oldPrices([oldRow])(); reviewRequired = true; }, both(PRICE));
// Pressed: the rows' missing prices are not listed as ones to type, and any other fault is.
rowErrors = ["Row 1: Unit price is required.", "Row 1: Unit is required."];
check("old prices, for the press", oldPrices([oldRow]), both(CONFIRM));
sayDownloadBlocked();
assert.deepStrictEqual([shownReason, shownErrors], [CONFIRM, ["Row 1: Unit is required."]]);
check("a missing price, for the press", oldPrices([pricedRow(current)], { originalOutputRows: [], basisConfirmed: true }), both(PRICE));
sayDownloadBlocked();
assert.deepStrictEqual([shownReason, shownErrors], [PRICE, rowErrors]);
// The Output of before a new analysis waits for Confirm, whatever became of its reference.
const OLDER = "Quote Basis changed since this Output was made. On the Quote Basis step, press Confirm Quotation Basis.";
check("an older Output, for the press", oldPrices([redrawnRow], { originalOutputRows: [], basisConfirmed: false }), both(OLDER));
sayDownloadBlocked();
assert.deepStrictEqual([shownReason, shownErrors], [OLDER, ["Row 1: Unit is required."]]);
for (const answer of ["", "The vinyl one"]) {
  check("an older Output with a question, for the press", oldPrices([redrawnRow], { originalOutputRows: [], basisConfirmed: false,
    blockingClarificationQuestions: [{ question: "Which floor?", answer, status: answer ? "answered" : "open" }] }), both(QUESTIONS_FIRST_REASON));
  sayDownloadBlocked();
  assert.deepStrictEqual([shownReason, shownErrors], [QUESTIONS_FIRST_REASON, ["Row 1: Unit is required."]]);
}
check("an older Output, opened to read", oldPrices([redrawnRow], { originalOutputRows: [], basisConfirmed: false, quoteViewOnly: true }), both(PRICE));
// So does an Output whose rows a Quote Basis change took out (a typed quantity, Re): it is not a quote without rows.
const takenOut = (more = {}) => oldPrices([], { originalOutputRows: [], basisConfirmed: false, heldOutput: { rows: [pricedRow(current)], confirmedRows: [], lines: [] }, ...more });
check("an Output emptied by a Quote Basis change", takenOut(), both(OLDER));
check("an emptied Output, opened to read", takenOut({ quoteViewOnly: true }), both(PRICE));
check("a quote never confirmed", takenOut({ heldOutput: null }), both(PRICE));
check("preparing", () => { state.isPreparingOutput = true; },
  { excel: ["Preparing the quote...", "true"], pdf: ["Preparing the quote...", "true"] });
check("generating", () => { state.isGenerating = true; },
  { excel: ["Preparing the quote...", "true"], pdf: ["Preparing the quote...", "true"] });
check("view only with a workbook but no PDF", () => { state.quoteViewOnly = true; freshPdf = false; },
  { excel: ["", "false"], pdf: ["Only an existing file can be opened in a view-only quote.", "true"] });
check("not on Output", () => { state.activeSidePanel = "basis"; rowsValid = false; },
  { excel: ["", "true"], pdf: ["", "true"] });

// The Output status says Ready only once Quote Basis is confirmed.
state = { basisConfirmed: true };
pendingRows = 0;
assert.strictEqual(outputHeaderStatus([{ description: "Synthetic row" }]).label, "Ready");
pendingRows = 1;
assert.strictEqual(outputHeaderStatus([{ description: "Synthetic row" }]).label, "Needs pricing");
state = { basisConfirmed: false };
pendingRows = 0;
assert.deepStrictEqual(outputHeaderStatus([{ description: "Synthetic row" }]), { label: "Confirm Quote Basis", className: "is-warn" });
assert.strictEqual(outputHeaderStatus([]).label, "Draft");
state = { basisConfirmed: false, outputRows: [], heldOutput: { rows: [], confirmedRows: [], lines: [] } };
assert.deepStrictEqual(outputHeaderStatus([]), { label: "Confirm Quote Basis", className: "is-warn" });
console.log("ok");
"""


class OutputButtonReasonsTest(unittest.TestCase):
    def test_greyed_downloads_say_why_and_status_follows_quote_basis(self):
        completed = subprocess.run([require_node(self), "-e", SCRIPT], cwd=str(ROOT), text=True,
                                   capture_output=True, check=False, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)
        self.assertEqual(completed.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
