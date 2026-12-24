// What staff decided about a line's price - a typed price, Included, "Price to be discussed" - when the quote's pricing
// reference changes (#209 rows 55 and 57). What still counts stays. When the quote's currency changed, staff are told
// before Confirm which typed prices no longer count, and those lines ask for a price until staff type one. Until the new
// prices are in, the Dashboard shows no amount. Synthetic data, no paid AI.
// Run one part: node scripts/playwright-typed-prices.mjs waiting|currency|copies|prices.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";

const part = ["waiting", "currency", "copies", "prices"].find((name) => name === process.argv[2]);
assert(part, "say which part to run: waiting, currency, copies or prices");
const run = new SyntheticQuoteRun("typed-prices-" + part);
const staff = new OutputStaff(run);
const LATER = ["-", "Price to be discussed"], INCLUDED = ["Included", "Included"], ASKED = ["???", "???"];
const NAMES = { carpet: "sqm synthetic carpet tile", vinyl: "sqm synthetic vinyl floor finish", door: "Hidden storage door",
  chair: "nos. synthetic cafe chair", counter: "Reception counter with timber top" };
const LINES = [
  { id: "carpet", section: "Synthetic Floors", text: NAMES.carpet, quantity: 10, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" },
  { id: "vinyl", section: "Synthetic Floors", text: NAMES.vinyl, quantity: 10, unit: "sqm", keyword: "synthetic-floors-synthetic-vinyl-floor-finish" },
  { id: "door", section: "Bespoke Works", text: NAMES.door, quantity: 2, unit: "nos" },
  { id: "chair", section: "Synthetic Rentals", text: NAMES.chair, quantity: 4, unit: "nos", keyword: "synthetic-rentals-synthetic-cafe-chair" },
  { id: "counter", section: "Bespoke Works", text: NAMES.counter, quantity: 1, unit: "nos" },
].filter(({ id }) => part !== "waiting" || ["carpet", "door"].includes(id));
// The app puts these on every quote.
const SERVICES = ["Lump sum for project management", "Waste disposal / Recycling at production venue"];
// The quote before its reference changes: carpet at the reference's price, two typed prices, one Included, one for later.
const BEFORE = { carpet: ["14.40", "144.00"], vinyl: ["11.00", "110.00"], door: ["500.00", "1,000.00"], chair: INCLUDED, counter: LATER };
const UNPRICED = { vinyl: ASKED, door: ASKED };

// Output as staff read it: each line's unit price and amount.
async function checkOutput(flow, expected, when) {
  const shown = Object.fromEntries((await flow.output()).rows.map(([, words, , price, amount]) => [words, [price, amount]]));
  same(LINES.map(({ id, text }) => [id, shown[text]]), LINES.map(({ id }) => [id, expected[id]]), "Output is not as expected " + when);
}

async function checkExcel(flow, { amounts, totals, currency }, when) {
  const read = await flow.readFile("xlsx", await flow.excel());
  // A description is the list of its lines in the file.
  same(read.rows.map((row) => [row.description.join(" "), row.amount]).sort(),
    [...LINES.map(({ id, text }) => [text, amounts[id]]), ...SERVICES.map((words) => [words, "Included"])].sort(),
    "the Excel does not hold the expected amounts " + when);
  same(read.totals.map((row) => [row.amount, row.currency]), totals.map((amount) => [amount, currency]), "the Excel does not hold the expected totals " + when);
}

async function card(flow, id) {
  const shown = flow.page.locator(`#dashboardSessionsList [data-quote-session-id="${id}"]`);
  return [await shown.locator(".dashboard-session-subtotal").innerText(), await shown.locator(".dashboard-session-total").innerText()];
}

// While the quote waits for its new prices its card shows no amount, whatever the reference's tax or currency is now.
async function checkWaitingCard(flow, id, when) {
  await flow.toDashboard();
  const shown = await card(flow, id);
  assert(!/\d/.test(shown.join()), "the Dashboard shows an amount for a quote that waits for its new prices " + when, shown);
  await run.openDashboardQuote(flow.page, id);
}

async function finishedQuote() {
  const flow = new QuoteFlow(run, await run.signedInPage());
  await run.buildToBasis(flow.page);
  await staff.toOutput(flow.page);
  for (const [line, price] of [["vinyl", "11"], ["door", "500"], ["chair", "Included"]]) {
    if (LINES.some(({ id }) => id === line)) await staff.typeInOutput(flow.page, line, "unit_price_override", price, { saved: false });
  }
  await staff.idle(flow.page);
  await checkOutput(flow, BEFORE, "before the reference changes");
  const id = await flow.quoteId();
  await flow.toDashboard();
  same(await card(flow, id), part === "waiting" ? ["SGD 1,144.00", "SGD 1,246.96"] : ["SGD 1,254.00", "SGD 1,366.86"], "the Dashboard does not show the finished quote's amounts");
  return { flow, id };
}

// The admin's change, then the quote opened again and its reference chosen, as the app's message says.
async function referenceChanged(flow, id, change) {
  await flow.changeReference(change);
  await run.openDashboardQuote(flow.page, id);
  await flow.chooseReferenceAgain();
}

// Confirm says once which typed prices no longer count, with their old amounts, and stays on Quote Basis.
async function confirmTells(flow, prices, when) {
  await run.openPanel(flow.page, "basis");
  await staff.decideAll(flow.page);
  await run.confirm(flow.page);
  await flow.page.waitForFunction(() => !appIsBusy() && (state.activeSidePanel === "output" || !document.querySelector("#stepMessagePopup").hidden), null, { timeout: 60000 });
  await staff.idle(flow.page);
  const seen = await flow.page.evaluate(() => ({ step: state.activeSidePanel, said: document.querySelector("#stepMessagePopupMessages").innerText.replace(/\s+/g, " ").trim() }));
  assert(seen.step === "basis" && prices.every(([line, price]) => seen.said.includes(NAMES[line]) && seen.said.includes(price)),
    "Confirm does not say first which typed prices no longer count " + when, seen);
  same(Object.keys(NAMES).filter((line) => seen.said.includes(NAMES[line])), prices.map(([line]) => line), "Confirm names other lines as well " + when);
}

async function confirmAgain(flow, expected, when) {
  await run.openPanel(flow.page, "basis");
  await staff.toOutput(flow.page);
  await checkOutput(flow, expected, when);
}

const TYPED = [["vinyl", "SGD 11.00"], ["door", "SGD 500.00"]];

const parts = {
  // With no line to price later, only the prices themselves say that they are the old ones.
  async waiting({ flow, id }) {
    await referenceChanged(flow, id, { cost: 20, taxRate: 0.2 });
    await checkWaitingCard(flow, id, "with another tax");
    await confirmAgain(flow, { ...BEFORE, carpet: ["24.00", "240.00"] }, "after the prices changed");
    await flow.toDashboard();
    same(await card(flow, id), ["SGD 1,240.00", "SGD 1,488.00"], "the Dashboard does not show the new amounts");
    await referenceChanged(flow, id, { currency: "USD" });
    await checkWaitingCard(flow, id, "in another currency");
  },

  // The currency alone, SGD to EUR: the typed prices end, by name, and nothing fills them in again.
  async currency({ flow, id }) {
    await referenceChanged(flow, id, { currency: "EUR" });
    const now = { ...BEFORE, ...UNPRICED };
    await confirmTells(flow, TYPED, "after the currency changed");
    await confirmAgain(flow, now, "after the currency changed");
    await confirmAgain(flow, now, "at a later Confirm");
    await flow.refresh();
    await confirmAgain(flow, now, "at a Confirm after a refresh");
    await run.moveTo(flow.page, "203.0.113.10");
    await run.openPanel(flow.page, "basis");
    for (const line of ["vinyl", "door", "chair", "counter"]) {
      await flow.decideLine(line, "Exclude");
      await flow.decideLine(line, "Include");
    }
    await confirmAgain(flow, now, "after every line was X'd and ticked again");

    await staff.typeInOutput(flow.page, "vinyl", "unit_price_override", "7", { saved: false });
    await staff.typeInOutput(flow.page, "door", "unit_price_override", "300");
    await confirmAgain(flow, { ...BEFORE, vinyl: ["7.00", "70.00"], door: ["300.00", "600.00"] }, "with prices typed in the new currency");
    await checkExcel(flow, { amounts: { carpet: 144, vinyl: 70, door: 600, chair: "Included", counter: LATER[1] }, totals: [814, 73.26, 887.26], currency: "EUR" }, "in the new currency");
    await flow.toDashboard();
    same(await card(flow, id), ["EUR 814.00", "EUR 887.26"], "the Dashboard does not show the amounts in the new currency");
  },

  // The currency and the prices, with a refresh before Confirm, then a copy, a new analysis, and the old currency back.
  async copies({ flow, id }) {
    await referenceChanged(flow, id, { currency: "EUR", cost: 20 });
    await flow.refresh();
    const now = { ...BEFORE, carpet: ["24.00", "240.00"], ...UNPRICED };
    await confirmTells(flow, TYPED, "after a refresh");
    await confirmAgain(flow, now, "after a refresh");
    const copyId = await staff.duplicate(flow.page, id);
    await run.openDashboardQuote(flow.page, copyId);
    await confirmAgain(flow, now, "in a copy");
    await run.moveTo(flow.page, "203.0.113.11");
    await flow.analyseAgain(cannedDraft(LINES));
    await confirmAgain(flow, now, "after Re-Analyse");
    await flow.toDashboard();

    await referenceChanged(flow, id, { currency: "SGD" });
    await confirmAgain(flow, { ...BEFORE, carpet: ["24.00", "240.00"] }, "back in the currency the prices were typed in");
  },

  // The prices alone: every typed price, Included and price-later line stays, and Confirm has nothing to say.
  async prices({ flow, id }) {
    await referenceChanged(flow, id, { cost: 20, taxRate: 0.2 });
    const now = { ...BEFORE, carpet: ["24.00", "240.00"] };
    await confirmAgain(flow, now, "after the prices changed");
    await flow.toDashboard();
    same(await card(flow, id), ["SGD 1,350.00", "SGD 1,620.00"], "the Dashboard does not show the new amounts");
    await run.openDashboardQuote(flow.page, id);
    await checkExcel(flow, { amounts: { carpet: 240, vinyl: 110, door: 1000, chair: "Included", counter: LATER[1] }, totals: [1350, 270, 1620], currency: "SGD" }, "after the prices changed");

    // Another change, and a new analysis before the prices are in.
    await run.moveTo(flow.page, "203.0.113.12");
    await flow.toDashboard();
    await referenceChanged(flow, id, { cost: 30 });
    await flow.analyseAgain(cannedDraft(LINES));
    const newer = { ...BEFORE, carpet: ["36.00", "360.00"] };
    await confirmAgain(flow, newer, "after Re-Analyse");

    // A quantity typed on the price-later row asks for its price; its tick on Quote Basis makes it one for later again.
    await staff.typeInOutput(flow.page, "counter", "quantity", "3");
    await run.openPanel(flow.page, "basis");
    await flow.decideLine("counter", "Exclude");
    await flow.decideLine("counter", "Include");
    await confirmAgain(flow, newer, "after the price-later line was X'd and ticked again");
  },
};

try {
  await run.start(cannedDraft(LINES), { storage: "sqlite" });
  await run.seedDatabase();
  await parts[part](await finishedQuote());
  run.finish({ part });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
