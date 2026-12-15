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
// The note rule's own helper, when app.js has it (the rules above call it).
const helpers = ["basisLineIsUnsizedNote"].filter((name) => functions.has(name));

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const context = { input, result: null };
vm.createContext(context);
vm.runInContext([
  // Stubs: the row's own normalisation, display text and money formatting are not under test here.
  "function normalizeOutputRow(row) { return row; }",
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
process.stdout.write(JSON.stringify(context.result));
