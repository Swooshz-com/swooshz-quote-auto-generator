// Runs the Quote Basis and Output rules of #334 row 5 (every billable row has a size; notes stay out of
// Output) and the Q6 total text on inputs read from stdin, so tests/test_billable_row_size.py can check
// them. Production functions are extracted from app.js unchanged; only rendering helpers are stubbed.
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("webapp/static/app.js", "utf8");
const functions = new Map(
  [...source.matchAll(/^(?:async )?function ([A-Za-z0-9_]+)\([^]*?^}/gm)].map((match) => [match[1], match[0]]),
);
const needed = [
  "numberOrNull", "normalizeUnit", "normalizeBasisTag", "isCustomPricingBasisLine", "basisQuantityText",
  "basisLineAllowsOutput", "basisLineNeedsQuantity", "outputRowFromBasisEntry", "outputPricingIsDeferred",
  "renderMatchSummary",
];
const missing = needed.filter((name) => !functions.has(name));
if (missing.length) throw new Error(`app.js no longer defines: ${missing.join(", ")}`);
// The note rule's own helpers, when app.js has them (the rules above call them).
const helpers = ["basisLineIsUnsizedNote", "basisLineRowText"].filter((name) => functions.has(name));

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const context = { input, result: null };
vm.createContext(context);
vm.runInContext([
  // Stubs: the row's own normalisation, display text and money formatting are not under test here.
  "function normalizeOutputRow(row) { return row; }",
  "function buildPricingAuthority(variant) { return { variant }; }",
  "function normalizeCategoryTitle(value) { return String(value || '').trim(); }",
  "function outputCatalogDescription(line) { return String(line.text || ''); }",
  "function basisLineIsInformationalDimension(line) { return line.booth_profile === true; }",
  "function matchSummaryStats(rows) { return { sections: 1, pricedRows: rows.length, total: 0 }; }",
  "function formatSubtotalValue() { return 'SGD 0.00'; }",
  "function formatOutputTotalValue() { return 'SGD 0.00'; }",
  "const elements = { matchSummary: { innerHTML: '' } };",
  ...[...needed, ...helpers].map((name) => functions.get(name)),
  `
  const section = { id: "s1", title: "Synthetic" };
  result = {
    output_rows: input.output_rows.map((line) => {
      const row = outputRowFromBasisEntry({ line, section, basis_order: 1 });
      return row ? { quantity: row.quantity, unit: row.unit } : null;
    }),
    allows_output: input.lines.map((line) => basisLineAllowsOutput(line)),
    needs_quantity: input.lines.map((line) => basisLineNeedsQuantity(line)),
    total_labels: input.summaries.map((rows) => {
      renderMatchSummary({ pricing_matches: rows });
      const labels = [...elements.matchSummary.innerHTML.matchAll(/<span class="stat-card-label">([^<]*)<\\/span>/g)];
      return labels.length ? labels[labels.length - 1][1] : null;
    }),
  };
  `,
].join("\n"), context);

// The whole path of a line as the page reads it, and the header of a set of rows: every production function
// and constant the roots use is loaded with them; only the page's own inputs (tax, currency, selected reference) are stubbed.
const path = { input, result: null };
vm.createContext(path);
const stubs = {
  collectTaxDetails: "() => ({ label: 'GST', rate: 0.09 })",
  collectQuoteCurrency: "() => 'SGD'",
  collectQuoteExchangeRate: "() => 1",
  quoteCommercialStateIsOwned: "() => false",
  pricingSelectionReviewMessage: "() => ''",
  outputRowFxMultiplier: "() => 1",
  currentPricingReference: "() => null",
  synchronizeOwnedOutputRowPrice: "(row) => row",
  canonicalizePrimaryOrderFields: "(value) => value",
  exactPricingReferenceSectionTitle: "() => ''",
};
vm.runInContext("var state = { outputRows: [], basisConfirmed: true, quoteCommercialLifecycle: '' }; var DEFAULT_TAX_RATE = 0.09;", path);
const constants = new Map([...source.matchAll(/^const ([A-Z][A-Z0-9_]*) = (?:.*;$|[^]*?^[\])}]+;$)/gm)].map((match) => [match[1], match[0]]));
const loaded = new Set([...Object.keys(stubs), "DEFAULT_TAX_RATE"]);
Object.entries(stubs).forEach(([name, body]) => vm.runInContext(`var ${name} = ${body};`, path));
function load(name) {
  const body = functions.get(name) || constants.get(name);
  if (loaded.has(name) || !body) return;
  loaded.add(name);
  for (const used of body.matchAll(/\b([a-zA-Z_][A-Za-z0-9_]*)\b/g)) load(used[1]);
  vm.runInContext(body, path);
}
["normalizeBasisLines", "basisLineAllowsOutput", "outputRowFromBasisEntry", "outputRowsToLineItems", "normalizeLineItem",
  "outputRowsValid", "outputHeaderStatus", "matchSummaryStats", "revisedQuoteRowForApply", "leadingQuantityPrefix",
  "pricingAuthorityContextMatches", "sameWordsButTheirSize"].forEach(load);
vm.runInContext(`
  const size = (row) => row && { description: row.description, quantity: row.quantity, unit: row.unit };
  result = {
    read_lines: (input.read_lines || []).map((raw) => {
      const [line] = normalizeBasisLines(raw);
      const allows = basisLineAllowsOutput(line);
      const row = allows ? outputRowFromBasisEntry({ line, section: { id: "s1", title: "Synthetic" }, basis_order: 1 }) : null;
      return {
        text: line.text, quantity: line.quantity ?? null, unit: line.unit ?? null, allows_output: allows,
        row: size(row), sent_row: row && size(normalizeLineItem(outputRowsToLineItems([row])[0])),
      };
    }),
    row_readings: (input.row_readings || []).map((row) => size(normalizeLineItem(row))),
    cleaned_texts: (input.cleaned_texts || []).map((text) => cleanCustomerQuoteLineText(text)),
    counted_texts: (input.counted_texts || []).map(({ text, quantity, unit }) => normalizedLineTextQuantityParts(text, quantity, unit).text),
    // Whether a price given for a row in the first words holds for it in the second, and whether they are one line's words.
    same_words: (input.same_words || []).map(([saved, now]) => [
      pricingAuthorityContextMatches({ context: pricingAuthorityContext({ description: saved }) }, { description: now }),
      sameWordsButTheirSize(saved, now, "nos"),
    ]),
    price_words: (input.price_words || []).map((text) => pricingAuthorityWords(text)),
    leading_sizes: (input.leading_sizes || []).map((text) => leadingQuantityPrefix(text)),
    revised_rows: (input.revisions || []).map(({ row, before, line }) =>
      size(normalizeLineItem(revisedQuoteRowForApply(row, before, line)))),
    headers: (input.headers || []).map((rows) => ({
      valid: outputRowsValid(rows).valid, status: outputHeaderStatus(rows).label, priced: matchSummaryStats(rows).pricedRows,
    })),
  };
`, path);
process.stdout.write(JSON.stringify({ ...context.result, ...path.result }));
