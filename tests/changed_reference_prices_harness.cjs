// What a quote's rows keep, show and say when its pricing reference changes currency (#209): the whole page script, with a
// stand-in screen and no server. One case a run: node tests/changed_reference_prices_harness.cjs <case>.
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
  // The admin's list as it is now, and the quote going on with it: the currency and rate are the list's own.
  const take = (currency, mark) => {
    state.pricingReferences = [reference(currency, mark)];
    Object.assign(state, { pricingReferenceId: "synthetic-reference", pricingReferenceSource: "company" });
    setQuoteCurrencyControls(currency); elements.quoteExchangeRate.value = "1";
    const own = state.pricingReferences[0];
    state.quoteCommercialSnapshot = { origin: "explicit_reselection", pricing_basis: { currency, source: own.source, id: own.id, digest: own.digest_sha256 } };
  };
  const row = (id, more = {}) => ({ source_basis_line_id: id, section: "Floors", description: id + " floor", quantity: 10, unit: "sqm", ...more });
  const priced = (id, variant, options = {}, more = {}) => { const own = row(id, more); return normalizeOutputRow({ ...own, price_mode: variant === "included" ? "Included" : "Priced", pricing_authority: buildPricingAuthority(variant, own, options) }); };
  const shown = (one) => outputCellDisplayValue(normalizeOutputRow(one), "quoted_unit_price");
  const reread = (rows) => rows.map((one) => normalizeOutputRow(normalizeLineItem(one)));
  take("SGD", "a");
  const typed = priced("vinyl", "manual", { price: 11, priceCurrency: "SGD" }, { pricing_keyword: "vinyl" });
  const older = priced("door", "manual", { price: 500 }); // typed before a price named its own currency
  const included = priced("chair", "included");
  const rows = [typed, older, included];
  const linesOf = (list) => [{ id: "floors", title: "Floors", lines: list.map((one) => ({ id: one.source_basis_line_id, tag: "Include", text: one.description, quantity: 10, unit: "sqm", ...(one.pricing_keyword ? { pricing_keyword: one.pricing_keyword } : {}) })) }];
  const line = (n) => state.quoteBasisSections[0].lines[n];
  // The quote as Output shows it after a Confirm.
  const quoteOf = (list) => Object.assign(state, { quoteBasisSections: linesOf(list), outputRows: list, originalOutputRows: list, lineItems: list, basisConfirmed: true, heldOutput: null, activeSidePanel: "basis", uncountedPricesSaid: [] });

  // Confirm as staff press it, with no server: how often it asked for the prices, and what it said.
  let asked = 0, said = [];
  renderMessages = (messages) => { said.push([messages].flat().join(" ")); };
  refreshLineItemsFromServer = async () => { asked += 1; return { ok: false, data: {} }; };
  missingDetailFields = () => [];
  saveSessionState = queueQuoteSessionDraftStateSave = () => {};
  saveQuoteSessionDraftState = async () => null;
  const press = async () => { [asked, said] = [0, []]; state.activeJob = null; await confirmBasis(); return { asked, said: said.findLast(Boolean) || "" }; };
`);
const press = async () => JSON.parse(await run("press().then(JSON.stringify)"));
const told = (names, one = false) => `Rows need a decision. This quote no longer uses the currency of the ${one ? "price" : "prices"} typed in Output for ${names}, so ${one ? "it no longer counts" : "they no longer count"}. `
  + `Confirm again to go on, then enter ${one ? "its price" : "their prices"} in Output. Code: NEEDS_INPUT.`;
const VINYL = '"vinyl floor" (SGD 11.00)', DOOR = '"door floor" (SGD 500.00)';
async function holds(words, when) {
  const { asked, said } = await press();
  assert.equal(asked, 0, "Confirm priced the rows without a word on the typed prices " + when);
  assert.equal(said, words, when);
}
const goesOn = async (when) => assert.equal((await press()).asked, 1, "Confirm is held " + when);

const cases = {
  // Another price list in the same currency changes none of them; another currency ends the typed ones only, and only until
  // the currency comes back. A row that no longer reads as it did has no price.
  rows() {
    const read = () => json("rows.map(shown)");
    assert.deepEqual(read(), ["11.00", "500.00", "Included"]);
    run(`take("SGD", "b");`);
    assert.deepEqual(read(), ["11.00", "500.00", "Included"]);
    run(`take("EUR", "c"); const kept = reread(rows);`);
    assert.deepEqual(json("kept.map(shown)"), ["???", "???", "Included"]);
    assert.deepEqual(json("kept.map((one) => one.pricing_authority.variant)"), ["manual", "manual", "included"], "what staff typed is forgotten");
    run(`take("SGD", "d");`);
    assert.deepEqual(json("kept.map(shown)"), ["11.00", "500.00", "Included"]);
    assert.equal(run(`shown({ ...kept[0], description: "another floor" })`), "???");
  },

  // Quote Basis does not call it a price, and Download Excel asks staff for it instead of sending them to Confirm.
  labels() {
    run(`
      take("EUR", "c");
      quoteOf(reread(rows));
      Object.assign(state, { activeSidePanel: "output", originalOutputRows: [normalizeOutputRow({ ...row("vinyl", { pricing_keyword: "vinyl" }), pricing_authority: buildPricingAuthority("historical", row("vinyl", { pricing_keyword: "vinyl" })) })] });
      const groups = () => state.quoteBasisSections[0].lines.map((one) => basisPricingGroup(one, state.quoteBasisSections[0]) + ": " + basisLinePillLabel(one));
    `);
    assert.deepEqual(json("groups()"), ["Review: Include", "Review: Include", "Matched: Included"]);
    assert.equal(run("downloadButtonBlockReason(outputRowsValid(), false)"), "Price every row first.");
  },

  // Confirm says it once and prices nothing; pressed again it goes on. A quote whose typed prices all count is not held.
  async hold() {
    run("quoteOf(rows);");
    await goesOn("although every typed price counts");
    run(`take("EUR", "c"); quoteOf(reread(rows));`);
    assert.equal((await press()).asked, 0, "Confirm priced the rows without a word on the typed prices");
    await goesOn("a second time");
    await goesOn("a third time");
  },

  // Each typed price that no longer counts, with its currency. An X'd line has none to say.
  async message() {
    run(`take("EUR", "c"); quoteOf(reread(rows));`);
    await holds(told(`${VINYL}, ${DOOR}`), "with two typed prices");
    run(`quoteOf(state.outputRows); line(1).tag = "Exclude";`);
    await holds(told(VINYL, true), "with one of the two lines X'd");
  },

  // Reset Draft on Quote Company leaves the currency staff chose. It took it back to the reference's once, so quotes saved then
  // still open in that one with prices typed in the other.
  async clearCompany() {
    run(`
      setQuoteCurrencyControls("USD"); elements.quoteExchangeRate.value = "0.75";
      state.quoteCommercialTouched = { ...emptyQuoteCommercialTouched(), quoteCurrency: true, quoteExchangeRate: true };
      quoteOf([priced("vinyl", "manual", { price: 11, priceCurrency: "USD" }, { pricing_keyword: "vinyl" })]);
    `);
    await goesOn("although the price is in the quote's currency");
    run("clearQuoteCompanyDetails(); quoteOf(reread(state.outputRows));");
    assert.equal(run("collectQuoteCurrency() + ' ' + elements.quoteExchangeRate.value"), "USD 0.75", "Reset Draft on Quote Company changed the currency or the rate");
    await goesOn("although Reset Draft on Quote Company left the currency");
    run(`setQuoteCurrencyControls("SGD"); quoteOf(reread(state.outputRows));`);
    await holds(told('"vinyl floor" (USD 11.00)', true), "in a quote saved after an earlier reset");
  },

  // An X'd line is not in the quote, so its typed price holds no other currency back, before the next Confirm and after it.
  // Ticked again it asks for a price, and Confirm says what was typed.
  async xdLine() {
    run(`
      updateBasisLines = updateQuoteBasisCard = () => {};
      const mural = priced("mural", "manual", { price: 9, priceCurrency: "SGD" });
      const choose = (code) => { elements.quoteCurrency.value = code; ["input", "change"].forEach((type) => handleQuoteDetailFieldChange({ type, target: elements.quoteCurrency })); };
      const confirmedWithout = (id) => {
        const left = HeldOutput.withLinesOut(null, { rows: state.outputRows, confirmedRows: state.outputRows, lines: HeldOutput.lines() });
        const [out, stay] = [(one) => one.source_basis_line_id === id, (one) => one.source_basis_line_id !== id];
        Object.assign(state, { heldOutput: { rows: left.rows.filter(out), confirmedRows: left.confirmedRows.filter(out), lines: left.lines.filter((one) => one.ids.includes(id)), out: [id] },
          outputRows: state.outputRows.filter(stay), originalOutputRows: state.originalOutputRows.filter(stay), basisConfirmed: true });
      };
    `);
    for (const confirmed of [false, true]) {
      const when = confirmed ? "after Confirm" : "before Confirm";
      run(`take("SGD", "a"); quoteOf([typed, included]); applyBasisTag("floors", "Exclude", 0); ${confirmed ? 'confirmedWithout("vinyl");' : ""} said = []; choose("USD");`);
      assert.deepEqual(json("[collectQuoteCurrency(), said.filter(Boolean)]"), ["USD", []], "an X'd line holds the currency back " + when);
      run(`elements.quoteExchangeRate.value = "0.75"; applyBasisTag("floors", "Include", 0);`);
      assert.deepEqual(json(`state.lineItems.filter((one) => one.source_basis_line_id === "vinyl").map(shown)`), ["???"], "a price in SGD counts in USD " + when);
      await holds(told(VINYL, true), "for the line ticked again " + when);
    }
    // Only the lines that are in the quote are named.
    run(`take("SGD", "a"); quoteOf([typed, mural, included]); applyBasisTag("floors", "Exclude", 0); said = []; choose("USD");`);
    assert.deepEqual(json("[collectQuoteCurrency(), said.filter(Boolean).length, said.join().includes('mural floor'), said.join().includes('vinyl floor')]"), ["SGD", 1, true, false]);
  },

  // Each line with a typed price is named once, at most twenty, and an older price without a currency of its own is no reason.
  async currencyKept() {
    run(`
      const choose = (code) => { elements.quoteCurrency.value = code; ["input", "change"].forEach((type) => handleQuoteDetailFieldChange({ type, target: elements.quoteCurrency })); };
      quoteOf([older, included]); choose("USD");
    `);
    assert.equal(run("collectQuoteCurrency()"), "USD");
    run(`setQuoteCurrencyControls("SGD"); quoteOf(Array.from({ length: 22 }, (_, n) => priced("many-" + n, "manual", { price: 11, priceCurrency: "SGD" }))); said = []; choose("USD");`);
    assert.deepEqual(json("said.filter(Boolean)"), [`The currency is still SGD, as prices were typed in SGD for ${Array.from({ length: 20 }, (_, n) => `"many-${n} floor" (SGD 11.00)`).join(", ")} and 2 more. `
      + "In Output, press Use reference price or Included for each of these rows. Then choose the currency, and type the price in it where the row needs one. Code: NEEDS_INPUT."]);
  },

  // A line that has its price needs no word: typed anew in an older Output, or staff chose another item for it.
  async pricedLines() {
    run(`
      take("EUR", "c");
      const kept = reread(rows), anew = priced("vinyl", "manual", { price: 7, priceCurrency: "EUR" }, { pricing_keyword: "vinyl" });
      const free = priced("door", "included");
      const olderOutput = (lineItems) => { quoteOf(kept); Object.assign(state, { basisConfirmed: false, originalOutputRows: [], lineItems, heldOutput: { rows: kept, confirmedRows: kept, lines: HeldOutput.lines() } }); };
      olderOutput([anew, kept[1], kept[2]]);
    `);
    await holds(told(DOOR, true), "with one line typed anew");
    run("olderOutput([anew, free, kept[2]]);");
    await goesOn("although one line is typed anew and the other is Included now");
    run(`quoteOf(kept); line(1).pricing_keyword = "vinyl";`);
    await holds(told(VINYL, true), "with another item chosen for the other line");
  },

  // The message is a small box: it names 20 rows, with long words cut short, and says how many more there are.
  async longQuote() {
    run(`
      const many = Array.from({ length: 23 }, (_, n) => priced("many-" + n, "manual", { price: 11, priceCurrency: "SGD" }, { description: "vinyl ".repeat(12) + n }));
      take("EUR", "c");
      quoteOf(reread(many));
    `);
    const { asked, said } = await press();
    assert.equal(asked, 0, "Confirm priced a long quote without a word on the typed prices");
    assert.equal(said, told(Array(20).fill(`"${"vinyl ".repeat(6)}v..." (SGD 11.00)`).join(", ") + " and 3 more"));
  },

  // The server answers such a row without a price, or with the reference's: the row keeps what staff typed, unpriced.
  async serverAnswer() {
    run(`
      take("EUR", "c");
      quoteOf(reread(rows));
      const answer = normalizeLineItem({ ...row("vinyl", { pricing_keyword: "vinyl" }), pricing_authority: buildPricingAuthority("catalog", row("vinyl", { pricing_keyword: "vinyl" }), { price: 10.4, catalogItem: state.pricingReferences[0].items[0] }) });
      applyDraftLineItems([answer]);
    `);
    assert.equal(run("shown(answer)"), "10.40");
    assert.deepEqual(json("state.lineItems.map(shown)"), ["???"], "the reference's price took the place of the one staff typed");
    run("quoteOf([rows[2]]); applyDraftLineItems([answer]);");
    assert.deepEqual(json("state.lineItems.map(shown)"), ["10.40"]);
  },

  // The reference is deleted for a while: the quote opened and saved without it still has both typed prices to say.
  async deletedReference() {
    run(`
      take("EUR", "c");
      const waiting = reread(rows), held = state.pricingReferences;
      state.pricingReferences = [];
      const opened = reread(waiting);
      state.pricingReferences = held;
      quoteOf(reread(opened));
    `);
    assert.deepEqual(json("state.outputRows.map((one) => one.pricing_authority.variant)"), ["manual", "manual", "included"], "a price staff typed is forgotten while the reference is gone");
    await holds(told(`${VINYL}, ${DOOR}`), "after the reference was deleted for a while");
  },

  // What one quote was told says nothing about the next one in the same tab.
  async newQuote() {
    run(`take("EUR", "c"); quoteOf(reread(rows));`);
    await holds(told(`${VINYL}, ${DOOR}`), "on the first quote");
    await run("startNewQuote()");
    run(`{ const { uncountedPricesSaid } = state; take("EUR", "c"); quoteOf(reread(rows)); Object.assign(state, { uncountedPricesSaid }); }`);
    await holds(told(`${VINYL}, ${DOOR}`), "on the next quote");
  },
};

(async () => {
  const name = process.argv[2];
  assert(Object.hasOwn(cases, name), "say which case to run: " + Object.keys(cases).join(", "));
  await cases[name]();
  process.stdout.write("ok\n");
})().catch((error) => { console.error(error); process.exitCode = 1; });
