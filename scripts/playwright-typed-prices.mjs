// What staff decided about a line's price - a typed price, Included, "Price to be discussed" - when the quote's pricing
// reference changes (#209 rows 55 and 57). What still counts stays. When the quote's currency changed, staff are told
// before Confirm which typed prices no longer count, and those lines ask for a price until staff type one. Until the new
// prices are in, the Dashboard shows no amount. Synthetic data, no paid AI.
// They stay through Re-Analyse too, also after Reset Draft. Analysis Findings names one that was given for staff's own words or
// section, one that cannot stay, and one whose line is gone (#445 row 50). Words typed on a service row stay with its price, and
// a list price chosen after the analysis stays at Reset Draft (rows 52 and 57).
// Quote Basis says what Output says of a line priced later at a size typed there (row 105), and an item picked for a line whose
// price was typed brings its own price at the first Confirm, which Output names (row 61).
// The first price typed for a line whose item an admin deleted stays at every later Confirm (row 121).
// Run one part: node scripts/playwright-typed-prices.mjs waiting|currency|copies|prices|analysis|chosen|picked|lost|long.
import { SyntheticQuoteRun, assert } from "./lib/synthetic-quote-run.mjs";
import { OutputStaff } from "./lib/output-row-edits.mjs";
import { QuoteFlow, cannedDraft, same } from "./lib/quote-flow-steps.mjs";
import { SavedChanges } from "./lib/saved-changes.mjs";

const part = ["waiting", "currency", "copies", "prices", "analysis", "chosen", "picked", "lost", "long"].find((name) => name === process.argv[2]);
assert(part, "say which part to run: waiting, currency, copies, prices, analysis, chosen, picked, lost or long");
const run = new SyntheticQuoteRun("typed-prices-" + part);
const staff = new OutputStaff(run);
const LATER = ["-", "Price to be discussed"], INCLUDED = ["Included", "Included"], ASKED = ["???", "???"];
const NAMES = { carpet: "sqm synthetic carpet tile", vinyl: "sqm synthetic vinyl floor finish", door: "Hidden storage door",
  chair: "nos. synthetic cafe chair", counter: "Reception counter with timber top" };
// Three lines the analysis found only possible items for, and the item staff pick for each.
const POSSIBLE = [{ id: "lamp", section: "Synthetic Lighting And AV", text: "ceiling spotlight fitting", quantity: 3, unit: "nos" },
  { id: "table", section: "Synthetic Rentals", text: "round bistro table", quantity: 2, unit: "nos" },
  { id: "cabinet", section: "Synthetic Rentals", text: "tall storage cabinet", quantity: 5, unit: "nos" }];
const AS_ANALYSED = Object.fromEntries(POSSIBLE.map(({ id, text }) => [id, { text }]));
const PICKED = { lamp: "nos. synthetic spotlight 3 inch", table: "nos. synthetic round table", cabinet: "nos. synthetic storage cabinet" };
const LINES = [
  { id: "carpet", section: "Synthetic Floors", text: NAMES.carpet, quantity: 10, unit: "sqm", keyword: "synthetic-floors-synthetic-carpet-tile" },
  { id: "vinyl", section: "Synthetic Floors", text: NAMES.vinyl, quantity: 10, unit: "sqm", keyword: "synthetic-floors-synthetic-vinyl-floor-finish" },
  { id: "door", section: "Bespoke Works", text: NAMES.door, quantity: 2, unit: "nos" },
  { id: "chair", section: "Synthetic Rentals", text: NAMES.chair, quantity: 4, unit: "nos", keyword: "synthetic-rentals-synthetic-cafe-chair" },
  { id: "counter", section: "Bespoke Works", text: NAMES.counter, quantity: 1, unit: "nos" },
  ...(part === "picked" ? POSSIBLE : []),
].filter(({ id }) => part !== "waiting" || ["carpet", "door"].includes(id));
// 200 lines: 120 at the reference's price, 40 staff type a price on and 40 to price later.
const LONG = Array.from({ length: 200 }, (_, n) => (n < 120
  ? { id: "tile-" + n, section: "Synthetic Floors", text: NAMES.carpet + ", part " + (n + 1), quantity: 10, unit: "sqm", keyword: LINES[0].keyword }
  : { id: (n < 160 ? "typed-" : "later-") + n, section: "Bespoke Works", text: "Hand made lounge joinery for the back wall, part " + (n + 1), quantity: 2, unit: "nos" }));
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

async function checkExcel(flow, { amounts, totals, currency, services = SERVICES.map((words) => [words, "Included"]) }, when) {
  const read = await flow.readFile("xlsx", await flow.excel());
  // A description is the list of its lines in the file.
  same(read.rows.map((row) => [row.description.join(" "), row.amount]).sort(),
    [...LINES.map(({ id, text }) => [text, amounts[id]]), ...services].sort(),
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

// The same while the quote is open: Next takes the reference as it is now, and Output shows its rows before Confirm.
async function referenceChangedInOpenQuote(flow, id, change, atNext = null, rate = "") {
  await run.openDashboardQuote(flow.page, id);
  await flow.idle();
  await flow.changeReference(change);
  // Next on Customer always saves; Upload's goes on without a save when nothing changed there.
  await run.openPanel(flow.page, "customer");
  await flow.page.locator("#sideNextButton").click({ force: true }); // greyed once a save was refused, it still says why
  await flow.chooseReferenceAgain({ rate });
  if (!atNext) return;
  await run.openPanel(flow.page, "output");
  await checkOutput(flow, atNext, "at Next, before Confirm");
}

// Confirm says once which typed prices no longer count, with their old amounts, and stays on Quote Basis; no row changes.
async function confirmTells(flow, prices, when) {
  await run.openPanel(flow.page, "basis");
  await staff.decideAll(flow.page);
  await run.confirm(flow.page, { goOn: false });
  await flow.page.waitForFunction(() => !appIsBusy() && (state.activeSidePanel !== "basis" || !document.querySelector("#stepMessagePopup").hidden), null, { timeout: 60000 });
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
  // The admin deletes the items of two lines: Output asks for their prices, and what staff give first stays.
  async lost({ flow, id }) {
    const { items } = await flow.changeReference({});
    await referenceChanged(flow, id, { items: items.filter((item) => ![NAMES.carpet, NAMES.chair].includes(item.description)) });
    const given = { ...BEFORE, carpet: ["50.00", "500.00"] };
    await confirmAgain(flow, { ...BEFORE, carpet: ASKED }, "after the items are gone");
    await staff.typeInOutput(flow.page, "carpet", "unit_price_override", "50");
    await checkOutput(flow, given, "with the first typed price");
    for (const when of ["at the next Confirm", "at the one after"]) {
      await confirmAgain(flow, given, when);
      assert(!(await flow.page.locator("#outputSidePanel").innerText()).includes("was replaced"), "Output says a price was replaced " + when);
    }
    await flow.refresh();
    await flow.idle();
    await checkOutput(flow, given, "after a refresh");
    await checkExcel(flow, { amounts: { carpet: 500, vinyl: 110, door: 1000, chair: "Included", counter: LATER[1] }, totals: [1610, 144.9, 1754.9], currency: "SGD" }, "after the items are gone");
    // Another currency ends it, and Confirm names it first like the others.
    await flow.toDashboard();
    await referenceChanged(flow, id, { currency: "USD" });
    await confirmTells(flow, [["carpet", "SGD 50.00"], ...TYPED], "after its item was deleted");
  },

  // With no line to price later, only the prices themselves say that they are the old ones.
  async waiting({ flow, id }) {
    await referenceChanged(flow, id, { cost: 20, taxRate: 0.2 });
    await checkWaitingCard(flow, id, "with another tax");
    await confirmAgain(flow, { ...BEFORE, carpet: ["24.00", "240.00"] }, "after the prices changed");
    await flow.toDashboard();
    same(await card(flow, id), ["SGD 1,240.00", "SGD 1,488.00"], "the Dashboard does not show the new amounts");
    await referenceChanged(flow, id, { currency: "USD" });
    await checkWaitingCard(flow, id, "in another currency");

    // Staff give the quote a currency of its own and type the price in that one: every price is theirs, so with another
    // change of the reference the quote goes on from Next, once its rate is typed, and keeps its amounts. No Confirm is needed.
    await run.openPanel(flow.page, "images");
    await flow.page.locator("#quoteCurrency").selectOption("GBP");
    await flow.page.locator("#quoteExchangeRate").fill("0.75");
    await flow.page.locator("#quoteExchangeRate").press("Tab");
    await staff.idle(flow.page);
    await run.openPanel(flow.page, "basis");
    await flow.decideLine("carpet", "Exclude");
    await confirmTells(flow, [["door", "SGD 500.00"]], "in the quote's own currency");
    await confirmAgain(flow, { door: ASKED }, "in the quote's own currency");
    await staff.typeInOutput(flow.page, "door", "unit_price_override", "400");
    await flow.toDashboard();
    same(await card(flow, id), ["GBP 800.00", "GBP 960.00"], "the Dashboard does not show the amounts in the quote's own currency");
    await referenceChangedInOpenQuote(flow, id, { currency: "EUR" }, null, "0.85");
    await flow.toDashboard();
    same(await card(flow, id), ["GBP 800.00", "GBP 960.00"], "the Dashboard lost the amounts staff typed in the quote's own currency");
  },

  // The currency alone, SGD to EUR: the typed prices end, by name, and nothing fills them in again.
  async currency({ flow, id }) {
    const now = { ...BEFORE, ...UNPRICED };
    await referenceChangedInOpenQuote(flow, id, { currency: "EUR" }, { ...now, carpet: ASKED });
    await confirmTells(flow, TYPED, "after the currency changed");
    await confirmAgain(flow, now, "after the currency changed");
    await confirmAgain(flow, now, "at a later Confirm");
    // Opened again, the quote says it once more.
    await flow.refresh();
    await confirmTells(flow, TYPED, "after a refresh");
    await confirmAgain(flow, now, "at a Confirm after a refresh");
    await run.moveTo(flow.page, "203.0.113.10");

    // Refreshed while Output is being prepared: that Confirm was told already, so it goes on by itself.
    await run.openPanel(flow.page, "basis");
    await staff.idle(flow.page);
    let asked = 0;
    // The refresh ends the first request itself: let go before it, its answer could finish that Confirm in the old page.
    await flow.page.route("**/api/line-items/normalize", (route) => { asked += 1; return asked > 1 ? route.continue() : undefined; });
    await run.confirm(flow.page, { goOn: false });
    await flow.page.waitForFunction(() => state.isPreparingOutput, null, { timeout: 30000 });
    for (let tries = 0; !asked && tries < 100; tries += 1) await flow.page.waitForTimeout(100);
    assert(asked, "Confirm did not ask for the prices");
    await flow.refresh();
    await flow.page.waitForFunction(() => !appIsBusy() && state.activeSidePanel === "customer" && state.basisConfirmed, null, { timeout: 60000 })
      .catch(async () => assert(false, "a Confirm did not go on after a refresh", await flow.page.evaluate(() => [state.activeSidePanel, stepMessagePopup.text])));
    await flow.page.unrouteAll({ behavior: "ignoreErrors" });
    await run.finishDetails(flow.page);
    await staff.idle(flow.page);
    await checkOutput(flow, now, "at a Confirm refreshed half way");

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
    await confirmTells(flow, TYPED, "in a copy");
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
    await referenceChangedInOpenQuote(flow, id, { cost: 20, taxRate: 0.2 }, { ...BEFORE, carpet: ASKED });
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
  },

  // The same analysis again: every line has the price staff gave it, on the page and in the Excel.
  async analysis({ flow, id }) {
    const { page } = flow;
    await run.openDashboardQuote(page, id);
    await run.openPanel(page, "output");
    const excel = [{ amounts: { carpet: 144, vinyl: 110, door: 1000, chair: "Included", counter: LATER[1] }, totals: [1254, 112.86, 1366.86], currency: "SGD" }];
    // Staff's own words for one row and section for another, each with its price typed after them.
    for (const [line, field, value] of [["vinyl", "description", "Vinyl floor finish, matt"], ["vinyl", "unit_price_override", "11"], ["chair", "section", "Meeting corner"], ["chair", "unit_price_override", "Included"]]) {
      await staff.typeInOutput(page, line, field, value, { saved: false });
    }
    await staff.idle(page);
    await flow.analyseAgain(cannedDraft(LINES));
    same(await findings(page), [`Re-Analyse put its own words or section back and kept the prices given for yours: "${NAMES.vinyl}" (SGD 11.00, given for "Vinyl floor finish, matt"), "${NAMES.chair}" (Included, given for it in "Meeting corner"). Check their prices in Output after Confirm.`],
      "Re-Analyse does not name exactly the prices given for staff's own words or section");
    await confirmAgain(flow, BEFORE, "after Re-Analyse of a quote with staff's own words");

    await run.moveTo(page, "203.0.113.13");
    await run.openPanel(page, "basis");
    await new SavedChanges(run).resetDraft(page, "resetQuoteBasisButton");
    await staff.idle(page);
    await flow.analyseAgain(cannedDraft(LINES));
    same(await findings(page), [], "Re-Analyse names a price that it kept on the same words");
    await confirmAgain(flow, BEFORE, "after Reset Draft on Quote Basis and Re-Analyse");
    await checkExcel(flow, ...excel, "after Reset Draft on Quote Basis and Re-Analyse");

    // The analysis writes another line under the same number, and leaves one out: staff are told of both prices. The note of the
    // analysis before, that one of them was kept, goes. With both lines back, also in the quote opened again, neither is gone.
    const matt = "Vinyl floor finish, matt", again = cannedDraft(LINES);
    await staff.typeInOutput(page, "vinyl", "description", matt, { saved: false });
    await staff.typeInOutput(page, "vinyl", "unit_price_override", "11", { saved: false });
    await staff.idle(page);
    await run.moveTo(page, "203.0.113.14");
    await flow.analyseAgain(again);
    same(await findings(page), [`Re-Analyse put its own words or section back and kept the price given for yours: "${NAMES.vinyl}" (SGD 11.00, given for "${matt}"). Check its price in Output after Confirm.`],
      "Re-Analyse does not name the price given for staff's own words");
    await flow.analyseAgain(cannedDraft(LINES.filter(({ id: line }) => line !== "vinyl").map((line) => (line.id === "door" ? { ...line, text: "Lockable storage cabinet" } : line))));
    same(await findings(page), [`Re-Analyse wrote the line anew, so the price given in Output was not kept for "${NAMES.door}" (SGD 500.00). Check its price in Output after Confirm.`,
      `Re-Analyse found no line for "${matt}" (SGD 11.00), so its price is not in the quote.`], "Re-Analyse does not name exactly the prices that it did not keep");
    const [vinyl, door] = [`"${matt}" (SGD 11.00)`, `"${NAMES.door}" (SGD 500.00)`];
    const back = (...named) => [`Re-Analyse wrote the lines anew, so the prices given in Output were not kept for ${named.join(", ")}. Check their prices in Output after Confirm.`];
    await run.moveTo(page, "203.0.113.15");
    await flow.analyseAgain(again);
    same(await findings(page), back(door, vinyl), "Re-Analyse says a line is gone that it wrote again");
    await flow.toDashboard();
    await run.openDashboardQuote(page, id);
    await run.openPanel(page, "basis");
    same(await findings(page), back(door, vinyl), "the quote opened again does not say the same of its prices");
    await flow.analyseAgain(again);
    same(await findings(page), back(vinyl, door), "Re-Analyse of the quote opened again does not say the same of its prices");
  },

  // Staff's words and prices on both service rows, and the list price chosen for a line whose typed price an analysis had kept.
  async chosen({ flow, id }) {
    const { page } = flow, services = [["Site office, hired", "900.00"], ["Skip hire, two trips", "120.00"]];
    const listed = { ...BEFORE, vinyl: ["10.40", "104.00"] };
    const checkServices = async (when) => same((await flow.output()).rows.map(([, words, , , amount]) => [words, amount]).slice(-2), services, "a service row lost its words or price " + when);
    await run.openDashboardQuote(page, id);
    await run.openPanel(page, "output");
    for (const [line, words, price] of [["vinyl", "Vinyl floor finish, matt", "11"], ["standard-project-management-fee", services[0][0], "900"], ["standard-waste-disposal", services[1][0], "120"]]) {
      await staff.typeInOutput(page, line, "description", words, { saved: false });
      await staff.typeInOutput(page, line, "unit_price_override", price, { saved: false });
    }
    await staff.idle(page);
    await flow.analyseAgain(cannedDraft(LINES));
    same((await findings(page)).length, 1, "Re-Analyse does not name the price given for staff's own words, or names a service row");
    await confirmAgain(flow, BEFORE, "after Re-Analyse");
    await checkServices("after Re-Analyse");

    await chooseListPrice(page, "vinyl");
    await resetBasis(page);
    same(await findings(page), [], "a finding names a typed price that the list price replaced");
    await confirmAgain(flow, listed, "after a list price was chosen and Reset Draft on Quote Basis");

    // The same in the Output of before, in a quote opened again before the Confirm after its analysis, and in its copy.
    await run.moveTo(page, "203.0.113.16");
    await staff.typeInOutput(page, "vinyl", "unit_price_override", "11");
    await flow.analyseAgain(cannedDraft(LINES));
    await flow.toDashboard();
    await run.openDashboardQuote(page, id);
    // While the line is still at Confirm there is no list price for it, staff are told what to do first, and the typed price stays.
    await run.openPanel(page, "output");
    await pressUseReferencePrice(page, "vinyl");
    await page.getByText("Tick this line on Quote Basis first, then choose Use reference price.").filter({ visible: true }).first().waitFor({ timeout: 30000 });
    await page.keyboard.press("Escape"); // the price box stays open for another answer
    await staff.idle(page);
    await checkOutput(flow, BEFORE, "after a refused list price");
    await run.openPanel(page, "basis");
    await flow.decideLine("vinyl", "Include");
    await run.openPanel(page, "output");
    await chooseListPrice(page, "vinyl");
    await run.openDashboardQuote(page, await staff.duplicate(page, id));
    await resetBasis(page);
    await confirmAgain(flow, listed, "after a list price was chosen in the Output of before, a copy was made, and Reset Draft in it");
    await run.moveTo(page, "203.0.113.17");
    await flow.analyseAgain(cannedDraft(LINES));
    await confirmAgain(flow, listed, "after the next Re-Analyse of the copy");
    await checkServices("after Reset Draft and Re-Analyse in a copy");
    await checkExcel(flow, { amounts: { carpet: 144, vinyl: 104, door: 1000, chair: "Included", counter: LATER[1] }, totals: [2268, 204.12, 2472.12], currency: "SGD",
      services: [[services[0][0], 900], [services[1][0], 120]] }, "after Reset Draft and Re-Analyse in a copy");
  },

  async picked() {
    const page = await run.signedInPage(), flow = new QuoteFlow(run, page);
    // Staff press the first item offered for the line. Its row then has that item's words.
    const pick = async (id) => {
      await run.openPanel(page, "basis");
      await (await run.basisControl(page, id, "[data-basis-possible-match-index]")).click();
      await flow.idle();
      LINES.find((line) => line.id === id).text = PICKED[id];
    };
    // Output names the lines whose typed price went with the pick, and no other.
    const named = async (id, when) => same(await page.evaluate(() => state.outputErrors),
      [`Quote Basis changed, so what was typed in Output was replaced for "${PICKED[id]}" (Unit price). Check this row.`], "Output does not name the price that was replaced " + when);
    const left = async (when) => same(await basisSays(page, "counter"), ["Unmatched", true], "Quote Basis does not say that the line is priced later " + when);
    await run.buildToBasis(page);
    await staff.toOutput(page);
    for (const [line, field, value] of [["carpet", "unit_price_override", "15"], ["door", "unit_price_override", "500"], ["chair", "unit_price_override", "Included"],
      ["lamp", "unit_price_override", "21"], ["table", "unit_price_override", "22"], ["cabinet", "unit_price_override", "23"], ["counter", "quantity", "3"]]) await staff.typeInOutput(page, line, field, value, { saved: false });
    await staff.idle(page);
    const typed = { ...BEFORE, carpet: ["15.00", "150.00"], vinyl: ["10.40", "104.00"], lamp: ["21.00", "63.00"], table: ["22.00", "44.00"], cabinet: ["23.00", "115.00"] };
    await checkOutput(flow, typed, "as typed");
    await left("at a quantity typed in Output");

    // Only the line that staff picked an item for takes another price, at this Confirm.
    await pick("lamp");
    const picked = { ...typed, lamp: ["11.70", "35.10"] };
    await confirmAgain(flow, picked, "after an item was picked for a line with a typed price");
    await named("lamp", "after an item was picked");
    await left("after Confirm");
    await run.openPanel(page, "output");
    const excel = { amounts: { carpet: 150, vinyl: 104, door: 1000, chair: "Included", counter: LATER[1], lamp: 35.1, table: 44, cabinet: 115 },
      totals: [1448.1, 130.33, 1578.43], currency: "SGD" };
    await checkExcel(flow, excel, "after an item was picked");

    await staff.typeInOutput(page, "counter", "unit", "sets");
    await left("at a unit typed in Output");
    await flow.refresh();
    await left("after a refresh");
    // The block's tick, pressed for other lines, changes nothing for it; the block's X takes it out and the same block's tick puts it back.
    await flow.decideBlock("Unmatched", "Bespoke Works", "Include");
    await left("after the block's tick");
    assert(await page.evaluate(() => state.outputRows.length > 0 && !outputIsOlder()), "a tick that changes nothing asks for a new Confirm");
    await flow.decideBlock("Unmatched", "Bespoke Works", "Exclude");
    same(await basisSays(page, "counter"), ["Unmatched", false], "the block's X takes the line to another block");
    await flow.decideBlock("Unmatched", "Bespoke Works", "Include");
    await left("after the block's X and tick");
    await confirmAgain(flow, picked, "after the block's X and tick, at another unit");
    await left("after Confirm at another unit");
    await run.openPanel(page, "output");
    await checkExcel(flow, excel, "after the block's X and tick");
    // Another quantity from Re, then the line's tick.
    await run.moveTo(page, "203.0.113.18");
    await flow.revise("counter", "Make it 4", { text: NAMES.counter, tag: null, quantity: 4, unit: null });
    await flow.decideLine("counter", "Include");
    await confirmAgain(flow, picked, "after Re gave another quantity and staff ticked the line");
    await left("after Re");

    // Re-Analyse keeps the typed prices. An item picked then brings its own as well, and Output names that line too.
    await flow.analyseAgain(cannedDraft(LINES.map((line) => ({ ...line, ...(AS_ANALYSED[line.id] || {}) }))));
    await pick("lamp");
    await pick("cabinet");
    picked.cabinet = ["21.60", "108.00"];
    await confirmAgain(flow, picked, "after Re-Analyse and an item picked for a line with a typed price");
    await named("cabinet", "after Re-Analyse");

    // The same when the quote's currency has changed since: Confirm says which other prices no longer count, and the next one prices the line.
    const id = await flow.quoteId();
    await flow.toDashboard();
    await referenceChanged(flow, id, { currency: "EUR" });
    await pick("table");
    await confirmTells(flow, [["carpet", "SGD 15.00"], ["door", "SGD 500.00"]], "after an item was picked in another currency");
    await confirmAgain(flow, { ...picked, carpet: ASKED, door: ASKED, table: ["15.00", "30.00"] }, "after an item was picked in another currency");
  },
};

// The group a line stands in on Quote Basis, and whether it reads "Price to be discussed" there.
async function basisSays(page, id) {
  await run.openPanel(page, "basis");
  return page.locator(`#basisReviewSurface li[data-basis-key="${id}"]`).evaluate((row) => (
    [row.closest(".basis-review-grid").getAttribute("aria-label"), row.innerText.includes("Price to be discussed")]));
}

// Use reference price in the row's own price cell; the server answers it.
async function pressUseReferencePrice(page, line) {
  const index = await staff.outputIndex(page, line);
  await page.locator(`#pricingMatchesBody tr[data-output-row="${index}"] [data-output-edit-field="unit_price_override"]`).first().click();
  await page.locator("#pricingMatchesBody [data-output-reference-action]").first().click();
}

async function chooseListPrice(page, line) {
  await pressUseReferencePrice(page, line);
  await page.waitForFunction((id) => !state.outputReferenceSelection && state.outputRows.find((row) => row.source_basis_line_id === id)?.pricing_authority?.variant === "catalog", line, { timeout: 30000 });
  await staff.idle(page);
}

async function resetBasis(page) {
  await run.openPanel(page, "basis");
  await new SavedChanges(run).resetDraft(page, "resetQuoteBasisButton");
  await staff.idle(page);
}

// What the Analysis Findings on Quote Basis say.
async function findings(page) {
  const shown = page.locator("#basisReviewSurface").getByText(/^Re-Analyse (put|wrote|found) /);
  return (await shown.count()) ? shown.allInnerTexts() : [];
}

// 200 rows through a change of currency: every row ends right, the message can be read and closed, and Confirm takes about
// as long as it did before the change.
async function long() {
  const page = await run.signedInPage(), flow = new QuoteFlow(run, page), seconds = {};
  const confirm = async (name) => {
    await run.openPanel(page, "basis");
    const start = Date.now();
    await run.confirm(page, { goOn: false });
    await page.waitForFunction(() => !appIsBusy() && (state.activeSidePanel === "customer" || !document.querySelector("#stepMessagePopup").hidden), null, { timeout: 120000 });
    seconds[name] = (Date.now() - start) / 1000;
    await staff.idle(page);
    if (await page.evaluate(() => state.activeSidePanel === "customer")) await run.finishDetails(page);
    return page.evaluate(() => state.activeSidePanel);
  };
  const rows = async (price) => {
    const shown = await page.evaluate(() => state.outputRows.map((row) => [row.source_basis_line_id, outputCellDisplayValue(row, "quoted_unit_price")]));
    const expected = (id) => (id.startsWith("tile-") ? "14.40" : id.startsWith("typed-") ? price : id.startsWith("later-") ? "-" : "Included");
    same([shown.length, shown.filter(([id, value]) => value !== expected(id)).slice(0, 5)], [LONG.length + SERVICES.length, []], "a long quote's rows are not as expected");
  };
  await run.buildToBasis(page);
  for (const [group, section] of [["Matched", "Synthetic Floors"], ["Unmatched", "Bespoke Works"]]) await flow.decideBlock(group, section, "Include");
  await staff.decideAll(page);
  same(await confirm("before"), "output", "a long quote was not confirmed");
  for (const { id } of LONG.filter((line) => line.id.startsWith("typed-"))) await staff.typeInOutput(page, id, "unit_price_override", "500", { saved: false });
  await staff.idle(page);
  await rows("500.00");

  const id = await flow.quoteId();
  await flow.toDashboard();
  await referenceChanged(flow, id, { currency: "EUR" });
  // The message opens on a phone, with no change of size after it.
  await page.setViewportSize({ width: 320, height: 568 });
  same(await confirm("told"), "basis", "Confirm says nothing on a long quote");
  // On a phone it is taller than the screen: its X stays in reach, and the keys scroll the words to their end (#430).
  for (const [width, height] of [[320, 568], [390, 844], [667, 375]]) {
    await page.setViewportSize({ width, height });
    const message = () => page.evaluate(() => {
      const [popup, words, close] = ["#stepMessagePopup", "#stepMessagePopupMessages", "#stepMessagePopupClose"].map((one) => document.querySelector(one));
      const range = document.createRange(), [box, shown, button] = [popup, words, close].map((one) => one.getBoundingClientRect());
      const text = words.lastElementChild.firstChild, sees = (at) => {
        range.setStart(text, at); range.setEnd(text, at + 1);
        const letter = range.getBoundingClientRect();
        return letter.top >= shown.top && letter.bottom <= shown.bottom;
      };
      return { inside: box.top >= 0 && box.left >= 0 && box.bottom <= innerHeight && box.right <= innerWidth,
        xInReach: close.contains(document.elementFromPoint(button.left + button.width / 2, button.top + button.height / 2)),
        sees: [sees(0), sees(text.length - 1)], focused: document.activeElement === words, stop: words.tabIndex };
    });
    // The page hears of its new size with the next frame.
    await page.evaluate(() => new Promise((resolve) => { requestAnimationFrame(() => requestAnimationFrame(resolve)); }));
    // Chrome lets the keys into every box that scrolls; Safari only into one that Tab stops at (stop).
    const first = await message();
    await page.locator("#stepMessagePopupClose").focus();
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("End");
    await page.waitForFunction(() => { const { scrollTop, scrollHeight, clientHeight } = document.querySelector("#stepMessagePopupMessages"); return scrollTop + clientHeight >= scrollHeight - 1; });
    same([first, await message()], [{ inside: true, xInReach: true, sees: [true, false], focused: false, stop: 0 }, { inside: true, xInReach: true, sees: [false, true], focused: true, stop: 0 }],
      `the message cannot be read and closed on a screen of ${width} x ${height}`);
    await page.keyboard.press("Home");
    await page.waitForFunction(() => document.querySelector("#stepMessagePopupMessages").scrollTop === 0);
    await page.evaluate(() => document.activeElement.blur());
  }
  const told = [];
  for (const [width, height] of [[1280, 900], [1366, 768]]) {
    await page.setViewportSize({ width, height });
    told.push(await page.evaluate(() => {
    const [popup, words, close] = ["#stepMessagePopup", "#stepMessagePopupMessages", "#stepMessagePopupClose"].map((one) => document.querySelector(one));
    const inside = (box) => box.top >= 0 && box.left >= 0 && box.bottom <= innerHeight && box.right <= innerWidth;
    return { named: words.innerText.split("SGD 500.00").length - 1, more: words.innerText.includes(" and 20 more, so they no longer count."), inside: [popup, close].map((one) => inside(one.getBoundingClientRect())),
      stops: words.tabIndex === 0, scrolls: words.scrollHeight > words.clientHeight };
    }));
  }
  // The first 20 by name, then how many more: 40 would take the message off the screen.
  same(told, told.map(({ scrolls }) => ({ named: 20, more: true, inside: [true, true], stops: scrolls, scrolls })), "the message on a long quote cannot be read and closed");
  await page.setViewportSize({ width: 1280, height: 900 });
  same(await confirm("after"), "output", "a second Confirm did not go on");
  await rows("???");
  assert(seconds.told < 5 && seconds.after < 4 * seconds.before + 10, "Confirm takes much longer on a long quote after the change", seconds);
  return seconds;
}

try {
  await run.start(cannedDraft(part === "long" ? LONG : LINES), { storage: "sqlite" });
  await run.seedDatabase();
  const seconds = part === "long" ? await long() : await parts[part](part === "picked" ? null : await finishedQuote());
  run.finish({ part, ...(seconds ? { seconds } : {}) });
} catch (error) {
  run.fail(error);
} finally {
  await run.close();
}
