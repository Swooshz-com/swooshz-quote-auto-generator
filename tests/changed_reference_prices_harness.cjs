// What a quote's rows keep, show and say when its pricing reference changes currency (#209): the whole page script, with a
// stand-in screen and no server.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("webapp/static/app.js", "utf8").replace(/\nboot\(\);\s*$/, "\n");
const noop = () => {};
function element() {
  const own = { value: "", textContent: "", innerHTML: "", hidden: true, disabled: false, dataset: {}, style: {}, options: [], children: [],
    classList: { add: noop, remove: noop, toggle: noop, contains: () => false } };
  return new Proxy(own, {
    get: (target, key) => (key in target || typeof key === "symbol" ? target[key]
      : /^(query|closest|get|contains|matches)/.test(key) ? (key === "querySelectorAll" ? () => [] : () => null) : noop),
    set: (target, key, value) => { target[key] = value; return true; },
  });
}
const nodes = new Map();
const find = (key) => { if (!nodes.has(key)) nodes.set(key, element()); return nodes.get(key); };
const store = { getItem: () => null, setItem: noop, removeItem: noop, key: () => null, length: 0 };
const page = { console, setTimeout: () => 0, clearTimeout: noop, setInterval: () => 0, clearInterval: noop, requestAnimationFrame: noop, queueMicrotask,
  URL, URLSearchParams, TextEncoder, TextDecoder, AbortController, Blob, structuredClone, crypto: globalThis.crypto, Intl, Event: class {}, CSS: { escape: String },
  localStorage: store, sessionStorage: store, location: { href: "http://127.0.0.1/", origin: "http://127.0.0.1", search: "", hash: "", pathname: "/" },
  history: { replaceState: noop, pushState: noop }, navigator: { onLine: true, userAgent: "vm" }, addEventListener: noop, removeEventListener: noop, scrollTo: noop,
  matchMedia: () => ({ matches: false, addEventListener: noop }), MutationObserver: class { observe() {} disconnect() {} }, ResizeObserver: class { observe() {} disconnect() {} },
  BroadcastChannel: class { postMessage() {} close() {} addEventListener() {} }, fetch: async () => { throw new Error("no request is expected here"); },
  document: { querySelector: find, getElementById: (id) => find("#" + id), querySelectorAll: () => [], createElement: element, addEventListener: noop, removeEventListener: noop,
    body: element(), documentElement: element(), visibilityState: "visible", activeElement: null, cookie: "", readyState: "complete" } };
page.window = page.self = page.globalThis = page;
vm.createContext(page);
vm.runInContext(source, page, { filename: "app.js" });
const run = (code) => vm.runInContext(code, page);
const json = (code) => JSON.parse(run(`JSON.stringify(${code})`));

run(`
  const reference = (currency, mark) => ({ id: "synthetic-reference", source: "company", currency, tax: { label: "GST", rate: 0.09 },
    digest_sha256: "sha256:" + mark.repeat(64), items: [{ id: "vinyl", section: "Floors", description: "vinyl floor", unit: "sqm", sale_unit_price: 10.4 }] });
  const take = (currency, mark) => {
    state.pricingReferences = [reference(currency, mark)];
    Object.assign(state, { pricingReferenceId: "synthetic-reference", pricingReferenceSource: "company" });
    elements.quoteCurrency.value = currency; elements.quoteExchangeRate.value = "1";
  };
  const row = (id, more = {}) => ({ source_basis_line_id: id, section: "Floors", description: id + " floor", quantity: 10, unit: "sqm", ...more });
  const priced = (id, variant, options = {}, more = {}) => { const own = row(id, more); return normalizeOutputRow({ ...own, price_mode: variant === "included" ? "Included" : "Priced", pricing_authority: buildPricingAuthority(variant, own, options) }); };
  const shown = (one) => outputCellDisplayValue(normalizeOutputRow(one), "quoted_unit_price");
  take("SGD", "a");
  const typed = priced("vinyl", "manual", { price: 11, priceCurrency: "SGD" }, { pricing_keyword: "vinyl" });
  const older = priced("door", "manual", { price: 500 });
  const included = priced("chair", "included");
  const rows = [typed, older, included];
`);
assert.deepEqual(json("rows.map(shown)"), ["11.00", "500.00", "Included"]);

// Another price list in the same currency changes none of them; another currency ends the typed ones only.
run(`take("SGD", "b");`);
assert.deepEqual(json("rows.map(shown)"), ["11.00", "500.00", "Included"]);
run(`take("EUR", "c"); const kept = rows.map((one) => normalizeOutputRow(normalizeLineItem(one)));`);
assert.deepEqual(json("kept.map(shown)"), ["???", "???", "Included"]);
assert.deepEqual(json("kept.map((one) => one.pricing_authority.variant)"), ["manual", "manual", "included"], "what staff typed is forgotten");
assert.deepEqual(json("kept.map((one) => Boolean(typedPriceInOtherCurrency(one)))"), [true, true, false]);

// Quote Basis does not call it a price, and Download Excel asks staff for it instead of sending them to Confirm.
run(`
  state.quoteBasisSections = [{ id: "floors", title: "Floors", lines: rows.map((one) => ({ id: one.source_basis_line_id, tag: "Include", text: one.description, quantity: 10, unit: "sqm", ...(one.pricing_keyword ? { pricing_keyword: one.pricing_keyword } : {}) })) }];
  Object.assign(state, { outputRows: kept, lineItems: kept, activeSidePanel: "output", quoteCommercialSnapshot: { origin: "explicit_reselection" },
    originalOutputRows: [normalizeOutputRow({ ...row("vinyl", { pricing_keyword: "vinyl" }), pricing_authority: buildPricingAuthority("historical", row("vinyl", { pricing_keyword: "vinyl" })) })] });
  const groups = () => state.quoteBasisSections[0].lines.map((line) => basisPricingGroup(line, state.quoteBasisSections[0]) + ": " + basisLinePillLabel(line));
`);
assert.deepEqual(json("groups()"), ["Review: Include", "Review: Include", "Matched: Included"]);
assert.equal(run("downloadButtonBlockReason(outputRowsValid(), false)"), "Price every row first.");

// What Confirm says: each typed price that no longer counts, with its currency. An X'd line has none to say.
assert.equal(run("uncountedTypedPricesMessage()"), 'The pricing reference is now in EUR, so the prices typed in Output for "vinyl floor" (SGD 11.00), '
  + '"door floor" (SGD 500.00) no longer count. Confirm again to go on, then enter their prices in Output.');
run(`state.quoteBasisSections[0].lines[1].tag = "Exclude";`);
assert.equal(run("uncountedTypedPricesMessage()"), 'The pricing reference is now in EUR, so the price typed in Output for "vinyl floor" (SGD 11.00) '
  + "no longer counts. Confirm again to go on, then enter its price in Output.");

// Staff changed the quote's own currency, not the reference: it says so. A price in the reference's currency still counts.
run(`state.quoteBasisSections[0].lines[1].tag = "Include"; take("SGD", "a"); elements.quoteCurrency.value = "USD";`);
assert.equal(run("uncountedTypedPricesMessage()"), 'This quote is now in USD, so the price typed in Output for "vinyl floor" (SGD 11.00) '
  + "no longer counts. Confirm again to go on, then enter its price in Output.");
run(`take("EUR", "c");`);

// The message is a small box: it names 8 rows, with long words cut short, and says how many more there are.
run(`const many = Array.from({ length: 11 }, (_, n) => ({ ...kept[0], source_basis_line_id: "many-" + n, description: "vinyl ".repeat(12) + n }));
  many.forEach((one) => { one.pricing_authority = { ...one.pricing_authority, context: pricingAuthorityContext(one) }; });
  const few = [state.outputRows, state.quoteBasisSections];
  state.outputRows = many;
  state.quoteBasisSections = [{ id: "floors", title: "Floors", lines: many.map((one) => ({ id: one.source_basis_line_id, tag: "Include", text: one.description, quantity: 10, unit: "sqm" })) }];`);
assert.equal(run("uncountedTypedPricesMessage()").split("SGD 11.00").length - 1, 8);
assert.match(run("uncountedTypedPricesMessage()"), /for "(vinyl ){9}vin\.\.\." \(SGD 11\.00\), .*\(SGD 11\.00\) and 3 more no longer count\./);
run(`[state.outputRows, state.quoteBasisSections] = few;`);

// The server answers such a row without a price, or with the reference's: the row keeps what staff typed, unpriced.
run(`const answer = normalizeLineItem({ ...row("vinyl", { pricing_keyword: "vinyl" }), pricing_authority: buildPricingAuthority("catalog", row("vinyl", { pricing_keyword: "vinyl" }), { price: 10.4, catalogItem: state.pricingReferences[0].items[0] }) });`);
assert.equal(run("shown(answer)"), "10.40");
assert.deepEqual(json("withTypedPricesInOtherCurrency([answer], kept).map(shown)"), ["???"]);
assert.deepEqual(json("withTypedPricesInOtherCurrency([answer], [kept[2]]).map(shown)"), ["10.40"]);

// The currency comes back: so do the prices typed in it. A row that no longer reads as it did has none.
run(`take("SGD", "d");`);
assert.deepEqual(json("kept.map(shown)"), ["11.00", "500.00", "Included"]);
assert.equal(run(`shown({ ...kept[0], description: "another floor" })`), "???");

// Confirm says it once and prices nothing; pressed again it goes on. A quote whose typed prices all count is not held.
(async () => {
  run(`
    let asked = 0;
    const said = [];
    renderMessages = (messages) => { said.push([messages].flat().join(" ")); };
    refreshLineItemsFromServer = async () => { asked += 1; return { ok: false, data: {} }; };
    missingDetailFields = () => [];
    saveSessionState = queueQuoteSessionDraftStateSave = () => {};
    saveQuoteSessionDraftState = async () => null;
    const press = async () => { state.activeJob = null; await confirmBasis(); return asked; };
  `);
  run(`state.quoteBasisSections[0].lines[1].tag = "Include"; state.activeSidePanel = "basis";`);
  const press = () => run("press()");
  assert.equal(await press(), 1, "Confirm is held although every typed price counts");
  run(`take("EUR", "c");`);
  assert.equal(await press(), 1, "Confirm priced the rows without a word on the typed prices");
  assert.match(run("said.findLast(Boolean)"), /"vinyl floor" \(SGD 11\.00\), "door floor" \(SGD 500\.00\) no longer count/);
  assert.equal(await press(), 2, "the second Confirm does not go on");
  process.stdout.write("ok\n");
})().catch((error) => { console.error(error); process.exitCode = 1; });
