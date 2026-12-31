// Runs the Quote Basis's own grouping (app.js `basisPricingGroup`) on drafts read from stdin and
// prints each line's group, so tests/test_quote_outcome.py can hold the server copy to the same rule.
// Production functions are extracted from app.js unchanged. The draft is both the current state and
// the original analysis, and its pricing reference is current: the server builds its outcome from one
// draft for its own reference, so that is the case the two rules must agree on.
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("webapp/static/app.js", "utf8");
const functions = new Map(
  [...source.matchAll(/^(?:async )?function ([A-Za-z0-9_]+)\([^]*?^}/gm)].map((match) => [match[1], match[0]]),
);
const needed = [
  "numberOrNull", "normalizeUnit", "cleanCustomerQuoteLineText", "canonicalPricingAuthorityText", "pricingAuthorityWords",
  "bracketedCatalogReferenceParts", "isInformationalDimensionText", "basisLineIsInformationalDimension",
  "indexedBasisEntries", "originalBasisLineForPricing", "outputIsOlder", "basisPricingRow", "basisAnalysisReferenceIsCurrentForPass",
  "formatQuantityNumber", "leadingNumber", "leadingQuantityPrefix", "normalizeQuantityPrefixUnit", "normalizedLineTextQuantityParts", "quantityUnitAliases", "sameWordsButTheirSize", "startsWithQuantityUnit", "stripLeadingQuantityCountFromLineText",
  "basisUnmatchedOffer", "basisRowSizeIsForLater", "outputPricingIsDeferred", "copiedCatalogueMatchHolds", "basisPricingGroup", "pricingReferenceLineText", "outputCatalogDescription",
];
const missing = needed.filter((name) => !functions.has(name));
if (missing.length) throw new Error(`app.js no longer defines: ${missing.join(", ")}`);
const constant = (name) => {
  const match = source.match(new RegExp(`^const ${name} = [^]*?;$`, "m"));
  if (!match) throw new Error(`app.js no longer defines ${name}`);
  return match[0];
};

const drafts = JSON.parse(fs.readFileSync(0, "utf8"));
const context = { drafts, result: null };
vm.createContext(context);
vm.runInContext([
  constant("PRICING_AUTHORITY_WHITESPACE_RE"),
  "let basisPricingIndex = null;",
  "const state = {};",
  // The server's precondition: the outcome is built for the draft's own pricing reference.
  "function basisAnalysisReferenceIsCurrent() { return true; }",
  "function analysisPricingReference() { return { source: 'company', id: 'synthetic-reference' }; }",
  "function currentPricingReference() { return analysisPricingReference(); }",
  "function pricingReferenceAuthorityBasis(reference) { return reference; }",
  // The snapshot fallback is never reached: the active rows are the snapshot's rows, so a line
  // with no active row has none in the snapshot either.
  "function normalizeLineItem() { throw new Error('snapshot fallback reached'); }",
  // Every row is in the draft's own currency, so no typed price is left over from another one (#209).
  "function typedPriceInOtherCurrency() { return null; }",
  ...needed.map((name) => functions.get(name)),
  `
  result = drafts.map((draft) => {
    state.outputRows = [];
    state.lineItems = draft.line_items;
    state.quoteBasisSections = draft.quote_basis_sections;
    state.originalAnalysisSnapshot = { quote_basis_sections: draft.quote_basis_sections, line_items: draft.line_items };
    return draft.quote_basis_sections.flatMap((section) => section.lines.map((line) => ({
      line_id: line.id || line.source_line_item_id || "",
      group: basisLineIsInformationalDimension(line) ? "Detected" : basisPricingGroup(line, section),
    })));
  });
  `,
].join("\n"), context);
process.stdout.write(JSON.stringify(context.result));
